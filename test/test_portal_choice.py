"""Owner / Admin portal choice for an owner who holds a committee seat (hermetic: no database).

The stored users.role is not touched; the SESSION role follows the portal. Owner is the default, Admin needs a seat
held today, and the choice travels in the session (browser) or a `portal` claim (API tokens).
"""
import pytest
from flask import Flask

from app.auth import jwt_handler as jh
from app.models import user as um
from app.security import portals as pc
from app.services import committee_service as cs

ROW = {"id": 7, "email": "t@x.com", "role": "admin", "society_id": 1, "linked_id": 14, "is_master_admin": False}


@pytest.fixture()
def seat(monkeypatch):
    """has_active_office() answers from this flag instead of the committee_offices table."""
    state = {"held": True, "core": False}
    monkeypatch.setattr(pc, "has_active_office", lambda sid, uid: state["held"])
    monkeypatch.setattr(pc, "has_core_office", lambda sid, uid: state["core"] and state["held"])
    monkeypatch.setattr(um, "active_select", lambda: "")
    return state


def _row(**over):
    return {**ROW, **over}


def _serve(monkeypatch, row):
    monkeypatch.setattr(um.db, "_execute", lambda *a, **k: row)


# ── who has two portals ─────────────────────────────────────────────────────────────────────────────────────
def test_only_a_flat_owner_with_a_seat_has_two_portals(seat):
    assert pc.seat_holder_portals("admin", 1, 7, 14) == ["owner", "admin"]          # appointed owner (stored as admin)
    assert pc.seat_holder_portals("apartment", 1, 7, 14) == ["owner", "admin"]      # seat recorded, role not elevated
    assert pc.seat_holder_portals("admin", 1, 2, None) == []                        # the society's own admin: no flat
    assert pc.seat_holder_portals("admin", None, 1, 14, True) == []                 # master
    assert pc.seat_holder_portals("auditor", 1, 7, 14) == []                        # other roles never get Admin
    seat["held"] = False
    assert pc.seat_holder_portals("apartment", 1, 7, 14) == []                      # seat ended


def test_owner_is_the_default_and_admin_must_be_asked_for():
    both = ["owner", "admin"]
    assert pc.resolve_portal(both, None) == "owner"
    assert pc.resolve_portal(both, "nonsense") == "owner"
    assert pc.resolve_portal(both, "admin") == "admin"
    assert pc.resolve_portal([], "admin") is None                                   # no seat: there is no choice to make
    assert pc.resolve_portal(["owner"], "admin") == "owner"


# ── the role the session gets ───────────────────────────────────────────────────────────────────────────────
def test_session_role_follows_the_portal(seat, monkeypatch):
    _serve(monkeypatch, _row())
    assert um.User.get(7).role == "apartment" and um.User.get(7).portal == "owner"
    assert um.User.get(7, portal="owner").role == "apartment"
    admin = um.User.get(7, portal="admin")
    assert admin.role == "admin" and admin.portal == "admin" and admin.portals == ["owner", "admin"]
    assert admin.linked_id == 14                                                    # the flat is never lost


def test_the_admin_portal_ends_with_the_seat(seat, monkeypatch):
    _serve(monkeypatch, _row())
    assert um.User.get(7, portal="admin").role == "admin"
    seat["held"] = False                                                            # term over: a token still asking for admin
    ended = um.User.get(7, portal="admin")
    assert ended.role == "admin"                                                    # stored role is the society admin's own...
    # ...but this row is an owner (linked_id) with no seat, so it has no portal choice at all: it is simply what it is
    assert ended.portals == [] and ended.portal is None


def test_an_owner_without_a_seat_cannot_ask_for_admin(seat, monkeypatch):
    seat["held"] = False
    _serve(monkeypatch, _row(role="apartment"))
    user = um.User.get(7, portal="admin")
    assert user.role == "apartment" and user.portals == []


def test_the_societys_own_admin_and_other_roles_are_untouched(seat, monkeypatch):
    _serve(monkeypatch, _row(id=2, linked_id=None))
    assert um.User.get(2, portal="owner").role == "admin"                           # no flat: always the admin portal
    _serve(monkeypatch, _row(role="auditor"))                                       # was promoted to admin by the old code
    assert um.User.get(7).role == "auditor"


def test_master_stays_master(seat, monkeypatch):
    _serve(monkeypatch, _row(society_id=None, linked_id=None, is_master_admin=True))
    assert um.User.get(1).role == "master"


# ── switching ───────────────────────────────────────────────────────────────────────────────────────────────
def test_switch_portal_validates_on_the_server(seat, monkeypatch):
    _serve(monkeypatch, _row())
    app = Flask("t")
    app.secret_key = "x"
    with app.test_request_context():
        user, err = pc.switch_portal(7, "admin")
        assert err is None and user.portal == "admin" and pc.session_portal() == "admin"
        user, err = pc.switch_portal(7, "owner")
        assert err is None and user.role == "apartment" and pc.session_portal() == "owner"
        assert pc.switch_portal(7, "root")[1]
        seat["held"] = False
        pc.remember_portal("owner")
        assert "only while you hold a seat" in pc.switch_portal(7, "admin")[1] or "only one portal" in pc.switch_portal(7, "admin")[1]
        assert pc.session_portal() == "owner"                                       # a refused switch changes nothing


def test_the_portal_is_forgotten_on_logout():
    app = Flask("t")
    app.secret_key = "x"
    with app.test_request_context():
        pc.remember_portal("admin")
        pc.forget_portal()
        assert pc.session_portal() is None


# ── API tokens carry the choice ─────────────────────────────────────────────────────────────────────────────
def test_tokens_carry_the_portal_and_the_bearer_path_uses_it(seat, monkeypatch):
    _serve(monkeypatch, _row())
    user = um.User.get(7, portal="admin")
    access, refresh, _a, _r = jh.generate_tokens(user)
    assert jh.verify_token(access)["portal"] == "admin" and jh.verify_token(refresh)["portal"] == "admin"
    monkeypatch.setattr(jh, "is_blacklisted", lambda jti: False)
    who, err = jh.authenticate_bearer(access)
    assert err is None and who.role == "admin"
    owner_access = jh.generate_tokens(um.User.get(7))[0]
    assert jh.authenticate_bearer(owner_access)[0].role == "apartment"
    plain = jh.generate_tokens_for(2, "a@x.com", "admin", 1)[0]                     # no portal claim, nothing added
    assert "portal" not in jh.verify_token(plain)


def test_the_login_routes_can_mint_tokens():
    """Regression: routes/auth.py imported generate_tokens_for AS generate_tokens and called it with one User, which
    raised TypeError on every /auth/login and /auth/refresh."""
    from app.routes import auth as routes_auth
    user = um.User(7, "t@x.com", "apartment", 1, 14, portal="owner", portals=["owner", "admin"])
    access, refresh, ajti, rjti = routes_auth.generate_tokens(user)
    assert access and refresh and ajti and rjti
    assert jh.verify_token(access)["portal"] == "owner"


# ── the Managing Committee forms: Admin portal, President only ───────────────────────────────────────────────
@pytest.fixture()
def board(monkeypatch):
    state = {"held": [], "president": True}
    monkeypatch.setattr(cs, "serving_office_codes", lambda sid, uid, on=None: list(state["held"]))
    monkeypatch.setattr(cs, "president_seated", lambda sid, on=None: state["president"])
    return state


def test_president_and_the_seatless_admin_manage_the_committee(board):
    board["held"] = ["president"]
    assert cs.may_manage(1, 7, "admin") is True
    assert cs.may_manage(1, 7, "apartment") is False                                # Owner portal: never
    board["held"] = ["secretary"]
    assert cs.may_manage(1, 7, "admin") is False                                    # another office-bearer: no
    board["held"] = []
    assert cs.may_manage(1, 2, "admin") is True                                     # society admin = the President's equal once seated
    assert cs.may_manage(None, 7, "admin") is False and cs.may_manage(1, None, "admin") is False


def test_a_vacant_presidency_does_not_lock_the_society_out(board):
    board["president"] = False
    board["held"] = []
    assert cs.may_manage(1, 2, "admin") is True                                     # the society's own admin may seat one
    board["held"] = ["secretary"]
    assert cs.may_manage(1, 7, "admin") is False                                    # but not another office-bearer


def test_the_tab_shows_the_forms_only_when_may_manage(board, monkeypatch):
    from app.dash_apps.pages import committee_page as cp
    def stub(name):
        return lambda *a, **k: None if name == "withdrawals_section" else cp.html.Div(name, id=name)
    for name in ("committee_body", "withdrawals_section", "appoint_form", "end_form", "grievance_form"):
        monkeypatch.setattr(cp, name, stub(name))
    monkeypatch.setattr(cs, "may_manage", lambda sid, uid, role: role == "admin" and board["president"])

    def ids(nodes):
        out = set()

        def walk(n):
            if getattr(n, "id", None):
                out.add(n.id if isinstance(n.id, str) else str(n.id))
            kids = getattr(n, "children", None)
            for k in (kids if isinstance(kids, (list, tuple)) else [kids]):
                if k is not None and not isinstance(k, (str, int, float)):
                    walk(k)
        for n in nodes:
            walk(n)
        return out
    assert {"appoint_form", "end_form", "grievance_form"} <= ids(cp.committee_tab("admin", 1))
    owner = cp.committee_tab("apartment", 1)
    assert not {"appoint_form", "end_form", "grievance_form"} & ids(owner) and "Admin Portal" in str(owner)
    board["president"] = False
    other = cp.committee_tab("admin", 1)
    assert not {"appoint_form", "end_form", "grievance_form"} & ids(other) and "Only the President" in str(other)


# ── the Dash action behind the chooser and the header click ─────────────────────────────────────────────────
def test_apply_choice_updates_session_store_tokens_and_landing(seat, monkeypatch):
    from app.dash_apps.callbacks import login_callbacks as lc
    from app.dash_apps.callbacks import portal_callbacks as pcb
    from app.security.roles import portal_home
    _serve(monkeypatch, _row())
    monkeypatch.setattr(pcb, "get_current_user_id", lambda: 7)
    monkeypatch.setattr(lc, "_redirect", lambda role, society_id: portal_home(role))   # setup-wizard lookup needs a database
    app = Flask("t")
    app.secret_key = "x"
    auth = {"authenticated": True, "role": "apartment", "portal": "owner", "portal_prompt": True, "apartment_id": 14}
    with app.test_request_context():
        new, path, toast = pcb.apply_choice("admin", auth)
        assert new["role"] == "admin" and new["portal"] == "admin" and new["portal_prompt"] is False
        assert new["apartment_id"] is None and jh.verify_token(new["access_token"])["portal"] == "admin"
        assert "admin" in path.lower() and toast["type"] == "success" and pc.session_portal() == "admin"

        back, path, _t = pcb.apply_choice("owner", new)
        assert back["role"] == "apartment" and back["apartment_id"] == 14 and "owner" in path.lower()
        assert pc.session_portal() == "owner"

        seat["held"] = False                                                         # seat ended: Admin is refused, prompt cleared
        refused, path, toast = pcb.apply_choice("admin", {**auth})
        assert toast["type"] == "error" and refused["portal_prompt"] is False and pc.session_portal() == "owner"


# ── Admin-first landing for a Core officer ───────────────────────────────────────────────────────────────────
def test_core_officer_lands_on_admin_but_may_still_choose_owner(seat):
    both = ["owner", "admin"]
    seat["core"] = True
    pref = pc.preferred_portal(1, 7, both)
    assert pref == "admin"
    assert pc.resolve_portal(both, None, pref) == "admin"          # no stated choice: Admin
    assert pc.resolve_portal(both, "owner", pref) == "owner"       # a stated Owner choice is honoured
    assert pc.resolve_portal(["owner"], None, "admin") == "owner"  # never a portal they cannot open


def test_non_core_seat_holder_still_lands_on_owner(seat):
    both = ["owner", "admin"]
    assert pc.preferred_portal(1, 7, both) is None                 # VP / JS / working member: deputy, not a seat of their own
    assert pc.resolve_portal(both, None, None) == "owner"


def test_session_role_defaults_to_admin_for_core_officer(seat, monkeypatch):
    _serve(monkeypatch, _row())
    seat["core"] = True
    assert um.User.get(7).role == "admin"
    assert um.User.get(7, portal="owner").role == "apartment"
