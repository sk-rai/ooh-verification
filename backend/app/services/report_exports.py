
"""CSV and PDF rendering for the same authorized evidence rows as the webapp."""
import csv
import io
import math
from collections import Counter
from pathlib import Path

from fpdf import FPDF


def safe_csv_value(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def evidence_csv(rows):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    fields = [
        "photo_id", "campaign_code", "campaign_name", "vendor_id", "vendor_name",
        "status", "confidence", "latitude", "longitude", "accuracy",
        "captured_at", "rejection_reasons", "evidence_type", "received_at",
    ]
    writer.writerow(fields)
    for row in rows:
        values = [row.get(key, "") for key in fields]
        values[11] = "; ".join(str(flag) for flag in row.get("rejection_reasons", []))
        writer.writerow([safe_csv_value(value) for value in values])
    return output.getvalue()


class ReportPDF(FPDF):
    def footer(self):
        self.set_y(-12)
        self.set_font("DejaVu", size=8)
        self.set_text_color(100, 100, 100)
        self.cell(0, 6, f"TrustCapture | Page {self.page_no()}", align="C")


def table_pdf(title, period, summary, headers, rows, widths):
    pdf = ReportPDF(orientation="L", format="A4")
    fonts = Path("/usr/share/fonts/truetype/dejavu")
    pdf.add_font("DejaVu", fname=str(fonts / "DejaVuSans.ttf"))
    pdf.add_font("DejaVu", style="B", fname=str(fonts / "DejaVuSans-Bold.ttf"))
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.add_page()
    pdf.set_font("DejaVu", "B", 17)
    pdf.cell(0, 10, title, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("DejaVu", size=10)
    pdf.multi_cell(0, 6, period, new_x="LMARGIN", new_y="NEXT")
    pdf.multi_cell(0, 6, summary, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    if not rows:
        pdf.cell(0, 8, "No records in the selected period.", new_x="LMARGIN", new_y="NEXT")
    else:
        pdf.set_font("DejaVu", size=8)
        with pdf.table(col_widths=widths, line_height=4.5) as table:
            heading = table.row()
            for name in headers:
                heading.cell(name)
            for values in rows:
                row = table.row()
                for value in values:
                    row.cell(str(value) if value is not None else "")
    return bytes(pdf.output())


def evidence_pdf(rows, start_date, end_date, title="TrustCapture - Evidence report", period=None):
    statuses = Counter(row["status"] for row in rows)
    kinds = Counter(row.get("evidence_type", "photo") for row in rows)
    campaigns = {row["campaign_code"] for row in rows if row.get("campaign_code")}
    vendors = {row["vendor_id"] for row in rows if row.get("vendor_id")}
    details = []
    for row in rows:
        latitude = row.get("latitude")
        longitude = row.get("longitude")
        location = f"{latitude:.5f}, {longitude:.5f}" if latitude or longitude else "Unavailable"
        details.append([
            row["campaign_name"], row["vendor_name"], row["vendor_id"],
            row.get("evidence_type", "photo"), row["status"],
            f"{row['confidence'] * 100:.0f}%", location,
            row.get("captured_at") or "",
            "; ".join(str(flag) for flag in row.get("rejection_reasons", [])),
        ])
    summary = (
        f"Total media: {len(rows)} | Photos: {kinds['photo']} | Videos: {kinds['video']} | "
        f"Other media: {len(rows)-kinds['photo']-kinds['video']} | "
        f"Campaigns represented: {len(campaigns)} | Vendors represented: {len(vendors)}. "
        f"Verified: {statuses['verified']} | Flagged: {statuses['flagged']} | "
        f"Rejected: {statuses['rejected']} | Pending/other: "
        f"{len(rows)-statuses['verified']-statuses['flagged']-statuses['rejected']}."
    )
    return table_pdf(
        title,
        period or f"Report period: {start_date or 'All'} to {end_date or 'Current'}",
        summary,
        ["Campaign", "Vendor", "ID", "Media", "Status", "Confidence", "GPS location", "Date/time", "Verification flags"],
        details, (35, 32, 20, 22, 20, 17, 37, 40, 47),
    )

def evidence_geojson(rows):
    features = []
    for row in rows:
        lat, lon = row.get("latitude"), row.get("longitude")
        if not row.get("has_location", True) or not isinstance(lat, (int,float)) or not isinstance(lon, (int,float)):
            continue
        if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        properties = {key: value for key,value in row.items() if key not in ("latitude","longitude","has_location")}
        features.append({"type":"Feature","id":row["photo_id"],"geometry":{"type":"Point","coordinates":[lon,lat]},"properties":properties})
    return {"type":"FeatureCollection","features":features}
