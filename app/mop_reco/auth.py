"""Who may open the application: users, passwords, sessions and the audit trail (2026-11-23).

Pure engine - no Streamlit (CLAUDE.md 8). The page gate and the Users page (app/auth_gate.py, app/pages/9_Users.py)
are a thin view over this module.

Rules this module holds:
  * Passwords are never stored. Only a salted scrypt hash is (standard library, no new dependency).
  * A wrong username and a wrong password give the SAME answer, so the screen never tells a stranger which usernames exist.
  * After `max_failed_attempts` wrong passwords in a row the account is locked for `lockout_minutes`. An administrator can
    unlock it at once (Users page, or scripts/manage_users.py on the server).
  * A browser holds only a random session token. The database holds only its SHA-256, so a copy of the database cannot be
    used to sign in as anyone. A session ends after `idle_minutes` without use or `absolute_hours` in all, when the user signs
    out, is deactivated or changes / has their password reset.
  * The last active administrator can never be deactivated or demoted (nobody could then manage users).
  * Every sign-in, failure, lock-out, sign-out, password change and user change is appended to `auth_events`. Nothing is
    updated or deleted there (CLAUDE.md rule 4).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import func

from .db import AppSession, AppUser, AuthEvent, PasswordCode

ROLES = ("admin", "user", "viewer")
ROLE_LABELS = {"admin": "Administrator", "user": "Operator", "viewer": "Viewer (look only)"}
# The screens a person can be given (2026-12-08). "users" is never ticked: only an administrator opens it. NULL screens on a user = all of these.
SCREENS = ("summary", "tasks", "cash", "float", "cms", "exceptions", "uploads", "masters", "matching", "refunds", "runs")
SCREEN_LABELS = {"summary": "Summary", "tasks": "Store Task", "cash": "Cash Position", "float": "Float", "cms": "CMS Review", "exceptions": "Exceptions",
                 "uploads": "Upload", "masters": "Masters", "matching": "Matching", "refunds": "Refunds", "runs": "Runs"}

DEFAULTS = {
    "min_password_length": 10,
    "max_failed_attempts": 5,
    "lockout_minutes": 15,
    "idle_minutes": 120,
    "absolute_hours": 12,
    "touch_seconds": 60,        # last_seen is written at most this often
    "code_minutes": 10,         # a password-change code works for this long, once
    "code_max_attempts": 5,     # wrong guesses before a code is dead
    "code_resend_seconds": 60,  # the next code cannot be asked for sooner than this
    "code_max_per_hour": 5,     # codes sent for one account in an hour
    "email_domains": ["citykartstores.com", "citykart.org"],     # a username that is an email address must end in one of these
}

# scrypt cost: 2**15 memory-hard. About 50 ms per check on a server - nothing for a person, expensive for a guesser.
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 15, 8, 1
_USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,39}$")


def settings(config_raw: Optional[dict] = None) -> dict:
    """The auth settings: the defaults above, overridden by config.yaml's `auth:` block."""
    out = dict(DEFAULTS)
    out.update({k: v for k, v in ((config_raw or {}).get("auth") or {}).items() if k in DEFAULTS})
    return out


def auth_disabled() -> bool:
    """MOP_AUTH=off switches the login off for development and tests ONLY. It is refused in production
    (MOP_REQUIRE_POSTGRES=1), so a stray variable cannot open the live application."""
    if os.environ.get("MOP_AUTH", "").strip().lower() != "off":
        return False
    if os.environ.get("MOP_REQUIRE_POSTGRES") == "1":
        return False
    return True


class AuthError(ValueError):
    """A request that cannot be done, with a reason fit to show a person."""


# --- passwords ---------------------------------------------------------------------------------------------------

def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, maxmem=2 ** 26, dklen=32)
    return "scrypt${}${}${}${}${}".format(_SCRYPT_N, _SCRYPT_R, _SCRYPT_P,
                                          base64.b64encode(salt).decode(), base64.b64encode(digest).decode())


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, hash_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        salt, want = base64.b64decode(salt_b64), base64.b64decode(hash_b64)
        got = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=int(n), r=int(r), p=int(p), maxmem=2 ** 26, dklen=len(want))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, want)


_DUMMY_HASH: Optional[str] = None


def _dummy_hash() -> str:
    """A valid hash of a throw-away value, made once per process, that an unknown username is checked against."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password(base64.b64encode(os.urandom(12)).decode())
    return _DUMMY_HASH


def password_problems(password: str, username: str = "", cfg: Optional[dict] = None) -> list:
    """Why a password is not acceptable (empty list = fine)."""
    cfg = cfg or DEFAULTS
    out = []
    if len(password) < int(cfg["min_password_length"]):
        out.append(f"at least {cfg['min_password_length']} characters")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        out.append("at least one letter and one digit")
    if username and username.lower() in password.lower():
        out.append("must not contain the username")
    return out


def _check_password(password: str, username: str, cfg: dict):
    problems = password_problems(password, username, cfg)
    if problems:
        raise AuthError("The password needs " + "; ".join(problems) + ".")


# --- audit -------------------------------------------------------------------------------------------------------

def log_event(session, event: str, username: str = "", detail: str = "", ip: str = "", commit: bool = True):
    session.add(AuthEvent(at=datetime.now(), username=(username or "")[:80], event=event, detail=(detail or "")[:500],
                          ip=(ip or "")[:64]))
    if commit:
        session.commit()


# --- users -------------------------------------------------------------------------------------------------------

def normalise_username(username: str) -> str:
    return (username or "").strip().lower()


def get_user(session, username: str) -> Optional[AppUser]:
    return session.query(AppUser).filter(AppUser.username == normalise_username(username)).one_or_none()


def _active_admins(session) -> int:
    return session.query(func.count(AppUser.id)).filter(AppUser.role == "admin", AppUser.active.is_(True)).scalar() or 0


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def clean_email(email: Optional[str]) -> Optional[str]:
    """An email as typed, with every space removed ('Banking@citykartstores .com' -> 'banking@citykartstores.com'), lower-case."""
    e = re.sub(r"\s+", "", email or "").lower()
    if not e:
        return None
    if not _EMAIL_RE.match(e):
        raise AuthError(f"'{email}' is not a valid email address.")
    return e


def create_user(session, username: str, display_name: str, role: str, password: str, by: str,
                must_change: bool = True, cfg: Optional[dict] = None, email: Optional[str] = None,
                require_code: bool = False, screens=None) -> AppUser:
    """A username is either the old kind (3-40 characters) or an EMAIL ADDRESS on one of `email_domains` (2026-12-08: people sign in with
    their official email). An email-address username is also the account's mailbox."""
    cfg = cfg or DEFAULTS
    username, display_name = (username or "").strip(), (display_name or "").strip()
    if "@" in username:
        username = clean_email(username)
        domain = username.rsplit("@", 1)[1]
        allowed = [d.lower() for d in cfg.get("email_domains", DEFAULTS["email_domains"])]
        if domain not in allowed:
            raise AuthError("The email must end in " + " or ".join("@" + d for d in allowed) + ".")
        email = email or username
    else:
        username = normalise_username(username)
        if not _USERNAME_RE.match(username):
            raise AuthError("The username must be 3-40 characters (lower-case letters, digits, dot, dash or underscore), or an official email address.")
    email = clean_email(email)
    if require_code and not email:
        raise AuthError("An email address is needed to require the emailed code.")
    if not display_name:
        raise AuthError("A name is required (it is recorded against everything the person does).")
    if role not in ROLES:
        raise AuthError(f"The role must be one of: {', '.join(ROLES)}.")
    screens = clean_screens(screens)
    if get_user(session, username):
        raise AuthError(f"The username '{username}' is already taken.")
    clash = session.query(AppUser).filter(func.lower(AppUser.display_name) == display_name.lower()).first()
    if clash:
        raise AuthError(f"The name '{display_name}' is already used by '{clash.username}'. Names are recorded in the audit trail, "
                        "so each must be unique - add a middle initial or the store/department.")
    _check_password(password, username, cfg)
    user = AppUser(username=username, display_name=display_name, role=role, password_hash=hash_password(password),
                   must_change_password=bool(must_change), active=True, failed_attempts=0, created_at=datetime.now(),
                   created_by=by or "", email=email, require_code=bool(require_code),
                   screens=(json.dumps(screens) if screens is not None else None))
    session.add(user)
    log_event(session, "user_created", username, f"role={role}; by {by}" + (f"; email {email}" if email else ""), commit=False)
    session.commit()
    return user


def set_email(session, user_id: int, email: Optional[str], by: str, cfg: Optional[dict] = None, code: Optional[str] = None):
    """Set or clear an account's mailbox. With one set, a password change / reset needs a code sent to it.
    Changing or removing a mailbox that is already on file needs a code sent to the CURRENT one (purpose 'reset'), otherwise an
    administrator could point the account at their own mailbox and then reset the password."""
    cfg = cfg or DEFAULTS
    user = session.get(AppUser, user_id)
    if user is None:
        raise AuthError("No such user.")
    new = clean_email(email)
    if needs_code(user) and new != user.email:
        _consume_code(session, user, "reset", code or "", cfg)
    user.email = new
    log_event(session, "email_changed", user.username, f"now {user.email or 'none'}; by {by}", commit=False)
    session.commit()


def clean_screens(screens) -> Optional[list]:
    """None = every screen. Otherwise a non-empty list of known screen names, in the application's own order."""
    if screens is None:
        return None
    wanted = [str(x).strip().lower() for x in screens]
    bad = [x for x in wanted if x not in SCREENS]
    if bad:
        raise AuthError("Unknown screen: " + ", ".join(bad) + ".")
    if not wanted:
        raise AuthError("Tick at least one screen - a person with none could sign in and see nothing.")
    return [x for x in SCREENS if x in wanted]


def effective_screens(user: AppUser) -> list:
    """What the person may open. Administrators: everything, including Users. Others: their ticks, or every screen when none are stored."""
    if user.role == "admin":
        return list(SCREENS) + ["users"]
    try:
        stored = json.loads(user.screens) if user.screens else None
    except ValueError:
        stored = None
    if stored is None:
        return list(SCREENS)
    return [x for x in SCREENS if x in stored]


def can_write(user: AppUser) -> bool:
    """A Viewer looks and never changes anything (every write route refuses them)."""
    return user.role != "viewer"


def set_screens(session, user_id: int, screens, by: str):
    user = session.get(AppUser, user_id)
    if user is None:
        raise AuthError("No such user.")
    cleaned = clean_screens(screens)
    user.screens = json.dumps(cleaned) if cleaned is not None else None
    log_event(session, "screens_changed", user.username, ("screens: " + ", ".join(cleaned) if cleaned is not None else "screens: all") + f"; by {by}", commit=False)
    session.commit()


def list_users(session) -> list:
    return session.query(AppUser).order_by(AppUser.username).all()


def set_active(session, user_id: int, active: bool, by: str):
    user = session.get(AppUser, user_id)
    if user is None:
        raise AuthError("No such user.")
    if not active and user.role == "admin" and user.active and _active_admins(session) <= 1:
        raise AuthError("This is the last active administrator - deactivating them would leave nobody able to manage users.")
    user.active = bool(active)
    if not active:
        revoke_user_sessions(session, user.id, commit=False)
    log_event(session, "user_activated" if active else "user_deactivated", user.username, f"by {by}", commit=False)
    session.commit()


def set_role(session, user_id: int, role: str, by: str):
    user = session.get(AppUser, user_id)
    if user is None:
        raise AuthError("No such user.")
    if role not in ROLES:
        raise AuthError(f"The role must be one of: {', '.join(ROLES)}.")
    if user.role == "admin" and role != "admin" and user.active and _active_admins(session) <= 1:
        raise AuthError("This is the last active administrator - demoting them would leave nobody able to manage users.")
    user.role = role
    log_event(session, "role_changed", user.username, f"now {role}; by {by}", commit=False)
    session.commit()


def unlock(session, user_id: int, by: str):
    user = session.get(AppUser, user_id)
    if user is None:
        raise AuthError("No such user.")
    user.failed_attempts, user.locked_until = 0, None
    log_event(session, "user_unlocked", user.username, f"by {by}", commit=False)
    session.commit()


def set_require_code(session, user_id: int, flag: bool, by: str, cfg: Optional[dict] = None, code: Optional[str] = None):
    """Mark / unmark an account as needing the emailed code. Turning it OFF needs a code sent to the mailbox (otherwise an administrator
    could switch it off and then reset the password)."""
    cfg = cfg or DEFAULTS
    user = session.get(AppUser, user_id)
    if user is None:
        raise AuthError("No such user.")
    if flag and not (user.email or "").strip():
        raise AuthError("This account has no email address on file.")
    if not flag and needs_code(user):
        _consume_code(session, user, "reset", code or "", cfg)
    user.require_code = bool(flag)
    log_event(session, "require_code_changed", user.username, f"now {'on' if flag else 'off'}; by {by}", commit=False)
    session.commit()


def mask_email(email: str) -> str:
    local, _, domain = (email or "").partition("@")
    return (local[:2] + "***@" + domain) if local else ""


def _code_digest(code: str, salt: str) -> str:
    return hashlib.sha256((salt + ":" + code).encode("utf-8")).hexdigest()


def needs_code(user: AppUser) -> bool:
    """An account marked `require_code` (and with a mailbox) changes or resets its password only with a code emailed to that mailbox."""
    return bool((user.email or "").strip()) and bool(user.require_code)


def request_password_code(session, user: AppUser, purpose: str, requested_by: str, cfg: Optional[dict] = None,
                          send=None, now: Optional[datetime] = None) -> str:
    """Email a one-time code to the account's mailbox and return the masked address it went to.

    purpose 'change' = the person changing their own password; 'reset' = an administrator setting a temporary one. Either way
    the code goes to the ACCOUNT's mailbox, never to the person asking - an administrator cannot reset it without whoever
    reads that mailbox. A new request ends the earlier unused codes. Limits: one per `code_resend_seconds`, `code_max_per_hour`
    an hour. The code is never stored, logged or returned - only a salted hash is kept."""
    cfg = cfg or DEFAULTS
    now = now or datetime.now()
    if purpose not in ("change", "reset"):
        raise AuthError("Unknown code purpose.")
    if not needs_code(user):
        raise AuthError("This account does not use an emailed code.")
    last = session.query(func.max(PasswordCode.created_at)).filter(PasswordCode.user_id == user.id).scalar()
    if last and (now - last).total_seconds() < int(cfg["code_resend_seconds"]):
        wait = int(cfg["code_resend_seconds"] - (now - last).total_seconds()) + 1
        raise AuthError(f"A code was sent a moment ago. Wait about {wait} second(s) before asking for another.")
    sent_hour = session.query(func.count(PasswordCode.id)).filter(
        PasswordCode.user_id == user.id, PasswordCode.created_at > now - timedelta(hours=1)).scalar() or 0
    if sent_hour >= int(cfg["code_max_per_hour"]):
        raise AuthError("Too many codes were asked for in the last hour. Try again later.")
    if send is None:
        from . import mailer
        send = mailer.send
    code = "".join(secrets.choice("0123456789") for _ in range(6))
    salt = secrets.token_hex(8)
    minutes = int(cfg["code_minutes"])
    what = "resetting the password of" if purpose == "reset" else "changing the password of"
    body = (f"Your MOP Reconciliation code is {code}\n\n"
            f"It is for {what} the account '{user.username}' ({user.display_name}) and works for {minutes} minutes, once.\n"
            f"Asked for by: {requested_by or user.display_name}.\n\n"
            "If you did not expect this, do not give the code to anyone and tell the administrator.")
    try:
        send(user.email, "MOP Reconciliation - your password code", body)
    except Exception as exc:  # noqa: BLE001 - mailer.MailError carries a reason fit to show
        log_event(session, "password_code_not_sent", user.username, f"{purpose}; {type(exc).__name__}")
        raise AuthError(str(exc)) from exc
    session.query(PasswordCode).filter(PasswordCode.user_id == user.id, PasswordCode.used.is_(False)).update({"used": True})
    session.add(PasswordCode(user_id=user.id, purpose=purpose, code_hash=salt + "$" + _code_digest(code, salt), sent_to=user.email,
                             requested_by=(requested_by or "")[:80], created_at=now, expires_at=now + timedelta(minutes=minutes)))
    log_event(session, "password_code_sent", user.username, f"{purpose}; to {mask_email(user.email)}; asked by {requested_by}", commit=False)
    session.commit()
    return mask_email(user.email)


def _consume_code(session, user: AppUser, purpose: str, code: str, cfg: dict, now: Optional[datetime] = None):
    """Accept the newest unused code of this purpose, once. Raises AuthError (a person-readable reason) otherwise."""
    now = now or datetime.now()
    code = re.sub(r"\s+", "", code or "")
    row = (session.query(PasswordCode).filter(PasswordCode.user_id == user.id, PasswordCode.purpose == purpose,
                                              PasswordCode.used.is_(False)).order_by(PasswordCode.id.desc()).first())
    if row is None or not code:
        raise AuthError("Enter the code emailed to " + mask_email(user.email) + ". Use 'Send code' to get one.")
    if row.expires_at < now:
        row.used = True
        session.commit()
        raise AuthError("That code has expired. Ask for a new one.")
    salt, _, want = row.code_hash.partition("$")
    if not hmac.compare_digest(_code_digest(code, salt), want):
        row.attempts = (row.attempts or 0) + 1
        if row.attempts >= int(cfg["code_max_attempts"]):
            row.used = True
        log_event(session, "password_code_wrong", user.username, f"{purpose}; {row.attempts} wrong", commit=False)
        session.commit()
        raise AuthError("The code is not correct." + (" That code is now cancelled - ask for a new one." if row.used else ""))
    row.used = True


def admin_reset_password(session, user_id: int, temp_password: str, by: str, cfg: Optional[dict] = None, code: Optional[str] = None):
    """An administrator sets a temporary password; the person must choose their own at the next sign-in.
    An account with a mailbox on file needs the code emailed to that mailbox (request_password_code, purpose 'reset')."""
    cfg = cfg or DEFAULTS
    user = session.get(AppUser, user_id)
    if user is None:
        raise AuthError("No such user.")
    _check_password(temp_password, user.username, cfg)
    if needs_code(user):
        _consume_code(session, user, "reset", code or "", cfg)
    user.password_hash = hash_password(temp_password)
    user.must_change_password = True
    user.failed_attempts, user.locked_until = 0, None
    revoke_user_sessions(session, user.id, commit=False)
    log_event(session, "password_reset", user.username, f"by {by}" + ("; code confirmed" if needs_code(user) else ""), commit=False)
    session.commit()


def change_password(session, user: AppUser, old_password: str, new_password: str, cfg: Optional[dict] = None,
                    keep_token_hash: Optional[str] = None, code: Optional[str] = None):
    """The person changes their own password. Every OTHER session of theirs ends.
    An account with a mailbox on file also needs the code emailed to it (request_password_code, purpose 'change')."""
    cfg = cfg or DEFAULTS
    if not verify_password(old_password, user.password_hash):
        log_event(session, "password_change_failed", user.username, "wrong current password")
        raise AuthError("The current password is not correct.")
    if old_password == new_password:
        raise AuthError("The new password must be different from the current one.")
    _check_password(new_password, user.username, cfg)
    if needs_code(user):
        _consume_code(session, user, "change", code or "", cfg)
    user.password_hash = hash_password(new_password)
    user.must_change_password = False
    revoke_user_sessions(session, user.id, except_token_hash=keep_token_hash, commit=False)
    log_event(session, "password_changed", user.username, "code confirmed" if needs_code(user) else "", commit=False)
    session.commit()


# --- signing in --------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class SignIn:
    user: Optional[AppUser]
    message: str = ""           # fit to show a person; never says which part was wrong


GENERIC_FAILURE = "The username or password is not correct."


def authenticate(session, username: str, password: str, cfg: Optional[dict] = None, ip: str = "",
                 now: Optional[datetime] = None) -> SignIn:
    cfg = cfg or DEFAULTS
    now = now or datetime.now()
    user = get_user(session, username)
    if user is None:
        # Spend the same time as a real check so the response time does not reveal whether the username exists. One scrypt run, exactly
        # as a real account costs: the dummy hash is made once, not on every attempt (making it each time cost TWO runs - audit S-1).
        verify_password(password, _dummy_hash())
        log_event(session, "login_failed", normalise_username(username), "unknown username", ip)
        return SignIn(None, GENERIC_FAILURE)
    if user.locked_until and user.locked_until > now:
        minutes = int((user.locked_until - now).total_seconds() // 60) + 1
        log_event(session, "login_blocked", user.username, "account locked", ip)
        return SignIn(None, f"This account is locked after too many wrong passwords. Try again in about {minutes} minute(s), "
                            "or ask an administrator to unlock it.")
    ok = verify_password(password, user.password_hash)
    if not ok:
        user.failed_attempts = (user.failed_attempts or 0) + 1
        detail = f"wrong password ({user.failed_attempts} in a row)"
        if user.failed_attempts >= int(cfg["max_failed_attempts"]):
            user.locked_until = now + timedelta(minutes=int(cfg["lockout_minutes"]))
            user.failed_attempts = 0
            detail += f"; locked for {cfg['lockout_minutes']} minutes"
        log_event(session, "login_failed", user.username, detail, ip)
        return SignIn(None, GENERIC_FAILURE)
    if not user.active:
        log_event(session, "login_blocked", user.username, "account deactivated", ip)
        return SignIn(None, "This account has been deactivated. Ask an administrator.")
    user.failed_attempts, user.locked_until, user.last_login_at = 0, None, now
    log_event(session, "login_ok", user.username, "", ip)
    return SignIn(user, "")


# --- sessions ----------------------------------------------------------------------------------------------------

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(session, user: AppUser, cfg: Optional[dict] = None, ip: str = "", now: Optional[datetime] = None) -> str:
    """Returns the raw token (given to the browser once, never stored)."""
    cfg = cfg or DEFAULTS
    now = now or datetime.now()
    token = secrets.token_urlsafe(32)
    session.add(AppSession(token_hash=_token_hash(token), user_id=user.id, created_at=now, last_seen_at=now,
                           expires_at=now + timedelta(hours=float(cfg["absolute_hours"])), revoked=False, ip=(ip or "")[:64]))
    session.commit()
    return token


def resolve_session(session, token: str, cfg: Optional[dict] = None, now: Optional[datetime] = None) -> Optional[AppUser]:
    """The signed-in user for a token, or None when it is unknown, ended, expired, idle too long or the user is deactivated."""
    cfg = cfg or DEFAULTS
    now = now or datetime.now()
    if not token:
        return None
    row = session.query(AppSession).filter(AppSession.token_hash == _token_hash(token)).one_or_none()
    if row is None or row.revoked or row.expires_at <= now:
        return None
    if now - row.last_seen_at > timedelta(minutes=float(cfg["idle_minutes"])):
        row.revoked = True
        session.commit()
        return None
    user = session.get(AppUser, row.user_id)
    if user is None or not user.active:
        return None
    if (now - row.last_seen_at).total_seconds() >= float(cfg["touch_seconds"]):
        row.last_seen_at = now
        session.commit()
    return user


def end_session(session, token: str, by_username: str = "", ip: str = ""):
    row = session.query(AppSession).filter(AppSession.token_hash == _token_hash(token or "")).one_or_none()
    if row is not None and not row.revoked:
        row.revoked = True
        log_event(session, "logout", by_username, "", ip, commit=False)
        session.commit()


def revoke_user_sessions(session, user_id: int, except_token_hash: Optional[str] = None, commit: bool = True):
    q = session.query(AppSession).filter(AppSession.user_id == user_id, AppSession.revoked.is_(False))
    if except_token_hash:
        q = q.filter(AppSession.token_hash != except_token_hash)
    for row in q.all():
        row.revoked = True
    if commit:
        session.commit()


def token_hash_of(token: str) -> str:
    return _token_hash(token)


def cookie_max_age_seconds(cfg: Optional[dict] = None) -> int:
    return int(float((cfg or DEFAULTS)["absolute_hours"]) * 3600)


def recent_events(session, limit: int = 200) -> list:
    return session.query(AuthEvent).order_by(AuthEvent.id.desc()).limit(limit).all()
