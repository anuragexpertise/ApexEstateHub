# app/services/event_service.py

import logging

from app.services.qr_service import generate_qr_code
from app.utils import today_ist
from database.db_manager import db
from database.money import D

logger = logging.getLogger(__name__)


def create_event(
    society_id: int,
    title: str,
    event_date: str,
    venue: str | None = None,
    description: str | None = None,
    event_time: str | None = None,
    ticket_price: float = D(0),
    ticket_price2: float = D(0),
    ticket_name: str = "Adult",
    ticket_name2: str = "Child",
    account_id: int | None = None,
    open_to: str = "all",
    image: str | None = None,
):
    """Create an event in society."""
    try:
        row = db._execute("""
            INSERT INTO events (
                society_id, title, description, venue, event_date, event_time,
                open_to, account_id, ticket_name, ticket_price,
                ticket_name2, ticket_price2, image, created_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
            RETURNING id
        """, (
            society_id, title, description, venue, event_date, event_time,
            open_to, account_id, ticket_name, ticket_price,
            ticket_name2, ticket_price2, image,
        ), fetch_one=True)
        return row["id"], "Event created successfully"
    except Exception as e:  # noqa: BLE001
        logger.error(f"Error creating event: {e}")
        return None, str(e)


def book_event_tickets(
    society_id: int,
    event_id: int,
    user_id: int,
    quantity_adult: int = 0,
    quantity_child: int = 0,
    mode: str = "cash",
    created_by: int | None = None,
    issued_date: str | None = None,
    particulars: str | None = None,
    cheque_no: str | None = None,
    transaction_id: str | None = None,
    acc_id: int | None = None,
):
    """
    Book event tickets via fn_sell_event_ticket and generate N individual
    ticket item QRs (<society_id>-EVT-<ticket_item_id>).

    Everything runs in ONE transaction: if any QR generation or DB write
    fails, the whole booking (receipt + ticket + items) rolls back.
    """
    from app.services.qr_service import generate_qr_code

    try:
        with db._conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT * FROM fn_sell_event_ticket(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    int(user_id),
                    int(event_id),
                    int(quantity_adult),
                    int(quantity_child),
                    mode,
                    created_by,
                    issued_date or today_ist().isoformat(),
                    particulars,
                    cheque_no,
                    transaction_id,
                ),
            )
            r = cur.fetchone()
            r = dict(r) if r else None
            ticket_id = (r or {}).get("ticket_id")
            receipt_id = (r or {}).get("receipt_id")
            if not ticket_id:
                return None, "Failed to book tickets"

            if acc_id and receipt_id:
                cur.execute(
                    "UPDATE receipts SET acc_id = %s WHERE id = %s",
                    (acc_id, receipt_id),
                )

            event_ticket_id = ticket_id
            created_items = []
            ticket_status = 'active' if (r or {}).get("status") == 'confirmed' else 'pending'

            for i in range(quantity_adult):
                cur.execute("""
                    INSERT INTO event_ticket_items (event_ticket_id, society_id, ticket_type, qr_payload, status)
                    VALUES (%s, %s, 'ADULT', 'TEMP_QR', %s)
                    RETURNING id
                """, (event_ticket_id, society_id, ticket_status))
                item_row = cur.fetchone()
                item_id = item_row["id"]

                qr_img, payload = generate_qr_code(society_id, "EVT", item_id)

                cur.execute("UPDATE event_ticket_items SET qr_payload = %s WHERE id = %s", (payload, item_id))
                created_items.append({
                    "item_id": item_id,
                    "ticket_type": "ADULT",
                    "qr_payload": payload,
                    "qr_img": qr_img,
                })

            for i in range(quantity_child):
                cur.execute("""
                    INSERT INTO event_ticket_items (event_ticket_id, society_id, ticket_type, qr_payload, status)
                    VALUES (%s, %s, 'CHILD', 'TEMP_QR', %s)
                    RETURNING id
                """, (event_ticket_id, society_id, ticket_status))
                item_row = cur.fetchone()
                item_id = item_row["id"]

                qr_img, payload = generate_qr_code(society_id, "EVT", item_id)

                cur.execute("UPDATE event_ticket_items SET qr_payload = %s WHERE id = %s", (payload, item_id))
                created_items.append({
                    "item_id": item_id,
                    "ticket_type": "CHILD",
                    "qr_payload": payload,
                    "qr_img": qr_img,
                })

            booking_ref = f"EVT-REF-{society_id}-{user_id}-{event_id}"
            return {
                "event_ticket_id": event_ticket_id,
                "receipt_id": (r or {}).get("receipt_id"),
                "booking_reference": booking_ref,
                "total_amount": D((r or {}).get("amount") or 0),
                "items": created_items,
            }, "Tickets booked successfully"

    except Exception as e:  # noqa: BLE001
        logger.error(f"Error booking event tickets: {e}")
        return None, str(e)


def get_user_event_tickets(society_id: int, user_id: int):
    """
    Fetch all active event bookings for a user with their individual scannable QR ticket items.
    """
    try:
        bookings = db._execute("""
            SELECT et.*, e.title as event_title, e.event_date, e.event_time, e.venue
              FROM event_tickets et
              JOIN events e ON e.id = et.event_id
             WHERE et.society_id = %s AND et.user_id = %s
             ORDER BY et.created_at DESC
        """, (society_id, user_id), fetch_all=True)

        results = []
        for b in (bookings or []):
            items = db._execute("""
                SELECT * FROM event_ticket_items WHERE event_ticket_id = %s ORDER BY ticket_type, id
            """, (b["id"],), fetch_all=True)

            item_list = []
            for it in (items or []):
                qr_img, _ = generate_qr_code(society_id, "EVT", it["id"])
                item_list.append({
                    "item_id": it["id"],
                    "ticket_type": it["ticket_type"],
                    "qr_payload": it["qr_payload"],
                    "status": it["status"],
                    "qr_img": qr_img,
                    "scanned_at": str(it.get("scanned_at") or ""),
                })

            results.append({
                "booking_id": b["id"],
                "event_title": b["event_title"],
                "event_date": str(b["event_date"]),
                "event_time": str(b.get("event_time") or ""),
                "venue": b.get("venue") or "",
                "total_amount": D(b["amount"]),
                "booking_reference": b["booking_reference"],
                "status": b["status"],
                "items": item_list,
            })

        return results
    except Exception as e:  # noqa: BLE001
        logger.error(f"Error fetching user event tickets: {e}")
        return []
