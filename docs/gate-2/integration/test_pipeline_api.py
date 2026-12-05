"""Synthetic ASGI or localhost HTTP rehearsal against disposable PostgreSQL."""

import asyncio
from base64 import b64encode
from datetime import timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
from uuid import uuid4

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.database import AsyncSessionLocal
from app.core.security import create_access_token
from app.models.device_key import DeviceKey
from app.services.device_key_service import compute_key_fingerprint
from tests import test_gate1_inspection_authz as gate1_fixture
from pipeline_api import app
from pipeline_transport import PROFILE


async def fixture():
    source = Path(__file__).resolve().parents[1] / "fixtures/v1/pipeline-measurements.json"
    raw = json.loads(source.read_text())["package"]
    form, workflow, requirement, document, a, b, key = (uuid4() for _ in range(7))
    definition = {"gate2_pipeline": {
        name: raw[name] for name in ("fields", "slots", "required_capabilities", "rule_version")
    } | {"repeat_items": [str(a), str(b)]}}
    signing_key = ec.generate_private_key(ec.SECP256R1())
    pem = signing_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode()
    async with AsyncSessionLocal() as db:
        actual = (await db.execute(text("SELECT current_database(),inet_server_port()"))).one()
        if tuple(actual) != ("trustcapture_gate2_test", 55482):
            raise RuntimeError("Expected isolated trustcapture_gate2_test database on port 55482")
    from itertools import count
    from secrets import randbelow
    gate1_fixture.fixture_number = count(10000 + randbelow(90000))
    ids, _ = await gate1_fixture.seed(AsyncSessionLocal)
    params = ids | dict(form=form,workflow=workflow,requirement=requirement,
                        document=document,definition=json.dumps(definition))
    async with AsyncSessionLocal.begin() as db:
        now = await db.scalar(text("SELECT clock_timestamp()"))
        db.add(DeviceKey(key_id=key, tenant_id=ids["tenant_id"], vendor_id=ids["vendor_id"],
                         device_id="synthetic-pipeline-device", public_key=pem,
                         key_fingerprint=compute_key_fingerprint(pem), active_from=now-timedelta(seconds=1),
                         inspection_enrollment_id=uuid4()))
        for sql in (
            "INSERT INTO inspection_form_version (id,tenant_id,owner_client_id,definition) VALUES (:form,:tenant_id,:owner_client_id,CAST(:definition AS jsonb))",
            "INSERT INTO inspection_workflow_version (id,tenant_id,owner_client_id) VALUES (:workflow,:tenant_id,:owner_client_id)",
            """INSERT INTO inspection_document_requirement (id,workflow_version_id,tenant_id,owner_client_id,form_version_id,position,min_instances,max_instances)
               VALUES (:requirement,:workflow,:tenant_id,:owner_client_id,:form,1,1,1)""",
            "UPDATE inspection_workflow_version SET published_at=clock_timestamp() WHERE id=:workflow",
            "UPDATE inspection_visit SET workflow_version_id=:workflow WHERE id=:visit_id",
            """INSERT INTO inspection_document_instance
               (id,visit_id,tenant_id,owner_client_id,form_version_id,ordinal,workflow_version_id,requirement_id,instance_number)
               VALUES (:document,:visit_id,:tenant_id,:owner_client_id,:form,1,:workflow,:requirement,1)""",
        ):
            await db.execute(text(sql), params)
        for item in (a,b):
            await db.execute(text("""INSERT INTO inspection_capture_target
              (id,document_instance_id,visit_id,field_id,slot_id,repeat_item_id,required)
              VALUES (gen_random_uuid(),:document,:visit_id,'result','photo',:item,false)"""), params | {"item":item})
        await db.execute(text("UPDATE inspection_visit SET package_sealed_at=clock_timestamp() WHERE id=:visit_id"), params)
    return ids, str(document), str(a), str(b), str(key), signing_key


def check(response, status, code=None):
    data = response.json()
    assert response.status_code == status, (response.status_code, data)
    if code:
        assert data["detail"]["code"] == code, data
    print(json.dumps({"method":response.request.method,"path":response.request.url.path,
                      "status":status,"response":data}, separators=(",",":")))
    return data


async def main():
    ids, document, a, b, key, signer = await fixture()
    scope = {k: str(ids[k]) if k != "generation" else ids[k]
             for k in ("owner_client_id","assignment_id","generation")}
    path = f"/api/v2/inspection-visits/{ids['visit_id']}"
    token = create_access_token({"sub":ids["vendor_id"],"vendor_id":ids["vendor_id"],"type":"vendor"})
    headers = {"Authorization":f"Bearer {token}","X-Tenant-ID":str(ids["tenant_id"])}
    storage = os.environ["INSPECTION_FILESYSTEM_ROOT"]
    assert Path(storage).is_absolute()
    live = os.getenv("GATE2_LIVE_HTTP") == "1"
    transport = None if live else ASGITransport(app=app)
    async with AsyncClient(transport=transport,base_url="http://127.0.0.1:8003",headers=headers,trust_env=False) as client:
        params = list(scope.items()) + [("client_capability", c) for c in (
            "repeat-same-item","conditional-photo","fixed-scale-decimal")]
        listing = check(await client.get("/api/v2/inspection-visits"),200)
        item, = listing["assignments"]
        assert item["visit_id"] == str(ids["visit_id"]) and item["document_instance_id"] == document
        assert item["assignment_id"] == scope["assignment_id"] and item["revision"] == 0
        assert listing["next_after_visit_id"] is None
        assert check(await client.get("/api/v2/inspection-visits",params={
            "after_visit_id":str(ids["visit_id"])}),200)["assignments"] == []
        other, *_ = await fixture()
        check(await client.get("/api/v2/inspection-visits",headers={
            "X-Tenant-ID":str(other["tenant_id"])}),403,"TENANT_SCOPE_MISMATCH")
        assert check(await client.get("/api/v2/inspection-visits"),200)["assignments"] == [item]
        package = check(await client.get(path+"/package",params=params),200)
        assert package["package"]["repeat_items"] == [a,b]
        capability = check(await client.get(path+"/package",params=scope),409,"UNSUPPORTED_CAPABILITY")
        assert capability["detail"]["missing_capabilities"] == package["package"]["required_capabilities"]
        payload = scope | {"profile":PROFILE,"rule_version":1,"document_instance_id":document,
            "expected_revision":0,"submit_key":"test-original","answers":{"document":{},"items":{
                a:{"result":"PASS","measurement":{"value":"2.50","unit":"mm","scale":2}},
                b:{"result":"FAIL","measurement":{"value":"3.75","unit":"mm","scale":2},"severity":"minor"},
            }},"evidence":[]}
        missing = check(await client.post(path+"/submit",json=payload),422,"SUBMISSION_VALIDATION_FAILED")
        assert [x["code"] for x in missing["detail"]["errors"]] == ["REQUIRED_EVIDENCE_MISSING"]
        check(await client.post(path+"/submit",json=payload|{"expected_revision":1}),409,"VISIT_REVISION_CONFLICT")
        original = b"synthetic pipeline capture"
        digest = sha256(original).hexdigest()
        reserve = scope | dict(document_instance_id=document,repeat_item_id=b,field_id="result",slot_id="photo",
            client_capture_id=str(uuid4()),upload_key="synthetic-upload",digest=digest,byte_length=len(original))
        result = check(await client.post(path+"/capture-reservations",json=reserve),201)
        capture_path=path+"/capture-reservations/"+result["reservation_id"]
        check(await client.put(capture_path+"/original",params=scope,content=original,
                               headers={"Content-Type":"application/octet-stream"}),200)
        result = check(await client.post(capture_path+"/finalize",json=reserve|{
            "key_id":key,"signature":b64encode(signer.sign(digest.encode(),ec.ECDSA(hashes.SHA256()))).decode()}),201)
        binding=dict(repeat_item_id=b,field_id="result",slot_id="photo",evidence_id=result["evidence_id"])
        wrong = check(await client.post(path+"/submit",json=payload|{"evidence":[binding|{"repeat_item_id":a}]}),
                      422,"SUBMISSION_VALIDATION_FAILED")
        assert [x["code"] for x in wrong["detail"]["errors"]] == ["EVIDENCE_TARGET_MISMATCH","REQUIRED_EVIDENCE_MISSING"]
        for offers, codes in (
            ([binding | {"evidence_id": str(uuid4())}], ["EVIDENCE_TARGET_MISMATCH", "REQUIRED_EVIDENCE_MISSING"]),
            ([binding | {"field_id": "measurement"}], ["EVIDENCE_TARGET_MISMATCH", "REQUIRED_EVIDENCE_MISSING"]),
            ([binding, binding | {"repeat_item_id": a}], ["EVIDENCE_CONFLICT", "EVIDENCE_CONFLICT", "REQUIRED_EVIDENCE_MISSING"]),
        ):
            rejected = check(await client.post(path+"/submit",json=payload|{"evidence":offers}),
                             422,"SUBMISSION_VALIDATION_FAILED")
            assert [e["code"] for e in rejected["detail"]["errors"]] == codes
        measurement = payload["answers"]["items"][b]["measurement"]
        measurement["value"] = "3.750"
        decimal = check(await client.post(path+"/submit",json=payload|{"evidence":[binding]}),
                        422,"SUBMISSION_VALIDATION_FAILED")
        assert [e["code"] for e in decimal["detail"]["errors"]] == ["DECIMAL_FORMAT"]
        measurement["value"] = "3.75"
        body=json.dumps(payload|{"evidence":[binding]},separators=(",",":")).encode()
        content_type={"Content-Type":"application/json"}
        accepted=check(await client.post(path+"/submit",content=body,headers=content_type),201)
        assert len(accepted["documents"]) == 1 and accepted["replayed"] is False
        check(await client.get(path+"/package",params=params),409,"VISIT_ALREADY_SUBMITTED")
        assert check(await client.get("/api/v2/inspection-visits"),200)["assignments"] == []
        check(await client.post(path+"/submit",content=body+b" ",headers=content_type),409,"IDEMPOTENCY_PAYLOAD_MISMATCH")
        replay=check(await client.post(path+"/submit",content=body,headers=content_type),201)
        assert replay == accepted|{"replayed":True}
    async with AsyncSessionLocal() as db:
        snapshots=(await db.execute(text("""SELECT s.id,s.accepted_revision,r.content
          FROM inspection_visit_submission s JOIN inspection_submission_document d ON d.submission_id=s.id
          JOIN inspection_document_revision r ON r.id=d.revision_id
          WHERE s.visit_id=:visit AND s.sealed"""),{"visit":ids["visit_id"]})).all()
        assert len(snapshots)==1 and str(snapshots[0].id)==accepted["submission_id"]
        snapshot=json.loads(snapshots[0].content)
        assert snapshot["answers"]["items"][1]["answers"]["measurement"]["value"]=="3.75"
        assert snapshot["evidence"][0]["repeat_item_id"]==b
        print(json.dumps({"sealed_count":len(snapshots),"success":accepted,"replay":replay},indent=2))


if __name__ == "__main__":
    asyncio.run(main())
