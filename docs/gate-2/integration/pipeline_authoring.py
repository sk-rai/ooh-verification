"""Owner-scoped form authoring for the disposable Gate 2 pipeline lab."""

from datetime import timedelta
import os
import json
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import Field, field_validator
from sqlalchemy import text

from app.core.database import get_db
from app.api.admin_demo_forms import DEMO_IDS, demo_path
from app.services.inspection_original_storage import get_inspection_original_storage
from pipeline_pilot import pilot_scope, require_pilot_campaign
from app.core.deps import get_current_client
from app.core.inspection_authz import lock_active_tenant
from app.services.inspection_submission import utc_timestamp

from pipeline_evidence import configuration
from pipeline_transport import VENDOR_IDENTIFIER, PROFILE, WireError, WireModel, uuid_text

router = APIRouter(prefix="/api/v2")
multi_authoring_router = APIRouter(prefix="/api/v3")
Database = Annotated[object, Depends(get_db)]


async def get_owner(request: Request, owner=Depends(get_current_client)):
    if str(owner.tenant_id) != str(request.state.tenant_id):
        raise WireError(403, "TENANT_SCOPE_MISMATCH")
    pilot = pilot_scope()
    if pilot and owner.email.lower() != pilot.owner_email:
        raise WireError(403, "INSPECTION_PILOT_UNAVAILABLE")
    return owner


Owner = Annotated[object, Depends(get_owner)]


class Rules(WireModel):
    rule_version: int = Field(ge=1, le=1)
    required_capabilities: list[str] = Field(max_length=3)
    fields: list[dict] = Field(max_length=32)
    slots: list[dict] = Field(max_length=16)


class Draft(WireModel):
    title: str = Field(min_length=1, max_length=120)
    rules: Rules


class DraftUpdate(Draft):
    expected_revision: int = Field(ge=1)


class Publish(WireModel):
    expected_revision: int = Field(ge=1)


class Assignment(WireModel):
    form_version_id: str
    vendor_id: str
    expires_in_hours: int = Field(default=168, ge=1, le=720)


class CampaignInspectionAssignment(Assignment):
    campaign_assignment_id: str

    _membership_uuid = field_validator("campaign_assignment_id")(uuid_text)


class MultiDocumentAssignment(WireModel):
    form_version_ids: list[str] = Field(min_length=2, max_length=2)
    vendor_id: str
    expires_in_hours: int = Field(default=168, ge=1, le=720)


class CampaignMultiDocumentAssignment(MultiDocumentAssignment):
    campaign_assignment_id: str

    _membership_uuid = field_validator("campaign_assignment_id")(uuid_text)


class CorrectionRequest(WireModel):
    source_submission_id: str
    reason: str = Field(min_length=1, max_length=1000)
    replace_follow_up_visit_id: str | None = None

    _uuid_fields = field_validator("source_submission_id")(uuid_text)

    @field_validator("replace_follow_up_visit_id")
    @classmethod
    def validate_replacement_id(cls, value):
        return uuid_text(value) if value is not None else None

    @field_validator("reason", mode="before")
    @classmethod
    def normalize_reason(cls, value):
        return value.strip() if isinstance(value, str) else value


class CorrectionDecisionRequest(WireModel):
    source_submission_id: str
    follow_up_submission_id: str
    outcome: Literal["accepted", "rejected"]
    reason: str | None = Field(default=None, min_length=1, max_length=1000)

    _uuid_fields = field_validator("source_submission_id", "follow_up_submission_id")(uuid_text)

    @field_validator("reason", mode="before")
    @classmethod
    def normalize_reason(cls, value):
        return value.strip() if isinstance(value, str) else value


def scope(owner):
    return {"tenant": owner.tenant_id, "owner": owner.client_id}


def wire_uuid(value):
    try:
        return UUID(uuid_text(value))
    except ValueError as error:
        raise WireError(422, "INVALID_REQUEST") from error


def check_rules(rules):
    # The first authored slice uses two issued items and the reviewed photo target.
    package = rules | dict(tenant_id="tenant", owner_client_id="owner", vendor_id="vendor",
                           visit_id="visit", assignment_id="assign", generation=1,
                           document_instance_id="document", form_version_id="form",
                           repeat_items=["item-a", "item-b"])
    supported = ["repeat-same-item", "conditional-photo", "fixed-scale-decimal"]
    try:
        errors = configuration(package, {"client_capabilities": supported})
    except (TypeError, KeyError, ValueError) as error:
        raise WireError(422, "INVALID_REQUEST") from error
    if errors:
        raise WireError(422, "FORM_CONFIGURATION_INVALID", configuration_errors=errors)
    if set(rules["required_capabilities"]) != set(supported):
        raise WireError(422, "UNSUPPORTED_FORM_SHAPE")
    fields = {field["id"]: field for field in rules["fields"]}
    if fields.get("result", {}).get("scope") != "item" or [
        (slot["field_id"], slot["id"]) for slot in rules["slots"]
    ] != [("result", "photo")]:
        raise WireError(422, "UNSUPPORTED_FORM_SHAPE")


client_profile_router = APIRouter(prefix="/api")


@client_profile_router.get("/clients/me")
async def local_client_profile(owner: Owner):
    return {
        "client_id": str(owner.client_id),
        "tenant_id": str(owner.tenant_id),
        "email": owner.email,
        "company_name": owner.company_name,
        "subscription_tier": owner.subscription_tier.value,
    }


def draft_summary(row):
    return {
        "draft_id": str(row["id"]),
        "title": row["title"],
        "revision": row["revision"],
        "published_form_version_id": (
            str(row["form_version_id"]) if row["form_version_id"] is not None else None
        ),
    }


@router.get("/inspection-form-drafts")
async def list_drafts(
    owner: Owner, db: Database,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    after_draft_id: str | None = None,
):
    await lock_active_tenant(db, owner.tenant_id)
    params = scope(owner) | {
        "after": wire_uuid(after_draft_id) if after_draft_id is not None else None,
        "limit": limit + 1,
    }
    rows = (await db.execute(text("""
        SELECT d.id, d.title, d.revision, p.form_version_id
        FROM gate2_form_draft d
        LEFT JOIN gate2_published_form p
          ON p.draft_id = d.id AND p.draft_revision = d.revision
          AND p.tenant_id = d.tenant_id AND p.owner_client_id = d.owner_client_id
        WHERE d.tenant_id = :tenant AND d.owner_client_id = :owner
          AND (CAST(:after AS uuid) IS NULL OR d.id > CAST(:after AS uuid))
        ORDER BY d.id
        LIMIT :limit
    """), params)).mappings().all()
    page = rows[:limit]
    return {
        "drafts": [draft_summary(row) for row in page],
        "next_after_draft_id": str(page[-1]["id"]) if len(rows) > limit else None,
    }


@router.get("/inspection-form-drafts/{draft_id}")
async def read_draft(draft_id: str, owner: Owner, db: Database):
    await lock_active_tenant(db, owner.tenant_id)
    params = scope(owner) | {"id": wire_uuid(draft_id)}
    row = (await db.execute(text("""
        SELECT d.id, d.title, d.revision, d.rules, p.form_version_id
        FROM gate2_form_draft d
        LEFT JOIN gate2_published_form p
          ON p.draft_id = d.id AND p.draft_revision = d.revision
          AND p.tenant_id = d.tenant_id AND p.owner_client_id = d.owner_client_id
        WHERE d.id = :id AND d.tenant_id = :tenant AND d.owner_client_id = :owner
    """), params)).mappings().one_or_none()
    if row is None:
        raise WireError(404, "FORM_DRAFT_NOT_FOUND")
    return draft_summary(row) | {"rules": row["rules"]}


@router.post("/inspection-form-drafts", status_code=201)
async def create_draft(body: Draft, owner: Owner, db: Database):
    await lock_active_tenant(db, owner.tenant_id)
    form_id = uuid4()
    await db.execute(text("""
        INSERT INTO gate2_form_draft(id,tenant_id,owner_client_id,revision,title,rules)
        VALUES (:id,:tenant,:owner,1,:title,CAST(:rules AS jsonb))
    """), scope(owner) | dict(id=form_id, title=body.title, rules=body.rules.model_dump_json()))
    await db.commit()
    return {"draft_id": str(form_id), "revision": 1}


async def locked_draft(db, owner, draft_id, expected):
    await lock_active_tenant(db, owner.tenant_id)
    row = (await db.execute(text("""
        SELECT revision,title,rules FROM gate2_form_draft
        WHERE id=:id AND tenant_id=:tenant AND owner_client_id=:owner FOR UPDATE
    """), scope(owner) | {"id": wire_uuid(draft_id)})).mappings().one_or_none()
    if row is None:
        raise WireError(404, "FORM_DRAFT_NOT_FOUND")
    if row["revision"] != expected:
        raise WireError(409, "FORM_DRAFT_REVISION_CONFLICT", current_revision=row["revision"])
    return row


@router.put("/inspection-form-drafts/{draft_id}")
async def update_draft(draft_id: str, body: DraftUpdate, owner: Owner, db: Database):
    row = await locked_draft(db, owner, draft_id, body.expected_revision)
    revision = row["revision"] + 1
    await db.execute(text("""
        UPDATE gate2_form_draft SET revision=:revision,title=:title,rules=CAST(:rules AS jsonb)
        WHERE id=:id AND tenant_id=:tenant AND owner_client_id=:owner
    """), scope(owner) | dict(id=wire_uuid(draft_id), revision=revision, title=body.title,
                            rules=body.rules.model_dump_json()))
    await db.commit()
    return {"draft_id": draft_id, "revision": revision}


@router.post("/inspection-form-drafts/{draft_id}/publish", status_code=201)
async def publish(draft_id: str, body: Publish, owner: Owner, db: Database):
    row = await locked_draft(db, owner, draft_id, body.expected_revision)
    params = scope(owner) | dict(id=wire_uuid(draft_id), revision=row["revision"])
    exists = await db.scalar(text("""
        SELECT form_version_id FROM gate2_published_form WHERE draft_id=:id AND draft_revision=:revision
    """), params)
    if exists:
        raise WireError(409, "FORM_DRAFT_ALREADY_PUBLISHED")
    check_rules(row["rules"])
    version = uuid4()
    definition = {"gate2_pipeline": row["rules"] | {"repeat_items": [str(uuid4()), str(uuid4())]},
                  "gate2_title": row["title"]}
    await db.execute(text("""
        INSERT INTO inspection_form_version(id,tenant_id,owner_client_id,definition)
        VALUES (:version,:tenant,:owner,CAST(:definition AS jsonb))
    """), params | dict(version=version, definition=json.dumps(definition)))
    await db.execute(text("""
        INSERT INTO gate2_published_form(draft_id,tenant_id,owner_client_id,draft_revision,form_version_id)
        VALUES (:id,:tenant,:owner,:revision,:version)
    """), params | {"version": version})
    await db.commit()
    return {"draft_id": draft_id, "draft_revision": row["revision"], "form_version_id": str(version)}


ASSIGNABLE_VENDOR = """
    v.tenant_id=:tenant AND v.status='active' AND v.vendor_id<>'REVIEW'
    AND (v.created_by_client_id=:owner OR EXISTS (
        SELECT 1 FROM vendor_client_associations a WHERE a.vendor_id=v.vendor_id
        AND a.client_id=:owner AND a.tenant_id=:tenant AND a.status='active'))
"""

@multi_authoring_router.get("/inspection-visits/{visit_id}/submission")
async def review_submission(visit_id: str, owner: Owner, db: Database):
    """Return the sealed Gate 2 snapshot and its exact pinned definitions."""
    params = scope(owner) | {"visit": wire_uuid(visit_id)}
    await lock_active_tenant(db, owner.tenant_id)
    rows = (await db.execute(text("""
        SELECT s.id AS submission_id, v.id AS visit_id, s.assignment_id, s.generation,
               s.accepted_revision, s.submitted_at, s.manifest_digest,
               m.ordinal, m.document_instance_id, m.revision_id,
               d.form_version_id, f.definition, r.content, r.digest
        FROM inspection_visit v
        JOIN inspection_visit_submission s ON s.visit_id = v.id AND s.sealed
        JOIN inspection_submission_document m ON m.submission_id = s.id AND m.visit_id = v.id
        JOIN inspection_document_instance d ON d.id = m.document_instance_id AND d.visit_id = v.id
        JOIN inspection_document_revision r ON r.id = m.revision_id AND r.visit_id = v.id
            AND r.document_instance_id = d.id
        JOIN inspection_form_version f ON f.id = d.form_version_id
            AND f.tenant_id = v.tenant_id AND f.owner_client_id = v.owner_client_id
        WHERE v.id = :visit AND v.tenant_id = :tenant AND v.owner_client_id = :owner
        ORDER BY m.ordinal
    """), params)).mappings().all()
    if not rows or any(
        not isinstance(row["definition"].get("gate2_pipeline"), dict) for row in rows
    ):
        raise WireError(404, "SEALED_SUBMISSION_NOT_FOUND")

    submission = rows[0]
    documents = []
    for row in rows:
        snapshot = json.loads(row["content"])
        documents.append({
            "ordinal": row["ordinal"],
            "document_instance_id": str(row["document_instance_id"]),
            "revision_id": str(row["revision_id"]),
            "form_version_id": str(row["form_version_id"]),
            "digest": row["digest"],
            "title": row["definition"].get("gate2_title"),
            "definition": row["definition"]["gate2_pipeline"],
            "answers": snapshot["answers"],
            "evidence": snapshot["evidence"],
        })
    return {
        "profile": PROFILE,
        "submission_id": str(submission["submission_id"]),
        "visit_id": str(submission["visit_id"]),
        "assignment_id": str(submission["assignment_id"]),
        "generation": submission["generation"],
        "accepted_revision": submission["accepted_revision"],
        "submitted_at": utc_timestamp(submission["submitted_at"]),
        "manifest_digest": submission["manifest_digest"],
        "documents": documents,
    }


@router.get("/inspection-form-versions")
async def list_form_versions(owner: Owner, db: Database):
    await lock_active_tenant(db, owner.tenant_id)
    rows = (await db.execute(text("""
        SELECT p.form_version_id,p.draft_id,p.draft_revision,
               f.definition->>'gate2_title' AS title,f.published_at
        FROM gate2_published_form p
        JOIN inspection_form_version f ON f.id=p.form_version_id
        WHERE p.tenant_id=:tenant AND p.owner_client_id=:owner
        ORDER BY f.published_at DESC,p.form_version_id
    """), scope(owner))).mappings().all()
    return {"versions": [
        dict(row) | {"published_at": utc_timestamp(row["published_at"])}
        for row in rows
    ]}


@router.get("/inspection-assignable-vendors")
async def list_assignable_vendors(owner: Owner, db: Database):
    await lock_active_tenant(db, owner.tenant_id)
    rows = (await db.execute(text(f"""
        SELECT v.vendor_id,v.name FROM vendors v
        WHERE {ASSIGNABLE_VENDOR} ORDER BY v.name,v.vendor_id
    """), scope(owner))).mappings().all()
    pilot = pilot_scope()
    return {"vendors": [dict(row) for row in rows if not pilot or row["vendor_id"] == pilot.vendor_id]}


async def recall_assignment(db, attempt):
    # Hold the owner lock through the write and commit so concurrent
    # requests for the same owner cannot both create a visit for one key.
    await db.execute(text("""
        SELECT client_id FROM clients
        WHERE client_id=:owner AND tenant_id=:tenant FOR UPDATE
    """), attempt)
    stored = (await db.execute(text("""
        SELECT request, response FROM gate2_assignment_attempt
        WHERE tenant_id=:tenant AND owner_client_id=:owner AND attempt_key=:key
    """), attempt)).mappings().one_or_none()
    if stored is None:
        return None
    if stored["request"] != json.loads(attempt["request"]):
        raise WireError(409, "IDEMPOTENCY_PAYLOAD_MISMATCH")
    return stored["response"]


@router.post("/inspection-assignments", status_code=201)
async def assign(
    body: Assignment, owner: Owner, db: Database,
    idempotency_key: Annotated[str | None, Header(
        alias="Idempotency-Key", min_length=1, max_length=128,
        pattern=r"^[A-Za-z0-9_-]+$",
    )] = None,
):
    return await create_assignment(body, [body.form_version_id], owner, db, idempotency_key)


@multi_authoring_router.post("/inspection-assignments", status_code=201)
async def assign_multiple(
    body: MultiDocumentAssignment, owner: Owner, db: Database,
    idempotency_key: Annotated[str, Header(
        alias="Idempotency-Key", min_length=1, max_length=128,
        pattern=r"^[A-Za-z0-9_-]+$",
    )],
):
    return await create_assignment(body, body.form_version_ids, owner, db, idempotency_key)


@router.get("/campaigns/{campaign_id}/inspections")
async def list_campaign_inspections(
    campaign_id: str, owner: Owner, db: Database,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    after_visit_id: str | None = None,
):
    return await campaign_inspection_listing(
        campaign_id, owner, db, limit, after_visit_id,
        multi_document=False,
    )


@multi_authoring_router.get("/campaigns/{campaign_id}/inspections")
async def list_campaign_multi_document_inspections(
    campaign_id: str, owner: Owner, db: Database,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    after_visit_id: str | None = None,
):
    return await campaign_inspection_listing(
        campaign_id, owner, db, limit, after_visit_id,
        multi_document=True,
    )


async def campaign_inspection_listing(
    campaign_id, owner, db, limit, after_visit_id, *,
    multi_document,
):
    params = scope(owner) | {
        "multi_document": multi_document,
        "campaign": wire_uuid(campaign_id),
        "cursor": wire_uuid(after_visit_id) if after_visit_id is not None else None,
        "limit": limit + 1,
    }
    pilot = require_pilot_campaign(params["campaign"])
    params["pilot_vendor"] = pilot.vendor_id if pilot else None
    await lock_active_tenant(db, owner.tenant_id)

    campaign = (await db.execute(text("""
        SELECT status::text AS status, start_date, end_date
        FROM public.campaigns
        WHERE campaign_id = :campaign AND tenant_id = :tenant AND client_id = :owner
        FOR SHARE
    """), params)).mappings().one_or_none()
    if campaign is None:
        raise WireError(404, "CAMPAIGN_NOT_FOUND")

    now = await db.scalar(text("SELECT clock_timestamp()"))
    issuance_open = (
        campaign["status"] == "active"
        and campaign["start_date"] <= now < campaign["end_date"]
    )

    memberships = (await db.execute(text(f"""
        SELECT m.assignment_id AS campaign_assignment_id, v.vendor_id, v.name
        FROM public.campaign_vendor_assignments m
        JOIN public.vendors v ON v.vendor_id = m.vendor_id
        WHERE m.campaign_id = :campaign AND {ASSIGNABLE_VENDOR}
        ORDER BY v.name, v.vendor_id
    """), params)).mappings().all()

    rows = (await db.execute(text("""
        SELECT l.visit_id, l.inspection_assignment_id AS assignment_id,
               l.campaign_assignment_id, l.generation, a.vendor_id,
               v.revision, v.expires_at, v.revoked_at, v.submitted_at,
               (m.assignment_id IS NOT NULL AND v.assignment_id = l.inspection_assignment_id
                AND v.generation = l.generation) AS membership_current,
               d.form_version_id, f.definition->>'gate2_title' AS title,
               s.id AS submission_id,
               (
                   SELECT jsonb_agg(
                       jsonb_build_object(
                           'ordinal', x.ordinal,
                           'form_version_id', x.form_version_id,
                           'title', xf.definition->>'gate2_title'
                       )
                       ORDER BY x.ordinal
                   )
                   FROM inspection_document_instance x
                   JOIN inspection_form_version xf
                     ON xf.id = x.form_version_id
                   WHERE x.visit_id = l.visit_id
               ) AS document_versions
        FROM public.inspection_campaign_link l
        JOIN public.inspection_visit v ON v.id = l.visit_id
        JOIN public.inspection_workflow_version w
          ON w.id = v.workflow_version_id
        JOIN public.inspection_assignment a ON a.id = l.inspection_assignment_id
        JOIN public.inspection_document_instance d
          ON d.visit_id = l.visit_id AND d.ordinal = 1
        JOIN public.inspection_form_version f ON f.id = d.form_version_id
        LEFT JOIN public.campaign_vendor_assignments m
          ON m.assignment_id = l.campaign_assignment_id
         AND m.campaign_id = l.campaign_id AND m.vendor_id = a.vendor_id
        LEFT JOIN public.inspection_visit_submission s ON s.visit_id = l.visit_id AND s.sealed
        WHERE l.campaign_id = :campaign AND l.tenant_id = :tenant
          AND l.owner_client_id = :owner
          AND w.multi_document_submission = :multi_document
          AND (CAST(:pilot_vendor AS text) IS NULL OR a.vendor_id = :pilot_vendor)
          AND (CAST(:cursor AS uuid) IS NULL OR l.visit_id > CAST(:cursor AS uuid))
        ORDER BY l.visit_id
        LIMIT :limit
    """), params)).mappings().all()

    inspections = []
    for row in rows[:limit]:
        if row["submitted_at"] is not None:
            status = "submitted"
        elif row["revoked_at"] is not None:
            status = "revoked"
        elif not row["membership_current"]:
            status = "membership_lost"
        elif now > row["expires_at"]:
            status = "expired"
        else:
            status = "open"
        inspections.append({
            "visit_id": str(row["visit_id"]),
            "assignment_id": str(row["assignment_id"]),
            "campaign_assignment_id": str(row["campaign_assignment_id"]),
            "generation": row["generation"],
            "vendor_id": row["vendor_id"],
            "revision": row["revision"],
            "expires_at": utc_timestamp(row["expires_at"]),
            "form_version_id": str(row["form_version_id"]),
            "title": row["title"],
            "status": status,
            "membership_current": row["membership_current"],
            "submission_id": str(row["submission_id"]) if row["submission_id"] else None,
        })

        if multi_document:
            inspections[-1]["documents"] = row["document_versions"]

    if multi_document:
        issuance_open = issuance_open and (
            os.getenv("GATE3_V3_ISSUANCE_ENABLED", "false").lower()
            == "true"
        )

    return {
        "campaign_id": str(params["campaign"]),
        "issuance_open": issuance_open,
        "assignable_memberships": [
            dict(row) | {"campaign_assignment_id": str(row["campaign_assignment_id"])}
            for row in memberships if not pilot or row["vendor_id"] == pilot.vendor_id
        ],
        "inspections": inspections,
        "next_after_visit_id": inspections[-1]["visit_id"] if len(rows) > limit else None,
    }


@router.post("/campaigns/{campaign_id}/inspection-assignments", status_code=201)
async def assign_campaign_inspection(
    campaign_id: str, body: CampaignInspectionAssignment, owner: Owner, db: Database,
    idempotency_key: Annotated[str, Header(
        alias="Idempotency-Key", min_length=1, max_length=128,
        pattern=r"^[A-Za-z0-9_-]+$",
    )],
):
    campaign = wire_uuid(campaign_id)
    pilot = require_pilot_campaign(campaign)
    if pilot and body.vendor_id != pilot.vendor_id:
        raise WireError(404, "ASSIGNABLE_VENDOR_NOT_FOUND")
    return await create_assignment(
        body, [body.form_version_id], owner, db, idempotency_key,
        campaign_id=campaign,
    )


@multi_authoring_router.post(
    "/campaigns/{campaign_id}/inspection-assignments",
    status_code=201,
)
async def assign_campaign_multi_document(
    campaign_id: str, body: CampaignMultiDocumentAssignment,
    owner: Owner, db: Database,
    idempotency_key: Annotated[str, Header(
        alias="Idempotency-Key", min_length=1, max_length=128,
        pattern=r"^[A-Za-z0-9_-]+$",
    )],
):
    campaign = wire_uuid(campaign_id)
    pilot = require_pilot_campaign(campaign)

    if pilot and body.vendor_id != pilot.vendor_id:
        raise WireError(404, "ASSIGNABLE_VENDOR_NOT_FOUND")

    return await create_assignment(
        body, body.form_version_ids, owner, db, idempotency_key,
        campaign_id=campaign,
        allow_new=(
            os.getenv("GATE3_V3_ISSUANCE_ENABLED", "false").lower()
            == "true"
        ),
    )


async def lock_campaign_membership(db, params):
    campaign = (await db.execute(text("""
        SELECT status::text AS status, start_date, end_date
        FROM public.campaigns
        WHERE campaign_id = :campaign AND tenant_id = :tenant AND client_id = :owner
        FOR SHARE
    """), params)).mappings().one_or_none()
    if campaign is None:
        raise WireError(404, "CAMPAIGN_NOT_FOUND")
    membership = await db.scalar(text("""
        SELECT assignment_id
        FROM public.campaign_vendor_assignments
        WHERE assignment_id = :membership AND campaign_id = :campaign AND vendor_id = :vendor
        FOR SHARE
    """), params)
    if membership is None:
        raise WireError(404, "CAMPAIGN_MEMBERSHIP_NOT_FOUND")
    now = await db.scalar(text("SELECT clock_timestamp()"))
    if campaign["status"] != "active" or not campaign["start_date"] <= now < campaign["end_date"]:
        raise WireError(409, "CAMPAIGN_INSPECTION_WINDOW_CLOSED")
    return campaign["end_date"]


async def create_assignment(
    body, form_version_ids, owner, db, idempotency_key, *,
    campaign_id=None, allow_new=True,
):
    if not VENDOR_IDENTIFIER.fullmatch(body.vendor_id):
        raise WireError(422, "INVALID_REQUEST")
    versions = [wire_uuid(value) for value in form_version_ids]
    await lock_active_tenant(db, owner.tenant_id)
    params = scope(owner) | {"vendor": body.vendor_id}
    attempt = None
    if idempotency_key is not None:
        request = body.model_dump()
        if campaign_id is not None:
            request = request | {"campaign_id": str(campaign_id)}

            if len(versions) == 1:
                request["form_version_id"] = str(versions[0])
            else:
                request["form_version_ids"] = [
                    str(version) for version in versions
                ]
        attempt = params | {
            "key": idempotency_key,
            "request": json.dumps(request, sort_keys=True, separators=(",", ":")),
        }
        replay = await recall_assignment(db, attempt)
        if replay is not None:
            return replay

    if not allow_new:
        raise WireError(503, "V3_ISSUANCE_DISABLED")

    documents = []
    for ordinal, version in enumerate(versions, 1):
        definition = await db.scalar(text("""
            SELECT f.definition
            FROM gate2_published_form p JOIN inspection_form_version f ON f.id = p.form_version_id
            WHERE p.form_version_id = :version AND p.tenant_id = :tenant
              AND p.owner_client_id = :owner
        """), params | {"version": version})
        if definition is None:
            raise WireError(404, "PUBLISHED_FORM_NOT_FOUND")
        documents.append({
            "document": uuid4(), "requirement": uuid4(), "version": version,
            "ordinal": ordinal, "definition": definition,
        })
    vendor = await db.scalar(text(f"""
        SELECT v.vendor_id FROM vendors v
        WHERE v.vendor_id=:vendor AND {ASSIGNABLE_VENDOR}
        FOR UPDATE
    """), params)
    if vendor is None or vendor == "REVIEW":
        raise WireError(404, "ASSIGNABLE_VENDOR_NOT_FOUND")
    campaign_params = None
    deadline = None
    if campaign_id is not None:
        campaign_params = params | {
            "campaign": campaign_id,
            "membership": UUID(body.campaign_assignment_id),
        }
        deadline = await lock_campaign_membership(db, campaign_params)
    response = await provision_assignment(
        db, params, documents, body.expires_in_hours, deadline=deadline,
    )
    if campaign_params is not None:
        await record_campaign_link(db, campaign_params, response)
    if attempt is not None:
        await db.execute(text("""
            INSERT INTO gate2_assignment_attempt
                (tenant_id,owner_client_id,attempt_key,visit_id,request,response)
            VALUES (:tenant,:owner,:key,:visit,CAST(:request AS jsonb),CAST(:response AS jsonb))
        """), attempt | {"visit": UUID(response["visit_id"]), "response": json.dumps(response)})
    await db.commit()
    return response


async def record_campaign_link(db, params, response):
    await db.execute(text("""
        INSERT INTO public.inspection_campaign_link (
            visit_id, tenant_id, owner_client_id, inspection_assignment_id,
            generation, campaign_id, campaign_assignment_id
        ) VALUES (
            :visit, :tenant, :owner, :assignment,
            :generation, :campaign, :membership
        )
    """), params | {
        "visit": UUID(response["visit_id"]),
        "assignment": UUID(response["assignment_id"]),
        "generation": response["generation"],
    })


async def provision_assignment(db, params, documents, expires_in_hours, *, deadline=None):
    """Issue and pin a visit in the caller’s transaction."""
    multi_document = len(documents) == 2
    visit, assignment, workflow = (uuid4() for _ in range(3))
    now = await db.scalar(text("SELECT clock_timestamp()"))
    expires = now + timedelta(hours=expires_in_hours)
    if deadline is not None:
        if now >= deadline:
            raise WireError(409, "CAMPAIGN_INSPECTION_WINDOW_CLOSED")
        expires = min(expires, deadline)
    params |= dict(visit=visit, assignment=assignment, workflow=workflow, expires=expires,
                   multi_document=multi_document)
    await db.execute(text("""
        INSERT INTO inspection_workflow_version
            (id, tenant_id, owner_client_id, multi_document_submission)
        VALUES (:workflow, :tenant, :owner, :multi_document)
    """), params)
    for document in documents:
        await db.execute(text("""
            INSERT INTO inspection_document_requirement
                (id, workflow_version_id, tenant_id, owner_client_id, form_version_id,
                 position, min_instances, max_instances)
            VALUES (:requirement, :workflow, :tenant, :owner, :version, :ordinal, 1, 1)
        """), params | document)
    await db.execute(text("""
        UPDATE inspection_workflow_version SET published_at = clock_timestamp()
        WHERE id = :workflow
    """), params)
    await db.execute(text("""
        INSERT INTO inspection_visit
            (id, tenant_id, owner_client_id, vendor_id, assignment_id, expires_at, workflow_version_id)
        VALUES (:visit, :tenant, :owner, :vendor, :assignment, :expires, :workflow)
    """), params)

    issued = []
    for document in documents:
        document_params = params | document
        await db.execute(text("""
            INSERT INTO inspection_document_instance
                (id, visit_id, tenant_id, owner_client_id, form_version_id,
                 ordinal, workflow_version_id, requirement_id, instance_number)
            VALUES (:document, :visit, :tenant, :owner, :version,
                    :ordinal, :workflow, :requirement, 1)
        """), document_params)
        if "source_document" in document:
            await db.execute(text("""
                INSERT INTO inspection_capture_target
                    (id, document_instance_id, visit_id, field_id, slot_id,
                     repeat_item_id, required)
                SELECT gen_random_uuid(), :document, :visit, field_id, slot_id,
                       repeat_item_id, required
                FROM inspection_capture_target
                WHERE document_instance_id = :source_document AND visit_id = :source_visit
            """), document_params)
        else:
            for item in document["definition"]["gate2_pipeline"]["repeat_items"]:
                await db.execute(text("""
                    INSERT INTO inspection_capture_target
                        (id, document_instance_id, visit_id, field_id, slot_id, repeat_item_id, required)
                    VALUES (gen_random_uuid(), :document, :visit, 'result', 'photo', :item, false)
                """), document_params | {"item": UUID(item)})
        issued.append({
            "ordinal": document["ordinal"],
            "document_instance_id": str(document["document"]),
            "form_version_id": str(document["version"]),
        })

    await db.execute(text("""
        UPDATE inspection_visit SET package_sealed_at = clock_timestamp() WHERE id = :visit
    """), params)
    response = {"visit_id": str(visit), "assignment_id": str(assignment),
                "generation": 1, "revision": 0, "expires_at": utc_timestamp(expires)}
    if multi_document:
        response["documents"] = issued
    else:
        response["document_instance_id"] = issued[0]["document_instance_id"]
        response["form_version_id"] = issued[0]["form_version_id"]
    return response


async def load_correction_source(db, params):
    source = (await db.execute(text("""
        SELECT a.vendor_id, w.multi_document_submission,
               l.campaign_id, l.campaign_assignment_id,
               l.inspection_assignment_id AS linked_assignment_id,
               l.generation AS linked_generation,
               s.assignment_id AS source_assignment_id,
               s.generation AS source_generation,
               EXISTS (
                   SELECT 1 FROM inspection_correction_link c
                   WHERE c.follow_up_visit_id = v.id
               ) AS is_follow_up
        FROM inspection_visit v
        JOIN inspection_visit_submission s
          ON s.visit_id = v.id AND s.id = :source_submission AND s.sealed
        JOIN inspection_assignment a
          ON a.id = s.assignment_id AND a.visit_id = v.id
          AND a.generation = s.generation AND a.tenant_id = v.tenant_id
        JOIN inspection_workflow_version w ON w.id = v.workflow_version_id
        LEFT JOIN inspection_campaign_link l
          ON l.visit_id = v.id AND l.tenant_id = v.tenant_id
          AND l.owner_client_id = v.owner_client_id
        WHERE v.id = :source_visit AND v.tenant_id = :tenant
          AND v.owner_client_id = :owner AND v.package_sealed_at IS NOT NULL
    """), params)).mappings().one_or_none()
    if source is None:
        raise WireError(404, "SEALED_SUBMISSION_NOT_FOUND")
    if not source["multi_document_submission"] or source["is_follow_up"]:
        raise WireError(409, "UNSUPPORTED_CORRECTION_SOURCE")
    if source["campaign_id"] is not None and (
        source["linked_assignment_id"], source["linked_generation"]
    ) != (
        source["source_assignment_id"], source["source_generation"]
    ):
        raise WireError(409, "CORRECTION_SOURCE_LINK_STALE")

    return source


def require_correction_campaign(source, campaign_id):
    if source["campaign_id"] != campaign_id:
        raise WireError(404, "SEALED_SUBMISSION_NOT_FOUND")

    if campaign_id is not None:
        pilot = require_pilot_campaign(campaign_id)
        if pilot and source["vendor_id"] != pilot.vendor_id:
            raise WireError(404, "SEALED_SUBMISSION_NOT_FOUND")


async def lock_correction_vendor(db, params):
    vendor = (await db.execute(text("""
        SELECT v.vendor_id, v.created_by_client_id
        FROM vendors v
        WHERE v.vendor_id = :vendor AND v.tenant_id = :tenant
          AND v.status = 'active' AND v.vendor_id <> 'REVIEW'
        FOR UPDATE
    """), params)).mappings().one_or_none()
    if vendor is None:
        raise WireError(404, "ASSIGNABLE_VENDOR_NOT_FOUND")
    if vendor["created_by_client_id"] != params["owner"]:
        association = await db.scalar(text("""
            SELECT a.association_id FROM vendor_client_associations a
            WHERE a.vendor_id = :vendor AND a.tenant_id = :tenant
              AND a.client_id = :owner AND a.status = 'active'
            ORDER BY a.association_id LIMIT 1 FOR SHARE
        """), params)
        if association is None:
            raise WireError(404, "ASSIGNABLE_VENDOR_NOT_FOUND")


def correction_decision_response(row):
    return {
        "source_submission_id": str(row["source_submission_id"]),
        "follow_up_visit_id": str(row["follow_up_visit_id"]),
        "follow_up_submission_id": str(row["follow_up_submission_id"]),
        "outcome": row["outcome"],
        "reason": row["reason"],
        "decided_by_client_id": str(row["decided_by_client_id"]),
        "decided_at": utc_timestamp(row["decided_at"]),
    }


@multi_authoring_router.get("/inspection-visits/{visit_id}/corrections")
async def read_correction_status(visit_id: str, owner: Owner, db: Database):
    """Read the original and its ordered attempts from one database snapshot."""
    await lock_active_tenant(db, owner.tenant_id)
    params = scope(owner) | {"visit": wire_uuid(visit_id)}
    rows = (await db.execute(text("""
        SELECT original.id AS source_submission_id, slot.current_follow_up_visit_id,
               c.reason, c.issued_at, c.issued_by_client_id,
               follow_up.id AS follow_up_visit_id,
               follow_up.assignment_id AS follow_up_assignment_id,
               follow_up.expires_at, sealed.id AS follow_up_submission_id,
               decision.outcome, decision.reason AS decision_reason,
               decision.decided_by_client_id, decision.decided_at,
               retirement.cause AS retirement_cause,
               CASE
                   WHEN c.follow_up_visit_id IS NULL THEN NULL
                   WHEN decision.outcome IS NOT NULL THEN decision.outcome
                   WHEN retirement.cause IS NOT NULL THEN retirement.cause
                   WHEN sealed.id IS NOT NULL THEN 'sealed_awaiting_decision'
                   WHEN follow_up.revoked_at IS NOT NULL THEN 'revoked'
                   WHEN EXISTS (
                       SELECT 1
                       FROM inspection_campaign_link link
                       WHERE link.visit_id = follow_up.id
                         AND NOT EXISTS (
                             SELECT 1
                             FROM campaign_vendor_assignments membership
                             WHERE membership.assignment_id =
                                   link.campaign_assignment_id
                               AND membership.campaign_id = link.campaign_id
                               AND membership.vendor_id = follow_up.vendor_id
                         )
                   ) THEN 'membership_lost'
                   WHEN clock_timestamp() > follow_up.expires_at THEN 'expired'
                   ELSE 'pending'
               END AS status
        FROM inspection_visit source
        JOIN inspection_visit_submission original
          ON original.visit_id = source.id AND original.sealed
        JOIN inspection_workflow_version w
          ON w.id = source.workflow_version_id AND w.multi_document_submission
        LEFT JOIN inspection_correction_slot slot
          ON slot.source_submission_id = original.id
          AND slot.tenant_id = source.tenant_id AND slot.owner_client_id = source.owner_client_id
        LEFT JOIN inspection_correction_link c
          ON c.source_submission_id = original.id AND c.source_visit_id = source.id
          AND c.tenant_id = source.tenant_id AND c.owner_client_id = source.owner_client_id
        LEFT JOIN inspection_visit follow_up
          ON follow_up.id = c.follow_up_visit_id AND follow_up.tenant_id = c.tenant_id
          AND follow_up.owner_client_id = c.owner_client_id
        LEFT JOIN inspection_visit_submission sealed
          ON sealed.visit_id = follow_up.id AND sealed.sealed
        LEFT JOIN inspection_correction_decision decision
          ON decision.follow_up_visit_id = follow_up.id
        LEFT JOIN inspection_correction_retirement retirement
          ON retirement.follow_up_visit_id = follow_up.id
        WHERE source.id = :visit AND source.tenant_id = :tenant
          AND source.owner_client_id = :owner
          AND NOT EXISTS (
              SELECT 1 FROM inspection_correction_link parent
              WHERE parent.follow_up_visit_id = source.id
          )
        ORDER BY c.issued_at, c.follow_up_visit_id
    """), params)).mappings().all()
    if not rows:
        raise WireError(404, "SEALED_SUBMISSION_NOT_FOUND")

    source_submission_id = str(rows[0]["source_submission_id"])
    effective = source_submission_id
    current = None
    attempts = []
    for row in rows:
        if row["follow_up_visit_id"] is None:
            continue
        is_current = row["follow_up_visit_id"] == row["current_follow_up_visit_id"]
        attempt = {
            "status": row["status"],
            "reason": row["reason"],
            "issued_at": utc_timestamp(row["issued_at"]),
            "issued_by_client_id": str(row["issued_by_client_id"]),
            "follow_up_visit_id": str(row["follow_up_visit_id"]),
            "follow_up_assignment_id": str(row["follow_up_assignment_id"]),
            "expires_at": utc_timestamp(row["expires_at"]),
            "follow_up_submission_id": (
                str(row["follow_up_submission_id"])
                if row["follow_up_submission_id"] is not None else None
            ),
            "retirement_cause": row["retirement_cause"],
            "decision": None,
            "is_current": is_current,
        }
        if row["outcome"] is not None:
            attempt["decision"] = correction_decision_response(dict(row) | {
                "reason": row["decision_reason"],
            })
        attempts.append(attempt)
        if is_current:
            current = attempt
        if row["outcome"] == "accepted":
            effective = attempt["follow_up_submission_id"]

    return {
        "source_visit_id": visit_id,
        "source_submission_id": source_submission_id,
        "effective_submission_id": effective,
        "correction": current,
        "attempts": attempts,
    }


@multi_authoring_router.get("/inspection-visits/{visit_id}/report")
async def report_submission(
    visit_id: str, owner: Owner, db: Database, submission_id: str | None = None,
):
    """Select an owner-authorized immutable seal for the consolidated report."""
    if submission_id is not None:
        wire_uuid(submission_id)

    original = await review_submission(visit_id, owner, db)
    original_id = original["submission_id"]
    try:
        history = await read_correction_status(visit_id, owner, db)
    except WireError as error:
        # Standalone v2 visits and directly opened follow-ups have no source history.
        if (error.status, error.detail["code"]) != (404, "SEALED_SUBMISSION_NOT_FOUND"):
            raise
        history = {"effective_submission_id": original_id, "attempts": []}

    effective_id = history["effective_submission_id"]
    selected_id = submission_id if submission_id is not None else effective_id
    selected = original
    if selected_id != original_id:
        attempt = next(
            (entry for entry in history["attempts"]
             if entry["follow_up_submission_id"] == selected_id),
            None,
        )
        if attempt is None:
            raise WireError(404, "SEALED_SUBMISSION_NOT_FOUND")
        selected = await review_submission(attempt["follow_up_visit_id"], owner, db)
        if selected["submission_id"] != selected_id:
            raise WireError(404, "SEALED_SUBMISSION_NOT_FOUND")

    return {
        "source_visit_id": visit_id,
        "source_submission_id": original_id,
        "effective_submission_id": effective_id,
        "selected_submission": selected,
        "correction_attempts": history["attempts"],
    }


@multi_authoring_router.post(
    "/inspection-visits/{visit_id}/corrections/{follow_up_visit_id}/decision", status_code=201,
)
async def decide_correction(
    visit_id: str, follow_up_visit_id: str, body: CorrectionDecisionRequest,
    owner: Owner, db: Database,
    idempotency_key: Annotated[str, Header(
        alias="Idempotency-Key", min_length=1, max_length=128,
        pattern=r"^[A-Za-z0-9_-]+$",
    )],
):
    return await decide_correction_impl(
        visit_id, follow_up_visit_id, body, owner, db, idempotency_key,
    )


@multi_authoring_router.post(
    "/campaigns/{campaign_id}/inspections/{visit_id}/corrections/"
    "{follow_up_visit_id}/decision",
    status_code=201,
)
async def decide_linked_correction(
    campaign_id: str, visit_id: str, follow_up_visit_id: str,
    body: CorrectionDecisionRequest, owner: Owner, db: Database,
    idempotency_key: Annotated[str, Header(
        alias="Idempotency-Key", min_length=1, max_length=128,
        pattern=r"^[A-Za-z0-9_-]+$",
    )],
):
    return await decide_correction_impl(
        visit_id, follow_up_visit_id, body, owner, db, idempotency_key,
        campaign_id=wire_uuid(campaign_id),
        allow_new=(
            os.getenv(
                "GATE3_CORRECTION_REVIEW_ENABLED", "false"
            ).lower() == "true"
        ),
    )


async def decide_correction_impl(
    visit_id, follow_up_visit_id, body, owner, db, idempotency_key, *,
    campaign_id=None, allow_new=True,
):
    if (body.outcome == "rejected") != (body.reason is not None):
        raise WireError(422, "INVALID_REQUEST")
    params = scope(owner) | {
        "source_visit": wire_uuid(visit_id),
        "source_submission": UUID(body.source_submission_id),
        "follow_up": wire_uuid(follow_up_visit_id),
        "follow_up_submission": UUID(body.follow_up_submission_id),
        "outcome": body.outcome,
        "reason": body.reason,
        "key": idempotency_key,
    }
    await lock_active_tenant(db, owner.tenant_id)
    await db.execute(text("""
        SELECT client_id FROM clients
        WHERE client_id = :owner AND tenant_id = :tenant FOR UPDATE
    """), params)
    source = await load_correction_source(db, params)
    require_correction_campaign(source, campaign_id)

    linked = await db.scalar(text("""
        SELECT 1 FROM inspection_correction_link
        WHERE follow_up_visit_id = :follow_up AND source_submission_id = :source_submission
          AND source_visit_id = :source_visit AND tenant_id = :tenant AND owner_client_id = :owner
    """), params)
    if linked is None:
        raise WireError(404, "CORRECTION_ATTEMPT_NOT_FOUND")

    if campaign_id is not None:
        linked_membership = await db.scalar(text("""
            SELECT campaign_assignment_id
            FROM inspection_campaign_link
            WHERE visit_id=:follow_up
              AND campaign_id=:campaign
              AND tenant_id=:tenant AND owner_client_id=:owner
        """), params | {"campaign": campaign_id})

        if linked_membership != source["campaign_assignment_id"]:
            raise WireError(404, "CORRECTION_ATTEMPT_NOT_FOUND")

    stored = (await db.execute(text("""
        SELECT * FROM inspection_correction_decision
        WHERE tenant_id = :tenant AND owner_client_id = :owner AND attempt_key = :key
    """), params)).mappings().one_or_none()
    if stored is not None:
        fields = ("source_submission_id", "follow_up_visit_id", "follow_up_submission_id",
                  "outcome", "reason")
        if tuple(stored[field] for field in fields) != (
            params["source_submission"], params["follow_up"], params["follow_up_submission"],
            body.outcome, body.reason,
        ):
            raise WireError(409, "IDEMPOTENCY_PAYLOAD_MISMATCH")
        return correction_decision_response(stored)

    if not allow_new:
        raise WireError(503, "CORRECTION_REVIEW_DISABLED")

    current = await db.scalar(text("""
        SELECT current_follow_up_visit_id FROM inspection_correction_slot
        WHERE source_submission_id = :source_submission
          AND tenant_id = :tenant AND owner_client_id = :owner
        FOR UPDATE
    """), params)
    if current != params["follow_up"]:
        raise WireError(409, "CORRECTION_ATTEMPT_STALE")

    decided = await db.scalar(text("""
        SELECT outcome FROM inspection_correction_decision
        WHERE follow_up_visit_id = :follow_up
    """), params)
    if decided is not None:
        raise WireError(409, "CORRECTION_ALREADY_DECIDED")

    await db.execute(text("""
        SELECT id FROM inspection_visit
        WHERE id = :follow_up AND tenant_id = :tenant AND owner_client_id = :owner
        FOR UPDATE
    """), params)
    sealed = await db.scalar(text("""
        SELECT id FROM inspection_visit_submission WHERE visit_id = :follow_up AND sealed
    """), params)
    if sealed is None:
        raise WireError(409, "CORRECTION_FOLLOW_UP_NOT_SEALED")
    if sealed != params["follow_up_submission"]:
        raise WireError(404, "SEALED_SUBMISSION_NOT_FOUND")

    decision = (await db.execute(text("""
        INSERT INTO inspection_correction_decision
            (follow_up_visit_id, source_submission_id, tenant_id, owner_client_id,
             follow_up_submission_id, decided_by_client_id, outcome, reason, attempt_key)
        VALUES (:follow_up, :source_submission, :tenant, :owner, :follow_up_submission,
                :owner, :outcome, :reason, :key)
        RETURNING *
    """), params)).mappings().one()
    response = correction_decision_response(decision)
    await db.commit()
    return response


async def retire_correction_attempt(db, params, current):
    """Fence an expired visit or record its terminal outcome before slot advancement."""
    previous = params | {"previous": current}
    visit = (await db.execute(text("""
        SELECT revoked_at, expires_at, submitted_at
        FROM inspection_visit
        WHERE id = :previous AND tenant_id = :tenant AND owner_client_id = :owner
        FOR UPDATE
    """), previous)).mappings().one()

    # Read the seal and decision after taking the visit lock used by submit.
    sealed = await db.scalar(text("""
        SELECT id FROM inspection_visit_submission WHERE visit_id = :previous AND sealed
    """), previous)
    decision = await db.scalar(text("""
        SELECT outcome FROM inspection_correction_decision
        WHERE follow_up_visit_id = :previous AND source_submission_id = :source_submission
          AND tenant_id = :tenant AND owner_client_id = :owner
    """), previous)
    if decision == "accepted":
        raise WireError(409, "CORRECTION_ALREADY_ACCEPTED")
    if sealed is not None or visit["submitted_at"] is not None:
        if sealed is None or decision != "rejected":
            raise WireError(409, "CORRECTION_AWAITING_DECISION")
        cause = "rejected"
    elif visit["revoked_at"] is not None:
        cause = "expired" if visit["revoked_at"] > visit["expires_at"] else "revoked"
    else:
        fenced = await db.scalar(text("""
            UPDATE inspection_visit SET revoked_at = clock_timestamp()
            WHERE id = :previous AND tenant_id = :tenant AND owner_client_id = :owner
              AND revoked_at IS NULL AND submitted_at IS NULL
              AND expires_at < clock_timestamp()
            RETURNING id
        """), previous)
        if fenced is None:
            raise WireError(409, "CORRECTION_FOLLOW_UP_OPEN")
        cause = "expired"

    await db.execute(text("""
        INSERT INTO inspection_correction_retirement
            (follow_up_visit_id, source_submission_id, tenant_id, owner_client_id, cause)
        VALUES (:previous, :source_submission, :tenant, :owner, :cause)
    """), previous | {"cause": cause})


@multi_authoring_router.post("/inspection-visits/{visit_id}/corrections", status_code=201)
async def issue_correction(
    visit_id: str, body: CorrectionRequest, owner: Owner, db: Database,
    idempotency_key: Annotated[str, Header(
        alias="Idempotency-Key", min_length=1, max_length=128,
        pattern=r"^[A-Za-z0-9_-]+$",
    )],
):
    return await issue_correction_impl(
        visit_id, body, owner, db, idempotency_key,
    )


@multi_authoring_router.post(
    "/campaigns/{campaign_id}/inspections/{visit_id}/corrections",
    status_code=201,
)
async def issue_linked_correction(
    campaign_id: str, visit_id: str, body: CorrectionRequest,
    owner: Owner, db: Database,
    idempotency_key: Annotated[str, Header(
        alias="Idempotency-Key", min_length=1, max_length=128,
        pattern=r"^[A-Za-z0-9_-]+$",
    )],
):
    return await issue_correction_impl(
        visit_id, body, owner, db, idempotency_key,
        campaign_id=wire_uuid(campaign_id),
        allow_new=(
            os.getenv(
                "GATE3_CORRECTION_ISSUANCE_ENABLED", "false"
            ).lower() == "true"
        ),
    )


async def issue_correction_impl(
    visit_id, body, owner, db, idempotency_key, *,
    campaign_id=None, allow_new=True,
):
    params = scope(owner) | {
        "source_visit": wire_uuid(visit_id),
        "source_submission": UUID(body.source_submission_id),
        "reason": body.reason,
        "key": idempotency_key,
    }
    await lock_active_tenant(db, owner.tenant_id)
    # Serialize correction keys and source issuance within this owner scope.
    await db.execute(text("""
        SELECT client_id FROM clients
        WHERE client_id = :owner AND tenant_id = :tenant FOR UPDATE
    """), params)
    source = await load_correction_source(db, params)
    require_correction_campaign(source, campaign_id)

    stored = (await db.execute(text("""
        SELECT source_visit_id, source_submission_id, reason, issuance_response
        FROM inspection_correction_link
        WHERE tenant_id = :tenant AND owner_client_id = :owner AND attempt_key = :key
    """), params)).mappings().one_or_none()
    if stored is not None:
        if (
            stored["source_visit_id"], stored["source_submission_id"], stored["reason"],
            stored["issuance_response"].get("replaces_follow_up_visit_id"),
        ) != (
            params["source_visit"], params["source_submission"], body.reason,
            body.replace_follow_up_visit_id,
        ):
            raise WireError(409, "IDEMPOTENCY_PAYLOAD_MISMATCH")
        return stored["issuance_response"]

    if not allow_new:
        raise WireError(503, "CORRECTION_ISSUANCE_DISABLED")

    current = await db.scalar(text("""
        SELECT current_follow_up_visit_id FROM inspection_correction_slot
        WHERE source_submission_id = :source_submission
          AND tenant_id = :tenant AND owner_client_id = :owner
        FOR UPDATE
    """), params)
    replacement_target = body.replace_follow_up_visit_id
    if current is not None and replacement_target is None:
        raise WireError(409, "CORRECTION_ALREADY_ISSUED")
    if replacement_target is not None and (
        current is None or replacement_target != str(current)
    ):
        raise WireError(409, "CORRECTION_ATTEMPT_STALE")

    issued = (await db.execute(text("""
        SELECT d.id AS source_document, d.form_version_id AS version,
               d.ordinal, d.instance_number, r.position, r.min_instances,
               r.max_instances, f.definition
        FROM inspection_submission_document m
        JOIN inspection_document_instance d
          ON d.id = m.document_instance_id AND d.visit_id = m.visit_id
        JOIN inspection_document_requirement r ON r.id = d.requirement_id
        JOIN inspection_form_version f ON f.id = d.form_version_id
          AND f.tenant_id = :tenant AND f.owner_client_id = :owner
        WHERE m.submission_id = :source_submission AND m.visit_id = :source_visit
          AND m.ordinal = d.ordinal
        ORDER BY d.ordinal
    """), params)).mappings().all()
    if [
        (d["ordinal"], d["instance_number"], d["position"], d["min_instances"], d["max_instances"])
        for d in issued
    ] != [(1, 1, 1, 1, 1), (2, 1, 2, 1, 1)] or any(
        not isinstance(d["definition"].get("gate2_pipeline"), dict) for d in issued
    ):
        raise WireError(409, "UNSUPPORTED_CORRECTION_SOURCE")

    params["vendor"] = source["vendor_id"]
    await lock_correction_vendor(db, params)
    if current is not None:
        await retire_correction_attempt(db, params, current)
    documents = [
        dict(row) | {"document": uuid4(), "requirement": uuid4()}
        for row in issued
    ]
    campaign_params = None
    deadline = None

    if campaign_id is not None:
        campaign_params = params | {
            "campaign": source["campaign_id"],
            "membership": source["campaign_assignment_id"],
        }

        deadline = await lock_campaign_membership(db, campaign_params)

    response = await provision_assignment(
        db, params, documents, 168, deadline=deadline,
    )

    if campaign_params is not None:
        await record_campaign_link(db, campaign_params, response)
        response = response | {
            "campaign_id": str(source["campaign_id"]),
            "campaign_assignment_id": str(
                source["campaign_assignment_id"]
            ),
        }

    response = response | {
        "source_visit_id": visit_id,
        "source_submission_id": body.source_submission_id,
    }
    if replacement_target is not None:
        response["replaces_follow_up_visit_id"] = replacement_target
    await db.execute(text("""
        INSERT INTO inspection_correction_link
            (source_submission_id, source_visit_id, follow_up_visit_id,
             tenant_id, owner_client_id, issued_by_client_id, reason,
             attempt_key, issuance_response)
        VALUES (:source_submission, :source_visit, :follow_up,
                :tenant, :owner, :owner, :reason, :key, CAST(:response AS jsonb))
    """), params | {
        "follow_up": UUID(response["visit_id"]), "response": json.dumps(response),
    })
    slot_params = params | {"follow_up": UUID(response["visit_id"])}
    if current is None:
        await db.execute(text("""
            INSERT INTO inspection_correction_slot
                (source_submission_id, tenant_id, owner_client_id, current_follow_up_visit_id)
            VALUES (:source_submission, :tenant, :owner, :follow_up)
        """), slot_params)
    else:
        await db.execute(text("""
            UPDATE inspection_correction_slot SET current_follow_up_visit_id = :follow_up
            WHERE source_submission_id = :source_submission
              AND tenant_id = :tenant AND owner_client_id = :owner
        """), slot_params)
    await db.commit()
    return response


@router.get("/inspection-owner-context")
async def inspection_owner_context(owner: Owner):
    pilot = pilot_scope()
    return {"tenant_id": str(owner.tenant_id), "owner_client_id": str(owner.client_id),
            "pilot_campaign_id": str(pilot.campaign_id) if pilot else None}


@router.get("/inspection-demo-templates")
async def inspection_demo_templates(owner: Owner):
    templates = []
    for demo_id in DEMO_IDS:
        packet = json.loads(demo_path(demo_id, "json").read_text(encoding="utf-8"))
        templates.append({key: packet[key] for key in ("demo_id", "title", "summary", "observations", "draft")})
    return {"templates": templates}


async def linked_owner_report(
    campaign_id, visit_id, owner, db, *, document_count=1,
):
    campaign = wire_uuid(campaign_id)
    pilot = require_pilot_campaign(campaign)
    link = (await db.execute(text("""
        SELECT l.campaign_id, l.campaign_assignment_id, a.vendor_id, c.campaign_code
        FROM inspection_campaign_link l
        JOIN inspection_assignment a ON a.id=l.inspection_assignment_id
        JOIN campaigns c ON c.campaign_id=l.campaign_id AND c.tenant_id=l.tenant_id
          AND c.client_id=l.owner_client_id
        WHERE l.visit_id=:visit AND l.campaign_id=:campaign AND l.tenant_id=:tenant
          AND l.owner_client_id=:owner
    """), scope(owner) | {"visit": wire_uuid(visit_id), "campaign": campaign})).mappings().one_or_none()
    if link is None or (pilot and link["vendor_id"] != pilot.vendor_id):
        raise WireError(404, "SEALED_SUBMISSION_NOT_FOUND")
    report = await review_submission(visit_id, owner, db)
    if len(report["documents"]) != document_count:
        raise WireError(404, "SEALED_SUBMISSION_NOT_FOUND")
    return report | {"campaign_id": str(link["campaign_id"]), "campaign_code": link["campaign_code"],
                     "campaign_assignment_id": str(link["campaign_assignment_id"]), "vendor_id": link["vendor_id"]}


@router.get("/campaigns/{campaign_id}/inspections/{visit_id}/report")
async def campaign_inspection_report(campaign_id: str, visit_id: str, owner: Owner, db: Database):
    return await linked_owner_report(campaign_id, visit_id, owner, db)


@router.get("/campaigns/{campaign_id}/inspections/{visit_id}/evidence/{evidence_id}")
async def campaign_inspection_photo(campaign_id: str, visit_id: str, evidence_id: str,
                                    owner: Owner, db: Database):
    report = await linked_owner_report(campaign_id, visit_id, owner, db)
    evidence = str(wire_uuid(evidence_id))
    binding = next((item for item in report["documents"][0]["evidence"]
                    if str(item.get("evidence_id")) == evidence), None)
    if binding is None:
        raise WireError(404, "INSPECTION_EVIDENCE_NOT_FOUND")
    receipt = (await db.execute(text("""
        SELECT c.storage_backend_id,c.storage_reference,r.byte_length,r.digest
        FROM inspection_capture_receipt c
        JOIN inspection_upload_reservation r ON r.id=c.reservation_id
        JOIN evidence e ON e.evidence_id=c.evidence_id
        WHERE c.evidence_id=:evidence AND c.id=:receipt AND r.visit_id=:visit
          AND e.tenant_id=:tenant AND e.vendor_id=:vendor
    """), scope(owner) | {"evidence": wire_uuid(evidence), "visit": wire_uuid(visit_id),
                          "receipt": wire_uuid(binding["receipt_id"]), "vendor": report["vendor_id"]})).mappings().one_or_none()
    if receipt is None or not receipt["storage_reference"] or receipt["storage_backend_id"] == "legacy":
        raise WireError(404, "INSPECTION_EVIDENCE_NOT_FOUND")
    await db.commit()
    content = await get_inspection_original_storage().read_finalized(
        receipt["storage_backend_id"], receipt["storage_reference"], length=receipt["byte_length"], digest=receipt["digest"])
    await linked_owner_report(campaign_id, visit_id, owner, db)
    media_type = "image/jpeg" if content.startswith(b"\xff\xd8\xff") else "application/octet-stream"
    return Response(content, media_type=media_type, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.get(
    "/campaigns/{campaign_id}/inspections/{visit_id}/report/pdf",
    response_class=Response,
)
async def campaign_inspection_pdf(
    campaign_id: str, visit_id: str, owner: Owner, db: Database,
):
    report = await linked_owner_report(campaign_id, visit_id, owner, db)

    if sum(len(doc["evidence"]) for doc in report["documents"]) > 32:
        raise WireError(413, "INSPECTION_REPORT_EVIDENCE_LIMIT")

    from pipeline_report_pdf import render_inspection_pdf

    selected_report = report | {
        "selected_submission": report,
        "source_submission_id": report["submission_id"],
        "effective_submission_id": report["submission_id"],
        "correction_attempts": [],
    }

    content = await render_inspection_pdf(
        selected_report,
        owner,
        db,
        get_inspection_original_storage(),
        report["vendor_id"],
    )

    await linked_owner_report(campaign_id, visit_id, owner, db)

    return Response(
        content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f'attachment; filename="inspection-{report["submission_id"]}.pdf"'
            ),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@multi_authoring_router.get(
    "/campaigns/{campaign_id}/inspections/{visit_id}/report"
)
async def campaign_multi_document_report(
    campaign_id: str, visit_id: str, owner: Owner, db: Database,
):
    return await linked_owner_report(
        campaign_id, visit_id, owner, db, document_count=2,
    )


@multi_authoring_router.get(
    "/campaigns/{campaign_id}/inspections/{visit_id}/corrections"
)
async def read_linked_correction_status(
    campaign_id: str, visit_id: str, owner: Owner, db: Database,
):
    await linked_owner_report(
        campaign_id, visit_id, owner, db, document_count=2,
    )
    return await read_correction_status(visit_id, owner, db)


@multi_authoring_router.get(
    "/campaigns/{campaign_id}/inspections/{visit_id}/effective-report"
)
async def linked_effective_report(
    campaign_id: str, visit_id: str, owner: Owner, db: Database,
    submission_id: str | None = None,
):
    original = await linked_owner_report(
        campaign_id, visit_id, owner, db, document_count=2,
    )

    report = await report_submission(
        visit_id, owner, db, submission_id,
    )

    selected = await linked_owner_report(
        campaign_id, report["selected_submission"]["visit_id"],
        owner, db, document_count=2,
    )

    if (
        selected["campaign_assignment_id"],
        selected["vendor_id"],
    ) != (
        original["campaign_assignment_id"],
        original["vendor_id"],
    ):
        raise WireError(404, "SEALED_SUBMISSION_NOT_FOUND")

    return report | {
        "campaign_id": original["campaign_id"],
        "campaign_code": original["campaign_code"],
        "campaign_assignment_id": original["campaign_assignment_id"],
        "vendor_id": original["vendor_id"],
    }


@multi_authoring_router.get(
    "/campaigns/{campaign_id}/inspections/{visit_id}/evidence/{evidence_id}"
)
async def campaign_multi_document_photo(
    campaign_id: str, visit_id: str, evidence_id: str,
    owner: Owner, db: Database,
):
    report = await linked_owner_report(
        campaign_id, visit_id, owner, db, document_count=2,
    )

    evidence = str(wire_uuid(evidence_id))

    matches = [
        (document, binding)
        for document in report["documents"]
        for binding in document["evidence"]
        if str(binding["evidence_id"]) == evidence
    ]

    if len(matches) != 1:
        raise WireError(404, "INSPECTION_EVIDENCE_NOT_FOUND")

    document, binding = matches[0]

    from pipeline_report_pdf import sealed_photo

    content, _ = await sealed_photo(
        db, get_inspection_original_storage(),
        owner, report, document, binding,
    )

    await linked_owner_report(
        campaign_id, visit_id, owner, db, document_count=2,
    )

    if content.startswith(bytes.fromhex("ffd8ff")):
        media_type = "image/jpeg"
    elif content.startswith(bytes.fromhex("89504e470d0a1a0a")):
        media_type = "image/png"
    elif content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        media_type = "image/webp"
    else:
        media_type = "application/octet-stream"

    return Response(
        content,
        media_type=media_type,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@multi_authoring_router.get(
    "/campaigns/{campaign_id}/inspections/{visit_id}/effective-report/pdf",
    response_class=Response,
)
async def linked_effective_report_pdf(
    campaign_id: str, visit_id: str, owner: Owner, db: Database,
    submission_id: str | None = None,
):
    report = await linked_effective_report(
        campaign_id, visit_id, owner, db, submission_id,
    )

    selected = report["selected_submission"]

    if sum(len(doc["evidence"]) for doc in selected["documents"]) > 32:
        raise WireError(413, "INSPECTION_REPORT_EVIDENCE_LIMIT")

    from pipeline_report_pdf import render_inspection_pdf

    content = await render_inspection_pdf(
        report, owner, db,
        get_inspection_original_storage(),
        report["vendor_id"],
    )

    confirmed = await linked_effective_report(
        campaign_id, visit_id, owner, db,
        selected["submission_id"],
    )

    if confirmed["selected_submission"]["manifest_digest"] != selected["manifest_digest"]:
        raise WireError(409, "INSPECTION_REPORT_CHANGED")

    if submission_id is None and (
        confirmed["effective_submission_id"] != report["effective_submission_id"]
    ):
        raise WireError(409, "INSPECTION_REPORT_CHANGED")

    filename = f'inspection-{selected["submission_id"]}.pdf'

    return Response(
        content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
