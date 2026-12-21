"""Run the privacy policy without importing CTFd or connecting to Docker."""
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest


@pytest.fixture
def identity():
    path = Path(__file__).resolve().parents[1] / "dojo_plugin/identity.py"
    spec = importlib.util.spec_from_file_location("dojo_plugin.identity", path)
    module = importlib.util.module_from_spec(spec)
    stubs = {
        "flask": SimpleNamespace(json=json, request=SimpleNamespace(path="")),
        "CTFd.utils": SimpleNamespace(get_config=lambda key: "users"),
        "CTFd.utils.user": SimpleNamespace(is_admin=lambda: False),
        "dojo_plugin.models": SimpleNamespace(UserProfiles=MagicMock()),
    }
    with patch.dict(sys.modules, stubs):
        spec.loader.exec_module(module)
    profile = SimpleNamespace(user_id=7, original_stu_id="U123456789", is_sso=True)
    module.UserProfiles.query.filter.return_value.all.return_value = [profile]
    return module


@pytest.mark.parametrize("role", ["guest", "self", "other", "dojo_admin", "admin"])
def test_only_platform_admin_gets_student_id(identity, role):
    identity.is_admin = lambda: role == "admin"
    user = SimpleNamespace(id=7, name="U123456789")
    suffix = " (U123456789)" if role == "admin" else ""
    assert identity.page_labels([user])[7] == "Hacker-7" + suffix
    user.name = "Ada"
    assert identity.page_labels([user])[7] == "Ada" + suffix
    # Messages and shared rankings must be safe even during an admin request.
    user.name = "u123456789"
    assert identity.public_label(user) == "Hacker-7"


def test_prefixless_student_id_is_masked(identity):
    profile = SimpleNamespace(user_id=7, original_stu_id="U123456789", is_sso=True)
    assert identity.contains_student_id("123456789", profile)
    assert identity.contains_student_id("u123456789", profile)
    assert identity.public_name(7, "123456789", profile) == "Hacker-7"
    assert identity.public_name(7, "Ada", profile) == "Ada"
    numeric_profile = SimpleNamespace(user_id=8, original_stu_id="123456789", is_sso=True)
    assert identity.contains_student_id("U123456789", numeric_profile)


def test_admin_then_member_uses_separate_labels(identity):
    users = [SimpleNamespace(id=7, name="Ada"), SimpleNamespace(id=8, name="missing")]
    identity.is_admin = lambda: True
    assert identity.page_labels(users) == {7: "Ada (U123456789)", 8: "Hacker-8"}
    identity.UserProfiles.query.filter.assert_called_once()
    identity.is_admin = lambda: False
    assert identity.page_labels(users) == {7: "Ada", 8: "Hacker-8"}


@pytest.mark.parametrize("path", ["/hacker/", "/hacker/7", "/dojo/test/admin/activity", "/settings"])
def test_private_responses_cannot_be_cached(identity, path):
    identity.request.path = path
    response = MagicMock(status_code=200, is_json=False)
    identity.protect_account_responses(response)
    assert response.cache_control.no_store is True


def test_registration_and_missing_profiles(identity):
    profile = SimpleNamespace(original_stu_id="Ada", is_sso=False)
    assert identity.public_name(3, "Ada", profile) == "Ada"
    assert identity.public_name(4, "unknown", None) == "Hacker-4"
    assert identity.page_labels([]) == {}
    identity.UserProfiles.query.filter.assert_not_called()


@pytest.mark.parametrize("path,data", [
    ("users", [{"id": 7, "name": "U123456789", "oauth_id": 123456789}]),
    ("users/7", {"id": 7, "name": "U123456789"}),
    ("users/me", {"id": 7, "name": "U123456789", "email": "u123456789@hust.edu.cn"}),
    ("users/me/solves", [{"user": {"id": 7, "name": "U123456789"}}]),
    ("scoreboard", [{"account_id": 7, "name": "U123456789"}]),
    ("scoreboard/top/10", {"1": {"id": 7, "name": "U123456789"}}),
    ("challenges/5/solves", [{"account_id": 7, "name": "U123456789"}]),
])
def test_ctfd_response_redaction(identity, path, data):
    identity.request.path = "/api/v1/" + path
    response = MagicMock(status_code=200, is_json=True)
    response.get_json.return_value = {"success": True, "data": data}
    identity.protect_account_responses(response)
    body = response.set_data.call_args[0][0]
    assert "Hacker-7" in body
    assert "123456789" not in body
    assert response.cache_control.no_store is True


def test_admin_response_is_private(identity):
    identity.request.path = "/api/v1/users/7"
    identity.is_admin = lambda: True
    response = MagicMock(status_code=200, is_json=True)
    response.get_json.return_value = {"data": {"id": 7, "name": "Ada"}}
    identity.protect_account_responses(response)
    response.set_data.assert_not_called()
    assert response.cache_control.no_store is True


def test_team_name_and_unrelated_records_are_untouched(identity):
    member = {"id": 7, "name": "Ada"}
    teams = [{"name": "Team", "members": [member]}]
    assert list(identity.account_rows("/api/v1/scoreboard", teams, True)) == [(member, "id")]
    assert not list(identity.account_rows("/api/v1/users/me/awards", [], False))


def test_notification_label_uses_student_id_suffix(identity):
    assert identity.notification_label(SimpleNamespace(id=7, name="U123456789")) == "Hacker 6789"
    identity.UserProfiles.query.filter.return_value.all.return_value = [
        SimpleNamespace(user_id=8, original_stu_id="202412345", is_sso=True),
        SimpleNamespace(user_id=9, original_stu_id="U2024001234", is_sso=True),
    ]
    assert identity.notification_label(SimpleNamespace(id=8, name="202412345")) == "Hacker 2345"
    assert identity.notification_label(SimpleNamespace(id=9, name="U2024001234")) == "Hacker 1234"


def test_notification_label_falls_back_to_name_suffix(identity):
    identity.UserProfiles.query.filter.return_value.all.return_value = [
        SimpleNamespace(user_id=10, original_stu_id="alice2024", is_sso=False),
    ]
    assert identity.notification_label(SimpleNamespace(id=10, name="alice2024")) == "Hacker 2024"

    identity.UserProfiles.query.filter.return_value.all.return_value = []
    assert identity.notification_label(SimpleNamespace(id=11, name="张三")) == "Hacker 张三"
    assert identity.notification_label(SimpleNamespace(id=12, name="Ada")) == "Hacker Ada"
