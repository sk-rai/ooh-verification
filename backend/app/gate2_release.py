"""Mount the reviewed Gate 2 v2 routes on the standard API."""

import os

from fastapi import APIRouter, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from pipeline_api import app as pipeline_app, request_error, service_error, wire_error
from pipeline_transport import WireError
from pipeline_pilot import Gate3PilotContext, configured_pilot, pilot_scope


ROUTES = frozenset({
    ("GET", "/api/v2/inspection-visits"),
    ("GET", "/api/v2/inspection-owner-context"),
    ("GET", "/api/v2/inspection-demo-templates"),
    ("GET", "/api/v2/campaigns/{campaign_id}/inspections/{visit_id}/report"),
    ("GET", "/api/v2/campaigns/{campaign_id}/inspections/{visit_id}/evidence/{evidence_id}"),
    ("GET", "/api/v2/campaigns/{campaign_id}/inspection-visits"),
    ("GET", "/api/v2/inspection-visits/{visit_id}/package"),
    ("POST", "/api/v2/inspection-visits/{visit_id}/capture-reservations"),
    ("PUT", "/api/v2/inspection-visits/{visit_id}/capture-reservations/{reservation_id}/original"),
    ("POST", "/api/v2/inspection-visits/{visit_id}/capture-reservations/{reservation_id}/finalize"),
    ("POST", "/api/v2/inspection-visits/{visit_id}/submit"),
    ("GET", "/api/v2/inspection-form-drafts"),
    ("GET", "/api/v2/inspection-form-drafts/{draft_id}"),
    ("POST", "/api/v2/inspection-form-drafts"),
    ("PUT", "/api/v2/inspection-form-drafts/{draft_id}"),
    ("POST", "/api/v2/inspection-form-drafts/{draft_id}/publish"),
    ("GET", "/api/v2/inspection-form-versions"),
    ("GET", "/api/v2/inspection-assignable-vendors"),
    ("GET", "/api/v2/campaigns/{campaign_id}/inspections"),
    ("POST", "/api/v2/campaigns/{campaign_id}/inspection-assignments"),
})


PDF_ROUTE = (
    "GET", "/api/v2/campaigns/{campaign_id}/inspections/{visit_id}/report/pdf"
)


V3_EXECUTION_ROUTES = frozenset({
    ("GET", "/api/v3/inspection-visits"),
    ("GET", "/api/v3/campaigns/{campaign_id}/inspection-visits"),
    ("GET", "/api/v3/inspection-visits/{visit_id}/package"),
    ("POST", "/api/v3/inspection-visits/{visit_id}/capture-reservations"),
    ("PUT", "/api/v3/inspection-visits/{visit_id}/capture-reservations/{reservation_id}/original"),
    ("POST", "/api/v3/inspection-visits/{visit_id}/capture-reservations/{reservation_id}/finalize"),
    ("POST", "/api/v3/inspection-visits/{visit_id}/submit"),
})

V3_ISSUANCE_ROUTE = (
    "POST", "/api/v3/campaigns/{campaign_id}/inspection-assignments"
)

V3_HISTORY_ROUTES = frozenset({
    ("GET", "/api/v3/campaigns/{campaign_id}/inspections"),
    ("GET", "/api/v3/campaigns/{campaign_id}/inspections/{visit_id}/report"),
    ("GET", "/api/v3/campaigns/{campaign_id}/inspections/{visit_id}/evidence/{evidence_id}"),
})

V3_PDF_ROUTE = (
    "GET",
    "/api/v3/campaigns/{campaign_id}/inspections/{visit_id}/effective-report/pdf",
)


CORRECTION_ISSUANCE_ROUTE = (
    "POST",
    "/api/v3/campaigns/{campaign_id}/inspections/{visit_id}/corrections",
)

CORRECTION_REVIEW_ROUTES = frozenset({
    ("GET", "/api/v3/campaigns/{campaign_id}/inspections/{visit_id}/corrections"),
    ("GET", "/api/v3/campaigns/{campaign_id}/inspections/{visit_id}/effective-report"),
    ("POST", "/api/v3/campaigns/{campaign_id}/inspections/{visit_id}/corrections/{follow_up_visit_id}/decision"),
})


def install_gate2(app):
    pilot_scope()
    active_routes = ROUTES
    if os.getenv("GATE3_PDF_EXPORT_ENABLED", "false").lower() == "true":
        active_routes = ROUTES | {PDF_ROUTE}

    execution = os.getenv(
        "GATE3_V3_EXECUTION_ENABLED", "false"
    ).lower() == "true"

    issuance = os.getenv(
        "GATE3_V3_ISSUANCE_ENABLED", "false"
    ).lower() == "true"

    history = os.getenv(
        "GATE3_V3_HISTORY_ENABLED", "false"
    ).lower() == "true"

    if issuance and not execution:
        raise RuntimeError("V3 issuance requires V3 execution")

    correction_issuance = os.getenv(
        "GATE3_CORRECTION_ISSUANCE_ENABLED", "false"
    ).lower() == "true"

    correction_review = os.getenv(
        "GATE3_CORRECTION_REVIEW_ENABLED", "false"
    ).lower() == "true"

    if correction_issuance and not execution:
        raise RuntimeError("Correction issuance requires V3 execution")

    if correction_review and not (execution or history):
        raise RuntimeError("Correction review requires V3 history")

    if execution or history:
        configured_pilot("GATE3")
        app.add_middleware(Gate3PilotContext)

    if execution:
        active_routes = active_routes | V3_EXECUTION_ROUTES | {
            V3_ISSUANCE_ROUTE, CORRECTION_ISSUANCE_ROUTE
        }

    if execution or history:
        active_routes = (
            active_routes | V3_HISTORY_ROUTES | CORRECTION_REVIEW_ROUTES
        )
        if os.getenv("GATE3_PDF_EXPORT_ENABLED", "false").lower() == "true":
            active_routes = active_routes | {V3_PDF_ROUTE}

    router = APIRouter()
    seen = set()
    for route in pipeline_app.routes:
        if not isinstance(route, APIRoute):
            continue
        keys = {(method, route.path) for method in route.methods}
        if not keys & active_routes:
            continue
        if not keys <= active_routes or keys & seen:
            raise RuntimeError(f"Unexpected Gate 2 route registration: {keys}")
        seen.update(keys)
        router.routes.append(route)

    if seen != active_routes:
        raise RuntimeError(f"Missing Gate 2 routes: {active_routes - seen}")
    app.include_router(router)

    def is_gate2(request):
        route = request.scope.get("route")
        return isinstance(route, APIRoute) and (request.method, route.path) in active_routes

    def scoped_handler(original, gate2_handler):
        async def handler(request, exc):
            if is_gate2(request):
                return await gate2_handler(request, exc)
            return await original(request, exc)
        return handler

    for exception, handler in (
        (HTTPException, service_error),
        (RequestValidationError, request_error),
    ):
        original = app.exception_handlers.get(exception)
        if original is None and exception is HTTPException:
            from starlette.exceptions import HTTPException as StarletteHTTPException
            original = app.exception_handlers[StarletteHTTPException]
        app.add_exception_handler(exception, scoped_handler(original, handler))

    app.add_exception_handler(WireError, wire_error)
