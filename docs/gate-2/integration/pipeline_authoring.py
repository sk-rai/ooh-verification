"""Owner-scoped form authoring for the disposable Gate 2 pipeline lab."""

from datetime import timedelta
import json
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, Request
from pydantic import Field
from sqlalchemy import text

from app.core.database import get_db
from app.core.deps import get_current_client
from app.core.inspection_authz import lock_active_tenant
from app.services.inspection_submission import utc_timestamp

from pipeline_evidence import configuration
from pipeline_transport import IDENTIFIER, PROFILE, WireError, WireModel, uuid_text

router = APIRouter(prefix="/api/v2")
multi_authoring_router = APIRouter(prefix="/api/v3")
Database = Annotated[object, Depends(get_db)]


async def get_owner(request: Request, owner=Depends(get_current_client)):
    if str(owner.tenant_id) != str(request.state.tenant_id):
        raise WireError(403, "TENANT_SCOPE_MISMATCH")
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


class MultiDocumentAssignment(WireModel):
    form_version_ids: list[str] = Field(min_length=2, max_length=2)
    vendor_id: str
    expires_in_hours: int = Field(default=168, ge=1, le=720)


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
    return {"vendors": [dict(row) for row in rows]}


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


async def create_assignment(body, form_version_ids, owner, db, idempotency_key):
    if not IDENTIFIER.fullmatch(body.vendor_id):
        raise WireError(422, "INVALID_REQUEST")
    versions = [wire_uuid(value) for value in form_version_ids]
    multi_document = len(versions) == 2
    await lock_active_tenant(db, owner.tenant_id)
    params = scope(owner) | {"vendor": body.vendor_id}
    attempt = None
    if idempotency_key is not None:
        attempt = params | {
            "key": idempotency_key,
            "request": json.dumps(body.model_dump(), sort_keys=True, separators=(",", ":")),
        }
        replay = await recall_assignment(db, attempt)
        if replay is not None:
            return replay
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
    visit, assignment, workflow = (uuid4() for _ in range(3))
    now = await db.scalar(text("SELECT clock_timestamp()"))
    expires = now + timedelta(hours=body.expires_in_hours)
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
    if attempt is not None:
        await db.execute(text("""
            INSERT INTO gate2_assignment_attempt
                (tenant_id,owner_client_id,attempt_key,visit_id,request,response)
            VALUES (:tenant,:owner,:key,:visit,CAST(:request AS jsonb),CAST(:response AS jsonb))
        """), attempt | {"visit": visit, "response": json.dumps(response)})
    await db.commit()
    return response
