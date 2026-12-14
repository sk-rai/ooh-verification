"""Durable campaign media upload keys, scoped to the authenticated vendor."""

import hashlib
import json
import re
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import text


def upload_digest(key, payload):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", key):
        raise HTTPException(400, "INVALID_EVIDENCE_UPLOAD_KEY")
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


async def lock_upload_attempt(db, tenant_id, vendor_id, key, digest):
    scope = {"tenant": UUID(str(tenant_id)), "vendor": vendor_id, "key": key}
    await db.execute(text("""
        INSERT INTO public.evidence_upload_attempt
            (tenant_id, vendor_id, upload_key, request_digest, media_id)
        VALUES (:tenant, :vendor, :key, :digest, :media_id)
        ON CONFLICT (tenant_id, vendor_id, upload_key) DO NOTHING
    """), scope | {"digest": digest, "media_id": uuid4()})
    # Preserve the provider identity even if storage succeeds and evidence persistence fails.
    await db.commit()

    attempt = (await db.execute(text("""
        SELECT media_id, request_digest, response
        FROM public.evidence_upload_attempt
        WHERE tenant_id=:tenant AND vendor_id=:vendor AND upload_key=:key
        FOR UPDATE
    """), scope)).mappings().one()
    if attempt["request_digest"] != digest:
        raise HTTPException(409, "EVIDENCE_UPLOAD_KEY_PAYLOAD_MISMATCH")
    return attempt


async def complete_upload_attempt(db, media_id, response):
    await db.execute(text("""
        UPDATE public.evidence_upload_attempt
        SET response=CAST(:response AS jsonb)
        WHERE media_id=:media_id
    """), {"media_id": media_id, "response": json.dumps(response)})
