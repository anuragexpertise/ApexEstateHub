# app/services/mailer.py
"""
Minimal SMTP sender (plain-text body, optional attachments).

Uses the SMTP_* settings already defined in app/config.py. When SMTP_HOST is
not configured, send_email() returns False and the caller decides what to do
(the password-reset flow logs the token so an operator can relay it).

STARTTLS: the connection is upgraded with STARTTLS when the server offers it.
If it does not, the email is still sent but a WARNING is logged asking the
operator to make STARTTLS available.
"""
import logging
import smtplib
from email.message import EmailMessage

from app.config import Config

log = logging.getLogger(__name__)


def smtp_configured() -> bool:
    return bool(Config.SMTP_HOST)


def _smtp_client(host: str, port: int, timeout: int):
    """
    Pick the right SMTP transport for the port:
      - 465: implicit TLS (SMTP_SSL) — used by Gmail/Yahoo over SSL
      - 587 (default): STARTTLS upgrade on a plain SMTP connection
    """
    if port == 465:
        return smtplib.SMTP_SSL(host, port, timeout=timeout)
    return smtplib.SMTP(host, port, timeout=timeout)


def send_email(to_addr: str, subject: str, body: str, attachments=None) -> bool:
    """
    Send a plain-text email, optionally with attachments. Returns True only if the SMTP server accepted it.

    attachments: an iterable of (filename, data: bytes, mimetype) such as ("Receipt_12.pdf", pdf_bytes, "application/pdf").
    """
    if not smtp_configured() or not to_addr:
        return False
    msg = EmailMessage()
    msg["From"] = Config.SMTP_FROM
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg.set_content(body)
    for filename, data, mimetype in attachments or ():
        maintype, _, subtype = (mimetype or "application/octet-stream").partition("/")
        msg.add_attachment(data, maintype=maintype or "application", subtype=subtype or "octet-stream", filename=filename)
    try:
        with _smtp_client(Config.SMTP_HOST, Config.SMTP_PORT, timeout=15) as smtp:
            smtp.ehlo()
            if Config.SMTP_PORT != 465:
                try:
                    smtp.starttls()
                    smtp.ehlo()
                except smtplib.SMTPNotSupportedError:
                    # The message is still sent (some internal relays have no TLS),
                    # but an operator must know it travelled in clear text.
                    log.warning(
                        "SMTP server %s:%s does not offer STARTTLS, so this email "
                        "(including password-reset tokens and any SMTP login) is sent "
                        "UNENCRYPTED. Please make STARTTLS available on the mail "
                        "server, or point SMTP_HOST at one that supports it.",
                        Config.SMTP_HOST, Config.SMTP_PORT)
            if Config.SMTP_USER:
                try:
                    smtp.login(Config.SMTP_USER, Config.SMTP_PASS)
                except smtplib.SMTPAuthenticationError:
                    log.error(
                        "SMTP login rejected for user %s at %s:%s. For Gmail/Google Workspace, "
                        "use a 16-char App Password (Account -> Security -> 2-Step Verification -> App passwords), "
                        "not your regular account password, and enable 2-Step Verification first.",
                        Config.SMTP_USER, Config.SMTP_HOST, Config.SMTP_PORT)
                    return False
            smtp.send_message(msg)
        return True
    except smtplib.SMTPServerDisconnected as exc:
        log.error(
            "SMTP server %s:%s closed the connection during %s. Common cause: Gmail/Google Workspace rejects a "
            "regular password at LOGIN — use an App Password instead (see the SMTP_AUTH_REJECTED log above). "
            "Underlying: %s",
            Config.SMTP_HOST, Config.SMTP_PORT, "AUTH/SEND", exc)
        return False
    except Exception:
        log.exception("send_email failed (to=%s)", to_addr)
        return False
