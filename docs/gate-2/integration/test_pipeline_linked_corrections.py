"""Campaign-linked correction lifecycle regression."""

import asyncio
import json
import os
import uuid

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.database import engine
from test_pipeline_linked_v3 import main, OWNER, CAMPAIGN


async def check_corrections(
    *, call, owner, vendor, other_owner, base, visit,
    sealed, pins, membership, body, params, answers,
):
    source_submission = sealed["submission_id"]
    correction_path = base + f"/inspections/{visit}/corrections"
    effective_path = base + f"/inspections/{visit}/effective-report"

    original = await call("GET", effective_path, owner)

    assert original["effective_submission_id"] == source_submission

    request = {
        "source_submission_id": source_submission,
        "reason": "Synthetic follow-up inspection"
    }

    key = owner | {"Idempotency-Key": str(uuid.uuid4())}

    await call(
        "POST", correction_path,
        other_owner | {"Idempotency-Key": str(uuid.uuid4())},
        404, json=request
    )

    first, duplicate = await asyncio.gather(
        call("POST", correction_path, key, 201, json=request),
        call("POST", correction_path, key, 201, json=request),
    )

    assert first == duplicate

    print("PASS concurrent same-key correction issuance returns one result")

    assert first["campaign_id"] == CAMPAIGN
    assert first["campaign_assignment_id"] == membership
    assert first["visit_id"] != visit

    assert [
        d["form_version_id"] for d in first["documents"]
    ] == pins

    assert await call(
        "POST", correction_path, key, 201, json=request
    ) == first

    mismatch = await call(
        "POST", correction_path, key, 409,
        json=request | {"reason": "Changed reason"}
    )

    assert mismatch["detail"]["code"] == (
        "IDEMPOTENCY_PAYLOAD_MISMATCH"
    )

    print("PASS correction inherits exact campaign membership and form order")

    os.environ["GATE3_CORRECTION_ISSUANCE_ENABLED"] = "false"

    assert await call(
        "POST", correction_path, key, 201, json=request
    ) == first

    await call(
        "POST", correction_path,
        owner | {"Idempotency-Key": str(uuid.uuid4())},
        503, json=request
    )

    os.environ["GATE3_CORRECTION_ISSUANCE_ENABLED"] = "true"

    print("PASS disabled correction issuance preserves committed replay")

    async def seal_visit(issued):
        path = f"/api/v3/inspection-visits/{issued['visit_id']}"

        package = await call(
            "GET", path + "/package", vendor,
            params=params | {
                "assignment_id": issued["assignment_id"],
                "generation": issued["generation"]
            }
        )

        documents = [
            item["package"] for item in package["documents"]
        ]

        assert [
            item["form_version_id"] for item in documents
        ] == pins

        payload = {
            "profile": "tc-inspection-semantics-v1",
            "owner_client_id": OWNER,
            "assignment_id": issued["assignment_id"],
            "generation": issued["generation"],
            "expected_revision": 0,
            "submit_key": str(uuid.uuid4()),
            "documents": [answers(item) for item in documents]
        }

        raw = json.dumps(payload, separators=(",", ":")).encode()
        headers = vendor | {"Content-Type": "application/json"}

        result = await call(
            "POST", path + "/submit", headers,
            201, content=raw
        )

        replay = await call(
            "POST", path + "/submit", headers,
            201, content=raw
        )

        assert result["submission_id"] == replay["submission_id"]
        assert len(result["documents"]) == 2

        return result

    first_seal = await seal_visit(first)

    waiting = await call("GET", effective_path, owner)

    assert waiting["effective_submission_id"] == source_submission

    print("PASS sealed follow-up remains pending owner decision")

    decision_path = (
        correction_path + f"/{first['visit_id']}/decision"
    )

    rejection = {
        "source_submission_id": source_submission,
        "follow_up_submission_id": first_seal["submission_id"],
        "outcome": "rejected",
        "reason": "Synthetic review requires replacement"
    }

    decision_key = owner | {"Idempotency-Key": str(uuid.uuid4())}

    rejected, duplicate_decision = await asyncio.gather(
        call("POST", decision_path, decision_key, 201, json=rejection),
        call("POST", decision_path, decision_key, 201, json=rejection),
    )

    assert rejected == duplicate_decision

    print("PASS concurrent same-key rejection returns one decision")

    os.environ["GATE3_CORRECTION_REVIEW_ENABLED"] = "false"

    assert await call(
        "POST", decision_path, decision_key,
        201, json=rejection
    ) == rejected

    await call(
        "POST", decision_path,
        owner | {"Idempotency-Key": str(uuid.uuid4())},
        503, json=rejection
    )

    os.environ["GATE3_CORRECTION_REVIEW_ENABLED"] = "true"

    print("PASS rejection recorded and decision replay remains available")

    replacement_request = request | {
        "reason": "Synthetic replacement inspection",
        "replace_follow_up_visit_id": first["visit_id"]
    }

    replacement = await call(
        "POST", correction_path,
        owner | {"Idempotency-Key": str(uuid.uuid4())},
        201, json=replacement_request
    )

    assert replacement["visit_id"] != first["visit_id"]
    assert replacement["assignment_id"] != first["assignment_id"]
    assert replacement["campaign_assignment_id"] == membership

    assert {
        d["document_instance_id"] for d in first["documents"]
    }.isdisjoint({
        d["document_instance_id"] for d in replacement["documents"]
    })

    replacement_seal = await seal_visit(replacement)

    acceptance_path = (
        correction_path + f"/{replacement['visit_id']}/decision"
    )

    accepted = await call(
        "POST", acceptance_path,
        owner | {"Idempotency-Key": str(uuid.uuid4())},
        201,
        json={
            "source_submission_id": source_submission,
            "follow_up_submission_id": replacement_seal["submission_id"],
            "outcome": "accepted"
        }
    )

    assert accepted["outcome"] == "accepted"

    effective = await call("GET", effective_path, owner)

    assert effective["effective_submission_id"] == (
        replacement_seal["submission_id"]
    )

    assert effective["selected_submission"]["submission_id"] == (
        replacement_seal["submission_id"]
    )

    for historical_id in (
        source_submission,
        first_seal["submission_id"]
    ):
        historical = await call(
            "GET", effective_path, owner,
            params={"submission_id": historical_id}
        )

        assert historical["selected_submission"]["submission_id"] == (
            historical_id
        )

    history = await call("GET", correction_path, owner)

    assert [
        attempt["status"] for attempt in history["attempts"]
    ] == ["rejected", "accepted"]

    print("PASS replacement and acceptance preserve original and rejected seals")

    async with engine.connect() as db:
        counts = (await db.execute(text("""
            SELECT
              (SELECT count(*) FROM inspection_correction_link
               WHERE source_submission_id=CAST(:source AS uuid)),
              (SELECT count(*) FROM inspection_correction_slot
               WHERE source_submission_id=CAST(:source AS uuid)),
              (SELECT count(*) FROM inspection_correction_decision
               WHERE source_submission_id=CAST(:source AS uuid)),
              (SELECT count(*) FROM inspection_correction_decision
               WHERE source_submission_id=CAST(:source AS uuid)
               AND outcome='accepted')
        """), {"source": source_submission})).one()

    assert tuple(counts) == (2, 1, 2, 1)

    print("PASS exactly one accepted correction")

    # A separate source permits competing issuance and decision keys.

    race_source = await call(
        "POST", base + "/inspection-assignments",
        owner | {"Idempotency-Key": str(uuid.uuid4())},
        201, json=body
    )

    race_seal = await seal_visit(race_source)

    race_path = (
        base + f"/inspections/{race_source['visit_id']}/corrections"
    )

    race_request = {
        "source_submission_id": race_seal["submission_id"],
        "reason": "Synthetic concurrent correction"
    }

    responses = await asyncio.gather(*[
        call(
            "POST", race_path,
            owner | {"Idempotency-Key": str(uuid.uuid4())},
            (201, 409), json=race_request
        )
        for _ in range(2)
    ])

    winners = [x for x in responses if "visit_id" in x]
    conflicts = [x for x in responses if "detail" in x]

    assert len(winners) == len(conflicts) == 1
    assert conflicts[0]["detail"]["code"] == "CORRECTION_ALREADY_ISSUED"

    race_follow_up = winners[0]
    race_follow_seal = await seal_visit(race_follow_up)

    race_decision_path = (
        race_path + f"/{race_follow_up['visit_id']}/decision"
    )

    common = {
        "source_submission_id": race_seal["submission_id"],
        "follow_up_submission_id": race_follow_seal["submission_id"]
    }

    results = await asyncio.gather(
        call(
            "POST", race_decision_path,
            owner | {"Idempotency-Key": str(uuid.uuid4())},
            (201, 409),
            json=common | {"outcome": "accepted"}
        ),
        call(
            "POST", race_decision_path,
            owner | {"Idempotency-Key": str(uuid.uuid4())},
            (201, 409),
            json=common | {
                "outcome": "rejected",
                "reason": "Synthetic competing decision"
            }
        )
    )

    decisions = [x for x in results if "outcome" in x]
    conflicts = [x for x in results if "detail" in x]

    assert len(decisions) == len(conflicts) == 1
    assert conflicts[0]["detail"]["code"] == "CORRECTION_ALREADY_DECIDED"

    async with engine.connect() as db:
        count = await db.scalar(text("""
            SELECT count(*)
            FROM inspection_correction_decision
            WHERE source_submission_id=CAST(:source AS uuid)
        """), {"source": race_seal["submission_id"]})

    assert count == 1

    print("PASS competing correction issuance keys create one follow-up")
    print("PASS concurrent acceptance and rejection produce one decision")

    # Direct database attempt with a different campaign membership.

    members = await call("GET", base + "/inspections", owner)

    other_membership = next(
        m["campaign_assignment_id"]
        for m in members["assignable_memberships"]
        if m["vendor_id"] == "9BIZMV"
    )

    foreign = await call(
        "POST", base + "/inspection-assignments",
        owner | {"Idempotency-Key": str(uuid.uuid4())},
        201,
        json=body | {
            "vendor_id": "9BIZMV",
            "campaign_assignment_id": other_membership
        }
    )

    try:
        async with engine.begin() as db:
            await db.execute(text("""
                INSERT INTO inspection_correction_link (
                    source_submission_id, source_visit_id,
                    follow_up_visit_id, tenant_id, owner_client_id,
                    issued_by_client_id, reason, attempt_key,
                    issuance_response
                )
                SELECT
                    CAST(:submission AS uuid), v.id,
                    CAST(:follow_up AS uuid), v.tenant_id,
                    v.owner_client_id, v.owner_client_id,
                    'Synthetic invalid membership',
                    :key, CAST(:response AS jsonb)
                FROM inspection_visit v
                WHERE v.id=CAST(:visit AS uuid)
            """), {
                "submission": source_submission,
                "follow_up": foreign["visit_id"],
                "visit": visit,
                "key": str(uuid.uuid4()),
                "response": json.dumps(foreign)
            })
    except DBAPIError as error:
        assert "Correction campaign membership mismatch" in str(error.orig)
    else:
        raise AssertionError("Invalid correction membership was accepted")

    print("PASS PostgreSQL rejects direct cross-membership correction")

    # Prepare a separate original for expiry and membership-loss checks.

    another = await call(
        "POST", base + "/inspection-assignments",
        owner | {"Idempotency-Key": str(uuid.uuid4())},
        201, json=body
    )

    another_seal = await seal_visit(another)

    another_path = (
        base + f"/inspections/{another['visit_id']}/corrections"
    )

    another_request = {
        "source_submission_id": another_seal["submission_id"],
        "reason": "Synthetic eligibility check"
    }

    async with engine.begin() as db:
        deadline = await db.scalar(text("""
            SELECT end_date FROM campaigns
            WHERE campaign_id=CAST(:campaign AS uuid)
        """), {"campaign": CAMPAIGN})

        await db.execute(text("""
            UPDATE campaigns
            SET end_date=now()-interval '1 second'
            WHERE campaign_id=CAST(:campaign AS uuid)
        """), {"campaign": CAMPAIGN})

    try:
        result = await call(
            "POST", another_path,
            owner | {"Idempotency-Key": str(uuid.uuid4())},
            409, json=another_request
        )

        assert result["detail"]["code"] == (
            "CAMPAIGN_INSPECTION_WINDOW_CLOSED"
        )

        print("PASS expired campaign rejects new correction")
    finally:
        async with engine.begin() as db:
            await db.execute(text("""
                UPDATE campaigns SET end_date=:deadline
                WHERE campaign_id=CAST(:campaign AS uuid)
            """), {
                "deadline": deadline,
                "campaign": CAMPAIGN
            })

    async def after_removal():
        result = await call(
            "POST", another_path,
            owner | {"Idempotency-Key": str(uuid.uuid4())},
            404, json=another_request
        )

        assert result["detail"]["code"] == (
            "CAMPAIGN_MEMBERSHIP_NOT_FOUND"
        )

        print("PASS removed and renewed membership cannot issue correction")

    return after_removal


if __name__ == "__main__":
    asyncio.run(main(correction_check=check_corrections))
