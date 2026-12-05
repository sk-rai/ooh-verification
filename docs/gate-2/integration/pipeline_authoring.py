"""Owner-scoped form authoring for the disposable Gate 2 pipeline lab."""

from datetime import timedelta
import json
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request
from pydantic import Field
from sqlalchemy import text

from app.core.database import get_db
from app.core.deps import get_current_client
from app.core.inspection_authz import lock_active_tenant
from app.services.inspection_submission import utc_timestamp

from pipeline_evidence import configuration
from pipeline_transport import IDENTIFIER, PROFILE, WireError, WireModel, uuid_text

router = APIRouter(prefix="/api/v2")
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


@router.post("/inspection-assignments", status_code=201)
async def assign(body: Assignment, owner: Owner, db: Database):
    if not IDENTIFIER.fullmatch(body.vendor_id):
        raise WireError(422, "INVALID_REQUEST")
    await lock_active_tenant(db, owner.tenant_id)
    params = scope(owner) | dict(version=wire_uuid(body.form_version_id),vendor=body.vendor_id)
    definition = await db.scalar(text("""
        SELECT f.definition FROM gate2_published_form p JOIN inspection_form_version f ON f.id=p.form_version_id
        WHERE p.form_version_id=:version AND p.tenant_id=:tenant AND p.owner_client_id=:owner
    """), params)
    if definition is None:
        raise WireError(404, "PUBLISHED_FORM_NOT_FOUND")
    vendor = await db.scalar(text("""
        SELECT v.vendor_id FROM vendors v WHERE v.vendor_id=:vendor AND v.tenant_id=:tenant
        AND v.status='active' AND (v.created_by_client_id=:owner OR EXISTS (
          SELECT 1 FROM vendor_client_associations a WHERE a.vendor_id=v.vendor_id
          AND a.client_id=:owner AND a.tenant_id=:tenant AND a.status='active'))
        FOR UPDATE
    """), params)
    if vendor is None or vendor == "REVIEW":
        raise WireError(404, "ASSIGNABLE_VENDOR_NOT_FOUND")
    visit, assignment, document, workflow, requirement = (uuid4() for _ in range(5))
    now = await db.scalar(text("SELECT clock_timestamp()"))
    expires = now + timedelta(hours=body.expires_in_hours)
    params |= dict(visit=visit, assignment=assignment, document=document, workflow=workflow,
                   requirement=requirement, expires=expires)
    for sql in (
        """INSERT INTO inspection_workflow_version (id,tenant_id,owner_client_id)
           VALUES (:workflow,:tenant,:owner)""",
        """INSERT INTO inspection_document_requirement
           (id,workflow_version_id,tenant_id,owner_client_id,form_version_id,position,min_instances,max_instances)
           VALUES (:requirement,:workflow,:tenant,:owner,:version,1,1,1)""",
        "UPDATE inspection_workflow_version SET published_at=clock_timestamp() WHERE id=:workflow",
        """INSERT INTO inspection_visit (id,tenant_id,owner_client_id,vendor_id,assignment_id,expires_at,workflow_version_id)
           VALUES (:visit,:tenant,:owner,:vendor,:assignment,:expires,:workflow)""",
        """INSERT INTO inspection_document_instance
           (id,visit_id,tenant_id,owner_client_id,form_version_id,ordinal,workflow_version_id,requirement_id,instance_number)
           VALUES (:document,:visit,:tenant,:owner,:version,1,:workflow,:requirement,1)""",
    ):
        await db.execute(text(sql), params)
    for item in definition["gate2_pipeline"]["repeat_items"]:
        await db.execute(text("""
            INSERT INTO inspection_capture_target (id,document_instance_id,visit_id,field_id,slot_id,repeat_item_id,required)
            VALUES (gen_random_uuid(),:document,:visit,'result','photo',:item,false)
        """), params | {"item": UUID(item)})
    await db.execute(text("UPDATE inspection_visit SET package_sealed_at=clock_timestamp() WHERE id=:visit"), params)
    await db.commit()
    return {"visit_id": str(visit), "assignment_id": str(assignment), "document_instance_id": str(document),
            "form_version_id": body.form_version_id, "generation": 1, "revision": 0, "expires_at": utc_timestamp(expires)}
