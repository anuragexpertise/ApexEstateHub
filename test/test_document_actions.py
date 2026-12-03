"""Print / Save as PDF / Email: the signed document spec, the server PDF, the e-mail attachment and the shared callbacks."""
import copy

import dash
import pytest

from app.dash_apps.callbacks import document_actions as da
from app.dash_apps.callbacks import document_actions_callbacks as dac
from app.services import document_delivery as dd
from app.services import document_pdf, document_spec as ds
from app.services import mailer

LH = {"society_name": "Rose Villa CHS", "society_address": "1 Park Rd, Pune", "logo_url": "", "background_url": "",
      "signature_url": "", "secretary_name": "A. Sharma"}


def _spec(**kw):
    base = dict(kind="receipt", title="Receipt #7", filename="Receipt_7", society_id=3, letterhead=LH,
                blocks=[ds.heading("Receipt #7"), ds.note("Provisional"), ds.rows([("Amount", "₹1,200.00"), ("Name", "राम शर्मा")])],
                qr_url="", subject="Receipt #7", stamp={"table": "receipts", "id": 7})
    base.update(kw)
    return ds.new_spec(**base)


@pytest.fixture(autouse=True)
def _session(monkeypatch):
    monkeypatch.setattr("app.services.document_spec.Config.SECRET_KEY", "k" * 32, raising=False)
    state = {"uid": 11, "sid": 3, "role": "apartment"}
    monkeypatch.setattr(dd, "get_current_user_id", lambda: state["uid"])
    monkeypatch.setattr(dd, "get_current_society_id", lambda: state["sid"])
    monkeypatch.setattr(dd, "get_current_user_role", lambda: state["role"])
    dd.reset_rate_limit()
    return state


@pytest.fixture
def state(_session):
    return _session


def test_sign_verify_roundtrip_and_tamper():
    tok = ds.sign_spec(_spec(), 11)
    assert ds.verify_spec(tok, user_id=11, society_id=3)["title"] == "Receipt #7"
    bad = copy.deepcopy(tok)
    bad["spec"]["blocks"][2]["rows"][0][1] = "₹1.00"
    with pytest.raises(ds.SpecError):
        ds.verify_spec(bad, user_id=11, society_id=3)


def test_spec_bound_to_user_and_society():
    tok = ds.sign_spec(_spec(), 11)
    with pytest.raises(ds.SpecError):
        ds.verify_spec(tok, user_id=12, society_id=3)
    with pytest.raises(ds.SpecError):
        ds.verify_spec(tok, user_id=11, society_id=4)
    assert ds.verify_spec(tok, user_id=11, society_id=4, any_society=True)
    with pytest.raises(ds.SpecError):
        ds.verify_spec(None, user_id=11, society_id=3)


def test_text_edit_only_for_admin():
    spec = _spec(blocks=[ds.text("original", editable=True)])
    assert ds.apply_text_edit(spec, "changed", role="apartment")["blocks"][0]["text"] == "original"
    assert ds.apply_text_edit(spec, "changed", role="admin")["blocks"][0]["text"] == "changed"


def test_render_pdf_all_block_kinds():
    spec = _spec(blocks=[ds.heading("Poll: Lift ₹ पानी"), ds.note("muted", tone="muted"), ds.rows([("a", "b")]),
                         ds.text("Title line\nbody ⚠ text", editable=True, title="Title line"),
                         ds.table(["Item", ds.cell("Amt", a="right", b=True)],
                                  [["x", ds.cell("₹5", a="right", c="#c00", bg="#eee")]])],
                 orientation="landscape")
    pdf = document_pdf.render_pdf(spec)
    assert pdf.startswith(b"%PDF") and len(pdf) > 1500


def test_html_to_blocks_keeps_colour_bold_colspan():
    html = ('<h3>Heading</h3><table><tr><th style="text-align:right">Amt</th></tr>'
            '<tr><td colspan="2" style="color:#1e7e34;font-weight:700">9</td></tr></table><p>Note</p>')
    blocks = ds.html_to_blocks(html)
    tbl = next(b for b in blocks if b["k"] == "table")
    c = tbl["rows"][0][0]
    assert c["b"] and c["s"] == 2 and c["c"].lower().startswith("#1e7e34")
    assert document_pdf.render_pdf(_spec(blocks=blocks)).startswith(b"%PDF")


def test_blocked_document_cannot_be_saved_or_emailed():
    tok = ds.sign_spec(_spec(blocked="Poll results are not declared yet."), 11)
    with pytest.raises(dd.DeliveryError, match="not declared"):
        dd.prepare_pdf(tok)


def test_prepare_pdf_rejects_forged_token_and_other_user(state):
    tok = ds.sign_spec(_spec(), 11)
    assert dd.prepare_pdf(tok)[1] == "Receipt_7.pdf"
    state["uid"] = 99
    with pytest.raises(dd.DeliveryError):
        dd.prepare_pdf(tok)


def test_email_sends_pdf_attachment(monkeypatch):
    sent = {}
    monkeypatch.setattr(mailer, "smtp_configured", lambda: True)
    monkeypatch.setattr(mailer, "send_email", lambda to, subj, body, attachments=None: sent.update(to=to, subj=subj, att=attachments) or True)
    res = dd.email_document(ds.sign_spec(_spec(), 11), None, " Owner@Example.com ")
    assert res["sent"] and sent["to"].lower() == "owner@example.com"
    name, data, mime = sent["att"][0]
    assert name == "Receipt_7.pdf" and mime == "application/pdf" and data.startswith(b"%PDF")


def test_email_invalid_address_and_smtp_missing_and_rate_limit(monkeypatch):
    tok = ds.sign_spec(_spec(), 11)
    with pytest.raises(dd.DeliveryError, match="valid e-mail"):
        dd.email_document(tok, None, "not-an-address")
    monkeypatch.setattr(mailer, "smtp_configured", lambda: False)
    res = dd.email_document(tok, None, "a@example.com")
    assert res["sent"] is False and res["pdf"].startswith(b"%PDF")
    monkeypatch.setattr(mailer, "smtp_configured", lambda: True)
    monkeypatch.setattr(mailer, "send_email", lambda *a, **k: True)
    for _ in range(dd.RATE_LIMIT):
        dd.email_document(tok, None, "a@example.com")
    with pytest.raises(dd.DeliveryError, match="Too many"):
        dd.email_document(tok, None, "a@example.com")


def test_email_failure_is_reported(monkeypatch):
    monkeypatch.setattr(mailer, "smtp_configured", lambda: True)
    monkeypatch.setattr(mailer, "send_email", lambda *a, **k: False)
    with pytest.raises(dd.DeliveryError, match="could not be sent"):
        dd.email_document(ds.sign_spec(_spec(), 11), None, "a@example.com")


def test_archive_fallback_to_plain_pdf_when_not_admin_or_archive_fails(state, monkeypatch):
    spec = _spec(kind="noc", blocks=[ds.text("NO OBJECTION CERTIFICATE\nbody", editable=True, title="NO OBJECTION CERTIFICATE")],
                 archive={"kind": "noc", "id": 5})
    tok = ds.sign_spec(spec, 11)
    assert dd.archive_copy(spec, None, "issued") is None          # apartment owner: no archive
    state["role"] = "admin"
    import app.services.document_archive as arch
    monkeypatch.setattr(arch, "archive_noc", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    _s, name, pdf = dd.prepare_pdf(tok, "NO OBJECTION CERTIFICATE\nedited")
    assert name == "Receipt_7.pdf" and pdf.startswith(b"%PDF")


def test_mailer_adds_attachment(monkeypatch):
    captured = {}

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def ehlo(self): pass
        def starttls(self): pass
        def login(self, *a): pass
        def send_message(self, msg): captured["msg"] = msg

    monkeypatch.setattr(mailer.Config, "SMTP_HOST", "smtp.example.com", raising=False)
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    assert mailer.send_email("a@example.com", "S", "B", attachments=[("x.pdf", b"%PDF-1", "application/pdf")])
    parts = list(captured["msg"].iter_attachments())
    assert parts[0].get_filename() == "x.pdf" and parts[0].get_content_type() == "application/pdf"


def test_button_builder_ids_are_uniform():
    for prefix in dac.DOCUMENT_KINDS:
        ids = [b.id for b in da.document_action_buttons(prefix).children]
        assert ids == [f"{prefix}-btn-print", f"{prefix}-btn-pdf", f"{prefix}-btn-email"]


def test_factory_registers_every_kind_without_duplicate_callbacks():
    app = dash.Dash(__name__, suppress_callback_exceptions=True)
    dac.register_document_actions_callbacks(app)
    keys = " ".join(app.callback_map)
    assert "doc-download" in keys and "doc-stamp-sink" in keys
    # 8 kinds x (print, e-mail open, PDF) + 5 stamping kinds + cancel + send
    assert len(app.callback_map) >= 8 * 3 + 5 + 2
