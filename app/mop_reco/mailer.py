"""Sending one plain-text email (2026-12-08). Used only for the password-change code (auth.request_password_code).

The settings come from the environment (never a file in the project, never the chat):
  MOP_SMTP_HOST, MOP_SMTP_PORT (default 587), MOP_SMTP_SECURITY = starttls (default) | ssl | none,
  MOP_SMTP_USER and MOP_SMTP_PASSWORD (both optional - a relay inside the network may need neither),
  MOP_SMTP_FROM (the sender address; defaults to the user).
On the server the password is stored machine-encrypted by deploy\\set_smtp_secret.ps1, like the ERP and database passwords.

A message body is never logged (it holds a code); a failure is raised as MailError with a reason fit to show a person.
"""
from __future__ import annotations

import logging
import os
import smtplib
import ssl
from email.message import EmailMessage

LOG = logging.getLogger(__name__)


class MailError(RuntimeError):
    """The email could not be sent. The text is safe to show (it never contains the password or the message)."""


def settings() -> dict:
    return {
        "host": os.environ.get("MOP_SMTP_HOST", "").strip(),
        "port": int(os.environ.get("MOP_SMTP_PORT", "587") or 587),
        "security": os.environ.get("MOP_SMTP_SECURITY", "starttls").strip().lower(),
        "user": os.environ.get("MOP_SMTP_USER", "").strip(),
        "password": os.environ.get("MOP_SMTP_PASSWORD", ""),
        "sender": os.environ.get("MOP_SMTP_FROM", "").strip() or os.environ.get("MOP_SMTP_USER", "").strip(),
    }


def configured() -> bool:
    cfg = settings()
    return bool(cfg["host"] and cfg["sender"])


def send(to: str, subject: str, body: str) -> None:
    cfg = settings()
    if not (cfg["host"] and cfg["sender"]):
        raise MailError("Email is not set up on this server (MOP_SMTP_HOST / MOP_SMTP_FROM). Ask the administrator.")
    if cfg["security"] not in ("starttls", "ssl", "none"):
        raise MailError(f"MOP_SMTP_SECURITY must be starttls, ssl or none (it is '{cfg['security']}').")
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = cfg["sender"], to, subject
    msg.set_content(body)
    try:
        if cfg["security"] == "ssl":
            server = smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=30, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(cfg["host"], cfg["port"], timeout=30)
        with server:
            if cfg["security"] == "starttls":
                server.starttls(context=ssl.create_default_context())
            if cfg["user"]:
                server.login(cfg["user"], cfg["password"])
            server.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        LOG.warning("email to %s could not be sent: %s: %s", to, type(exc).__name__, exc)
        raise MailError(f"The email could not be sent ({type(exc).__name__}). Try again, or ask the administrator.") from exc
