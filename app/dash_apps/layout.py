# app/dash_apps/layout.py
"""
Exposes serve_layout() — the single function imported by
app/__init__.py  create_dash_app()  and by  app/dash_apps/__init__.py.

All it does is delegate to app_shell.shell_layout() so that both
import paths resolve to the same HTML tree. The layout is built per
request so the user's chosen language (from the eh_lang cookie) flows
into every rendered string.
"""

from flask import request

from app.dash_apps.app_shell import shell_layout
from app.utils.i18n import detect_language


def serve_layout():
    """Return the top-level Dash layout component tree, in the user's language."""
    lang = detect_language()
    return shell_layout(lang=lang)
