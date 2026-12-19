"""Generate printable PDF counterparts directly from the curated demo JSON packets."""
import json
from pathlib import Path

from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen.canvas import Canvas

ASSETS = Path(__file__).resolve().parents[3] / "backend/app/demo_forms"
WIDTH, HEIGHT = A4
LEFT = 42
RIGHT = WIDTH - LEFT
INK = HexColor("#172E40")
MUTED = HexColor("#526777")
TEAL = HexColor("#086F73")
LINE = HexColor("#C7D3DA")
PALE = HexColor("#F3F8F8")


def text(c, x, y, value, size=10, color=INK, bold=False):
    c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
    c.setFillColor(color)
    c.drawString(x, y, value)


def wrapped(c, x, y, value, width, size=10, color=INK, leading=13):
    for line in simpleSplit(value, "Helvetica", size, width):
        text(c, x, y, line, size, color)
        y -= leading
    return y


def line(c, x1, y, x2):
    c.setStrokeColor(LINE)
    c.setLineWidth(0.7)
    c.line(x1, y, x2, y)


def checks(c, x, y, options):
    for option in options:
        c.setStrokeColor(MUTED)
        c.rect(x, y - 2, 9, 9, fill=0, stroke=1)
        text(c, x + 15, y, option, 10)
        x += 15 + c.stringWidth(option, "Helvetica", 10) + 22


def photo_policy(slot):
    fail = {"eq": [{"scope": "item", "field": "result"}, "FAIL"]}
    accessible = {"not": {"eq": [{"scope": "item", "field": "result"}, "NA"]}}
    if slot["visible_if"] == slot["required_if"] == fail:
        return "Required on FAIL; hidden on PASS and N/A."
    if slot["visible_if"] == slot["required_if"] == accessible:
        return "Required on PASS or FAIL; hidden on N/A."
    if slot["visible_if"] == accessible and slot["required_if"] == fail:
        return "Optional on PASS; required on FAIL; hidden on N/A."
    raise ValueError("PDF renderer does not support this photo rule")


def observation(c, item, top, photo, measurement, options, severities):
    height = 174
    bottom = top - height
    c.setStrokeColor(LINE)
    c.setFillColor(white)
    c.roundRect(LEFT, bottom, RIGHT - LEFT, height, 8, fill=1, stroke=1)
    c.setFillColor(TEAL)
    c.roundRect(LEFT + 13, top - 31, 24, 20, 4, fill=1, stroke=0)
    text(c, LEFT + 20, top - 24, str(item['ordinal']), 11, white, True)
    text(c, LEFT + 47, top - 24, item['title'], 13, INK, True)
    prompt_end = wrapped(c, LEFT + 14, top - 47, item['prompt'], RIGHT - LEFT - 28, 10, MUTED, 12)
    assert prompt_end >= top - 70, "Observation prompt exceeds the allocated area"
    text(c, LEFT + 14, top - 78, "Result (required)", 9, MUTED, True)
    checks(c, LEFT + 160, top - 79, ["N/A" if value == "NA" else value for value in options])
    text(c, LEFT + 14, top - 99, f"Measurement ({measurement['unit']}, {measurement['scale']} decimals)", 9, MUTED, True)
    line(c, LEFT + 160, top - 101, RIGHT - 14)
    text(c, LEFT + 14, top - 120, "Severity (FAIL only)", 9, MUTED, True)
    checks(c, LEFT + 160, top - 121, [v.capitalize() for v in severities])
    text(c, LEFT + 14, top - 141, "Reason (N/A only)", 9, MUTED, True)
    line(c, LEFT + 160, top - 143, RIGHT - 14)
    text(c, LEFT + 14, top - 162, "Photo evidence", 9, TEAL, True)
    text(c, LEFT + 160, top - 162, photo, 9, INK)
    return bottom - 13


def render(packet, path):
    rules = packet['draft']['rules']
    fields = {field['id']: field for field in rules['fields']}
    assert set(fields) == {'result', 'measurement', 'severity', 'explanation'}
    assert all(f['scope'] == 'item' for f in fields.values())
    assert len(rules['slots']) == 1 and rules['slots'][0]['field_id'] == 'result'
    photo = photo_policy(rules['slots'][0])
    c = Canvas(str(path), pagesize=A4, pageCompression=1)
    c.setTitle(packet['title'] + ' - TrustCapture demo form')
    c.setAuthor('TrustCapture')
    c.setSubject('Original illustrative two-observation inspection form')
    c.setFillColor(TEAL)
    c.rect(0, HEIGHT - 7, WIDTH, 7, fill=1, stroke=0)
    text(c, LEFT, HEIGHT - 38, 'TrustCapture', 13, TEAL, True)
    c.setFillColor(PALE)
    c.roundRect(RIGHT - 132, HEIGHT - 43, 132, 20, 5, stroke=0, fill=1)
    text(c, RIGHT - 119, HEIGHT - 36, 'DEMO TEMPLATE', 9, TEAL, True)
    text(c, LEFT, HEIGHT - 71, packet['title'], 21, INK, True)
    y = wrapped(c, LEFT, HEIGHT - 92, packet['summary'], RIGHT - LEFT, 11, MUTED, 14)
    y -= 9
    line(c, LEFT, y, RIGHT)
    y -= 17
    text(c, LEFT, y, 'Example asset: ' + packet['asset_reference'], 10, INK, True)
    text(c, RIGHT - 165, y, 'Gate 2 v2 / revision 1', 10, MUTED)
    y -= 18
    y = wrapped(c, LEFT, y, packet['scope'], RIGHT - LEFT, 10, INK, 13)
    y -= 5
    text(c, LEFT, y, 'Complete the two issued observations.', 10, INK, True)
    y -= 13
    text(c, LEFT, y, 'PASS/FAIL: measurement required. FAIL: severity required. N/A: reason required.', 9, MUTED)
    y -= 14
    for item in packet['observations']:
        y = observation(c, item, y, photo, fields['measurement'], fields['result']['options'], fields['severity']['options'])
    y -= 2
    text(c, LEFT, y, 'DEMONSTRATION SCOPE', 9, TEAL, True)
    y -= 13
    y = wrapped(c, LEFT, y, 'Original TrustCapture sample for customer-defined service criteria. This is an illustrative form, not a statutory checklist, accredited inspection, safety determination or certificate. Photos require site permission.', RIGHT - LEFT, 9, MUTED, 11)
    y -= 4
    text(c, LEFT, y, 'Public research references (click to open)', 9, INK, True)
    y -= 13
    for source in packet['sources']:
        label = source['title']
        text(c, LEFT, y, label, 8.5, TEAL)
        c.linkURL(source['url'], (LEFT, y - 2, LEFT + c.stringWidth(label, 'Helvetica', 8.5), y + 9), relative=0)
        y -= 12
    assert y > 36, 'PDF content overlaps footer'
    line(c, LEFT, 32, RIGHT)
    text(c, LEFT, 18, packet['demo_id'] + '  /  v' + str(packet['demo_version']), 8, MUTED)
    text(c, RIGHT - 38, 18, '1 of 1', 8, MUTED)
    c.showPage()
    c.save()


if __name__ == '__main__':
    for source in sorted(ASSETS.glob('*.json')):
        packet = json.loads(source.read_text(encoding='utf-8'))
        render(packet, source.with_suffix('.pdf'))
        print('Generated',source.with_suffix('.pdf').name)
