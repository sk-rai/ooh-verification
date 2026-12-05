"""Adapt wire references to the frozen evaluator after trusted receipt lookup."""

from pathlib import Path
import sys

from pipeline_transport import Submission, evaluator_id, wire_id

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "conformance"))
from run import configuration, evaluate

PACKAGE_UUIDS = (
    "tenant_id", "owner_client_id", "visit_id", "assignment_id",
    "document_instance_id", "form_version_id",
)
RECEIPT_UUIDS = (
    "tenant_id", "owner_client_id", "visit_id", "assignment_id",
    "document_instance_id", "repeat_item_id", "receipt_id", "evidence_id",
)
DIAGNOSTIC_UUIDS = ("document_instance_id", "repeat_item_id", "receipt_id")


def translate_ids(record, keys, convert):
    return record | {key: convert(record[key]) for key in keys if record.get(key) is not None}


def evaluate_submission(package: dict, request: Submission, resolved_receipts: dict) -> dict:
    """Evaluate against the pinned package and server-resolved receipt metadata.

    The caller authenticates the request, verifies its scope and reads the receipt
    metadata under the visit lock. Missing or unauthorized receipts are omitted
    from resolved_receipts. This function does not use client-supplied eligibility.
    """
    adapted_package = translate_ids(package, PACKAGE_UUIDS, evaluator_id)
    adapted_package["repeat_items"] = [evaluator_id(item) for item in package["repeat_items"]]
    receipts = []
    for offered in request.evidence:
        recorded = resolved_receipts.get(offered.evidence_id)
        if recorded is None:
            # Preserve evidence identity and the offered claim without inventing a receipt.
            recorded = {"evidence_id": offered.evidence_id, "receipt_id": None}
        receipt = translate_ids(recorded, RECEIPT_UUIDS, evaluator_id)
        receipt.update(
            for_repeat_item_id=evaluator_id(offered.repeat_item_id),
            for_slot_id=offered.slot_id,
            _offered_field_id=offered.field_id,
        )
        receipts.append(receipt)

    result = evaluate(adapted_package, {
        "client_capabilities": package["required_capabilities"],
        "answers": {
            "document": request.answers.document,
            "items": {evaluator_id(item): answers for item, answers in request.answers.items.items()},
        },
        "receipts": receipts,
    })
    for error in result["configuration_errors"]:
        if error["subject_id"] == adapted_package["form_version_id"]:
            error["subject_id"] = package["form_version_id"]
    result["errors"] = [translate_ids(e, DIAGNOSTIC_UUIDS, wire_id) for e in result["errors"]]
    for item in result["submission_projection"].get("items", []):
        item["repeat_item_id"] = wire_id(item["repeat_item_id"])
    result["evidence_bindings"] = [
        translate_ids(binding, RECEIPT_UUIDS, wire_id) for binding in result["evidence_bindings"]
    ]
    return {key: result[key] for key in (
        "configuration_errors", "errors", "can_submit", "submission_projection", "evidence_bindings",
    )}
