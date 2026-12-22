"""Linked v3 integration regression on an isolated synthetic database."""

import asyncio
import json
import os
import uuid

import httpx
from sqlalchemy import text

from app.main import app
from app.core.database import engine
from app.core.security import create_access_token

TENANT = "5276a009-016b-4dfe-8c41-66fff93021b8"
OWNER = "aced78f0-4dae-46c1-bdea-aafa810cb92c"
CAMPAIGN = "8b127b6f-94ea-4241-bb4c-4352c29899d3"
VENDOR = "G10001"

base = f"/api/v3/campaigns/{CAMPAIGN}"

def identity(subject, kind, tenant=TENANT):
    data = {"sub": subject, "type": kind}

    if kind == "vendor":
        data["vendor_id"] = subject

    return {
        "Authorization": "Bearer " + create_access_token(data),
        "X-Tenant-ID": tenant
    }

async def main(correction_check=None):
    async with engine.connect() as db:
        name, revision = (
            await db.execute(text("""
                SELECT current_database(), version_num
                FROM alembic_version
            """))
        ).one()

    assert name.startswith("tc_gate3_linked_v3_")
    assert revision in (
        "035_correction_campaign_scope" if correction_check else "034_evidence_upload_attempt",
        "036_merge_gate3_attendance",
    )

    # The restricted-role rehearsal pre-provisions this association.
    async with engine.begin() as db:
        active = await db.scalar(text("""
            SELECT EXISTS (
                SELECT 1 FROM vendor_client_associations
                WHERE vendor_id=:vendor
                  AND client_id=CAST(:owner AS uuid)
                  AND status='active'
            )
        """), {"vendor": VENDOR, "owner": OWNER})

        if not active:
            await db.execute(text("""
                INSERT INTO vendor_client_associations (
                    association_id, vendor_id, client_id,
                    tenant_id, status, enrolled_at
                )
                VALUES (
                    gen_random_uuid(), :vendor, CAST(:owner AS uuid),
                    CAST(:tenant AS uuid), 'active', now()
                )
                ON CONFLICT (vendor_id, client_id)
                DO UPDATE SET status='active', deactivated_at=NULL
            """), {
                "vendor": VENDOR,
                "owner": OWNER,
                "tenant": TENANT,
            })

    print("PASS synthetic vendor-client association prepared")

    owner = identity(OWNER, "client")
    vendor = identity(VENDOR, "vendor")
    other_vendor = identity("9BIZMV", "vendor")

    other_owner = identity(
        "fd85b2d2-1e14-4a20-91fb-20a38af56978",
        "client",
        "1d195654-dba8-45b1-8f2c-aa44f558af01"
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://local"
    ) as c:

        async def call(method, path, headers, expected=200, **kwargs):
            response = await c.request(
                method, path, headers=headers, **kwargs
            )
            allowed = expected if isinstance(expected, tuple) else (expected,)
            assert response.status_code in allowed, (
                method, path, response.status_code,
                response.text[:400]
            )
            return response.json() if response.content else None

        listing = await call(
            "GET", base + "/inspections", owner
        )

        assert listing["issuance_open"]

        membership = next(
            member["campaign_assignment_id"]
            for member in listing["assignable_memberships"]
            if member["vendor_id"] == VENDOR
        )

        forms = await call(
            "GET", "/api/v2/inspection-form-versions", owner
        )

        pins = [
            next(
                version["form_version_id"]
                for version in forms["versions"]
                if version["title"] == title
            )
            for title in (
                "Elevator AMC door service",
                "Escalator step-skirt service"
            )
        ]

        key = str(uuid.uuid4())
        issue_headers = owner | {"Idempotency-Key": key}

        body = {
            "vendor_id": VENDOR,
            "campaign_assignment_id": membership,
            "form_version_ids": pins
        }

        issued = await call(
            "POST", base + "/inspection-assignments",
            issue_headers, 201, json=body
        )

        assert [
            x["form_version_id"] for x in issued["documents"]
        ] == pins

        assert [
            x["ordinal"] for x in issued["documents"]
        ] == [1, 2]

        assert await call(
            "POST", base + "/inspection-assignments",
            issue_headers, 201, json=body
        ) == issued

        mismatch = await call(
            "POST", base + "/inspection-assignments",
            issue_headers, 409,
            json=body | {"form_version_ids": pins[::-1]}
        )

        assert mismatch["detail"]["code"] == (
            "IDEMPOTENCY_PAYLOAD_MISMATCH"
        )

        visit = issued["visit_id"]

        print("PASS ordered linked v3 issuance and exact replay")

        owner_list = await call(
            "GET", base + "/inspections", owner
        )

        row = next(
            x for x in owner_list["inspections"]
            if x["visit_id"] == visit
        )

        assert [
            d["form_version_id"] for d in row["documents"]
        ] == pins

        v2 = await call(
            "GET",
            f"/api/v2/campaigns/{CAMPAIGN}/inspections",
            owner
        )

        assert visit not in {
            x["visit_id"] for x in v2["inspections"]
        }

        await call(
            "GET", base + "/inspections", other_owner, 404
        )

        print("PASS separate v2/v3 owner listings and tenant isolation")

        home = await call(
            "GET", "/api/v3/inspection-visits", vendor
        )

        linked = await call(
            "GET", base + "/inspection-visits", vendor
        )

        assert visit in {
            x["visit_id"] for x in home["assignments"]
        }

        assert visit in {
            x["visit_id"] for x in linked["assignments"]
        }

        wrong = await call(
            "GET", base + "/inspection-visits", other_vendor
        )

        assert visit not in {
            x["visit_id"] for x in wrong["assignments"]
        }

        visit_path = f"/api/v3/inspection-visits/{visit}"

        params = {
            "owner_client_id": OWNER,
            "assignment_id": issued["assignment_id"],
            "generation": issued["generation"],
            "client_capability": [
                "repeat-same-item",
                "conditional-photo",
                "fixed-scale-decimal"
            ]
        }

        package = await call(
            "GET", visit_path + "/package", vendor,
            params=params
        )

        await call(
            "GET", visit_path + "/package",
            other_vendor, 404, params=params
        )

        documents = [
            entry["package"] for entry in package["documents"]
        ]

        assert [
            d["form_version_id"] for d in documents
        ] == pins

        print("PASS vendor discovery, ordered package and access isolation")

        def answers(package):
            return {
                "document_instance_id": package["document_instance_id"],
                "rule_version": package["rule_version"],
                "answers": {
                    "document": {},
                    "items": {
                        item: {
                            "result": "PASS",
                            "measurement": {
                                "value": "2.50",
                                "unit": "mm",
                                "scale": 2
                            }
                        }
                        for item in package["repeat_items"]
                    }
                },
                "evidence": []
            }

        submit = {
            "profile": "tc-inspection-semantics-v1",
            "owner_client_id": OWNER,
            "assignment_id": issued["assignment_id"],
            "generation": issued["generation"],
            "expected_revision": 0,
            "submit_key": str(uuid.uuid4()),
            "documents": [answers(d) for d in documents]
        }

        invalid = json.loads(json.dumps(submit))

        second_item = documents[1]["repeat_items"][0]

        del invalid["documents"][1]["answers"]["items"][
            second_item
        ]["measurement"]

        await call(
            "POST", visit_path + "/submit", vendor,
            422, json=invalid
        )

        async with engine.connect() as db:
            count = await db.scalar(text("""
                SELECT count(*)
                FROM inspection_visit_submission
                WHERE visit_id = CAST(:visit AS uuid)
            """), {"visit": visit})

        assert count == 0

        print("PASS second document validation failure leaves zero submissions")

        raw = json.dumps(
            submit, separators=(",", ":")
        ).encode()

        submit_headers = vendor | {
            "Content-Type": "application/json"
        }

        sealed = await call(
            "POST", visit_path + "/submit",
            submit_headers, 201, content=raw
        )

        replay = await call(
            "POST", visit_path + "/submit",
            submit_headers, 201, content=raw
        )

        assert sealed["submission_id"] == replay["submission_id"]
        assert sealed["accepted_revision"] == 1
        assert replay["replayed"] is True
        assert len(sealed["documents"]) == 2

        report_path = base + f"/inspections/{visit}/report"

        report = await call("GET", report_path, owner)

        assert report["submission_id"] == sealed["submission_id"]

        assert [
            d["form_version_id"] for d in report["documents"]
        ] == pins

        print("PASS one atomic seal with two revisions and exact replay")

        after_removal = None

        if correction_check:
            after_removal = await correction_check(
                call=call, owner=owner, vendor=vendor,
                other_owner=other_owner, base=base,
                visit=visit, sealed=sealed, pins=pins,
                membership=membership, body=body,
                params=params, answers=answers,
            )


        # Create a second open linked visit for membership loss tests.

        second = await call(
            "POST", base + "/inspection-assignments",
            owner | {"Idempotency-Key": str(uuid.uuid4())},
            201, json=body
        )

        os.environ["GATE3_V3_ISSUANCE_ENABLED"] = "false"

        assert await call(
            "POST", base + "/inspection-assignments",
            issue_headers, 201, json=body
        ) == issued

        await call(
            "POST", base + "/inspection-assignments",
            owner | {"Idempotency-Key": str(uuid.uuid4())},
            503, json=body
        )

        await call("GET", report_path, owner)

        print("PASS issuance disabled, committed replay and history preserved")

        await call(
            "DELETE",
            f"/api/campaigns/{CAMPAIGN}/vendors/{VENDOR}",
            owner, 204
        )

        await call(
            "POST", f"/api/campaigns/{CAMPAIGN}/vendors",
            owner, 201, json={"vendor_ids": [VENDOR]}
        )

        new_list = await call(
            "GET", base + "/inspections", owner
        )

        replacement = next(
            m["campaign_assignment_id"]
            for m in new_list["assignable_memberships"]
            if m["vendor_id"] == VENDOR
        )

        assert replacement != membership

        discovery = await call(
            "GET", base + "/inspection-visits", vendor
        )

        assert second["visit_id"] not in {
            x["visit_id"] for x in discovery["assignments"]
        }

        second_params = params | {
            "assignment_id": second["assignment_id"],
            "generation": second["generation"]
        }

        await call(
            "GET",
            f"/api/v3/inspection-visits/{second['visit_id']}/package",
            vendor, 403, params=second_params
        )

        await call(
            "POST", visit_path + "/submit",
            submit_headers, 403, content=raw
        )

        assert await call(
            "GET", report_path, owner
        ) == report

        print("PASS removal and re-add cannot revive old linked v3 visits")
        print("PASS historical seal preserved after membership loss")

        if after_removal:
            await after_removal()


    await engine.dispose()
    print("PASS LINKED V3 BACKEND REGRESSION")

if __name__ == "__main__":
    asyncio.run(main())
