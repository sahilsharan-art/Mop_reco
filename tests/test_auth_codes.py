"""The emailed one-time code for a password change / reset (mop_reco/auth.py request_password_code). Throw-away database; mail is faked."""
from __future__ import annotations

import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from mop_reco import auth, mailer
from mop_reco.db import AuthEvent, PasswordCode, get_engine, get_session, init_db

PW = "Correct-horse-9"
CFG = auth.settings({"auth": {"code_resend_seconds": 60, "code_max_per_hour": 3, "code_max_attempts": 3, "code_minutes": 10}})


@pytest.fixture
def session(tmp_path):
    s = get_session(init_db(get_engine(tmp_path / "t.db")))
    yield s
    s.close()


class Outbox:
    def __init__(self):
        self.mail = []

    def __call__(self, to, subject, body):
        self.mail.append((to, subject, body))

    def last_code(self):
        return re.search(r"code is (\d{6})", self.mail[-1][2]).group(1)


def _banking(session):
    return auth.create_user(session, "banking", "BANKING", "admin", PW, "test", must_change=False, cfg=CFG,
                            email="Banking@citykartstores .com", require_code=True)


def test_email_is_cleaned_and_validated(session):
    assert _banking(session).email == "banking@citykartstores.com"
    with pytest.raises(auth.AuthError):
        auth.clean_email("not an email")
    assert auth.clean_email("  ") is None


def test_account_without_email_changes_password_as_before(session):
    u = auth.create_user(session, "plain", "Plain User", "user", PW, "test", must_change=False, cfg=CFG)
    auth.change_password(session, u, PW, "Brand-new-pw-7", CFG)          # no code asked for, none needed
    assert auth.verify_password("Brand-new-pw-7", u.password_hash)
    with pytest.raises(auth.AuthError):
        auth.request_password_code(session, u, "change", "plain", CFG, send=Outbox())


def test_change_needs_the_emailed_code_and_it_works_once(session):
    u, box = _banking(session), Outbox()
    with pytest.raises(auth.AuthError, match="Enter the code"):
        auth.change_password(session, u, PW, "Brand-new-pw-7", CFG)                # no code requested yet
    masked = auth.request_password_code(session, u, "change", "BANKING", CFG, send=box)
    assert masked == "ba***@citykartstores.com"
    assert box.mail[0][0] == "banking@citykartstores.com"                           # goes to the account's mailbox
    code = box.last_code()
    with pytest.raises(auth.AuthError, match="not correct"):
        auth.change_password(session, u, PW, "Brand-new-pw-7", CFG, code="000000" if code != "000000" else "111111")
    assert auth.verify_password(PW, u.password_hash)                                # unchanged by a wrong code
    auth.change_password(session, u, PW, "Brand-new-pw-7", CFG, code=code)
    assert auth.verify_password("Brand-new-pw-7", u.password_hash)
    with pytest.raises(auth.AuthError):                                             # the same code cannot be used again
        auth.change_password(session, u, "Brand-new-pw-7", "Another-new-pw-8", CFG, code=code)


def test_the_code_is_never_stored_or_logged(session):
    u, box = _banking(session), Outbox()
    auth.request_password_code(session, u, "change", "BANKING", CFG, send=box)
    code = box.last_code()
    row = session.query(PasswordCode).one()
    assert code not in row.code_hash
    assert all(code not in (e.detail or "") for e in session.query(AuthEvent))


def test_wrong_guesses_cancel_the_code(session):
    u, box = _banking(session), Outbox()
    auth.request_password_code(session, u, "change", "BANKING", CFG, send=box)
    code = box.last_code()
    bad = "000000" if code != "000000" else "111111"
    for _ in range(3):
        with pytest.raises(auth.AuthError):
            auth.change_password(session, u, PW, "Brand-new-pw-7", CFG, code=bad)
    with pytest.raises(auth.AuthError):                                             # now even the right code is dead
        auth.change_password(session, u, PW, "Brand-new-pw-7", CFG, code=code)


def test_an_expired_code_is_refused(session):
    u, box = _banking(session), Outbox()
    auth.request_password_code(session, u, "change", "BANKING", CFG, send=box, now=datetime.now() - timedelta(minutes=30))
    with pytest.raises(auth.AuthError, match="expired"):
        auth.change_password(session, u, PW, "Brand-new-pw-7", CFG, code=box.last_code())


def test_resend_and_hourly_limits(session):
    u, box = _banking(session), Outbox()
    t0 = datetime.now() - timedelta(minutes=30)
    auth.request_password_code(session, u, "change", "BANKING", CFG, send=box, now=t0)
    with pytest.raises(auth.AuthError, match="moment ago"):
        auth.request_password_code(session, u, "change", "BANKING", CFG, send=box, now=t0 + timedelta(seconds=10))
    auth.request_password_code(session, u, "change", "BANKING", CFG, send=box, now=t0 + timedelta(minutes=1))
    auth.request_password_code(session, u, "change", "BANKING", CFG, send=box, now=t0 + timedelta(minutes=2))
    with pytest.raises(auth.AuthError, match="Too many"):
        auth.request_password_code(session, u, "change", "BANKING", CFG, send=box, now=t0 + timedelta(minutes=3))


def test_a_new_code_cancels_the_earlier_one(session):
    u, box = _banking(session), Outbox()
    t0 = datetime.now() - timedelta(minutes=5)
    auth.request_password_code(session, u, "change", "BANKING", CFG, send=box, now=t0)
    first = box.last_code()
    auth.request_password_code(session, u, "change", "BANKING", CFG, send=box, now=t0 + timedelta(minutes=2))
    second = box.last_code()
    if first != second:
        with pytest.raises(auth.AuthError):
            auth.change_password(session, u, PW, "Brand-new-pw-7", CFG, code=first)
    auth.change_password(session, u, PW, "Brand-new-pw-7", CFG, code=second)


def test_admin_reset_of_an_account_with_email_needs_the_code_from_that_mailbox(session):
    boss = auth.create_user(session, "boss", "Boss Admin", "admin", PW, "test", must_change=False, cfg=CFG)
    u, box = _banking(session), Outbox()
    with pytest.raises(auth.AuthError, match="Enter the code"):
        auth.admin_reset_password(session, u.id, "Temp-pass-4321", boss.display_name, CFG)
    auth.request_password_code(session, u, "reset", boss.display_name, CFG, send=box)
    assert box.mail[0][0] == "banking@citykartstores.com"                           # not to the administrator asking
    auth.admin_reset_password(session, u.id, "Temp-pass-4321", boss.display_name, CFG, code=box.last_code())
    assert u.must_change_password is True
    # a 'change' code cannot be used for a reset
    box2 = Outbox()
    auth.request_password_code(session, u, "change", "BANKING", CFG, send=box2, now=datetime.now() + timedelta(minutes=5))
    with pytest.raises(auth.AuthError):
        auth.admin_reset_password(session, u.id, "Temp-pass-9999", boss.display_name, CFG, code=box2.last_code())


def test_a_mail_failure_is_reported_and_leaves_no_code(session):
    u = _banking(session)

    def broken(to, subject, body):
        raise mailer.MailError("The email could not be sent (SMTPException).")

    with pytest.raises(auth.AuthError, match="could not be sent"):
        auth.request_password_code(session, u, "change", "BANKING", CFG, send=broken)
    assert session.query(PasswordCode).count() == 0


def test_mailer_refuses_when_not_configured(monkeypatch):
    for k in ("MOP_SMTP_HOST", "MOP_SMTP_FROM", "MOP_SMTP_USER"):
        monkeypatch.delenv(k, raising=False)
    assert not mailer.configured()
    with pytest.raises(mailer.MailError, match="not set up"):
        mailer.send("a@b.com", "s", "b")


# --- email as the username, the domain rule, the optional code, and the forgotten-password reset (2026-12-08) ---

def test_username_can_be_an_official_email_and_is_the_mailbox(session):
    u = auth.create_user(session, " Priya.Shah@CityKartStores.com ", "Priya Shah", "user", PW, "admin", must_change=False, cfg=CFG)
    assert u.username == "priya.shah@citykartstores.com" and u.email == u.username
    assert u.require_code is False and not auth.needs_code(u)                    # no code for an ordinary user
    other = auth.create_user(session, "a.b@citykart.org", "A B", "user", PW, "admin", must_change=False, cfg=CFG)
    assert other.username == "a.b@citykart.org"
    assert auth.authenticate(session, "PRIYA.SHAH@citykartstores.com", PW, CFG).user is not None       # signs in with the email, any case


def test_email_username_must_be_on_an_official_domain(session):
    with pytest.raises(auth.AuthError, match="must end in"):
        auth.create_user(session, "someone@gmail.com", "Some One", "user", PW, "admin", must_change=False, cfg=CFG)
    with pytest.raises(auth.AuthError):
        auth.create_user(session, "not-an-email@", "X Y", "user", PW, "admin", must_change=False, cfg=CFG)
    auth.create_user(session, "old_style_name", "Old Style", "user", PW, "admin", must_change=False, cfg=CFG)   # the old kind still works


def test_user_can_change_own_password_without_a_code(session):
    u = auth.create_user(session, "ravi@citykartstores.com", "Ravi K", "user", PW, "admin", must_change=False, cfg=CFG)
    auth.change_password(session, u, PW, "Brand-new-pw-7", CFG)
    assert auth.verify_password("Brand-new-pw-7", u.password_hash)


def test_require_code_can_be_switched_on_but_only_off_with_a_code(session):
    u = auth.create_user(session, "ravi@citykartstores.com", "Ravi K", "user", PW, "admin", must_change=False, cfg=CFG)
    auth.set_require_code(session, u.id, True, "boss", CFG)
    assert auth.needs_code(u)
    with pytest.raises(auth.AuthError, match="Enter the code"):
        auth.set_require_code(session, u.id, False, "boss", CFG)
    box = Outbox()
    auth.request_password_code(session, u, "reset", "boss", CFG, send=box)
    auth.set_require_code(session, u.id, False, "boss", CFG, code=box.last_code())
    assert not auth.needs_code(u)
