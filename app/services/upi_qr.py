"""UPI payment QR for the society's own handle (societies.upi_vpa).

The QR carries a standard ``upi://pay`` link: payee handle, payee name, currency, and optionally an amount and a note.
It is generated here on the server, so it is always in step with the handle the admin saved, and the handle is shown
beside it as text for an owner who would rather type it. It does not collect or confirm any payment: the owner pays in
their own UPI app and then reports the payment with its UTR, and an admin confirms it (see README, Path 6).
"""
from __future__ import annotations

import base64
import io
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

# The same shape the database accepts (societies.upi_vpa CHECK and fn_set_society_upi).
VPA_RE = re.compile(r"^[A-Za-z0-9._-]{2,64}@[A-Za-z0-9.-]{2,32}$")


def is_valid_vpa(vpa: str | None) -> bool:
    return bool(vpa) and bool(VPA_RE.match(vpa))


def build_upi_uri(vpa: str, payee_name: str | None = None, amount=None, note: str | None = None) -> str:
    """Return a ``upi://pay`` link. Raises ValueError for a malformed handle or a non-positive amount."""
    if not is_valid_vpa(vpa):
        raise ValueError("not a valid UPI handle")
    parts = [f"pa={quote(vpa, safe='@')}"]
    if payee_name and payee_name.strip():
        parts.append(f"pn={quote(payee_name.strip()[:60], safe='')}")
    if amount is not None and amount != "":
        try:
            amt = Decimal(str(amount)).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            raise ValueError("amount is not a number") from None
        if not amt.is_finite() or amt <= 0:
            raise ValueError("amount must be positive")
        parts.append(f"am={amt}")
    parts.append("cu=INR")
    if note and note.strip():
        parts.append(f"tn={quote(note.strip()[:50], safe='')}")
    return "upi://pay?" + "&".join(parts)


def qr_png_data_uri(text: str, box_size: int = 6) -> str:
    """Render ``text`` as a QR code and return it as a ``data:image/png;base64,...`` URI."""
    import qrcode  # imported here so the module loads (and build_upi_uri works) without Pillow
    img = qrcode.make(text, box_size=box_size, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
