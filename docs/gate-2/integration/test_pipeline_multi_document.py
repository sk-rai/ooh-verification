"""Exercise published two-document assignments against disposable PostgreSQL."""

import asyncio
from base64 import b64encode
from datetime import timedelta
from hashlib import sha256
from itertools import count
import json
from pathlib import Path
from secrets import randbelow
import sys
from uuid import UUID, uuid4

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.database import AsyncSessionLocal
from app.models.client import Client
from app.models.device_key import DeviceKey
from app.services.device_key_service import compute_key_fingerprint
from pipeline_api import app
from pipeline_transport import PROFILE
from test_pipeline_authoring import check, fixtures, headers


async def enroll_fixture_key(ids):
    key_id = uuid4()
    signer = ec.generate_private_key(ec.SECP256R1())
    public_key = signer.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode()
    async with AsyncSessionLocal.begin() as db:
        now = await db.scalar(text("SELECT clock_timestamp()"))
        db.add(DeviceKey(
            key_id=key_id, tenant_id=ids["tenant_id"], vendor_id=ids["vendor_id"],
            device_id=f"synthetic-v3-{key_id}", public_key=public_key,
            key_fingerprint=compute_key_fingerprint(public_key),
            active_from=now - timedelta(seconds=1), inspection_enrollment_id=uuid4(),
        ))
    return str(key_id), signer


def document_answers(package, result, evidence):
    first, second = package["repeat_items"]
    item = {"result": result, "measurement": {"value": "3.75", "unit": "mm", "scale": 2}}
    if result == "FAIL":
        item["severity"] = "minor"
    return {
        "document_instance_id": package["document_instance_id"],
        "rule_version": package["rule_version"],
        "answers": {"document": {}, "items": {
            first: {"result": "PASS", "measurement": {"value": "2.50", "unit": "mm", "scale": 2}},
            second: item,
        }},
        "evidence": evidence,
    }


async def check_historical_review(client, visit_path, ids, owner, vendor, accepted,
                                  packages, evidence_id, draft_path, rules):
    review_path = visit_path + "/submission"
    review = check(await client.get(review_path, headers=owner), 200)
    for field in ("submission_id", "accepted_revision", "manifest_digest"):
        assert review[field] == accepted[field], review

    expected_documents = [
        (ordinal, package["document_instance_id"], package["form_version_id"],
         member["revision_id"], member["digest"])
        for ordinal, (package, member) in enumerate(zip(packages, accepted["documents"]), 1)
    ]
    assert [
        (doc["ordinal"], doc["document_instance_id"], doc["form_version_id"],
         doc["revision_id"], doc["digest"])
        for doc in review["documents"]
    ] == expected_documents, review
    for doc, package in zip(review["documents"], packages):
        assert doc["definition"]["fields"] == package["fields"], doc
        assert doc["definition"]["repeat_items"] == package["repeat_items"], doc
    bindings = review["documents"][0]["evidence"]
    assert len(bindings) == 1 and bindings[0]["evidence_id"] == evidence_id, bindings
    assert not review["documents"][1]["evidence"]
    print("PASS owner review preserves document order, pinned definitions, and sealed evidence")

    wrong_owner_id = uuid4()
    async with AsyncSessionLocal.begin() as db:
        db.add(Client(
            client_id=wrong_owner_id, tenant_id=ids["tenant_id"],
            company_name="Synthetic historical review outsider",
            email=f"{wrong_owner_id}@example.invalid",
            password_hash="unused", phone_number="+15550102002",
        ))
    wrong_owner = headers(ids | {"owner_client_id": wrong_owner_id}, "client")
    check(await client.get(review_path, headers=wrong_owner),
          404, "SEALED_SUBMISSION_NOT_FOUND")
    other, _ = await fixtures.seed(AsyncSessionLocal)
    check(await client.get(review_path, headers=headers(other, "client")),
          404, "SEALED_SUBMISSION_NOT_FOUND")
    check(await client.get(review_path, headers=owner | {"X-Tenant-ID": str(other["tenant_id"])}),
          403, "TENANT_SCOPE_MISMATCH")
    assert (await client.get(review_path, headers=vendor)).status_code == 403
    print("PASS historical review denies wrong owner, wrong tenant, and vendor access")

    check(await client.put(draft_path, headers=owner, json={
        "title": "Synthetic pipeline v3", "expected_revision": 2, "rules": rules,
    }), 200)
    successor = check(await client.post(
        draft_path + "/publish", headers=owner, json={"expected_revision": 3},
    ), 201)
    assert successor["form_version_id"] not in [p["form_version_id"] for p in packages]
    assert check(await client.get(review_path, headers=owner), 200) == review
    print("PASS publishing revision 3 leaves the historical response unchanged")


async def main(expected_db, *, correction_check=None):
    db_prefix, revision = (
        ("tc_gate2_multi_", "030_multi_document_seal")
        if correction_check is None
        else ("tc_gate2_correction_032_", "032_inspection_correction_decisions")
    )
    if not expected_db.startswith(db_prefix):
        raise SystemExit(f"Expected a disposable {db_prefix} database.")
    async with AsyncSessionLocal() as db:
        identity = (await db.execute(text("""
            SELECT current_database(), inet_server_port(), version_num FROM alembic_version
        """))).one()
        assert tuple(identity) == (expected_db, 55482, revision), identity

    fixtures.fixture_number = count(10000 + randbelow(89999))
    ids, _ = await fixtures.seed(AsyncSessionLocal)
    owner, vendor = headers(ids, "client"), headers(ids, "vendor")
    fixture_path = Path(__file__).resolve().parents[1] / "fixtures/v1/pipeline-measurements.json"
    fixture_package = json.loads(fixture_path.read_text(encoding="utf-8"))["package"]
    rules = {key: fixture_package[key] for key in (
        "rule_version", "required_capabilities", "fields", "slots",
    )}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        draft = {"title": "Synthetic pipeline v1", "rules": rules}
        created = check(await client.post("/api/v2/inspection-form-drafts", headers=owner, json=draft), 201)
        draft_path = f"/api/v2/inspection-form-drafts/{created['draft_id']}"
        first_version = check(await client.post(
            draft_path + "/publish", headers=owner, json={"expected_revision": 1},
        ), 201)["form_version_id"]
        updated_fields = [
            field | {"options": ["minor", "major", "critical"]}
            if field["id"] == "severity" else field for field in rules["fields"]
        ]
        check(await client.put(draft_path, headers=owner, json={
            "title": "Synthetic pipeline v2", "expected_revision": 1,
            "rules": rules | {"fields": updated_fields},
        }), 200)
        second_version = check(await client.post(
            draft_path + "/publish", headers=owner, json={"expected_revision": 2},
        ), 201)["form_version_id"]
        assert first_version != second_version
        pins = [first_version, second_version]

        assignment_path = "/api/v3/inspection-assignments"
        assignment_headers = owner | {"Idempotency-Key": str(uuid4())}
        assignment_body = {"vendor_id": ids["vendor_id"], "form_version_ids": pins}
        assignment = check(await client.post(
            assignment_path, headers=assignment_headers, json=assignment_body,
        ), 201)
        assert check(await client.post(
            assignment_path, headers=assignment_headers, json=assignment_body,
        ), 201) == assignment
        check(await client.post(assignment_path, headers=assignment_headers, json={
            **assignment_body, "form_version_ids": pins[::-1],
        }), 409, "IDEMPOTENCY_PAYLOAD_MISMATCH")
        assert [entry["ordinal"] for entry in assignment["documents"]] == [1, 2]
        assert [entry["form_version_id"] for entry in assignment["documents"]] == pins

        discovery_path = "/api/v3/inspection-visits"
        discovery = check(await client.get(discovery_path, headers=vendor), 200)
        assert [entry["visit_id"] for entry in discovery["assignments"]] == [assignment["visit_id"]]
        visit_id = UUID(assignment["visit_id"])
        visit_path = f"{discovery_path}/{visit_id}"
        scope = {
            "owner_client_id": str(ids["owner_client_id"]),
            "assignment_id": assignment["assignment_id"], "generation": assignment["generation"],
        }
        query = scope | {"client_capability": rules["required_capabilities"]}
        package = check(await client.get(visit_path + "/package", headers=vendor, params=query), 200)
        assert [entry["ordinal"] for entry in package["documents"]] == [1, 2]
        first, second = [entry["package"] for entry in package["documents"]]
        documents = [first["document_instance_id"], second["document_instance_id"]]
        assert documents == [entry["document_instance_id"] for entry in assignment["documents"]]
        assert [first["form_version_id"], second["form_version_id"]] == pins
        assert first["fields"] == rules["fields"] and second["fields"] == updated_fields
        check(await client.get(
            visit_path.replace("/api/v3/", "/api/v2/") + "/package", headers=vendor, params=query,
        ), 409, "UNSUPPORTED_VISIT_DOCUMENT_CONFIGURATION")
        print("PASS published versions issued, discovered, and loaded in pinned order")

        key_id, signer = await enroll_fixture_key(ids)
        original = b"synthetic published-form capture"
        digest = sha256(original).hexdigest()
        capture = scope | {
            "document_instance_id": documents[0], "repeat_item_id": first["repeat_items"][1],
            "field_id": "result", "slot_id": "photo", "client_capture_id": str(uuid4()),
            "upload_key": str(uuid4()), "digest": digest, "byte_length": len(original),
        }
        reserve_path = visit_path + "/capture-reservations"
        reserved = check(await client.post(reserve_path, headers=vendor, json=capture), 201)
        capture_path = f"{reserve_path}/{reserved['reservation_id']}"
        check(await client.put(
            capture_path + "/original", params=scope, content=original,
            headers=vendor | {"Content-Type": "application/octet-stream"},
        ), 200)
        finalized = check(await client.post(capture_path + "/finalize", headers=vendor, json=capture | {
            "key_id": key_id,
            "signature": b64encode(signer.sign(digest.encode(), ec.ECDSA(hashes.SHA256()))).decode(),
        }), 201)
        offer = {"repeat_item_id": capture["repeat_item_id"], "field_id": "result",
                 "slot_id": "photo", "evidence_id": finalized["evidence_id"]}
        wrong_offer = offer | {"repeat_item_id": second["repeat_items"][1]}
        payload = scope | {
            "profile": PROFILE, "expected_revision": 0, "submit_key": str(uuid4()),
            "documents": [document_answers(first, "FAIL", [offer]),
                          document_answers(second, "FAIL", [wrong_offer])],
        }
        rejected = check(await client.post(visit_path + "/submit", headers=vendor, json=payload),
                         422, "SUBMISSION_VALIDATION_FAILED")
        assert [(error["document_instance_id"], error["code"])
                for error in rejected["detail"]["errors"]] == [
            (documents[1], "EVIDENCE_TARGET_MISMATCH"),
            (documents[1], "REQUIRED_EVIDENCE_MISSING"),
        ], rejected
        async with AsyncSessionLocal() as db:
            state = (await db.execute(text("""
                SELECT v.revision, v.submitted_at,
                    (SELECT count(*) FROM inspection_visit_submission WHERE visit_id = v.id),
                    (SELECT count(*) FROM inspection_document_revision WHERE visit_id = v.id)
                FROM inspection_visit v WHERE v.id = :visit
            """), {"visit": visit_id})).one()
            assert tuple(state) == (0, None, 0, 0), state
        print("PASS wrong-document evidence rejected with zero submission writes")

        payload["submit_key"] = str(uuid4())
        payload["documents"][1] = document_answers(second, "PASS", [])
        raw = json.dumps(payload, separators=(",", ":")).encode()
        json_headers = vendor | {"Content-Type": "application/json"}
        submit_path = visit_path + "/submit"
        accepted = check(await client.post(submit_path, headers=json_headers, content=raw), 201)
        assert accepted["accepted_revision"] == 1 and accepted["replayed"] is False
        assert [entry["document_instance_id"] for entry in accepted["documents"]] == documents
        check(await client.get(visit_path + "/package", headers=vendor, params=query),
              409, "VISIT_ALREADY_SUBMITTED")
        check(await client.post(submit_path, headers=json_headers, content=raw + b"\n"),
              409, "IDEMPOTENCY_PAYLOAD_MISMATCH")
        replay = check(await client.post(submit_path, headers=json_headers, content=raw), 201)
        assert replay == (accepted | {"replayed": True}), replay
        assert check(await client.get(discovery_path, headers=vendor), 200)["assignments"] == []
        print("PASS exact replay after package closure and whitespace-only conflict")

        if correction_check is not None:
            await correction_check(
                client, owner=owner, vendor=vendor, scope=scope, visit_path=visit_path,
                accepted=accepted, capabilities=rules["required_capabilities"], pins=pins,
            )
            assert check(await client.post(
                submit_path, headers=json_headers, content=raw,
            ), 201) == replay
            print("PASS original exact submission replay is unchanged after correction")

        await check_historical_review(
            client, visit_path, ids, owner, vendor, accepted,
            [first, second], offer["evidence_id"], draft_path, rules,
        )

    async with AsyncSessionLocal() as db:
        state = (await db.execute(text("""
            SELECT count(*), min(accepted_revision), bool_and(sealed)
            FROM inspection_visit_submission WHERE visit_id = :visit
        """), {"visit": visit_id})).one()
        assert tuple(state) == (1, 1, True), state
        rows = (await db.execute(text("""
            SELECT s.request_digest, m.ordinal, m.document_instance_id, r.content
            FROM inspection_visit_submission s
            JOIN inspection_submission_document m ON m.submission_id = s.id
            JOIN inspection_document_revision r ON r.id = m.revision_id
            WHERE s.id = :submission AND s.visit_id = :visit AND s.sealed
            ORDER BY m.ordinal
        """), {"submission": UUID(accepted["submission_id"]), "visit": visit_id})).all()
    assert [(row.ordinal, str(row.document_instance_id)) for row in rows] == list(enumerate(documents, 1))
    assert all(row.request_digest == sha256(raw).hexdigest() for row in rows)
    contents = [json.loads(row.content) for row in rows]
    assert [entry["form_version_id"] for entry in contents] == pins
    bindings = contents[0]["evidence"]
    assert len(bindings) == 1 and offer["evidence_id"] in json.dumps(bindings), bindings
    assert not contents[1]["evidence"], contents[1]
    print("PASS one sealed submission, two ordered revisions, and evidence only on Document 1")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: test_pipeline_multi_document.py DISPOSABLE_DATABASE")
    asyncio.run(main(sys.argv[1]))
