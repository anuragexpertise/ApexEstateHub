"""Visitor gate pass rendered as an event-ticket PNG: shareable, no guest login."""
import base64
import io

from PIL import Image, ImageDraw, ImageFont

from app.services import visitor_flow as vf

W, H = 720, 1180
NAVY, GREY = "#15304f", "#64748b"


def _text(draw, y, value, size, colour=NAVY):
    """Centred line, shrunk to fit the ticket width."""
    value = str(value)
    font = ImageFont.load_default(size=size)
    while size > 16 and draw.textlength(value, font=font) > W - 80:
        size -= 2
        font = ImageFont.load_default(size=size)
    draw.text((W / 2, y), value, font=font, fill=colour, anchor="ma")


def render_ticket(row: dict, qr_data_uri: str) -> str:
    """row: visitors columns plus society_name and flat_number. Returns a PNG data URI."""
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, W, 170), fill=NAVY)
    _text(d, 40, row.get("society_name") or "Society", 40, "white")
    _text(d, 105, "Visitor gate pass", 30, "#cbd5e1")
    _text(d, 205, row.get("name") or "Visitor", 52)
    _text(d, 280, f"Visiting flat {row.get('flat_number') or '-'}", 32, GREY)

    qr = Image.open(io.BytesIO(base64.b64decode(qr_data_uri.split(",", 1)[1])))
    img.paste(qr.convert("RGB").resize((500, 500), Image.NEAREST), (110, 345))

    # perforation between the QR stub and the details
    for x in range(30, W - 30, 28):
        d.line((x, 880, x + 14, 880), fill="#cbd5e1", width=3)

    day = row.get("visit_date")
    _text(d, 915, day.strftime("%d %b %Y") if hasattr(day, "strftime") else str(day or ""), 44)
    start, end = row.get("visit_time_from"), row.get("visit_time_to")
    if start or end:
        _text(d, 980, f"{str(start or '00:00')[:5]} to {str(end or '23:59')[:5]}", 32)
    _text(d, 1025, vf.describe(row), 30)
    if row.get("vehicle_number"):
        _text(d, 1062, f"Vehicle {row['vehicle_number']}", 30, GREY)
    _text(d, 1105, "Show this QR code to security at the gate", 26, GREY)
    _text(d, 1140, f"Pass no. {row.get('id')}", 24, GREY)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
