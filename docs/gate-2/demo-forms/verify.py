"""Offline checks for the demo library, production route registration and admin auth."""
import asyncio
import json
import os
import secrets
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

os.environ['DATABASE_URL'] = 'postgresql+asyncpg://unused@127.0.0.1:1/unused'
os.environ['JWT_SECRET_KEY'] = secrets.token_hex(32)
os.environ['AWS_EC2_METADATA_DISABLED'] = 'true'
os.environ['GATE2_LINKED_V2_ENABLED'] = 'false'

import bcrypt
from fastapi import FastAPI
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient
from app.api.admin_demo_forms import ASSETS, DEMO_IDS, router
from app.core.admin_deps import get_current_admin
from app.core.admin_token_fingerprint import compute_pwf, PWF_CLAIM
from app.core.database import get_db
from app.core.security import create_access_token
from app.main import app as production_app
from pipeline_authoring import Draft, check_rules


def calls(dependency):
    return {dependency.call} | set().union(*(calls(child) for child in dependency.dependencies))


async def verify():
    routes = [r for r in production_app.routes if isinstance(r, APIRoute) and r.path.startswith('/api/admin/demo-forms')]
    assert len(routes) == 3 and all(get_current_admin in calls(r.dependant) for r in routes)
    assert not any(r.path.startswith('/api/v2/') for r in production_app.routes)
    print('PASS all demo routes require the production admin dependency; linked v2 remains disabled')
    app = FastAPI()
    app.include_router(router)
    admin_id = str(uuid4())
    password_hash = bcrypt.hashpw(secrets.token_bytes(32), bcrypt.gensalt()).decode()
    admin_row = Mock(admin_id=admin_id,is_active=True,password_hash=password_hash)
    db = AsyncMock()
    db.execute.return_value = Mock()
    db.execute.return_value.scalar_one_or_none.return_value = admin_row
    async def database():
        yield db
    app.dependency_overrides[get_db] = database
    token = create_access_token({'sub':admin_id,'type':'admin',PWF_CLAIM:compute_pwf(password_hash)})
    valid = {'Authorization':'Bearer '+token}
    vendor = create_access_token({'sub':'test-vendor','type':'vendor','vendor_id':'test-vendor'})
    owner = create_access_token({'sub':str(uuid4()),'type':'client'})
    wrong = create_access_token({'sub':admin_id,'type':'admin',PWF_CLAIM:'incorrect'})
    paths = ['/api/admin/demo-forms', *[f'/api/admin/demo-forms/{i}/{fmt}' for i in DEMO_IDS for fmt in ('json','pdf')]]
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://localhost') as client:
        for path in paths:
            assert (await client.get(path)).status_code in (401,403)
            for invalid in (vendor,owner,wrong):
                assert (await client.get(path,headers={'Authorization':'Bearer '+invalid})).status_code==401
        admin_row.is_active=False
        assert (await client.get(paths[0],headers=valid)).status_code==401
        admin_row.is_active=True
        print('PASS anonymous, client, vendor, stale admin fingerprint and disabled admin denied')
        listing=await client.get(paths[0],headers=valid)
        assert listing.status_code==200 and [f['demo_id'] for f in listing.json()['forms']]==list(DEMO_IDS)
        for demo_id in DEMO_IDS:
            packet=json.loads((ASSETS/(demo_id+'.json')).read_text(encoding='utf-8'))
            draft=Draft.model_validate(packet['draft'])
            check_rules(draft.rules.model_dump())
            j=await client.get(f'/api/admin/demo-forms/{demo_id}/json',headers=valid)
            pdf=await client.get(f'/api/admin/demo-forms/{demo_id}/pdf',headers=valid)
            assert j.status_code==200 and j.json()==packet
            assert pdf.status_code==200 and pdf.headers['content-type'].startswith('application/pdf') and pdf.content==(ASSETS/(demo_id+'.pdf')).read_bytes()
            assert 'no-store' in j.headers['cache-control'] and 'no-store' in pdf.headers['cache-control']
            print('PASS authored draft and exact JSON/PDF download',demo_id)
        assert (await client.get('/api/admin/demo-forms/unknown/json',headers=valid)).status_code==404
        assert (await client.get('/api/admin/demo-forms/unknown/pdf',headers=valid)).status_code==404
        print('PASS unknown identifiers denied')


if __name__ == '__main__':
    asyncio.run(verify())
