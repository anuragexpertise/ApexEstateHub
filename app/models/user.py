# app/models/user.py
from flask_login import UserMixin

from app.security.roles import resolve_role
from database.db_manager import db


def _resolve_role(raw_role: str, society_id, is_master_admin_flag: bool) -> str:
    """Thin wrapper kept for existing callers; the derivation (admin + no
    society + is_master_admin -> virtual "master") lives in
    app/security/roles.py so login, session loading and token refresh can't
    disagree."""
    return resolve_role(raw_role, society_id, is_master_admin_flag)


_ACTIVE_COL = {"has": None, "checked_at": 0.0}


def active_select() -> str:
    """", active" when users.active exists, else "". Lets code that ships before the migration still run: a database
    without the column simply has no way to disable a login yet. A positive answer is cached for the process; a
    negative one is re-checked every 60 seconds so the migration takes effect without a restart."""
    import time
    if _ACTIVE_COL["has"] or (_ACTIVE_COL["has"] is False and time.monotonic() - _ACTIVE_COL["checked_at"] < 60):
        return ", active" if _ACTIVE_COL["has"] else ""
    try:
        row = db._execute(
            "SELECT 1 AS x FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'users' AND column_name = 'active'",
            fetch_one=True)
        _ACTIVE_COL["has"] = bool(row)
    except Exception:  # noqa: BLE001
        _ACTIVE_COL["has"] = False
    _ACTIVE_COL["checked_at"] = time.monotonic()
    return ", active" if _ACTIVE_COL["has"] else ""


class User(UserMixin):
    def __init__(self, user_id, email, role, society_id=None, linked_id=None):
        self.id = user_id
        self.email = email
        self.role = role
        self.society_id = society_id
        # apartments.id / vendors.id / security_staff.id for role in
        # ('apartment','vendor','security') — NULL for admin/master.
        # Added alongside get_current_linked_id() in audit_context.py:
        # role/society_id alone can't answer "is this the caller's own
        # record" (their own apartment, their own vendor profile, their
        # own duty shift), which is what most ownership checks actually
        # need — those were still reading auth-store's client-editable
        # apartment_id/vendor_id/security_id for that, same trust gap as
        # role, just missing from the server session until now.
        self.linked_id = linked_id
        self.name = email.split('@')[0].title() # Default name from email
    
    @staticmethod
    def get(user_id):
        try:
            result = db._execute(
                "SELECT id, email, role, society_id, linked_id, is_master_admin" + active_select() +
                " FROM users WHERE id = %s",
                (user_id,), fetch_one=True
            )
            if result and result.get("active") is False:
                return None          # disabled login: an open session ends on its next request
            if result:
                role = _resolve_role(result['role'], result.get('society_id'), result.get('is_master_admin'))
                # If user has an active committee office, grant admin portal access
                if result.get('society_id') and role not in ('master', 'admin'):
                    office = db._execute(
                        "SELECT 1 FROM committee_offices WHERE society_id = %s AND user_id = %s AND status = 'active' "
                        "AND term_start <= (NOW() AT TIME ZONE 'Asia/Kolkata')::date "
                        "AND (term_end IS NULL OR term_end >= (NOW() AT TIME ZONE 'Asia/Kolkata')::date)",
                        (result['society_id'], result['id']), fetch_one=True)
                    if office:
                        role = 'admin'
                return User(
                    user_id=result['id'],
                    email=result['email'],
                    role=role,
                    society_id=result.get('society_id'),
                    linked_id=result.get('linked_id'),
                )
        except Exception as e:  # noqa: BLE001
            print(f"Error loading user {user_id}: {e}")
        return None

    @staticmethod
    def find_by_email(email, society_id=None):
        try:
            query  = "SELECT id, email, role, society_id, linked_id, is_master_admin FROM users WHERE lower(email) = lower(%s)"
            params = [email]
            if society_id:
                query  += " AND society_id = %s"
                params.append(society_id)
            result = db._execute(query, tuple(params), fetch_one=True)
            if result:
                role = _resolve_role(result['role'], result.get('society_id'), result.get('is_master_admin'))
                if result.get('society_id') and role not in ('master', 'admin'):
                    office = db._execute(
                        "SELECT 1 FROM committee_offices WHERE society_id = %s AND user_id = %s AND status = 'active' "
                        "AND term_start <= (NOW() AT TIME ZONE 'Asia/Kolkata')::date "
                        "AND (term_end IS NULL OR term_end >= (NOW() AT TIME ZONE 'Asia/Kolkata')::date)",
                        (result['society_id'], result['id']), fetch_one=True)
                    if office:
                        role = 'admin'
                return User(
                    user_id=result['id'],
                    email=result['email'],
                    role=role,
                    society_id=result.get('society_id'),
                    linked_id=result.get('linked_id'),
                )
        except Exception as e:  # noqa: BLE001
            print(f"Error finding user: {e}")
        return None


    @staticmethod
    def create(email, password_hash, role, society_id=None, name=None, phone=None, created_by=None):
        """Create a new user"""
        try:
            result = db._execute(
                """INSERT INTO users (email, password_hash, role, society_id, name, login_method, created_by)
                   VALUES (%s, %s, %s, %s, %s, 'password', %s)
                   RETURNING id""",
                ((email or "").strip().lower(), password_hash, role, society_id, name, created_by), fetch_one=True
            )
            if result:
                return User.get(result['id'])
        except Exception as e:  # noqa: BLE001
            print(f"Error creating user: {e}")
        return None
    
    def get_id(self):
        return str(self.id)
    
    def is_master_admin(self):
        # self.role is already the RESOLVED role (User.get runs it through
        # _resolve_role), so the only correct test is "did that derivation
        # produce the virtual platform role". This used to also return True for
        # `role == 'admin' and society_id is None` — which is exactly the case
        # the derivation deliberately does NOT promote (flag missing). That
        # clause granted a society-less admin platform-wide data, contradicting
        # roles.resolve_role() and routes/auth.py. Compare through
        # roles.MASTER_ROLE so the vocabulary stays in one module.
        from app.security.roles import MASTER_ROLE
        return self.role == MASTER_ROLE
    
    def is_admin(self):
        return self.role == 'admin' and self.society_id is not None
    
    def is_apartment_owner(self):
        return self.role == 'apartment'
    
    def is_vendor(self):
        return self.role == 'vendor'
    
    def is_security(self):
        return self.role == 'security'
    
    def to_dict(self):
        return {
            'id': self.id,
            'email': self.email,
            'role': self.role,
            'society_id': self.society_id,
            'linked_id': self.linked_id,
            'name': self.name,
            'is_master_admin': self.is_master_admin()
        }