"""Isolated regression for the temporary staging legacy registration fallback.

Run from backend with PYTHONPATH=. python ../staging/test_legacy_device_registration.py.
"""
import os
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID

from fastapi import HTTPException, Request
from app.api.auth import register_vendor_device
from app.core.security import create_access_token
from app.schemas.auth import VendorRegisterDevice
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


if __name__ == "__main__":
    unittest.main()
