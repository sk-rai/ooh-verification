"""Exercise the Gate 2 correction lifecycle against disposable PostgreSQL."""

import asyncio
import sys
from uuid import UUID, uuid4

from sqlalchemy import text

from app.core.database import AsyncSessionLocal
from pipeline_transport import PROFILE
from test_pipeline_multi_document import check, document_answers, main


async def check_correction_lifecycle(client, *, owner, vendor, scope, visit_path,
                                     accepted, capabilities, pins):
    route = visit_path + "/corrections"
    original_id = accepted["submission_id"]

    def keyed():
        return owner | {"Idempotency-Key": str(uuid4())}

    async def history(effective):
        result = check(await client.get(route, headers=owner), 200)
        assert result["source_submission_id"] == original_id
        assert result["effective_submission_id"] == effective
        return result

    async def seal(assignment):
        follow_up_path = f"/api/v3/inspection-visits/{assignment['visit_id']}"
        follow_up_scope = scope | {
            "assignment_id": assignment["assignment_id"], "generation": assignment["generation"],
        }
        package = check(await client.get(
            follow_up_path + "/package", headers=vendor,
            params=follow_up_scope | {"client_capability": capabilities},
        ), 200)
        documents = [entry["package"] for entry in package["documents"]]
        assert [entry["form_version_id"] for entry in documents] == pins
        sealed = check(await client.post(follow_up_path + "/submit", headers=vendor, json=follow_up_scope | {
            "profile": PROFILE, "expected_revision": 0, "submit_key": str(uuid4()),
            "documents": [document_answers(document, "PASS", []) for document in documents],
        }), 201)
        assert sealed["accepted_revision"] == 1 and not sealed["replayed"]
        return sealed

    def decision_path(assignment):
        return f"{route}/{assignment['visit_id']}/decision"

    def decision_body(sealed, outcome):
        return {
            "source_submission_id": original_id,
            "follow_up_submission_id": sealed["submission_id"],
            "outcome": outcome,
        }

    original_review = check(await client.get(visit_path + "/submission", headers=owner), 200)
    report_path = visit_path + "/report"
    initial_report = check(await client.get(report_path, headers=owner), 200)
    assert initial_report["source_submission_id"] == original_id
    assert initial_report["effective_submission_id"] == original_id
    assert initial_report["selected_submission"] == original_review
    assert initial_report["correction_attempts"] == []
    assert (await client.get(report_path, headers=vendor)).status_code == 403
    assert (await history(original_id))["attempts"] == []

    issue_body = {"source_submission_id": original_id, "reason": "Verify the original finding"}
    issue_headers = keyed()
    first = check(await client.post(route, headers=issue_headers, json=issue_body), 201)
    assert (await history(original_id))["correction"]["status"] == "pending"
    first_seal = await seal(first)
    assert (await history(original_id))["correction"]["status"] == "sealed_awaiting_decision"

    replace_body = issue_body | {
        "replace_follow_up_visit_id": first["visit_id"],
        "reason": "Replace the rejected follow-up",
    }
    replace_headers = keyed()
    check(await client.post(route, headers=replace_headers, json=replace_body),
          409, "CORRECTION_AWAITING_DECISION")

    reject_body = decision_body(first_seal, "rejected") | {"reason": "  Clarify the finding  "}
    assert (await client.post(
        decision_path(first), headers=vendor | {"Idempotency-Key": str(uuid4())}, json=reject_body,
    )).status_code == 403
    reject_headers = keyed()
    rejection = check(await client.post(
        decision_path(first), headers=reject_headers, json=reject_body,
    ), 201)
    assert rejection["reason"] == "Clarify the finding"
    assert rejection["decided_by_client_id"] == scope["owner_client_id"]
    assert (await history(original_id))["correction"]["status"] == "rejected"

    second = check(await client.post(route, headers=replace_headers, json=replace_body), 201)
    assert second["replaces_follow_up_visit_id"] == first["visit_id"]
    assert second["visit_id"] != first["visit_id"]
    assert second["assignment_id"] != first["assignment_id"]
    assert {d["document_instance_id"] for d in first["documents"]}.isdisjoint(
        d["document_instance_id"] for d in second["documents"]
    )
    assert check(await client.post(route, headers=issue_headers, json=issue_body), 201) == first
    assert check(await client.post(route, headers=replace_headers, json=replace_body), 201) == second
    assert check(await client.post(
        decision_path(first), headers=reject_headers, json=reject_body,
    ), 201) == rejection
    check(await client.post(decision_path(first), headers=reject_headers,
                            json=reject_body | {"reason": "Changed reason"}),
          409, "IDEMPOTENCY_PAYLOAD_MISMATCH")
    check(await client.post(route, headers=keyed(), json=replace_body),
          409, "CORRECTION_ATTEMPT_STALE")
    print("PASS rejection permits replacement and earlier issuance and decision results replay")

    second_seal = await seal(second)
    assert (await history(original_id))["correction"]["status"] == "sealed_awaiting_decision"
    waiting_report = check(await client.get(report_path, headers=owner), 200)
    assert waiting_report["effective_submission_id"] == original_id
    assert waiting_report["selected_submission"] == original_review
    assert [attempt["status"] for attempt in waiting_report["correction_attempts"]] == [
        "rejected", "sealed_awaiting_decision",
    ]
    print("PASS default report keeps the original seal until owner acceptance")
    accept_headers = keyed()
    accept_body = decision_body(second_seal, "accepted")
    approval = check(await client.post(decision_path(second), headers=accept_headers, json=accept_body), 201)
    assert approval["outcome"] == "accepted" and approval["reason"] is None
    assert check(await client.post(
        decision_path(second), headers=accept_headers, json=accept_body,
    ), 201) == approval
    check(await client.post(
        decision_path(second), headers=keyed(),
        json=decision_body(second_seal, "rejected") | {"reason": "Conflicting decision"},
    ), 409, "CORRECTION_ALREADY_DECIDED")
    check(await client.post(
        route, headers=keyed(), json=replace_body | {"replace_follow_up_visit_id": second["visit_id"]},
    ), 409, "CORRECTION_ALREADY_ACCEPTED")

    effective = await history(second_seal["submission_id"])
    assert effective["correction"]["decision"] == approval
    default_report = check(await client.get(report_path, headers=owner), 200)
    assert default_report["source_submission_id"] == original_id
    assert default_report["effective_submission_id"] == second_seal["submission_id"]
    assert default_report["selected_submission"]["submission_id"] == second_seal["submission_id"]
    assert default_report["selected_submission"]["manifest_digest"] == second_seal["manifest_digest"]
    assert [doc["ordinal"] for doc in default_report["selected_submission"]["documents"]] == [1, 2]
    assert [doc["form_version_id"] for doc in default_report["selected_submission"]["documents"]] == pins

    original_report = check(await client.get(
        report_path, headers=owner, params={"submission_id": original_id},
    ), 200)
    assert original_report["effective_submission_id"] == second_seal["submission_id"]
    assert original_report["selected_submission"] == original_review

    rejected_report = check(await client.get(
        report_path, headers=owner, params={"submission_id": first_seal["submission_id"]},
    ), 200)
    rejected_review = check(await client.get(
        f"/api/v3/inspection-visits/{first['visit_id']}/submission", headers=owner,
    ), 200)
    assert rejected_report["selected_submission"] == rejected_review
    assert rejected_report["effective_submission_id"] == second_seal["submission_id"]
    assert [attempt["status"] for attempt in rejected_report["correction_attempts"]] == [
        "rejected", "accepted",
    ]

    check(await client.get(report_path, headers=owner, params={"submission_id": str(uuid4())}),
          404, "SEALED_SUBMISSION_NOT_FOUND")
    check(await client.get(report_path, headers=owner, params={"submission_id": "bad-id"}),
          422, "INVALID_REQUEST")
    print("PASS default report follows acceptance and explicit seal selection remains stable")
    assert [
        (item["follow_up_visit_id"], item["status"], item["retirement_cause"], item["is_current"])
        for item in effective["attempts"]
    ] == [
        (first["visit_id"], "rejected", "rejected", False),
        (second["visit_id"], "accepted", None, True),
    ]
    assert check(await client.get(visit_path + "/submission", headers=owner), 200) == original_review
    for issued, sealed in ((first, first_seal), (second, second_seal)):
        reviewed = check(await client.get(
            f"/api/v3/inspection-visits/{issued['visit_id']}/submission", headers=owner,
        ), 200)
        assert reviewed["submission_id"] == sealed["submission_id"]
        assert reviewed["manifest_digest"] == sealed["manifest_digest"]

    async with AsyncSessionLocal() as db:
        counts = (await db.execute(text("""
            SELECT
                (SELECT count(*) FROM inspection_correction_link WHERE source_submission_id = :source),
                (SELECT count(*) FROM inspection_correction_slot WHERE source_submission_id = :source),
                (SELECT count(*) FROM inspection_correction_retirement WHERE source_submission_id = :source),
                (SELECT count(*) FROM inspection_correction_decision WHERE source_submission_id = :source),
                (SELECT count(*) FROM inspection_correction_decision
                 WHERE source_submission_id = :source AND outcome = 'accepted')
        """), {"source": UUID(original_id)})).one()
    assert tuple(counts) == (2, 1, 1, 2, 1), counts
    print("PASS exactly one accepted correction is effective and all three seals remain readable")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: test_pipeline_corrections.py DISPOSABLE_DATABASE")
    asyncio.run(main(sys.argv[1], correction_check=check_correction_lifecycle))
