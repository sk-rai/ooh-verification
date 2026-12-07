"""Check real OTP, device login and inspection enrollment on the disposable lab."""

import asyncio
from base64 import b64encode
from itertools import count
from secrets import randbelow
import sys
from unittest.mock import AsyncMock, patch
from uuid import UUID

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.api import auth
from app.core.database import AsyncSessionLocal
from app.core.inspection_authz import require_receipt_key
from app.models.inspection_visit import InspectionVisit
from app.models.vendor import Vendor
from pipeline_api import app
from test_pipeline_authoring import fixtures


def result(response, status):
    # Never include credentials or enrollment proofs in test output.
    assert response.status_code == status, (response.request.url.path, response.status_code)
    return response.json()


async def main(expected_db):
    async with AsyncSessionLocal() as db:
        identity = (await db.execute(text(
            "SELECT current_database(), inet_server_port(), version_num FROM alembic_version"
        ))).one()
    assert expected_db.startswith("tc_gate2_correction_032_")
    assert tuple(identity) == (expected_db, 55482, "032_inspection_correction_decisions")
    fixtures.fixture_number = count(10000 + randbelow(89998))
    first, _ = await fixtures.seed(AsyncSessionLocal)
    second, _ = await fixtures.seed(AsyncSessionLocal)

    async with AsyncSessionLocal() as db:
        db.add(Vendor(vendor_id=first["vendor_id"], tenant_id=second["tenant_id"],
                      created_by_client_id=second["owner_client_id"], name="Duplicate probe",
                      phone_number="+15550100000"))
        try:
            await db.flush()
        except IntegrityError as error:
            assert error.orig.sqlstate == "23505"
        else:
            raise AssertionError("The vendor ID should be globally unique")
    print("PASS database rejects the same vendor code in another tenant")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8003") as client:
        for ids, other in ((first, second), (second, first)):
            await check_vendor(client, ids, other)
    print("PASS real OTP and device sign-in resolve both tenants and deny the same code in the wrong tenant")
    print("PASS OTP proof enrolls the key, ordinary sign-in preserves it, and rotation uses trusted receipt time")


async def check_vendor(client, ids, other):
    tenant = {"X-Tenant-ID": str(ids["tenant_id"])}
    foreign = {"X-Tenant-ID": str(other["tenant_id"])}
    vendor_id = ids["vendor_id"]
    private = ec.generate_private_key(ec.SECP256R1())
    public = private.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode()
    device = {"vendor_id": vendor_id, "device_id": f"synthetic-{ids['tenant_id']}"}
    prefix = "/api/auth/vendor"

    def sign(value):
        return b64encode(private.sign(value.encode(), ec.ECDSA(hashes.SHA256()))).decode()

    async with AsyncSessionLocal() as db:
        phone = (await db.get(Vendor, vendor_id)).phone_number
    request = {"phone_number": phone, "vendor_id": vendor_id}

    async def otp_login(*, enroll=False, wrong_tenant=False):
        with patch.object(auth.sms_service, "send_otp_sms", new=AsyncMock(return_value=True)) as sms:
            result(await client.post(prefix + "/request-otp", headers=tenant, json=request), 200)
            otp = sms.await_args.args[1]
        response = await client.post(prefix + "/verify-otp", headers=foreign if wrong_tenant else tenant,
                                     json=request | {"otp": otp, "device_id": device["device_id"],
                                                     "request_inspection_enrollment": enroll})
        return result(response, 404 if wrong_tenant else 200)

    result(await client.post(prefix + "/request-otp", headers=foreign, json=request), 404)
    await otp_login(wrong_tenant=True)
    otp = await otp_login(enroll=True)
    assert otp["tenant_id"] == str(ids["tenant_id"]) and otp["vendor_id"] == vendor_id
    assert set(otp) == {"access_token", "token_type", "expires_in", "tenant_id", "vendor_id",
                        "inspection_enrollment_proof"}

    async def enroll(session):
        proof = session["inspection_enrollment_proof"]
        headers = tenant | {"Authorization": "Bearer " + session["access_token"]}
        return result(await client.post(prefix + "/inspection-device", headers=headers,
                                        json={"device_id": device["device_id"], "public_key": public,
                                              "enrollment_proof": proof, "proof_signature": sign(proof)}), 201)

    original = await enroll(otp)
    result(await client.post(prefix + "/register-device", headers=tenant,
                             json={"device_id": device["device_id"], "public_key": public}), 200)
    async with AsyncSessionLocal() as db:
        admitted_at = await db.scalar(text("SELECT clock_timestamp()"))

    result(await client.post(prefix + "/challenge", headers=foreign, json=device), 404)

    async def device_login(headers, expected):
        challenge = result(await client.post(prefix + "/challenge", headers=tenant, json=device), 200)["challenge"]
        return result(await client.post(prefix + "/device-login", headers=headers,
                                        json=device | {"challenge": challenge, "signature": sign(challenge)}), expected)

    await device_login(foreign, 404)
    signed_in = await device_login(tenant, 200)
    ordinary = await otp_login()
    for response in (ordinary, signed_in):
        assert response["tenant_id"] == str(ids["tenant_id"]) and response["vendor_id"] == vendor_id
        assert set(response) == {"access_token", "token_type", "expires_in", "tenant_id", "vendor_id"}

    async with AsyncSessionLocal() as db:
        visit = await db.get(InspectionVisit, ids["visit_id"])
        now = await db.scalar(text("SELECT clock_timestamp()"))
        key = await require_receipt_key(db, visit=visit, key_id=UUID(original["key_id"]), received_at=now)
        assert key.key_fingerprint == original["key_fingerprint"]

    renewed = await enroll(await otp_login(enroll=True))
    assert renewed["key_id"] != original["key_id"]
    assert renewed["key_fingerprint"] == original["key_fingerprint"]
    async with AsyncSessionLocal() as db:
        visit = await db.get(InspectionVisit, ids["visit_id"])
        await require_receipt_key(db, visit=visit, key_id=UUID(original["key_id"]), received_at=admitted_at)
        now = await db.scalar(text("SELECT clock_timestamp()"))
        try:
            await require_receipt_key(db, visit=visit, key_id=UUID(original["key_id"]), received_at=now)
        except HTTPException as error:
            assert error.detail == "CAPTURE_KEY_INELIGIBLE"
        else:
            raise AssertionError("The retired key cannot qualify for newly admitted bytes")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
