"""Issue an owner's visitor pass: a `visitors` row plus a QR code. No login, channel or event is created.

Used by the Visitor Pass tab, the Create Channel form (type "Visitor") and the REST route."""
import logging

from app.services import visitor_flow as vf
from app.services.alert_service import create_walk_in_visitor
from app.services.qr_service import generate_qr_code
from app.utils import today_ist
from database.db_manager import db

logger = logging.getLogger(__name__)


def create_visitor_pass(society_id: int, apartment_id: int, user_id: int, name: str, *,
                        mobile: str | None = None, purpose: str | None = None,
                        vehicle_number: str | None = None, pass_type: str | None = None,
                        visit_date=None, valid_until=None, time_from=None, time_to=None):
    """Returns (visitor_id, terms, message). visitor_id is None when nothing was saved.

    The caller supplies society, flat and user from the SERVER session."""
    name = (name or "").strip()
    if not name:
        return None, None, "Visitor name is required."
    # Every login of a flat shares role='apartment'. A "visitor" member must not be able to admit other people.
    who = db._execute("SELECT user_type FROM users WHERE id=%s AND society_id=%s",
                      (user_id, society_id), fetch_one=True)
    if not who or who.get("user_type") == "visitor":
        return None, None, "Your login cannot issue visitor passes. Ask the flat owner."
    terms, error = vf.pass_terms(pass_type, visit_date, valid_until, time_from, time_to, today_ist())
    if error:
        return None, None, error

    visitor_id, message = create_walk_in_visitor(
        society_id=society_id, name=name, mobile=(mobile or "").strip() or None,
        purpose=(purpose or "").strip() or None, apartment_id=apartment_id,
        vehicle_number=(vehicle_number or "").strip() or None, security_user_id=None,
    )
    if not visitor_id:
        return None, None, message or "Failed to create the visitor pass."

    db._execute(
        """UPDATE visitors SET source='owner', status='approved', approved_by=%s, pass_type=%s,
           visit_date=%s, valid_until=%s, visit_time_from=%s, visit_time_to=%s WHERE id=%s""",
        (user_id, terms["pass_type"], terms["visit_date"], terms["valid_until"],
         terms["visit_time_from"], terms["visit_time_to"], visitor_id),
    )
    image, payload = generate_qr_code(int(society_id), "VST", int(visitor_id))
    if not image:  # on failure the second value is the error text, not a payload
        logger.error("visitor pass %s saved without a QR: %s", visitor_id, payload)
        return visitor_id, terms, "Pass saved, but the QR could not be generated. Cancel it and retry."
    db._execute("UPDATE visitors SET qr_payload=%s WHERE id=%s", (payload, visitor_id))
    return visitor_id, terms, f"Pass created for {name}. Download the gate pass from the Visitor Pass tab."
