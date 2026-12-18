"""Isolated regression for the temporary staging legacy registration fallback.

Run from backend with PYTHONPATH=. python ../staging/test_legacy_device_registration.py.
"""
import os
import base64
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException, Request
from app.api.auth import register_vendor_device, vendor_request_challenge, vendor_device_login
from app.core.security import create_access_token, decode_access_token
from app.schemas.auth import VendorRegisterDevice, ChallengeRequest, DeviceLoginRequest
from app.models.vendor import VendorStatus

TENANT = "5c5d9e45-649d-402a-9506-e9391fe80665"
DEFAULT_TENANT = "e27c6c7a-7f5b-43df-bdc4-abd76ebb99aa"
FLAG = "GATE2_STAGING_LEGACY_DEVICE_ENABLED"


def request(vendor=None, *, tenant=None, token_type="vendor", subject=None, bearer=None):
    headers = []
    if vendor:
        bearer = create_access_token({"sub": subject or vendor, "type": token_type, "vendor_id": vendor})
    if bearer:
        headers.append((b"authorization", f"Bearer {bearer}".encode()))
    if tenant:
        headers.append((b"x-tenant-id", tenant.encode()))
    req = Request({"type": "http", "headers": headers})
    req.state.tenant_id = tenant or DEFAULT_TENANT
    return req


class LegacyRegistrationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.vendor = Mock(vendor_id="G10000", tenant_id=UUID(TENANT), public_key=None)
        self.db = AsyncMock()
        self.db.execute.return_value = Mock()
        self.db.execute.return_value.scalar_one_or_none.return_value = self.vendor
        self.data = VendorRegisterDevice(device_id="bound-device", public_key="test-key")
        self.flag = patch.dict(os.environ, {FLAG: "true"})
        self.lock = patch("app.api.auth.lock_active_tenant", new_callable=AsyncMock)
        self.key = patch("app.services.device_key_service.register_key_version", new_callable=AsyncMock)
        self.flag.start()
        self.lock_active = self.lock.start()
        self.register_key = self.key.start()
        self.addCleanup(self.flag.stop)
        self.addCleanup(self.lock.stop)
        self.addCleanup(self.key.stop)

    async def test_signed_legacy_request_resolves_exact_vendor_and_tenant(self):
        result = await register_vendor_device(self.data, request("G10000"), self.db)
        self.assertIs(result, self.vendor)
        query = self.db.execute.await_args.args[0]
        self.assertEqual(set(query.compile().params.values()), {"bound-device", "G10000", TENANT, VendorStatus.ACTIVE})
        self.assertIn("device_verified IS true", str(query))
        self.assertIsNotNone(query._for_update_arg)
        self.lock_active.assert_awaited_once_with(self.db, UUID(TENANT))
        self.register_key.assert_awaited_once()
        self.db.commit.assert_awaited_once()

    async def test_wrong_explicit_tenant_denied(self):
        with self.assertRaises(HTTPException) as error:
            await register_vendor_device(self.data, request("G10000", tenant=DEFAULT_TENANT), self.db)
        self.assertEqual(error.exception.status_code, 403)
        self.db.execute.assert_not_awaited()
        self.db.commit.assert_not_awaited()

    async def test_missing_or_wrong_identity_cannot_register_approved_device(self):
        for req in (request(tenant=TENANT), request("OTHER1", tenant=TENANT),
                    request("G10000", tenant=TENANT, token_type="client"),
                    request("G10000", tenant=TENANT, subject="OTHER1"),
                    request(tenant=TENANT, bearer="invalid-token")):
            with self.subTest():
                with self.assertRaises(HTTPException) as error:
                    await register_vendor_device(self.data, req, self.db)
                self.assertEqual(error.exception.status_code, 403)
        self.db.commit.assert_not_awaited()
        self.register_key.assert_not_awaited()

    async def test_no_matching_device_denied(self):
        self.db.execute.return_value.scalar_one_or_none.return_value = None
        with self.assertRaises(HTTPException) as error:
            await register_vendor_device(self.data, request("G10000"), self.db)
        self.assertEqual(error.exception.status_code, 404)
        self.db.commit.assert_not_awaited()

    async def test_flag_disabled_retains_original_tenant_resolution(self):
        self.db.execute.return_value.scalar_one_or_none.return_value = None
        with patch.dict(os.environ, {FLAG: "false"}):
            with self.assertRaises(HTTPException) as error:
                await register_vendor_device(self.data, request("G10000"), self.db)
        self.assertEqual(error.exception.status_code, 404)
        self.assertEqual(set(self.db.execute.await_args.args[0].compile().params.values()), {"bound-device", DEFAULT_TENANT})
        self.lock_active.assert_not_awaited()


class LegacyDeviceLoginTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        public_key = self.private_key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        ).decode()
        self.vendor = Mock(vendor_id="G10000", tenant_id=UUID(TENANT),
                           status=VendorStatus.ACTIVE, device_verified=True,
                           public_key=public_key)
        self.db = AsyncMock()
        self.db.execute.return_value = Mock()
        self.db.execute.return_value.scalar_one_or_none.return_value = self.vendor
        self.flag = patch.dict(os.environ, {FLAG: "true"})
        self.flag.start()
        self.addCleanup(self.flag.stop)
        self.lock = patch("app.api.auth.lock_active_tenant", new_callable=AsyncMock)
        self.lock_active = self.lock.start()
        self.addCleanup(self.lock.stop)

    async def issue_challenge(self):
        result = await vendor_request_challenge(
            ChallengeRequest(vendor_id="G10000", device_id="bound-device"), request(), self.db
        )
        self.assertEqual(set(self.db.execute.await_args.args[0].compile().params.values()),
                         {"G10000", "bound-device", TENANT})
        return result["challenge"]

    def signed_request(self, challenge, private_key=None, device_id="bound-device"):
        key = private_key or self.private_key
        signature = key.sign(challenge.encode(), ec.ECDSA(hashes.SHA256()))
        return DeviceLoginRequest(vendor_id="G10000", device_id=device_id,
                                  challenge=challenge, signature=base64.b64encode(signature).decode())

    async def test_real_signature_and_single_use_challenge(self):
        challenge = await self.issue_challenge()
        data = self.signed_request(challenge)
        result = await vendor_device_login(data, request(), self.db)
        self.assertEqual(result["tenant_id"], UUID(TENANT))
        claims = decode_access_token(result["access_token"])
        self.assertEqual(claims["sub"], "G10000")
        self.assertEqual(claims["auth_method"], "device_attestation")
        self.assertIsNotNone(self.db.execute.await_args.args[0]._for_update_arg)
        self.db.commit.assert_awaited_once()
        with self.assertRaises(HTTPException) as error:
            await vendor_device_login(data, request(), self.db)
        self.assertEqual(error.exception.status_code, 401)
        self.db.commit.assert_awaited_once()

    async def test_wrong_key_denied(self):
        data = self.signed_request(await self.issue_challenge(), ec.generate_private_key(ec.SECP256R1()))
        with self.assertRaises(HTTPException) as error:
            await vendor_device_login(data, request(), self.db)
        self.assertEqual(error.exception.status_code, 401)
        self.db.commit.assert_not_awaited()

    async def test_wrong_tenant_denied_at_both_steps(self):
        data = ChallengeRequest(vendor_id="G10000", device_id="bound-device")
        with self.assertRaises(HTTPException) as error:
            await vendor_request_challenge(data, request(tenant=DEFAULT_TENANT), self.db)
        self.assertEqual(error.exception.status_code, 403)
        login = self.signed_request(await self.issue_challenge())
        with self.assertRaises(HTTPException) as error:
            await vendor_device_login(login, request(tenant=DEFAULT_TENANT), self.db)
        self.assertEqual(error.exception.status_code, 403)
        self.db.commit.assert_not_awaited()

    async def test_device_mismatch_denied(self):
        challenge = await self.issue_challenge()
        data = self.signed_request(challenge, device_id="other-device")
        with self.assertRaises(HTTPException) as error:
            await vendor_device_login(data, request(), self.db)
        self.assertEqual(error.exception.status_code, 401)
        self.db.execute.return_value.scalar_one_or_none.return_value = None
        with self.assertRaises(HTTPException) as error:
            await vendor_request_challenge(ChallengeRequest(vendor_id="G10000", device_id="other-device"), request(), self.db)
        self.assertEqual(error.exception.status_code, 404)
        self.db.commit.assert_not_awaited()

    async def test_revoked_verification_denied_after_challenge(self):
        data = self.signed_request(await self.issue_challenge())
        self.vendor.device_verified = False
        with self.assertRaises(HTTPException) as error:
            await vendor_device_login(data, request(), self.db)
        self.assertEqual(error.exception.status_code, 403)
        self.db.commit.assert_not_awaited()

    async def test_other_vendor_and_disabled_flag_keep_default_tenant(self):
        self.db.execute.return_value.scalar_one_or_none.return_value = None
        for vendor_id, flag in (("OTHER1", "true"), ("G10000", "false")):
            with patch.dict(os.environ, {FLAG: flag}):
                with self.assertRaises(HTTPException) as error:
                    await vendor_request_challenge(ChallengeRequest(vendor_id=vendor_id, device_id="bound-device"), request(), self.db)
                self.assertEqual(error.exception.status_code, 404)
                self.assertEqual(set(self.db.execute.await_args.args[0].compile().params.values()),
                                 {vendor_id, "bound-device", DEFAULT_TENANT})
        self.lock_active.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
