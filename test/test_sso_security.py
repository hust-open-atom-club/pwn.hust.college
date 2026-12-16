"""Regression tests for SSO account identifiers and local password login."""
import importlib.util
import random
import re
import string
from pathlib import Path

import pytest
import requests

from utils import HOST, PROTO, db_sql, db_sql_one, get_user_id

# bcrypt-sha256 hash of the empty string (the legacy register_sso password).
EMPTY_PASSWORD_HASH = (
    "$bcrypt-sha256$v=2,t=2b,r=12$3VLsmpudZNHvYtQOLnH.BO$"
    "VXyW/fyqyAHJ3dC.MaMNoR5ykHQvfdq"
)


def _load_account_security():
    path = Path(__file__).resolve().parents[1] / "dojo_plugin/account_security.py"
    spec = importlib.util.spec_from_file_location(
        "dojo_plugin.account_security", path
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _csrf(text):
    match = re.search("'csrfNonce': \"(\\w+)\"", text)
    assert match, "Failed to find CSRF token"
    return match.group(1)


def _register(name, email, password):
    base = f"{PROTO}://{HOST}"
    session = requests.Session()
    page = session.get(base + "/register")
    nonce = _csrf(page.text)
    return session.post(
        base + "/register",
        data={"name": name, "email": email, "password": password, "nonce": nonce},
        allow_redirects=False,
    )


@pytest.mark.parametrize(
    "email,expected",
    [
        ("student@hust.edu.cn", True),
        ("Student@HUST.EDU.CN", True),
        ("student@hust.edu.cn.", True),
        ("student@placeholder.hust.edu.cn", False),
        ("student@example.com", False),
        ("student@hust.edu.cn.evil.com", False),
        ("", False),
    ],
)
def test_is_sso_email(email, expected):
    assert _load_account_security().is_sso_email(email) is expected


@pytest.mark.parametrize(
    "name,expected",
    [
        ("U202412345", True),
        ("m20201234", True),
        ("202412345", True),
        ("T2026001", False),
        ("Hacker-782", False),
        ("alice", False),
    ],
)
def test_looks_like_student_id(name, expected):
    assert _load_account_security().looks_like_student_id(name) is expected


def test_legacy_sso_to_oauth_id():
    mod = _load_account_security()
    assert mod.legacy_sso_to_oauth_id("U202412345") == 202412345
    assert mod.legacy_sso_to_oauth_id("202412345") == 2412345
    assert mod.legacy_sso_to_oauth_id("bad") is None


def test_register_rejects_reserved_identifiers():
    suffix = "".join(random.choices(string.ascii_lowercase, k=8))
    name = f"rx_{suffix}"
    response = _register(name, f"{name}@hust.edu.cn", "password123")
    assert response.status_code == 200
    assert "reserved" in response.text
    assert db_sql_one(f"SELECT COUNT(*) FROM users WHERE name='{name}'") == "0"

    student_id = "U" + "".join(random.choices(string.digits, k=9))
    response = _register(student_id, f"{name}@example.com", "password123")
    assert response.status_code == 200
    assert "reserved" in response.text
    assert db_sql_one(f"SELECT COUNT(*) FROM users WHERE name='{student_id}'") == "0"


def test_empty_password_login_rejected(random_user):
    name, _ = random_user
    uid = get_user_id(name)
    # Simulate an account whose local password hash was created from "".
    db_sql(f"UPDATE users SET password='{EMPTY_PASSWORD_HASH}' WHERE id={uid}")

    base = f"{PROTO}://{HOST}"
    session = requests.Session()
    page = session.get(base + "/login")
    nonce = _csrf(page.text)
    response = session.post(
        base + "/login",
        data={"name": name, "password": "", "nonce": nonce},
        allow_redirects=False,
    )
    assert response.status_code == 200
    me = session.get(base + "/api/v1/users/me", allow_redirects=False)
    assert me.status_code in (302, 403)


def test_profile_update_rejects_reserved_identifiers(random_user):
    name, session = random_user
    base = f"{PROTO}://{HOST}"

    response = session.patch(base + "/api/v1/users/me", json={"email": f"{name}@hust.edu.cn"})
    assert response.status_code == 400
    assert "reserved" in response.text

    student_id = "U" + "".join(random.choices(string.digits, k=9))
    response = session.patch(base + "/api/v1/users/me", json={"name": student_id})
    assert response.status_code == 400
    assert "reserved" in response.text

    response = session.patch(
        base + "/api/v1/users/me",
        json={"email": f"{name}@example.org", "confirm": name},
    )
    assert response.status_code == 200 and response.json()["success"]

    response = session.patch(base + "/api/v1/users/me", json={"name": "nick_" + name[-8:]})
    assert response.status_code == 200 and response.json()["success"]
