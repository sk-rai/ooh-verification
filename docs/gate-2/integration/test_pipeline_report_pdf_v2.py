"""Completed v2 PDF renderer regression using synthetic inspection data."""

import unittest
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from PIL import Image

from pipeline_report_pdf import photo_preview, render_inspection_pdf


class CompletedPDFTest(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.items = [str(uuid4()), str(uuid4())]
        self.photos = []

        for color in ("blue", "red"):
            buffer = BytesIO()
            Image.new("RGB", (640, 480), color).save(
                buffer, format="JPEG"
            )
            self.photos.append(buffer.getvalue())

        self.bindings = [
            {
                "repeat_item_id": item,
                "field_id": "result",
                "slot_id": "photo",
                "evidence_id": str(uuid4()),
                "receipt_id": str(uuid4()),
            }
            for item in self.items
        ]

        submission_id = str(uuid4())

        self.document = {
            "ordinal": 1,
            "title": "Synthetic elevator inspection",
            "form_version_id": str(uuid4()),
            "document_instance_id": str(uuid4()),
            "revision_id": str(uuid4()),
            "definition": {
                "fields": [
                    {"id": "result"},
                    {"id": "measurement"},
                    {"id": "severity"},
                ]
            },
            "answers": {
                "document": {},
                "items": [
                    {
                        "repeat_item_id": self.items[0],
                        "answers": {
                            "result": "PASS",
                            "measurement": {
                                "value": "2.50",
                                "unit": "mm",
                                "scale": 2,
                            },
                        },
                    },
                    {
                        "repeat_item_id": self.items[1],
                        "answers": {
                            "result": "FAIL",
                            "measurement": {
                                "value": "3.75",
                                "unit": "mm",
                                "scale": 2,
                            },
                            "severity": "major",
                        },
                    },
                ],
            },
            "evidence": self.bindings,
        }

        self.report = {
            "selected_submission": {
                "submission_id": submission_id,
                "visit_id": str(uuid4()),
                "assignment_id": str(uuid4()),
                "accepted_revision": 1,
                "submitted_at": "2026-12-21T08:00:00Z",
                "manifest_digest": "a" * 64,
                "documents": [self.document],
            },
            "source_submission_id": submission_id,
            "effective_submission_id": submission_id,
            "correction_attempts": [],
            "campaign_code": "SYNTHETIC",
            "campaign_assignment_id": str(uuid4()),
        }

        self.owner = SimpleNamespace(
            company_name="Synthetic elevator customer"
        )

    async def render(self):
        return await render_inspection_pdf(
            self.report, self.owner, None, None, "G10001"
        )

    async def test_two_distinct_photos(self):
        calls = []

        async def read(db, storage, owner, submission, doc, binding):
            index = self.items.index(binding["repeat_item_id"])
            self.assertEqual(binding, self.bindings[index])
            calls.append(index)

            original = self.photos[index]

            return original, {
                "received_at": "2026-12-21T07:59:00Z",
                "verification_method": "SYNTHETIC",
                "digest": sha256(original).hexdigest(),
            }

        with patch("pipeline_report_pdf.sealed_photo", read):
            pdf = await self.render()

        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertEqual(calls, [0, 1])
        self.assertEqual(pdf.count(b"/Subtype /Image"), 2)

    async def test_unavailable_photo_fails_entire_report(self):
        async def failed(*args, **kwargs):
            raise HTTPException(
                503, "INSPECTION_STORAGE_UNAVAILABLE"
            )

        with patch("pipeline_report_pdf.sealed_photo", failed):
            with self.assertRaises(HTTPException) as result:
                await self.render()

        self.assertEqual(result.exception.status_code, 503)

    def test_invalid_image_rejected(self):
        with self.assertRaises(HTTPException) as result:
            photo_preview(b"invalid image content")

        self.assertEqual(result.exception.status_code, 503)


if __name__ == "__main__":
    unittest.main()
