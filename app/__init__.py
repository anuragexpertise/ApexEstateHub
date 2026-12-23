# app/__init__.py
"""
Flask + Dash application factory for EstateHub.
"""

import posixpath
import logging
import os
import uuid
from pathlib import Path

from flask import Flask, abort, jsonify, request
from flask_cors import CORS
from flask_login import LoginManager, current_user, login_required
from flask_wtf.csrf import CSRFProtect
from werkzeug.exceptions import HTTPException

# ── Patch Dash 2.14.2 IndexError bug (State + ALL pattern matching) ──
# Must be imported before dash.Dash.dispatch is used (i.e. before any
# callback request is handled). See app/dash_patch.py for details.
import app.dash_patch  # noqa: F401  (side effect: patches Dash.dispatch)
from app.auth.token_blacklist import ensure_blacklist_table
from app.security.audit_context import set_actor, clear_actor
from app.security.secret_policy import is_production

log = logging.getLogger(__name__)

login_manager = LoginManager()
csrf = CSRFProtect()


def _cid() -> str:
    """Correlation ID for the current request (set by before_request)."""
    return getattr(request, "correlation_id", "") or str(uuid.uuid4())


def _wants_json() -> bool:
    """True for API/auth calls and XHR/fetch requests, false for a browser
    navigating directly to a page."""
    if request.path.startswith(("/api/", "/auth/")):
        return True
    best = request.accept_mimetypes.best_match(["application/json", "text/html"])
    return best == "application/json" and \
        request.accept_mimetypes[best] > request.accept_mimetypes["text/html"]


_ERROR_PAGE = """<!DOCTYPE html>
<html><head><title>{title}</title>
<style>
body{{font-family:-apple-system,Segoe UI,Roboto,sans-serif;background:#f6f7fb;
     display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}}
.card{{background:#fff;border-radius:12px;padding:40px;max-width:420px;text-align:center;
      box-shadow:0 4px 20px rgba(0,0,0,.08)}}
.card h1{{font-size:22px;margin:0 0 10px}}
.card p{{color:#666;margin:0 0 20px}}
.card a{{color:#667eea;text-decoration:none;font-weight:600}}
</style></head>
<body><div class="card"><h1>{title}</h1><p>{message}</p>
<a href="/">Back to EstateHub</a></div></div></body></html>"""


def _register_error_handlers(app: Flask) -> None:
    """
    A previously-uncaught exception anywhere in a Flask view (most often a
    DB/network failure — see database/db_manager.py) returned Flask's bare
    default error page with no JSON body. Any fetch()-based caller (login.html,
    push.js, Dash's own client) that then does response.json() throws a second,
    unrelated error, and the user sees either nothing or a generic "network
    error" that isn't actually accurate. These handlers guarantee every error
    response is JSON for API/fetch callers and a small branded page otherwise,
    and never leaks a stack trace or raw exception text to the user.
    """

    @app.errorhandler(404)
    def _not_found(exc):
        if _wants_json():
            return jsonify({
                "success": False,
                "message": "Not found",
                "correlation_id": _cid(),
            }), 404
        return _ERROR_PAGE.format(
            title="Page not found",
            message="That page doesn't exist or may have moved.",
        ), 404

    @app.errorhandler(403)
    def _forbidden(exc):
        log.warning("Access denied on %s %s", request.method, request.path)
        if _wants_json():
            return jsonify({
                "success": False,
                "message": "You don't have permission to access this resource.",
                "correlation_id": _cid(),
            }), 403
        return _ERROR_PAGE.format(
            title="Access Denied",
            message="You don't have permission to view this page. Contact your administrator if you believe this is an error.",
        ), 403

    @app.errorhandler(500)
    def _server_error(exc):
        log.exception("Unhandled server error on %s %s", request.method, request.path)
        if _wants_json():
            return jsonify({
                "success": False,
                "message": "Something went wrong on our end. Please try again shortly.",
                "correlation_id": _cid(),
            }), 500
        return _ERROR_PAGE.format(
            title="Something went wrong",
            message="We hit an unexpected error. Please try again in a moment.",
        ), 500

    @app.errorhandler(Exception)
    def _unhandled(exc):
        # Any exception not already a recognised HTTP error (e.g. a raw
        # psycopg2.OperationalError bubbling up from a route with no local
        # try/except) lands here instead of crashing the worker with a
        # blank response.
        if isinstance(exc, HTTPException):
            return exc
        log.exception("Unhandled exception on %s %s", request.method, request.path)
        
        # Check for database connection errors specifically
        is_db_error = False
        try:
            import psycopg2
            if isinstance(exc, psycopg2.OperationalError):
                is_db_error = True
        except ImportError:
            pass
        # A torn-down / unavailable connection pool raises RuntimeError, not a
        # psycopg2 error — treat it the same way so users get the 503 DB message.
        if not is_db_error and isinstance(exc, RuntimeError):
            msg = str(exc).lower()
            if "pool unavailable" in msg or "connection pool" in msg:
                is_db_error = True
        
        if is_db_error:
            if _wants_json():
                return jsonify({
                    "success": False,
                    "message": "Database connection temporarily unavailable. Please try again shortly.",
                    "correlation_id": _cid(),
                }), 503
            return _ERROR_PAGE.format(
                title="Database Unreachable",
                message="We lost connection to the database. Please try again in a moment.",
            ), 503

        if _wants_json():
            return jsonify({
                "success": False,
                "message": "Something went wrong on our end. Please try again shortly.",
                "correlation_id": _cid(),
            }), 500
        return _ERROR_PAGE.format(
            title="Something went wrong",
            message="We hit an unexpected error. Please try again in a moment.",
        ), 500


def _ensure_asset_dirs(base: Path):
    for sub in ("default/society", "default/apartment", "default/vendor",
                "default/security", "default/concern", "default/event"):
        (base / sub).mkdir(parents=True, exist_ok=True)


# ── Flask factory ─────────────────────────────────────────────────────────────

def create_app(config_name: str | None = None) -> Flask:
    config_name = config_name or os.getenv("FLASK_CONFIG", "development")

    app = Flask(
        __name__,
        static_folder=os.path.join(os.path.dirname(__file__), "static"),
        static_url_path="/static",
    )

    # Config
    from app.config import config as config_map
    app.config.from_object(config_map[config_name])

    # Production must never silently fall back to SQLite. Refuse to start if no
    # real database (DATABASE_URL or PG* vars) is configured.
    if is_production() and str(app.config.get("SQLALCHEMY_DATABASE_URI", "")).startswith("sqlite"):
        raise RuntimeError(
            "DATABASE_URL (or PGHOST/PGPORT/PGDATABASE/PGUSER/PGPASSWORD) must be set "
            "in production. Refusing to start with a SQLite fallback database."
        )

    # Render terminates TLS and forwards X-Forwarded-*. Trust exactly one proxy
    # hop so request.is_secure, url_for(_external) and remote_addr (rate
    # limiting, audit log) reflect the real client. Set TRUSTED_PROXY_HOPS=0
    # to disable when running without a proxy.
    _hops = int(os.getenv("TRUSTED_PROXY_HOPS", "1"))
    if _hops > 0:
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=_hops, x_proto=_hops, x_host=_hops)

    # Extensions
    login_manager.init_app(app)
    # CORS: the app is same-origin (Dash + Flask). Cross-origin access is
    # opt-in via CORS_ORIGINS (comma-separated); default is no CORS headers.
    _origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
    if _origins:
        CORS(app, origins=_origins, supports_credentials=True)
    # Idempotently create the JWT blacklist table at boot so revoked tokens
    # (logout, rotation) persist across restarts.
    ensure_blacklist_table()
    # CSRF protects state-changing Flask routes (/auth, /api, /push, /esign,
    # ...). Dash endpoints are exempted below in create_dash_app() because the
    # Dash UI is same-origin and its callbacks post to /_dash-update-component;
    # API routes use Bearer tokens (not cookies), so CSRF is not applicable
    # there either.
    csrf.init_app(app)
    _register_error_handlers(app)

    # ── Correlation ID + security headers on every response ──────────────────
    # A correlation ID (client-supplied via X-Correlation-ID, else generated)
    # is attached to every request so error logs and the client-visible
    # correlation ID refer to the same server-side log entry.
    @app.before_request
    def _set_correlation_id():
        request.correlation_id = (
            request.headers.get("X-Correlation-ID") or str(uuid.uuid4())
        )

    @app.before_request
    def _bind_audit_actor():
        """Bind the current request's actor to PostgreSQL session variables
        app.actor_id / app.actor_role so SQL audit triggers capture who acted,
        instead of NULL. Uses the server-side Flask-Login session (never the
        client-editable auth-store)."""
        try:
            from flask_login import current_user
            if current_user and current_user.is_authenticated:
                set_actor(int(current_user.get_id()), getattr(current_user, 'role', None))
            else:
                set_actor(None, None)
        except Exception:
            set_actor(None, None)

    @app.teardown_request
    def _clear_audit_actor(exc=None):
        clear_actor()

    _HSTS = "max-age=31536000; includeSubDomains"          # 1 year
    _CSP = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://unpkg.com; "
        "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://unpkg.com; "
        "img-src 'self' data: https:; "
        "connect-src 'self'; "
        "font-src 'self' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://unpkg.com; "
        "frame-ancestors 'none';"
    )
    @app.after_request
    def _security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Strict-Transport-Security"] = _HSTS
        response.headers["Content-Security-Policy"] = _CSP
        response.headers.setdefault("X-Correlation-ID", getattr(request, "correlation_id", ""))
        return response

    # Offline/local runs: when the database is unreachable at startup, boot in
    # degraded mode instead of crashing. DB-backed requests then return 503 via
    # the registered error handlers. Set ESTATEHUB_FAIL_CLOSED=1 to restore the
    # original crash-on-unreachable-DB behaviour.
    _fail_closed = os.getenv("ESTATEHUB_FAIL_CLOSED", "").strip().lower() in ("1", "true", "yes", "on")
    if not app.config.get('TESTING'):
        from app.services.secret_vault import assert_vault_ready
        try:
            from database.db_manager import db as _vault_db
            assert_vault_ready(_vault_db)
            app.config["DB_AVAILABLE"] = True
        except RuntimeError:
            if _fail_closed:
                raise
            log.warning("Database unreachable at startup — running in OFFLINE/degraded mode")
            app.config["DB_AVAILABLE"] = False
        except Exception as e:                      # database unreachable at import
            if _fail_closed:
                log.error("Database unreachable at startup: %s", e)
                raise RuntimeError(f"Database unavailable at startup: {e}") from e
            if getattr(e, "pgcode", None) == "42P01" or type(e).__name__ == "UndefinedTable":
                log.warning("Database is reachable but its schema is not installed (%s) — running in OFFLINE/degraded mode. "
                            "Install it with: python3 database/migrate.py --seed", str(e).splitlines()[0])
            else:
                log.warning("Database unreachable at startup — running in OFFLINE/degraded mode: %s", e)
            app.config["DB_AVAILABLE"] = False

    # Initialize background jobs
    if not app.config.get('TESTING') and os.environ.get('WERKZEUG_RUN_MAIN') != 'true':
        try:
            from app.services.scheduler import init_scheduler
            init_scheduler()
        except Exception as e:  # noqa: BLE001
            log.error(f"Failed to initialize scheduler: {e}")

    # Asset dirs
    assets_path = Path(__file__).parent / "assets"
    _ensure_asset_dirs(assets_path)
    from flask import send_from_directory

    from app.services import object_store
    object_store.init_app(app)

    def _is_login_branding(filename: str) -> bool:
        society, _, _name = filename.partition("/")
        if not society.isdigit():
            return False
        try:
            from app.dash_apps.drilldown.renderers import get_image_url
            from database.db_manager import db
            row = db._execute("SELECT logo, login_background FROM societies WHERE id = %s",
                              (int(society),), fetch_one=True) or {}
        except Exception:  # noqa: BLE001  (unknown means private)
            log.exception("login branding lookup failed")
            return False
        requested = f"/assets/{filename}"
        return any(get_image_url(row.get(column), None, "society", int(society)) == requested
                   for column in ("logo", "login_background"))

    @app.route("/assets/<path:filename>")
    def serve_asset(filename):
        # Login step 2 shows the chosen society's logo and background before anyone has signed in, so those two
        # files (exactly the ones the societies row names) are public. Every other asset needs a session.
        if not current_user.is_authenticated:
            if _is_login_branding(filename):
                object_store.fetch(filename)
                return send_from_directory(str(assets_path), filename)
            abort(401)
        # G1: Only serve assets belonging to the user's own society.
        # Assets live under app/assets/<society_id>/...; the first segment of
        # the *requested* path (not of the absolute filesystem path) is the
        # society id. default/... and other non-numeric folders are shared.
        # Resolve ".." BEFORE the society check: default/../1/x must be judged as 1/x.
        filename = posixpath.normpath(filename.replace("\\", "/")).lstrip("/")
        if filename == ".." or filename.startswith("../"):
            abort(404)
        first_segment = filename.split("/", 1)[0]
        if first_segment.isdigit():
            same_society = str(getattr(current_user, "society_id", None)) == str(int(first_segment))
            if not same_society and getattr(current_user, "role", None) != "master" and not _is_login_branding(filename):
                abort(403)
        object_store.fetch(filename)
        return send_from_directory(str(assets_path), filename)

    @app.route("/print_doc/<doc_type>")
    @login_required
    def print_doc(doc_type):
        import os

        import markdown
        base_dir = Path(__file__).parent.parent
        if doc_type == "readme":
            file_path = base_dir / "docs" / "ADMIN_QUICKSTART.md"
            title = "EstateHub Instructions"
        elif doc_type == "agreement":
            file_path = base_dir / "database" / "AGREEMENT.md"
            title = "EstateHub Agreement"
        else:
            return "Document not found", 404
            
        content = ""
        if os.path.exists(file_path):
            with open(file_path, "r") as f:
                content = f.read()
                
        # Parse Markdown to HTML
        html_content = markdown.markdown(content)
        
        html_page = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <title>{title}</title>
            <style>
                body {{ font-family: -apple-system, sans-serif; line-height: 1.6; padding: 20px; max-width: 800px; margin: 0 auto; }}
                pre {{ white-space: pre-wrap; font-family: inherit; }}
                @media print {{
                    .no-print {{ display: none; }}
                }}
            </style>
        </head>
        <body onload="window.print()">
            <button class="no-print" onclick="window.print()" style="padding: 10px; margin-bottom: 20px; cursor: pointer;">Print</button>
            <div>{html_content}</div>
        </body>

        </html>
        """
        return html_page

    @app.route("/print_wizard/<path:category>")
    @login_required
    def print_wizard(category):
        """Clean, standalone print view of any Setup Wizard step.

        window.print() on the SPA page also prints the wizard modal (greyed
        backdrop box); this renders the step's content on its own page, like
        /print_doc does for Instructions/Agreement. `state` / `constitution`
        query args carry the not-yet-saved dropdown picks, since the wizard only
        persists them on submit. The society always comes from the session.
        """
        from html import escape as _esc  # noqa: F401

        from flask import request

        from app.dash_apps.pages.setup_wizard import (
            CATEGORIES,
            render_category_content,
            step_label,
        )
        from app.dash_apps.print_render import component_to_html, render_print_page
        from app.security.audit_context import get_current_society_id

        # Normalise for case-insensitive lookup
        cat_key = category
        if cat_key.lower() == "review":
            cat_key = "Review"
        if cat_key not in CATEGORIES:
            return "Category not found", 404
        state = (request.args.get("state") or "").strip()[:64] or None
        constitution = (request.args.get("constitution") or "").strip()[:32] or None
        try:
            sid = get_current_society_id()
            if cat_key == "Review":
                from app.dash_apps.pages.setup_wizard import render_review
                from app.services import onboarding_service as ob
                draft = ob.load_draft(sid)
                body = component_to_html(render_review(draft, sid))
            else:
                body = component_to_html(render_category_content(
                    cat_key, sid, state, constitution=constitution))
        except Exception as e:  # noqa: BLE001
            log.error("print_wizard failed for %s: %s", cat_key, e)
            return "Unable to render this section for printing.", 500
        return render_print_page(step_label(cat_key), body)

    # Flask-Login
    login_manager.login_view = "auth.login"

    @login_manager.user_loader
    def load_user(user_id):
        from app.models.user import User
        from app.security.portals import session_portal
        # An office-bearer owner has an Owner and an Admin portal; the session remembers which one is open.
        return User.get(int(user_id), portal=session_portal())

    # Blueprints
    try:
        from app.routes.api import api_bp
        from app.routes.auth import auth_bp
        from app.routes.presumed_visitor import presumed_bp
        from app.routes.push_routes import push_bp
        from app.routes.scan import scan_bp
        from app.routes.sse import sse_bp
        from app.routes.web import web_bp
        app.register_blueprint(auth_bp, url_prefix="/auth")
        app.register_blueprint(api_bp,  url_prefix="/api")
        app.register_blueprint(web_bp)
        app.register_blueprint(scan_bp)
        csrf.exempt(scan_bp)
        app.register_blueprint(push_bp)
        csrf.exempt(push_bp)          # push.js sends a Bearer access token, no CSRF token; every write route checks it
        app.register_blueprint(sse_bp)
        app.register_blueprint(presumed_bp)
        from app.routes.verify import verify_bp
        app.register_blueprint(verify_bp)
        from app.routes.esign_routes import esign_bp
        app.register_blueprint(esign_bp, url_prefix="/api")
        from app.routes.evidence_routes import evidence_bp
        app.register_blueprint(evidence_bp)
        from app.routes.document_routes import documents_bp
        app.register_blueprint(documents_bp)
        from app.routes.concern_resolution_routes import concern_resolution_bp
        app.register_blueprint(concern_resolution_bp)
        from app.routes.attendance_routes import attendance_bp
        app.register_blueprint(attendance_bp)
        from app.routes.cron_routes import cron_bp
        app.register_blueprint(cron_bp)
        csrf.exempt(cron_bp)          # no cookies: the Bearer CRON_SECRET is the check
        log.info("Blueprints registered ✓")
    except Exception as exc:  # noqa: BLE001
        log.warning("Blueprint registration partial: %s", exc)

    return app


# ── Dash factory ──────────────────────────────────────────────────────────────

def create_dash_app(flask_app: Flask):
    from app.dash_apps import create_dash_app as _make_dash
    dash_app = _make_dash(flask_app)
    # Exempt Dash's own endpoints from CSRF: Dash posts to
    # /_dash-update-component from the same origin, and API routes use Bearer
    # tokens (not cookies), so CSRF is not applicable to them. Everything else
    # under /auth, /api, /push, /esign remains CSRF-protected.
    for _ep, _vf in list(flask_app.view_functions.items()):
        if 'dash' in _ep or _ep.startswith('_dash'):
            csrf.exempt(_vf)
    return dash_app
