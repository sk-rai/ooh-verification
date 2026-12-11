
import os

required_cloudinary_settings = (
    "CLOUDINARY_CLOUD_NAME",
    "CLOUDINARY_API_KEY",
    "CLOUDINARY_API_SECRET",
    "INSPECTION_CLOUDINARY_CLOUD",
    "INSPECTION_CLOUDINARY_KEY",
    "INSPECTION_CLOUDINARY_SECRET",
)
missing = [name for name in required_cloudinary_settings if not os.getenv(name)]
if missing:
    raise RuntimeError("Missing staging storage settings: " + ", ".join(missing))

if os.getenv("TC_CAMPAIGN_MEDIA_PREFIX") != "trustcapture-gate2-staging/campaign":
    raise RuntimeError("Set the dedicated Gate 2 campaign media prefix")
if os.getenv("INSPECTION_ORIGINAL_BACKEND") != "cloudinary":
    raise RuntimeError("Select Cloudinary for staging inspection originals")
if os.getenv("INSPECTION_CLOUDINARY_FOLDER") != "trustcapture-gate2-staging/inspection":
    raise RuntimeError("Set the dedicated Gate 2 inspection originals folder")
if any(os.getenv(name) == "true" for name in ("TESTING", "USE_MOCK_STORAGE")):
    raise RuntimeError("Mock campaign storage is enabled")

from fastapi.routing import APIRoute

from app.api import app_config, evidence, integrity, photos, tracks, vendor_campaigns
from app.main import app as standard_app
from pipeline_api import app


for module in (vendor_campaigns, app_config, evidence, photos, tracks, integrity):
    app.include_router(module.router)

version_route, = (
    route
    for route in standard_app.routes
    if isinstance(route, APIRoute)
    and route.path == "/api/app/version-check"
    and "GET" in route.methods
)
app.router.routes.append(version_route)
