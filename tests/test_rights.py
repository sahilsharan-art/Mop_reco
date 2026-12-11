"""Rights: a Viewer role (look only) and per-person screen ticks (CLAUDE.md 6.58). Throw-away database, synthetic users."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from mop_reco import auth
from test_api_v2 import ORIGIN, PASSWORD, login, setup  # noqa: F401  (the fixture and helpers of the API tests)


def _make(factory, username, role="user", screens=None):
    with factory() as s:
        return auth.create_user(s, username, username.split("@")[0].title().replace(".", " ") + " Test", role, PASSWORD, "test",
                                must_change=False, screens=screens).id


def test_effective_screens(setup):
    _, factory = setup
    with factory() as s:
        admin = auth.get_user(s, "demo.admin"); op = auth.get_user(s, "demo.operator")
        assert set(auth.effective_screens(admin)) == set(auth.SCREENS) | {"users"}
        assert set(auth.effective_screens(op)) == set(auth.SCREENS)              # no ticks stored = every screen
        auth.set_screens(s, op.id, ["summary", "cash"], "test")
        assert auth.effective_screens(op) == ["summary", "cash"]
        with pytest.raises(auth.AuthError, match="at least one"):
            auth.set_screens(s, op.id, [], "test")
        with pytest.raises(auth.AuthError, match="Unknown screen"):
            auth.set_screens(s, op.id, ["summary", "payroll"], "test")
        auth.set_screens(s, op.id, None, "test")                                    # back to every screen
        assert set(auth.effective_screens(op)) == set(auth.SCREENS)


def test_viewer_role_is_known_and_can_be_set(setup):
    _, factory = setup
    uid = _make(factory, "cfo@citykart.org", role="viewer")
    with factory() as s:
        assert auth.get_user(s, "cfo@citykart.org").role == "viewer"
        auth.set_role(s, uid, "user", "test"); auth.set_role(s, uid, "viewer", "test")


def test_viewer_can_read_but_never_write(setup):
    c, factory = setup
    _make(factory, "cfo@citykart.org", role="viewer")
    h = login(c, "cfo@citykart.org")
    assert c.get("/api/mop/tasks").status_code == 200
    assert c.get("/api/mop/cash").status_code == 200
    r = c.post("/api/mop/float/remark", headers=h, json={"store": "DEMO-A", "business_date": "2026-01-01", "text": "x"})
    assert r.status_code == 403 and "view-only" in r.json()["detail"].lower()
    r = c.post("/api/mop/tasks/1", headers=h, json={"action": "remark", "text": "x"})
    assert r.status_code == 403
    # the person can still change their own password and sign out
    assert c.post("/api/mop/auth/logout", headers=h).status_code == 200


def test_operator_still_writes(setup):
    c, _ = setup
    h = login(c, "demo.operator")
    assert c.post("/api/mop/tasks/1", headers=h, json={"action": "remark", "text": "x"}).status_code != 403


def test_screen_ticks_limit_what_a_person_can_open(setup):
    c, factory = setup
    _make(factory, "limited@citykart.org", screens=["summary", "cash"])
    login(c, "limited@citykart.org")
    assert c.get("/api/mop/cash").status_code == 200
    r = c.get("/api/mop/tasks")
    assert r.status_code == 403 and "access" in r.json()["detail"].lower()
    assert c.get("/api/mop/float").status_code == 403
    assert c.get("/api/mop/summary").status_code == 200                              # the Summary's own figures
    assert c.get("/api/mop/exceptions").status_code == 403
    assert c.get("/api/mop/uploads").status_code == 403


def test_users_are_admin_only_whatever_the_ticks(setup):
    c, factory = setup
    _make(factory, "limited@citykart.org")
    login(c, "limited@citykart.org")
    assert c.get("/api/mop/users").status_code == 403


def test_me_and_bootstrap_carry_the_screens(setup):
    c, factory = setup
    _make(factory, "limited@citykart.org", role="viewer", screens=["summary", "cash"])
    login(c, "limited@citykart.org")
    me = c.get("/api/mop/auth/me").json()
    user = me.get("user", me)
    assert user["role"] == "viewer" and user["screens"] == ["summary", "cash"]


def test_admin_creates_a_viewer_with_screens_and_edits_them(setup):
    c, factory = setup
    h = login(c, "demo.admin")
    r = c.post("/api/mop/users", headers=h, json={"username": "cfo@citykart.org", "display_name": "Rohit Goyal", "password": "One-time-pass-77",
                                                  "role": "viewer", "screens": ["summary", "tasks", "cash"]})
    assert r.status_code == 200, r.text
    uid = r.json()["id"]
    assert r.json()["role"] == "viewer" and r.json()["screens"] == ["summary", "tasks", "cash"]
    r = c.post(f"/api/mop/users/{uid}", headers=h, json={"action": "set_screens", "screens": ["summary"]})
    assert r.status_code == 200 and r.json()["screens"] == ["summary"]
    r = c.post(f"/api/mop/users/{uid}", headers=h, json={"action": "set_screens", "screens": []})
    assert r.status_code == 422
    r = c.post(f"/api/mop/users/{uid}", headers=h, json={"action": "set_screens", "screens": None})
    assert r.status_code == 200 and "tasks" in r.json()["screens"]
    r = c.post(f"/api/mop/users/{uid}", headers=h, json={"action": "role", "role": "user"})
    assert r.status_code == 200 and r.json()["role"] == "user"
