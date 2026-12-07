"""Verify authoring through vendor package discovery using fresh fixtures."""

import argparse
import asyncio
from itertools import count
import json
from pathlib import Path
from secrets import randbelow
from uuid import UUID, uuid4

from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.database import AsyncSessionLocal
from app.core.security import create_access_token
from app.models.client import Client
from pipeline_api import app
from tests import test_gate1_inspection_authz as fixtures


def headers(ids, actor):
    subject = str(ids["owner_client_id"]) if actor == "client" else ids["vendor_id"]
    token = create_access_token({"sub": subject, "type": actor, "vendor_id": ids["vendor_id"]})
    return {"X-Tenant-ID": str(ids["tenant_id"]), "Authorization": "Bearer " + token}


def check(response, status, code=None):
    data = response.json()
    assert response.status_code == status, (response.status_code, data)
    if code:
        assert data["detail"]["code"] == code, data
    print(json.dumps({"method": response.request.method, "path": response.request.url.path,
                      "status": status, "response": data}, separators=(",", ":")))
    return data


async def main(seed_android=False, expected_db="trustcapture_gate2_test"):
    async with AsyncSessionLocal() as db:
        where = (await db.execute(text(
            "SELECT current_database(), inet_server_port(), version_num FROM alembic_version"
        ))).one()
        assert expected_db == "trustcapture_gate2_test" or (
            expected_db.startswith("tc_gate2_correction_032_")
            and where.version_num == "032_inspection_correction_decisions"
        ), where
        assert tuple(where[:2]) == (expected_db, 55482), where
    fixtures.fixture_number = count(10000 + randbelow(89999))
    ids, _ = await fixtures.seed(AsyncSessionLocal)
    other, _ = await fixtures.seed(AsyncSessionLocal)
    package_path = Path(__file__).resolve().parents[1] / "fixtures/v1/pipeline-measurements.json"
    package = json.loads(package_path.read_text())["package"]
    rules = {key: package[key] for key in ("rule_version", "required_capabilities", "fields", "slots")}
    draft = {"title": "Synthetic pipeline", "rules": rules}
    owner, vendor, outsider = headers(ids, "client"), headers(ids, "vendor"), headers(other, "client")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        profile = (await client.get("/api/clients/me", headers=owner))
        assert profile.status_code == 200
        assert profile.json()["client_id"] == str(ids["owner_client_id"])
        assert profile.json()["tenant_id"] == str(ids["tenant_id"])
        wrong_tenant = owner | {"X-Tenant-ID": str(other["tenant_id"])}
        check(await client.get("/api/clients/me", headers=wrong_tenant),
              403, "TENANT_SCOPE_MISMATCH")
        assert (await client.get("/api/clients/me", headers=vendor)).status_code == 403
        print("PASS local client profile, wrong-tenant rejection and vendor-token rejection")
        draft_first = check(await client.post("/api/v2/inspection-form-drafts",json=draft,headers=owner),201)
        path = "/api/v2/inspection-form-drafts/" + draft_first["draft_id"]
        drafts_path = "/api/v2/inspection-form-drafts"
        reopened = check(await client.get(path, headers=owner), 200)
        assert reopened == {
            "draft_id": draft_first["draft_id"], "title": draft["title"],
            "revision": 1, "rules": rules, "published_form_version_id": None,
        }
        if not seed_android:
            another = check(await client.post(
                drafts_path, headers=owner, json=draft | {"title": "Synthetic second draft"},
            ), 201)
            page = check(await client.get(drafts_path, headers=owner, params={"limit": 1}), 200)
            assert len(page["drafts"]) == 1
            assert page["next_after_draft_id"] == page["drafts"][0]["draft_id"]
            next_page = check(await client.get(drafts_path, headers=owner, params={
                "limit": 1, "after_draft_id": page["next_after_draft_id"],
            }), 200)
            assert len(next_page["drafts"]) == 1 and next_page["next_after_draft_id"] is None
            assert {page["drafts"][0]["draft_id"], next_page["drafts"][0]["draft_id"]} == {
                draft_first["draft_id"], another["draft_id"],
            }
            check(await client.get(drafts_path, headers=owner, params={"after_draft_id": "bad-id"}),
                  422, "INVALID_REQUEST")

            sibling = uuid4()
            async with AsyncSessionLocal.begin() as db:
                db.add(Client(
                    client_id=sibling, tenant_id=ids["tenant_id"],
                    company_name="Synthetic draft outsider", email=f"{sibling}@example.invalid",
                    password_hash="unused", phone_number="+15550102002",
                ))
            wrong_owner = headers(ids | {"owner_client_id": sibling}, "client")
            for denied in (wrong_owner, outsider):
                check(await client.get(path, headers=denied), 404, "FORM_DRAFT_NOT_FOUND")
                assert check(await client.get(drafts_path, headers=denied), 200)["drafts"] == []
            assert (await client.get(path, headers=vendor)).status_code == 403
            assert (await client.get(drafts_path, headers=vendor)).status_code == 403
            print("PASS owner draft reopening, pagination, and tenant and owner isolation")
        check(await client.post(path+"/publish",json={"expected_revision":1},headers=outsider),404,"FORM_DRAFT_NOT_FOUND")
        first = check(await client.post(path+"/publish",json={"expected_revision":1},headers=owner),201)
        check(await client.post(path+"/publish",json={"expected_revision":1},headers=owner),409,"FORM_DRAFT_ALREADY_PUBLISHED")
        published_first = check(await client.get(path, headers=owner), 200)
        assert published_first["published_form_version_id"] == first["form_version_id"]

        async def assign(version, auth=owner, vendor_id=ids["vendor_id"], status=201, code=None):
            return check(await client.post("/api/v2/inspection-assignments", headers=auth,
                json={"form_version_id":version,"vendor_id":vendor_id}),status,code)

        versions = check(await client.get("/api/v2/inspection-form-versions", headers=owner), 200)
        assert [v["form_version_id"] for v in versions["versions"]] == [first["form_version_id"]]
        assert check(await client.get("/api/v2/inspection-form-versions", headers=outsider),
                     200)["versions"] == []
        vendors = check(await client.get("/api/v2/inspection-assignable-vendors", headers=owner), 200)
        assert [v["vendor_id"] for v in vendors["vendors"]] == [ids["vendor_id"]]
        assert (await client.get("/api/v2/inspection-form-versions", headers=vendor)).status_code == 403
        check_id = first["form_version_id"]
        await assign(check_id, auth=outsider, status=404, code="PUBLISHED_FORM_NOT_FOUND")
        await assign(check_id, vendor_id=other["vendor_id"], status=404, code="ASSIGNABLE_VENDOR_NOT_FOUND")
        retry_headers = owner | {"Idempotency-Key": "synthetic-create-assignment-01"}
        request = {"form_version_id": check_id, "vendor_id": ids["vendor_id"]}

        async def create_or_replay():
            return check(await client.post("/api/v2/inspection-assignments",
                                           headers=retry_headers, json=request), 201)

        old, duplicate = await asyncio.gather(create_or_replay(), create_or_replay())
        assert duplicate == old
        assert await create_or_replay() == old
        check(await client.post("/api/v2/inspection-assignments", headers=retry_headers,
                                json=request | {"expires_in_hours": 24}),
              409, "IDEMPOTENCY_PAYLOAD_MISMATCH")
        assert await create_or_replay() == old

        async def fetch(assignment):
            query = [(key,assignment[key]) for key in ("assignment_id","generation")]
            query += [("owner_client_id",str(ids["owner_client_id"]))]
            query += [("client_capability",v) for v in rules["required_capabilities"]]
            return check(await client.get("/api/v2/inspection-visits/"+assignment["visit_id"]+"/package",
                                          params=query,headers=vendor),200)

        original = await fetch(old)
        assert original["package"]["form_version_id"] == check_id
        assert len(original["package"]["repeat_items"]) == 2
        if seed_android:
            async with AsyncSessionLocal() as db:
                async def account(fixture):
                    phone = await db.scalar(text("SELECT phone_number FROM vendors WHERE vendor_id=:vendor"),
                                            {"vendor": fixture["vendor_id"]})
                    return {"vendor_id": fixture["vendor_id"], "vendor_phone": phone,
                            "tenant_id": str(fixture["tenant_id"])}

                counts = (await db.execute(text("""
                    SELECT
                        (SELECT count(*) FROM inspection_upload_reservation WHERE visit_id=:visit),
                        (SELECT count(*) FROM inspection_capture_receipt c
                            JOIN inspection_upload_reservation r ON r.id=c.reservation_id
                            WHERE r.visit_id=:visit),
                        (SELECT count(*) FROM inspection_visit_submission WHERE visit_id=:visit),
                        (SELECT count(*) FROM device_keys WHERE vendor_id=:vendor
                            AND inspection_enrollment_id IS NOT NULL)
                """), {"visit": UUID(old["visit_id"]), "vendor": ids["vendor_id"]})).one()
                assert tuple(counts) == (0, 0, 0, 0)
                print(json.dumps(old | await account(ids) | {
                    "owner_client_id": str(ids["owner_client_id"]),
                    "repeat_items": original["package"]["repeat_items"],
                    "isolation_account": await account(other),
                    "reservations": 0, "receipts": 0, "submissions": 0, "inspection_keys": 0,
                }, indent=2))
            return
        assert (await client.get("/api/v2/inspection-visits",headers=vendor)).json()["assignments"][0]["visit_id"] == old["visit_id"]

        updated_fields = [field | {"options":["minor","major","critical"]}
                          if field["id"] == "severity" else field for field in rules["fields"]]
        newer = draft | {"title":"Synthetic pipeline v2","expected_revision":1,
                         "rules":rules|{"fields":updated_fields}}
        check(await client.put(path,json=newer,headers=owner),200)
        edited = check(await client.get(path, headers=owner), 200)
        assert edited["revision"] == 2 and edited["rules"]["fields"] == updated_fields
        assert edited["published_form_version_id"] is None
        assert [entry["form_version_id"] for entry in check(await client.get(
            "/api/v2/inspection-form-versions", headers=owner,
        ), 200)["versions"]] == [check_id]
        print("PASS saved successor is unpublished while the earlier version remains assignable")
        check(await client.put(path,json=newer,headers=owner),409,"FORM_DRAFT_REVISION_CONFLICT")
        second = check(await client.post(path+"/publish",json={"expected_revision":2},headers=owner),201)
        assert second["form_version_id"] != check_id
        published = check(await client.get(path, headers=owner), 200)
        assert published["revision"] == 2
        assert published["published_form_version_id"] == second["form_version_id"]
        page = check(await client.get(drafts_path, headers=owner), 200)
        summary = next(entry for entry in page["drafts"] if entry["draft_id"] == draft_first["draft_id"])
        assert summary == {key: value for key, value in published.items() if key != "rules"}
        print("PASS draft list and detail identify the currently published revision")
        versions = check(await client.get("/api/v2/inspection-form-versions", headers=owner), 200)
        assert [v["form_version_id"] for v in versions["versions"]] == [
            second["form_version_id"], first["form_version_id"]
        ]
        next_assignment = await assign(second["form_version_id"])
        assert await fetch(old) == original
        new = await fetch(next_assignment)
        assert new["package"]["form_version_id"] == second["form_version_id"]
        assert new["package"]["fields"] == updated_fields
        discovered=check(await client.get("/api/v2/inspection-visits",headers=vendor),200)
        assert {a["visit_id"] for a in discovered["assignments"]} == {old["visit_id"],next_assignment["visit_id"]}
        assert check(await client.get("/api/v2/inspection-visits",headers=headers(other,"vendor")),200)["assignments"] == []

    async with AsyncSessionLocal() as db:
        try:
            async with db.begin_nested():
                await db.execute(text("UPDATE inspection_form_version SET definition='{}' WHERE id=:id"),
                                 {"id":UUID(check_id)})
        except DBAPIError as error:
            assert getattr(error.orig,"sqlstate",None) == "55000"
        else:
            raise AssertionError("Published form was mutable")
    print("PASS draft, publish, assignment, discovery, package load, tenant isolation and immutable version pinning")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed-android", action="store_true")
    parser.add_argument("--database", default="trustcapture_gate2_test")
    args = parser.parse_args()
    asyncio.run(main(args.seed_android, args.database))
