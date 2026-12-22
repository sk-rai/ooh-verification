"""Signed evidence and historical PDF regression for linked v3."""

import asyncio
import json
import uuid
from base64 import b64encode
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import UUID

import httpx
from PIL import Image, ImageDraw
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import text

from app.main import app
from app.core.database import engine
from test_pipeline_linked_v3 import (
    TENANT, OWNER, CAMPAIGN, identity
)
from datetime import timedelta
from cryptography.hazmat.primitives import serialization
from app.core.database import AsyncSessionLocal
from app.models.device_key import DeviceKey
from app.services.device_key_service import compute_key_fingerprint


async def enroll_fixture_key(ids):
    key_id = uuid.uuid4()
    signer = ec.generate_private_key(ec.SECP256R1())

    public_key = signer.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode()

    async with AsyncSessionLocal.begin() as db:
        now = await db.scalar(text("SELECT clock_timestamp()"))

        db.add(DeviceKey(
            key_id=key_id,
            tenant_id=ids["tenant_id"],
            vendor_id=ids["vendor_id"],
            device_id=f"synthetic-v3-{key_id}",
            public_key=public_key,
            key_fingerprint=compute_key_fingerprint(public_key),
            active_from=now - timedelta(seconds=1),
            inspection_enrollment_id=uuid.uuid4(),
        ))

    return str(key_id), signer


def document_answers(package, result, evidence):
    first, second = package["repeat_items"]

    item = {
        "result": result,
        "measurement": {"value": "3.75", "unit": "mm", "scale": 2},
    }

    if result == "FAIL":
        item["severity"] = "minor"

    return {
        "document_instance_id": package["document_instance_id"],
        "rule_version": package["rule_version"],
        "answers": {
            "document": {},
            "items": {
                first: {
                    "result": "PASS",
                    "measurement": {
                        "value": "2.50", "unit": "mm", "scale": 2
                    }
                },
                second: item,
            },
        },
        "evidence": evidence,
    }

VENDOR = "9BIZMV"
BASE = f"/api/v3/campaigns/{CAMPAIGN}"


def synthetic_photo(color, label):
    buffer = BytesIO()

    image = Image.new("RGB", (640, 480), color)
    ImageDraw.Draw(image).text((30, 30), label, fill="white")
    image.save(buffer, "JPEG")

    return buffer.getvalue()


async def main():
    async with engine.connect() as db:
        name, revision = (
            await db.execute(text("""
                SELECT current_database(), version_num
                FROM alembic_version
            """))
        ).one()

    assert name.startswith("tc_gate3_evidence_")
    assert revision == "035_correction_campaign_scope"

    owner = identity(OWNER, "client")
    vendor = identity(VENDOR, "vendor")

    other_owner = identity(
        "fd85b2d2-1e14-4a20-91fb-20a38af56978",
        "client",
        "1d195654-dba8-45b1-8f2c-aa44f558af01"
    )

    key_id, signer = await enroll_fixture_key({
        "tenant_id": UUID(TENANT),
        "vendor_id": VENDOR
    })

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://local"
    ) as c:

        async def call(method, path, headers, expected=200, **kwargs):
            r = await c.request(method, path, headers=headers, **kwargs)
            assert r.status_code == expected, (
                method, path, r.status_code, r.text[:400]
            )
            return r.json()

        listing = await call("GET", BASE + "/inspections", owner)

        membership = next(
            x["campaign_assignment_id"]
            for x in listing["assignable_memberships"]
            if x["vendor_id"] == VENDOR
        )

        versions = await call(
            "GET", "/api/v2/inspection-form-versions", owner
        )

        pins = [
            next(
                v["form_version_id"] for v in versions["versions"]
                if v["title"] == title
            )
            for title in (
                "Elevator AMC door service",
                "Escalator step-skirt service"
            )
        ]

        original = await call(
            "POST", BASE + "/inspection-assignments",
            owner | {"Idempotency-Key": str(uuid.uuid4())},
            201,
            json={
                "vendor_id": VENDOR,
                "campaign_assignment_id": membership,
                "form_version_ids": pins
            }
        )

        originals = {}

        async def get_package(issued):
            path = f"/api/v3/inspection-visits/{issued['visit_id']}"

            scope = {
                "owner_client_id": OWNER,
                "assignment_id": issued["assignment_id"],
                "generation": issued["generation"]
            }

            package = await call(
                "GET", path + "/package", vendor,
                params=scope | {
                    "client_capability": [
                        "repeat-same-item",
                        "conditional-photo",
                        "fixed-scale-decimal"
                    ]
                }
            )

            docs = [x["package"] for x in package["documents"]]

            assert [d["form_version_id"] for d in docs] == pins

            return path, scope, docs

        async def capture(path, scope, doc, content):
            digest = sha256(content).hexdigest()

            request = scope | {
                "document_instance_id": doc["document_instance_id"],
                "repeat_item_id": doc["repeat_items"][1],
                "field_id": "result",
                "slot_id": "photo",
                "client_capture_id": str(uuid.uuid4()),
                "upload_key": str(uuid.uuid4()),
                "digest": digest,
                "byte_length": len(content)
            }

            reserve_path = path + "/capture-reservations"

            reserved = await call(
                "POST", reserve_path, vendor,
                201, json=request
            )

            target = f"{reserve_path}/{reserved['reservation_id']}"

            await call(
                "PUT", target + "/original",
                vendor | {"Content-Type": "application/octet-stream"},
                200, params=scope, content=content
            )

            receipt = await call(
                "POST", target + "/finalize", vendor, 201,
                json=request | {
                    "key_id": key_id,
                    "signature": b64encode(
                        signer.sign(
                            digest.encode(),
                            ec.ECDSA(hashes.SHA256())
                        )
                    ).decode()
                }
            )

            evidence_id = receipt["evidence_id"]
            originals[evidence_id] = content

            return {
                "repeat_item_id": request["repeat_item_id"],
                "field_id": "result",
                "slot_id": "photo",
                "evidence_id": evidence_id
            }

        def payload(scope, docs, offers):
            return scope | {
                "profile": "tc-inspection-semantics-v1",
                "expected_revision": 0,
                "submit_key": str(uuid.uuid4()),
                "documents": [
                    document_answers(doc, "FAIL", [offer])
                    for doc, offer in zip(docs, offers)
                ]
            }

        async def seal(path, data):
            raw = json.dumps(data, separators=(",", ":")).encode()

            headers = vendor | {"Content-Type": "application/json"}

            accepted = await call(
                "POST", path + "/submit", headers,
                201, content=raw
            )

            replay = await call(
                "POST", path + "/submit", headers,
                201, content=raw
            )

            assert accepted["submission_id"] == replay["submission_id"]
            assert replay["replayed"] is True
            assert len(accepted["documents"]) == 2

            return accepted

        async def verify_photos(issued, offers):
            report_path = BASE + f"/inspections/{issued['visit_id']}"

            report = await call(
                "GET", report_path + "/report", owner
            )

            for doc, offer in zip(report["documents"], offers):
                binding, = doc["evidence"]

                assert binding["evidence_id"] == offer["evidence_id"]
                assert binding["repeat_item_id"] == offer["repeat_item_id"]

                photo_path = report_path + "/evidence/" + binding["evidence_id"]

                response = await c.get(photo_path, headers=owner)

                assert response.status_code == 200
                assert response.content == originals[binding["evidence_id"]]

                denied = await c.get(photo_path, headers=other_owner)
                assert denied.status_code in (403, 404)

            return report

        original_path, scope, docs = await get_package(original)

        offers = [
            await capture(
                original_path, scope, docs[0],
                synthetic_photo("#315a88", "Original document 1")
            ),
            await capture(
                original_path, scope, docs[1],
                synthetic_photo("#9c5937", "Original document 2")
            )
        ]

        wrong = [
            offers[0],
            offers[1] | {
                "evidence_id": offers[0]["evidence_id"]
            }
        ]

        await call(
            "POST", original_path + "/submit",
            vendor, 422, json=payload(scope, docs, wrong)
        )

        async with engine.connect() as db:
            count = await db.scalar(text("""
                SELECT count(*) FROM inspection_visit_submission
                WHERE visit_id=CAST(:visit AS uuid)
            """), {"visit": original["visit_id"]})

        assert count == 0

        print("PASS cross-document evidence substitution rejected")

        original_seal = await seal(
            original_path, payload(scope, docs, offers)
        )

        original_report = await verify_photos(original, offers)

        print("PASS two signed originals sealed and retrieved byte-for-byte")

        correction_path = (
            BASE + f"/inspections/{original['visit_id']}/corrections"
        )

        follow_up = await call(
            "POST", correction_path,
            owner | {"Idempotency-Key": str(uuid.uuid4())},
            201,
            json={
                "source_submission_id": original_seal["submission_id"],
                "reason": "Synthetic photographic follow-up"
            }
        )

        follow_path, follow_scope, follow_docs = await get_package(follow_up)

        reused = [
            offer | {"repeat_item_id": doc["repeat_items"][1]}
            for offer, doc in zip(offers, follow_docs)
        ]

        await call(
            "POST", follow_path + "/submit", vendor, 422,
            json=payload(follow_scope, follow_docs, reused)
        )

        print("PASS original evidence cannot satisfy fresh correction targets")

        follow_offers = [
            await capture(
                follow_path, follow_scope, follow_docs[0],
                synthetic_photo("#38765b", "Correction document 1")
            ),
            await capture(
                follow_path, follow_scope, follow_docs[1],
                synthetic_photo("#774b93", "Correction document 2")
            )
        ]

        follow_seal = await seal(
            follow_path,
            payload(follow_scope, follow_docs, follow_offers)
        )

        await verify_photos(follow_up, follow_offers)

        assert {
            x["evidence_id"] for x in offers
        }.isdisjoint({
            x["evidence_id"] for x in follow_offers
        })

        await call(
            "POST",
            correction_path + f"/{follow_up['visit_id']}/decision",
            owner | {"Idempotency-Key": str(uuid.uuid4())},
            201,
            json={
                "source_submission_id": original_seal["submission_id"],
                "follow_up_submission_id": follow_seal["submission_id"],
                "outcome": "accepted"
            }
        )

        assert await verify_photos(original, offers) == original_report

        print("PASS fresh correction photos and immutable original report")

        pdf_path = (
            BASE + f"/inspections/{original['visit_id']}"
            "/effective-report/pdf"
        )

        for filename, selected, expected in (
            (
                "original-v3.pdf",
                original_seal["submission_id"],
                offers
            ),
            (
                "effective-v3.pdf",
                None,
                follow_offers
            )
        ):
            response = await c.get(
                pdf_path,
                headers=owner,
                params={"submission_id": selected} if selected else {}
            )

            assert response.status_code == 200, response.text[:300]
            assert response.headers["content-type"] == "application/pdf"
            assert response.content.startswith(b"%PDF-")

            Path("/output", filename).write_bytes(response.content)

            Path("/output", filename + ".json").write_text(
                json.dumps([x["evidence_id"] for x in expected])
            )

        print("PASS original and effective v3 PDF downloads HTTP 200")

    await engine.dispose()

asyncio.run(main())
