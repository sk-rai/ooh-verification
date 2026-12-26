"""Disposable Gate 2 pipeline API mounted independently of the Gate 1 app."""

import json
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api import auth, inspection_capture
from app.core.database import get_db
from app.core.deps import get_current_vendor
from app.core.inspection_authz import check_open_visit, lock_vendor_visit_access
from app.middleware.tenant_context import TenantContextMiddleware
from app.services.inspection_capture import require_capture_package, reserve_inspection_upload
from app.services.inspection_original_storage import get_inspection_original_storage
from app.services.inspection_submission import canonical_json, digest_of, utc_timestamp

from pipeline_authoring import client_profile_router, multi_authoring_router, router as authoring_router
from pipeline_pilot import pilot_scope
from pipeline_evidence import evaluate_submission
from pipeline_transport import (
    VENDOR_IDENTIFIER, MAX_GENERATION, MAX_REQUEST_BYTES, PROFILE, WireError,
    MultiDocumentSubmission, Submission, parse_submission,
    negotiated_capabilities, require_same_attempt, uuid_text,
)
from app.schemas.inspection_capture import InspectionCaptureFinalize, InspectionCaptureRequest

app = FastAPI(title="TrustCapture Gate 2 Pipeline Lab")
app.add_middleware(TenantContextMiddleware)
app.include_router(auth.router)
app.include_router(authoring_router)
app.include_router(multi_authoring_router)
app.include_router(client_profile_router)
PREFIX = "/api/v2/inspection-visits/{visit_id}"
MULTI_PREFIX = "/api/v3/inspection-visits/{visit_id}"
async def get_pipeline_vendor(request: Request, actor=Depends(get_current_vendor)):
    if str(actor.tenant_id) != str(request.state.tenant_id):
        raise WireError(403, "TENANT_SCOPE_MISMATCH")
    pilot = pilot_scope()
    if pilot and actor.vendor_id != pilot.vendor_id:
        raise WireError(403, "INSPECTION_PILOT_UNAVAILABLE")
    return actor


Actor = Annotated[object, Depends(get_pipeline_vendor)]
Database = Annotated[object, Depends(get_db)]
Storage = Annotated[object, Depends(get_inspection_original_storage)]
Generation = Annotated[int, Query(ge=1, le=MAX_GENERATION)]


@app.get("/health")
def health():
    return {"status": "healthy", "service": "TrustCapture Gate 2 Pipeline Lab"}


@app.exception_handler(WireError)
async def wire_error(request, error):
    return JSONResponse({"detail": error.detail}, status_code=error.status)


@app.exception_handler(HTTPException)
async def service_error(request, error):
    detail = error.detail
    if request.url.path.startswith(("/api/v2/", "/api/v3/")) and isinstance(detail, str):
        detail = {"code": detail}
    return JSONResponse({"detail": detail}, status_code=error.status_code, headers=error.headers)


@app.exception_handler(RequestValidationError)
async def request_error(request, error):
    if any(item["type"] == "json_invalid" for item in error.errors()):
        return JSONResponse({"detail": {"code": "INVALID_JSON"}}, status_code=400)
    return JSONResponse({"detail": {"code": "INVALID_REQUEST"}}, status_code=422)


async def authorized_visit(db, actor, visit_id, owner, assignment, generation):
    try:
        ids = [UUID(uuid_text(value)) for value in (visit_id, owner, assignment)]
    except ValueError as error:
        raise WireError(422, "INVALID_REQUEST") from error
    if type(generation) is not int or not 1 <= generation <= MAX_GENERATION:
        raise WireError(422, "INVALID_REQUEST")
    if not VENDOR_IDENTIFIER.fullmatch(actor.vendor_id):
        raise WireError(403, "VENDOR_INACTIVE")
    visit = await lock_vendor_visit_access(
        db, tenant_id=actor.tenant_id, vendor_id=actor.vendor_id, visit_id=ids[0],
        owner_client_id=ids[1], assignment_id=ids[2], generation=generation,
    )
    pilot = pilot_scope()
    if pilot and not await db.scalar(text("SELECT EXISTS (SELECT 1 FROM inspection_campaign_link WHERE visit_id=:visit AND campaign_id=:campaign)"), {"visit": visit.id, "campaign": pilot.campaign_id}):
        raise WireError(404, "VISIT_NOT_FOUND")
    return visit


async def scoped_visit(db, actor, visit_id, owner, assignment, generation):
    visit = await authorized_visit(db, actor, visit_id, owner, assignment, generation)
    multi_document = await db.scalar(text("""
        SELECT multi_document_submission
        FROM inspection_workflow_version
        WHERE id = :workflow
    """), {"workflow": visit.workflow_version_id})
    if multi_document:
        raise WireError(409, "UNSUPPORTED_VISIT_DOCUMENT_CONFIGURATION")

    await require_capture_package(db, visit)
    document = (await db.execute(text("""
        SELECT d.id, d.form_version_id, f.definition
        FROM inspection_document_instance d JOIN inspection_form_version f ON f.id=d.form_version_id
        WHERE d.visit_id=:visit
    """), {"visit": visit.id})).mappings().one()
    semantic = document["definition"].get("gate2_pipeline")
    if not isinstance(semantic, dict):
        raise WireError(404, "VISIT_NOT_FOUND")
    package = semantic | {
        "tenant_id": str(visit.tenant_id), "owner_client_id": str(visit.owner_client_id),
        "vendor_id": visit.vendor_id, "visit_id": str(visit.id), "assignment_id": str(visit.assignment_id),
        "generation": visit.generation, "document_instance_id": str(document["id"]),
        "form_version_id": str(document["form_version_id"]),
    }
    return visit, package


@app.get("/api/v2/inspection-visits")
async def list_assignments(actor: Actor, db: Database,
                           limit: Annotated[int, Query(ge=1, le=50)] = 20,
                           after_visit_id: str | None = None):
    """Discover open pipeline assignments for the signed-in vendor."""
    return await discover_v2_assignments(actor, db, limit, after_visit_id)


@app.get("/api/v2/campaigns/{campaign_id}/inspection-visits")
async def list_campaign_assignments(
    campaign_id: str,
    actor: Actor,
    db: Database,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    after_visit_id: str | None = None,
):
    """Discover the vendor's open v2 visits linked to this campaign."""
    try:
        campaign = UUID(uuid_text(campaign_id))
    except ValueError as error:
        raise WireError(422, "INVALID_REQUEST") from error
    return await discover_v2_assignments(
        actor, db, limit, after_visit_id, campaign_id=campaign,
    )


async def discover_v2_assignments(actor, db, limit, after_visit_id, *, campaign_id=None):
    if actor.status.value != "active" or not VENDOR_IDENTIFIER.fullmatch(actor.vendor_id):
        raise WireError(403, "VENDOR_INACTIVE")
    try:
        cursor = UUID(uuid_text(after_visit_id)) if after_visit_id is not None else None
    except ValueError as error:
        raise WireError(422, "INVALID_REQUEST") from error

    pilot = pilot_scope()
    if pilot:
        if campaign_id is not None and campaign_id != pilot.campaign_id:
            return {"assignments": [], "next_after_visit_id": None}
        campaign_id = pilot.campaign_id

    rows = (await db.execute(text("""
        SELECT v.id AS visit_id,v.owner_client_id,v.assignment_id,v.generation,v.revision,
               v.expires_at,d.id AS document_instance_id,d.form_version_id,
               f.definition->>'gate2_title' AS title
        FROM inspection_visit v
        JOIN tenant_config tenant ON tenant.tenant_id=v.tenant_id AND tenant.is_active
        JOIN inspection_document_instance d ON d.visit_id=v.id
        JOIN inspection_form_version f ON f.id=d.form_version_id
        WHERE v.tenant_id=:tenant AND v.vendor_id=:vendor
          AND v.package_sealed_at IS NOT NULL AND v.submitted_at IS NULL AND v.revoked_at IS NULL
          AND v.expires_at>=clock_timestamp() AND v.generation BETWEEN 1 AND :max_generation
          AND jsonb_typeof(f.definition->'gate2_pipeline')='object'
          AND (CAST(:cursor AS uuid) IS NULL OR v.id>CAST(:cursor AS uuid))
          AND (SELECT count(*) FROM inspection_document_instance x WHERE x.visit_id=v.id)=1
          AND (
              CAST(:campaign_filter AS uuid) IS NULL OR EXISTS (
                  SELECT 1 FROM public.inspection_campaign_link issued_link
                  WHERE issued_link.visit_id = v.id
                    AND issued_link.campaign_id = CAST(:campaign_filter AS uuid)
              )
          )
          AND NOT EXISTS (
              SELECT 1
              FROM public.inspection_campaign_link link
              WHERE link.visit_id = v.id
                AND (
                    link.inspection_assignment_id <> v.assignment_id
                    OR link.generation <> v.generation
                    OR NOT EXISTS (
                        SELECT 1
                        FROM public.campaign_vendor_assignments membership
                        JOIN public.campaigns campaign
                          ON campaign.campaign_id = membership.campaign_id
                        WHERE membership.assignment_id = link.campaign_assignment_id
                          AND membership.campaign_id = link.campaign_id
                          AND membership.vendor_id = v.vendor_id
                          AND campaign.tenant_id = v.tenant_id
                          AND campaign.client_id = v.owner_client_id
                    )
                )
          )
        ORDER BY v.id
        LIMIT :fetch_count
    """), {"tenant": actor.tenant_id, "vendor": actor.vendor_id, "max_generation": MAX_GENERATION,
           "cursor": cursor, "fetch_count": limit + 1,
           "campaign_filter": campaign_id})).mappings().all()
    page = rows[:limit]
    return {
        "assignments": [dict(row) | {"expires_at": utc_timestamp(row["expires_at"])} for row in page],
        "next_after_visit_id": str(page[-1]["visit_id"]) if len(rows) > limit else None,
    }


@app.get(PREFIX + "/package")
async def load_package(visit_id: str, owner_client_id: str, assignment_id: str,
                       generation: Generation, actor: Actor, db: Database,
                       client_capability: Annotated[list[str] | None, Query()] = None):
    visit, package = await scoped_visit(db, actor, visit_id, owner_client_id, assignment_id, generation)
    await check_open_visit(db, visit)
    negotiated_capabilities(package["required_capabilities"], client_capability or [])
    return {"profile": PROFILE, "revision": visit.revision,
            "expires_at": utc_timestamp(visit.expires_at), "package": package}


@app.get("/api/v3/inspection-visits")
async def list_multi_document_assignments(
    actor: Actor, db: Database,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    after_visit_id: str | None = None,
):
    return await discover_v3_assignments(
        actor, db, limit, after_visit_id,
    )


@app.get("/api/v3/campaigns/{campaign_id}/inspection-visits")
async def list_campaign_multi_document_assignments(
    campaign_id: str, actor: Actor, db: Database,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    after_visit_id: str | None = None,
):
    try:
        campaign = UUID(uuid_text(campaign_id))
    except ValueError as error:
        raise WireError(422, "INVALID_REQUEST") from error

    return await discover_v3_assignments(
        actor, db, limit, after_visit_id, campaign_id=campaign,
    )


async def discover_v3_assignments(
    actor, db, limit, after_visit_id, *, campaign_id=None,
):
    if actor.status.value != "active" or not VENDOR_IDENTIFIER.fullmatch(actor.vendor_id):
        raise WireError(403, "VENDOR_INACTIVE")
    try:
        cursor = UUID(uuid_text(after_visit_id)) if after_visit_id is not None else None
    except ValueError as error:
        raise WireError(422, "INVALID_REQUEST") from error

    pilot = pilot_scope()
    if pilot:
        if campaign_id is not None and campaign_id != pilot.campaign_id:
            return {"assignments": [], "next_after_visit_id": None}
        campaign_id = pilot.campaign_id

    rows = (await db.execute(text("""
        SELECT v.id AS visit_id, v.owner_client_id, v.assignment_id, v.generation,
               v.revision, v.expires_at
        FROM inspection_visit v
        JOIN tenant_config tenant ON tenant.tenant_id = v.tenant_id AND tenant.is_active
        JOIN inspection_workflow_version w ON w.id = v.workflow_version_id
        WHERE v.tenant_id = :tenant AND v.vendor_id = :vendor
          AND w.multi_document_submission
          AND v.package_sealed_at IS NOT NULL AND v.submitted_at IS NULL
          AND v.revoked_at IS NULL AND v.expires_at >= clock_timestamp()
          AND v.generation BETWEEN 1 AND :max_generation
          AND (CAST(:cursor AS uuid) IS NULL OR v.id > CAST(:cursor AS uuid))
          AND (
              CAST(:campaign_filter AS uuid) IS NULL OR EXISTS (
                  SELECT 1
                  FROM inspection_campaign_link issued_link
                  WHERE issued_link.visit_id = v.id
                    AND issued_link.campaign_id = :campaign_filter
              )
          )
          AND NOT EXISTS (
              SELECT 1
              FROM inspection_campaign_link link
              WHERE link.visit_id = v.id
                AND (
                    link.inspection_assignment_id <> v.assignment_id
                    OR link.generation <> v.generation
                    OR NOT EXISTS (
                        SELECT 1
                        FROM campaign_vendor_assignments membership
                        JOIN campaigns campaign
                          ON campaign.campaign_id = membership.campaign_id
                        WHERE membership.assignment_id =
                              link.campaign_assignment_id
                          AND membership.campaign_id = link.campaign_id
                          AND membership.vendor_id = v.vendor_id
                          AND campaign.tenant_id = v.tenant_id
                          AND campaign.client_id = v.owner_client_id
                    )
                )
          )
        ORDER BY v.id
        LIMIT :fetch_count
    """), {"tenant": actor.tenant_id, "vendor": actor.vendor_id,
           "max_generation": MAX_GENERATION, "cursor": cursor,
           "fetch_count": limit + 1,
           "campaign_filter": campaign_id})).mappings().all()
    page = rows[:limit]
    return {
        "assignments": [dict(row) | {"expires_at": utc_timestamp(row["expires_at"])}
                        for row in page],
        "next_after_visit_id": str(page[-1]["visit_id"]) if len(rows) > limit else None,
    }


async def require_multi_document_package(db, visit):
    if visit.package_sealed_at is None:
        raise WireError(409, "PACKAGE_NOT_SEALED")

    rows = (await db.execute(text("""
        SELECT d.id, d.ordinal, d.instance_number, d.form_version_id, f.definition
        FROM inspection_document_instance d
        JOIN inspection_workflow_version w ON w.id = d.workflow_version_id
        JOIN inspection_form_version f ON f.id = d.form_version_id
        WHERE d.visit_id = :visit AND w.multi_document_submission
        ORDER BY d.ordinal
    """), {"visit": visit.id})).mappings().all()
    if [(row["ordinal"], row["instance_number"]) for row in rows] != [(1, 1), (2, 1)]:
        raise WireError(409, "UNSUPPORTED_VISIT_DOCUMENT_CONFIGURATION")

    if any(not isinstance(row["definition"].get("gate2_pipeline"), dict) for row in rows):
        raise WireError(409, "UNSUPPORTED_VISIT_DOCUMENT_CONFIGURATION")
    return rows


@app.get(MULTI_PREFIX + "/package")
async def load_multi_document_package(
    visit_id: str, owner_client_id: str, assignment_id: str, generation: Generation,
    actor: Actor, db: Database,
    client_capability: Annotated[list[str] | None, Query()] = None,
):
    visit = await authorized_visit(db, actor, visit_id, owner_client_id, assignment_id, generation)
    await check_open_visit(db, visit)
    rows = await require_multi_document_package(db, visit)
    documents = multi_document_packages(visit, rows)
    required = list(dict.fromkeys(
        capability
        for document in documents
        for capability in document["package"]["required_capabilities"]
    ))
    negotiated_capabilities(required, client_capability or [])
    return {"profile": PROFILE, "revision": visit.revision,
            "expires_at": utc_timestamp(visit.expires_at), "documents": documents}


def multi_document_packages(visit, rows):
    identity = {
        "tenant_id": str(visit.tenant_id), "owner_client_id": str(visit.owner_client_id),
        "vendor_id": visit.vendor_id, "visit_id": str(visit.id),
        "assignment_id": str(visit.assignment_id), "generation": visit.generation,
    }
    return [
        {"ordinal": row["ordinal"], "package": row["definition"]["gate2_pipeline"] | identity | {
            "document_instance_id": str(row["id"]),
            "form_version_id": str(row["form_version_id"]),
        }}
        for row in rows
    ]


async def check_capture_json(request: Request, body):
    raw = await request.json()
    if type(raw.get("generation")) is not int or not 1 <= body.generation <= MAX_GENERATION:
        raise WireError(422, "INVALID_REQUEST")
    try:
        for field in ("owner_client_id", "assignment_id", "document_instance_id",
                      "repeat_item_id", "client_capture_id"):
            uuid_text(raw[field])
        if isinstance(body, InspectionCaptureFinalize):
            uuid_text(raw["key_id"])
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise WireError(422, "INVALID_REQUEST") from error


@app.post(PREFIX + "/capture-reservations", status_code=201)
async def reserve(visit_id: str, body: InspectionCaptureRequest, request: Request,
                  response: Response, actor: Actor, db: Database):
    await check_capture_json(request, body)
    await scoped_visit(db, actor, visit_id, str(body.owner_client_id), str(body.assignment_id), body.generation)
    return await inspection_capture.reserve_capture(UUID(visit_id), body, response, actor, db)


@app.put(PREFIX + "/capture-reservations/{reservation_id}/original")
async def upload(visit_id: str, reservation_id: str, owner_client_id: str, assignment_id: str,
                 generation: Generation, request: Request, actor: Actor, db: Database, storage: Storage):
    try:
        reservation = UUID(uuid_text(reservation_id))
    except ValueError as error:
        raise WireError(422, "INVALID_REQUEST") from error
    await scoped_visit(db, actor, visit_id, owner_client_id, assignment_id, generation)
    return await inspection_capture.store_capture_original(
        UUID(visit_id), reservation, UUID(owner_client_id), UUID(assignment_id),
        request, generation, actor, db, storage,
    )


@app.post(PREFIX + "/capture-reservations/{reservation_id}/finalize", status_code=201)
async def finalize(visit_id: str, reservation_id: str, body: InspectionCaptureFinalize,
                   request: Request, response: Response, actor: Actor, db: Database, storage: Storage):
    await check_capture_json(request, body)
    try:
        reservation = UUID(uuid_text(reservation_id))
    except ValueError as error:
        raise WireError(422, "INVALID_REQUEST") from error
    await scoped_visit(db, actor, visit_id, str(body.owner_client_id), str(body.assignment_id), body.generation)
    return await inspection_capture.finalize_capture(
        UUID(visit_id), reservation, body, response, actor, db, storage,
    )


@app.post(MULTI_PREFIX + "/capture-reservations", status_code=201)
async def reserve_multi_document(
    visit_id: str, body: InspectionCaptureRequest, request: Request,
    response: Response, actor: Actor, db: Database,
):
    await check_capture_json(request, body)
    await authorized_visit(
        db, actor, visit_id, str(body.owner_client_id), str(body.assignment_id), body.generation,
    )
    result = await reserve_inspection_upload(
        db, actor=actor, visit_id=UUID(visit_id), request=body,
        validate_package=require_multi_document_package,
    )
    await db.commit()
    if result.replayed:
        response.status_code = 200
    return result


@app.put(MULTI_PREFIX + "/capture-reservations/{reservation_id}/original")
async def upload_multi_document(
    visit_id: str, reservation_id: str, owner_client_id: str, assignment_id: str,
    generation: Generation, request: Request, actor: Actor, db: Database, storage: Storage,
):
    try:
        reservation = UUID(uuid_text(reservation_id))
    except ValueError as error:
        raise WireError(422, "INVALID_REQUEST") from error
    visit = await authorized_visit(db, actor, visit_id, owner_client_id, assignment_id, generation)
    await require_multi_document_package(db, visit)
    return await inspection_capture.store_capture_original(
        visit.id, reservation, UUID(owner_client_id), UUID(assignment_id),
        request, generation, actor, db, storage,
    )


@app.post(MULTI_PREFIX + "/capture-reservations/{reservation_id}/finalize", status_code=201)
async def finalize_multi_document(
    visit_id: str, reservation_id: str, body: InspectionCaptureFinalize,
    request: Request, response: Response, actor: Actor, db: Database, storage: Storage,
):
    await check_capture_json(request, body)
    try:
        reservation = UUID(uuid_text(reservation_id))
    except ValueError as error:
        raise WireError(422, "INVALID_REQUEST") from error
    visit = await authorized_visit(
        db, actor, visit_id, str(body.owner_client_id), str(body.assignment_id), body.generation,
    )
    await require_multi_document_package(db, visit)
    return await inspection_capture.finalize_capture(
        visit.id, reservation, body, response, actor, db, storage,
    )


async def resolve_receipts(db, visit, offers):
    ids = sorted({UUID(offer.evidence_id) for offer in offers})
    if not ids:
        return {}
    rows = (await db.execute(text("""
        SELECT c.id AS receipt_id,c.evidence_id,r.visit_id,r.assignment_id,r.generation,
               x.owner_client_id,x.tenant_id,x.vendor_id,t.document_instance_id,
               t.repeat_item_id,t.field_id,t.slot_id,
               (e.file_hash=r.digest AND c.received_at<=r.deadline
                AND k.inspection_enrollment_id IS NOT NULL AND k.revoked_at IS NULL
                AND k.tenant_id=x.tenant_id AND k.vendor_id=x.vendor_id
                AND c.received_at>=k.active_from
                AND (k.active_to IS NULL OR c.received_at<k.active_to)) AS eligible
        FROM inspection_capture_receipt c
        JOIN inspection_upload_reservation r ON r.id=c.reservation_id
        JOIN inspection_visit x ON x.id=r.visit_id
        JOIN inspection_capture_target t ON t.id=r.target_id
        JOIN evidence e ON e.evidence_id=c.evidence_id
        JOIN device_keys k ON k.key_id=c.key_id
        WHERE c.evidence_id=ANY(CAST(:ids AS uuid[]))
          AND x.tenant_id=:tenant AND x.vendor_id=:vendor
          AND e.tenant_id=x.tenant_id AND e.vendor_id=x.vendor_id
    """), {"ids": ids, "tenant": visit.tenant_id, "vendor": visit.vendor_id})).mappings().all()
    return {str(row["evidence_id"]): jsonable_encoder(dict(row)) for row in rows}


def acknowledgement(visit, submission, manifest, manifest_digest, replayed):
    return {
        "code": "VISIT_SUBMITTED", "submission_id": str(submission),
        "visit_id": str(visit.id), "assignment_id": str(visit.assignment_id),
        "generation": visit.generation, "accepted_revision": manifest["accepted_revision"],
        "submitted_at": manifest["submitted_at"], "manifest_digest": manifest_digest,
        "documents": manifest["documents"], "replayed": replayed,
    }


async def read_submission(request, **parser_options):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise WireError(422, "INVALID_REQUEST")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_REQUEST_BYTES:
            raise WireError(422, "INVALID_REQUEST")
        body.extend(chunk)
    return parse_submission(
        bytes(body), request.headers.get("content-encoding", "identity"), **parser_options,
    )


async def replay_submission(db, visit, attempt):
    data = attempt.request
    existing = (await db.execute(text("""
        SELECT id,request_digest,manifest,manifest_digest FROM inspection_visit_submission
        WHERE visit_id=:visit AND assignment_id=:assignment AND submit_key=:key AND sealed
    """), {"visit": visit.id, "assignment": visit.assignment_id, "key": data.submit_key})).mappings().one_or_none()
    if existing:
        require_same_attempt(attempt, existing["request_digest"])
        return acknowledgement(visit, existing["id"], json.loads(existing["manifest"]),
                               existing["manifest_digest"], True)
    return None


@app.post(PREFIX + "/submit", status_code=201)
async def submit(visit_id: str, request: Request, actor: Actor, db: Database):
    attempt = await read_submission(request)
    data = attempt.request
    visit, package = await scoped_visit(db, actor, visit_id, data.owner_client_id, data.assignment_id, data.generation)
    replay = await replay_submission(db, visit, attempt)
    if replay is not None:
        return replay
    await check_open_visit(db, visit)
    if data.expected_revision != visit.revision:
        raise WireError(409, "VISIT_REVISION_CONFLICT", current_revision=visit.revision)
    if data.document_instance_id != package["document_instance_id"]:
        raise WireError(422, "INVALID_REQUEST")
    evaluated = evaluate_submission(package, data, await resolve_receipts(db, visit, data.evidence))
    if not evaluated["can_submit"]:
        raise WireError(422, "SUBMISSION_VALIDATION_FAILED",
                        configuration_errors=evaluated["configuration_errors"], errors=evaluated["errors"])
    result = await seal_submission(db, visit, attempt, [(package, evaluated)])
    await db.commit()
    return result


@app.post(MULTI_PREFIX + "/submit", status_code=201)
async def submit_multi_document(visit_id: str, request: Request, actor: Actor, db: Database):
    attempt = await read_submission(request, model=MultiDocumentSubmission)
    data = attempt.request
    visit = await authorized_visit(
        db, actor, visit_id, data.owner_client_id, data.assignment_id, data.generation,
    )
    rows = await require_multi_document_package(db, visit)
    replay = await replay_submission(db, visit, attempt)
    if replay is not None:
        return replay
    await check_open_visit(db, visit)
    if data.expected_revision != visit.revision:
        raise WireError(409, "VISIT_REVISION_CONFLICT", current_revision=visit.revision)

    packages = [entry["package"] for entry in multi_document_packages(visit, rows)]
    if [entry.document_instance_id for entry in data.documents] != [
        package["document_instance_id"] for package in packages
    ]:
        raise WireError(422, "INVALID_REQUEST")

    resolved = await resolve_receipts(
        db, visit, [offer for entry in data.documents for offer in entry.evidence],
    )
    shared = data.model_dump(exclude={"documents"})
    evaluated_documents = []
    configuration_errors, errors = [], []
    can_submit = True
    for package, entry in zip(packages, data.documents):
        document_request = Submission.model_validate(shared | entry.model_dump())
        evaluated = evaluate_submission(package, document_request, resolved)
        can_submit = can_submit and evaluated["can_submit"]
        target = {"document_instance_id": package["document_instance_id"]}
        configuration_errors.extend(error | target for error in evaluated["configuration_errors"])
        errors.extend(error | target for error in evaluated["errors"])
        evaluated_documents.append((package, evaluated))

    if not can_submit:
        raise WireError(422, "SUBMISSION_VALIDATION_FAILED",
                        configuration_errors=configuration_errors, errors=errors)

    result = await seal_submission(db, visit, attempt, evaluated_documents)
    await db.commit()
    return result


async def seal_submission(db, visit, attempt, evaluated_documents):
    accepted_at = await db.scalar(text("SELECT clock_timestamp()"))
    if accepted_at > visit.expires_at:
        raise WireError(410, "VISIT_EXPIRED")

    submission = uuid4()
    params = dict(visit=visit.id, assignment=visit.assignment_id, generation=visit.generation,
                  submission=submission, key=attempt.request.submit_key,
                  request_digest=attempt.digest, submitted_at=accepted_at,
                  accepted_revision=visit.revision + 1)
    revisions = []
    documents = []
    for ordinal, (package, evaluated) in enumerate(evaluated_documents, 1):
        document = UUID(package["document_instance_id"])
        revision = uuid4()
        content = canonical_json({
            "profile": PROFILE, "document_instance_id": str(document),
            "form_version_id": package["form_version_id"],
            "answers": evaluated["submission_projection"],
            "evidence": evaluated["evidence_bindings"],
        })
        digest = digest_of(content)
        revisions.append(params | dict(document=document, revision=revision,
                                       ordinal=ordinal, content=content, digest=digest))
        documents.append({"document_instance_id": str(document),
                          "revision_id": str(revision), "digest": digest})

    manifest = {
        "version": 1, "visit_id": str(visit.id), "assignment_id": str(visit.assignment_id),
        "generation": visit.generation, "workflow_version_id": str(visit.workflow_version_id),
        "submitted_at": utc_timestamp(accepted_at), "accepted_revision": params["accepted_revision"],
        "documents": documents,
    }
    serialized = canonical_json(manifest)
    manifest_digest = digest_of(serialized)
    await db.execute(text("""
        INSERT INTO inspection_visit_submission
            (id,visit_id,assignment_id,generation,submit_key,request_digest,
             manifest,manifest_digest,submitted_at,accepted_revision)
        VALUES (:submission,:visit,:assignment,:generation,:key,:request_digest,
                :manifest,:manifest_digest,:submitted_at,:accepted_revision)
    """), params | {"manifest": serialized, "manifest_digest": manifest_digest})

    for revision in revisions:
        await db.execute(text("""
            INSERT INTO inspection_document_revision (id,visit_id,document_instance_id,content,digest)
            VALUES (:revision,:visit,:document,:content,:digest)
        """), revision)
        await db.execute(text("""
            INSERT INTO inspection_submission_document
                (submission_id,visit_id,document_instance_id,revision_id,ordinal)
            VALUES (:submission,:visit,:document,:revision,:ordinal)
        """), revision)

    await db.execute(text("""
        UPDATE inspection_visit_submission SET sealed=true WHERE id=:submission
    """), params)
    visit.revision = manifest["accepted_revision"]
    visit.submitted_at = accepted_at
    await db.flush()
    return acknowledgement(visit, submission, manifest, manifest_digest, False)
