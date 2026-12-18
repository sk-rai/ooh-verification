"""Real JSONB persistence regression using the isolated local rehearsal database."""
import asyncio
import os
import sys
from datetime import date
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from fastapi import Request
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


async def main():
    url = Path(sys.argv[1]).read_text().strip()
    parsed = urlsplit(url)
    assert parsed.hostname == "127.0.0.1" and parsed.port == 55483
    assert parsed.path == "/tc_prod_024_rehearsal"
    url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    os.environ["DATABASE_URL"] = url
    from app.api.tracks import TrackSyncRequest, sync_track
    from app.models.vendor import Vendor, VendorStatus
    from app.models.vendor_track import VendorTrack

    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            transaction = await conn.begin()
            try:
                assert await conn.scalar(text("SELECT current_database()")) == "tc_prod_024_rehearsal"
                async with AsyncSession(bind=conn, expire_on_commit=False,
                                        join_transaction_mode="create_savepoint") as db:
                    vendor = await db.scalar(select(Vendor).where(Vendor.status == VendorStatus.ACTIVE).limit(1))
                    assert vendor is not None
                    test_date = date(2099, 1, 1)
                    assert not await db.scalar(select(VendorTrack.track_id).where(VendorTrack.vendor_id == vendor.vendor_id, VendorTrack.track_date == test_date))
                    req = Request({"type": "http", "headers": []})
                    points = [{"lat": 37.422, "lon": -122.084, "timestamp_ms": 1797597000000 + i * 60000} for i in range(29)]
                    with patch("app.api.tracks.date") as mocked_date:
                        mocked_date.today.return_value = test_date
                        first = await sync_track(TrackSyncRequest(points=points[:24]), req, db, vendor)
                        second = await sync_track(TrackSyncRequest(points=points[24:]), req, db, vendor)
                        replay = await sync_track(TrackSyncRequest(points=points[24:]), req, db, vendor)
                    assert first["total_points_today"] == 24
                    assert second["total_points_today"] == replay["total_points_today"] == 29
                    assert first["track_id"] == second["track_id"] == replay["track_id"]
                    stored = (await db.execute(text("SELECT point_count, points FROM vendor_tracks WHERE track_id=CAST(:id AS uuid)"), {"id": first["track_id"]})).one()
                    assert stored.point_count == 29 and len(stored.points) == 29
                    assert len({p["timestamp_ms"] for p in stored.points}) == 29
                    print("PASS persisted 24 initial points, 5 appended points, and no duplicates on exact retry")
            finally:
                await transaction.rollback()
                print("PASS isolated regression transaction rolled back")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
