"""Render a portable service record from an already selected Gate 2 seal."""

from io import BytesIO
from hashlib import sha256
import json
import os
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException
from fpdf import FPDF
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import text


async def sealed_photo(db, storage, owner, submission, document, binding):
    """Resolve only the immutable receipt bound to this exact sealed target."""
    row = (await db.execute(text("""
        SELECT c.storage_backend_id, c.storage_reference,
               r.byte_length, r.digest, c.received_at,
               c.verification_method
        FROM inspection_visit_submission s
        JOIN inspection_visit v ON v.id = s.visit_id
        JOIN inspection_submission_document m ON m.submission_id = s.id AND m.visit_id = v.id
        JOIN inspection_upload_reservation r ON r.visit_id = v.id
            AND r.assignment_id = s.assignment_id AND r.generation = s.generation
        JOIN inspection_capture_receipt c ON c.reservation_id = r.id
        JOIN inspection_capture_target t ON t.id = r.target_id AND t.visit_id = v.id
            AND t.document_instance_id = m.document_instance_id
        JOIN evidence e ON e.evidence_id = c.evidence_id
            AND e.tenant_id = v.tenant_id AND e.vendor_id = v.vendor_id
        WHERE s.id = :submission AND s.sealed
          AND v.tenant_id = :tenant AND v.owner_client_id = :owner
          AND m.document_instance_id = :document AND m.revision_id = :revision
          AND c.id = :receipt AND c.evidence_id = :evidence
          AND t.repeat_item_id IS NOT DISTINCT FROM :item
          AND t.field_id = :field AND t.slot_id = :slot
    """), {
        "submission": UUID(submission["submission_id"]),
        "tenant": owner.tenant_id,
        "owner": owner.client_id,
        "document": UUID(document["document_instance_id"]),
        "revision": UUID(document["revision_id"]),
        "receipt": UUID(binding["receipt_id"]),
        "evidence": UUID(binding["evidence_id"]),
        "item": UUID(binding["repeat_item_id"]) if binding["repeat_item_id"] else None,
        "field": binding["field_id"],
        "slot": binding["slot_id"],
    })).mappings().one_or_none()
    if (
        row is None
        or not row["storage_reference"]
        or row["storage_backend_id"] == "legacy"
    ):
        raise HTTPException(503, "INSPECTION_REPORT_EVIDENCE_UNAVAILABLE")

    metadata = dict(row)
    await db.commit()
    content = await storage.read_finalized(
        metadata["storage_backend_id"], metadata["storage_reference"],
        length=metadata["byte_length"], digest=metadata["digest"],
    )
    if (
        len(content) != metadata["byte_length"]
        or sha256(content).hexdigest() != metadata["digest"]
    ):
        raise HTTPException(503, "INSPECTION_REPORT_EVIDENCE_CORRUPT")

    return content, metadata


def photo_preview(content):
    """Embed a bounded preview. The receipt continues to identify the original."""
    try:
        with Image.open(BytesIO(content), formats=("JPEG", "PNG", "WEBP")) as image:
            if image.width * image.height > 25_000_000 or getattr(image, "is_animated", False):
                raise ValueError("Unsupported image dimensions or frames")
            preview = ImageOps.exif_transpose(image)
            preview.thumbnail((1200, 900))
            output = BytesIO()
            preview.convert("RGB").save(output, format="JPEG", quality=86)
            return output
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as error:
        raise HTTPException(503, "INSPECTION_REPORT_IMAGE_UNAVAILABLE") from error


def display_value(value):
    if isinstance(value, dict) and {"value", "unit", "scale"} <= value.keys():
        return f"{value['value']} {value['unit']}"
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def label(field):
    return field.replace("_", " ").capitalize()


class InspectionReportPDF(FPDF):
    def footer(self):
        self.set_y(-12)
        self.set_font("Report", "", 8)
        self.set_text_color(100, 110, 120)
        self.cell(
            0, 5,
            f"TrustCapture | Sealed inspection record | Page {self.page_no()} of {{nb}}",
            align="C"
        )


async def render_inspection_pdf(report, owner, db, storage, vendor_id):
    selected = report["selected_submission"]
    pdf = InspectionReportPDF()
    pdf.alias_nb_pages()
    font_dir = Path(os.environ.get("INSPECTION_REPORT_FONT_DIR", "/usr/share/fonts/truetype/dejavu"))
    try:
        pdf.add_font("Report", fname=str(font_dir / "DejaVuSans.ttf"))
        pdf.add_font("Report", style="B", fname=str(font_dir / "DejaVuSans-Bold.ttf"))
    except OSError as error:
        raise HTTPException(503, "INSPECTION_REPORT_FONT_UNAVAILABLE") from error
    pdf.set_title("Inspection service report")
    pdf.set_margins(17, 16, 17)
    pdf.set_auto_page_break(True, margin=16)
    pdf.add_page()

    def line(value, *, size=10, bold=False):
        pdf.set_font("Report", "B" if bold else "", size)
        pdf.set_text_color(22, 38, 55)
        pdf.multi_cell(0, 5.5 if size < 15 else 9, str(value), new_x="LMARGIN", new_y="NEXT",
                       wrapmode="CHAR")

    is_effective = selected["submission_id"] == report["effective_submission_id"]
    line("Inspection service report", size=20, bold=True)
    line("Effective record" if is_effective else "Historical record", bold=True)
    pdf.ln(2)
    for heading, value in (
        ("Customer account", owner.company_name),
        ("Campaign", report.get("campaign_code", "Standalone inspection")),
        ("Campaign membership", report.get("campaign_assignment_id", "Not applicable")),
        ("Assigned vendor", vendor_id),
        ("Visit", selected["visit_id"]),
        ("Assignment", selected["assignment_id"]),
        ("Submitted at", selected["submitted_at"]),
        ("Submission", selected["submission_id"]),
        ("Accepted revision", selected["accepted_revision"]),
    ):
        line(f"{heading}: {value}")
    line("Manifest SHA-256", size=9, bold=True)
    line(selected["manifest_digest"], size=8)

    if report["source_submission_id"] != report["effective_submission_id"]:
        line(f"Original submission: {report['source_submission_id']}")
        line(f"Effective submission: {report['effective_submission_id']}")

    for attempt in report["correction_attempts"]:
        if attempt["follow_up_submission_id"] == selected["submission_id"]:
            line(f"Correction status: {attempt['status'].replace('_', ' ')}")
            decision = attempt["decision"]
            if decision:
                line(f"Owner decision: {decision['decided_at']} | {decision['decided_by_client_id']}")
            break
    line("Service observations and evidence record. No equipment safety certification.", size=9)

    for document in selected["documents"]:
        if len(selected["documents"]) > 1 or pdf.will_page_break(30):
            pdf.add_page()
        else:
            pdf.ln(6)
        line(f"Document {document['ordinal']} | {document['title'] or 'Inspection observations'}",
             size=16, bold=True)
        line(f"Pinned form version: {document['form_version_id']}", size=9)
        fields = {field["id"]: field for field in document["definition"]["fields"]}
        groups = [(None, document["answers"]["document"])]
        groups.extend((item["repeat_item_id"], item["answers"]) for item in document["answers"]["items"])
        for number, (item_id, answers) in enumerate(groups):
            bindings = [entry for entry in document["evidence"] if entry["repeat_item_id"] == item_id]
            if item_id is None and not answers and not bindings:
                continue
            pdf.ln(3)
            line(f"Observation {number}" if item_id else "Document observations", size=12, bold=True)
            if item_id:
                line(f"Issued item: {item_id}", size=9)
            for field_id, field in fields.items():
                if field_id in answers:
                    line(f"{field.get('label') or label(field_id)}: {display_value(answers[field_id])}")
            for binding in bindings:
                content, metadata = await sealed_photo(
                    db, storage, owner, selected, document, binding
                )
                preview = photo_preview(content)
                if pdf.will_page_break(110):
                    pdf.add_page()
                    line(f"Document {document['ordinal']} | Observation {number or 'document-level'}",
                         size=12, bold=True)
                    if item_id:
                        line(f"Issued item: {item_id}", size=9)
                line(f"Evidence: {binding['field_id']} / {binding['slot_id']}", bold=True)
                line(f"Evidence ID: {binding['evidence_id']}", size=9)
                line(f"Receipt ID: {binding['receipt_id']}", size=9)
                line(f"Received at: {metadata['received_at']}", size=9)
                line(f"Verification: {metadata['verification_method']}", size=9)
                line(f"Original SHA-256: {metadata['digest']}", size=9)
                line("Sealed receipt | original bytes verified", size=9)
                pdf.image(preview, x=pdf.l_margin, y=pdf.get_y(), w=110, h=60,
                          keep_aspect_ratio=True)
                pdf.ln(64)
        if not document["evidence"]:
            line("No evidence attached to this document.", size=9)
    return bytes(pdf.output())
