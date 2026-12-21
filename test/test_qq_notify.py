"""Exercise QQ solve notice formatting without CTFd or a database."""
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest


@pytest.fixture
def modules():
    root = Path(__file__).resolve().parents[1]

    class FakeBlueprint:
        def __init__(self, *args, **kwargs):
            pass

        def route(self, *args, **kwargs):
            def decorator(fn):
                return fn
            return decorator

    class FakeType:
        def __init__(self, *args, **kwargs):
            pass

    fake_db = SimpleNamespace(
        Model=object,
        Column=lambda *a, **k: None,
        ForeignKey=lambda *a, **k: None,
        relationship=lambda *a, **k: None,
        Integer=FakeType, String=FakeType, DateTime=FakeType, Boolean=FakeType,
    )
    base_stubs = {
        "flask": SimpleNamespace(
            Blueprint=FakeBlueprint,
            current_app=SimpleNamespace(_get_current_object=lambda: SimpleNamespace()),
            render_template=lambda *a, **k: "",
            request=SimpleNamespace(get_json=lambda **k: None),
        ),
        "sqlalchemy": SimpleNamespace(),
        "sqlalchemy.exc": SimpleNamespace(IntegrityError=Exception),
        "CTFd": ModuleType("CTFd"),
        "CTFd.models": SimpleNamespace(db=fake_db),
        "CTFd.utils": ModuleType("CTFd.utils"),
        "CTFd.utils.decorators": SimpleNamespace(
            admins_only=lambda fn: fn, authed_only=lambda fn: fn
        ),
        "CTFd.utils.user": SimpleNamespace(get_current_user=lambda: None),
    }

    identity_spec = importlib.util.spec_from_file_location(
        "dojo_plugin.identity", root / "dojo_plugin/identity.py"
    )
    identity_module = importlib.util.module_from_spec(identity_spec)
    identity_stubs = {
        "flask": SimpleNamespace(json=json, request=SimpleNamespace(path="")),
        "CTFd.utils": SimpleNamespace(get_config=lambda key: "users"),
        "CTFd.utils.user": SimpleNamespace(is_admin=lambda: False),
        "dojo_plugin.models": SimpleNamespace(UserProfiles=MagicMock()),
    }
    with patch.dict(sys.modules, {**base_stubs, **identity_stubs}):
        identity_spec.loader.exec_module(identity_module)

    package = ModuleType("dojo_plugin")
    package.__path__ = [str(root / "dojo_plugin")]
    utils_package = ModuleType("dojo_plugin.utils")
    utils_package.__path__ = [str(root / "dojo_plugin/utils")]
    qq_stubs = {
        **base_stubs,
        "dojo_plugin": package,
        "dojo_plugin.identity": identity_module,
        "dojo_plugin.models": SimpleNamespace(DojoChallenges=MagicMock()),
        "dojo_plugin.utils": utils_package,
        "dojo_plugin.utils.dojo": SimpleNamespace(get_current_dojo_challenge=lambda user: None),
    }
    spec = importlib.util.spec_from_file_location(
        "dojo_plugin.qq_notify", root / "dojo_plugin/qq_notify.py"
    )
    qq_module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, qq_stubs):
        spec.loader.exec_module(qq_module)
    return identity_module, qq_module


def test_solve_notice_shows_last_four_student_id_digits(modules):
    identity_module, qq = modules
    identity_module.UserProfiles.query.filter.return_value.all.return_value = [
        SimpleNamespace(user_id=7, original_stu_id="U202412345", is_sso=True),
    ]
    query = MagicMock()
    query.join.return_value.filter.return_value.all.return_value = [
        SimpleNamespace(group_openid="group-openid-123"),
    ]
    qq.QQGroup.query = query
    qq.QQGroup.enabled = SimpleNamespace(is_=lambda value: True)
    qq._solve_details = lambda user, challenge: (
        "Fall 2026 - 系统安全", "Use After Free", "Level 1.1"
    )
    captured = {}

    class Executor:
        def submit(self, fn, openids, content, app):
            captured.update(openids=openids, content=content, app=app)

    qq._executor = Executor()
    qq.notify_user_solve(SimpleNamespace(id=7, name="U202412345", hidden=False), SimpleNamespace(id=1))

    assert captured["openids"] == ("group-openid-123",)
    assert captured["content"] == (
        "🏆 pwn.hust.college 解题播报\n"
        "恭喜 Hacker 2345 成功完成题目！\n"
        "道馆：Fall 2026 - 系统安全\n"
        "模块：Use After Free\n"
        "题目：Level 1.1"
    )
    assert "U202412345" not in captured["content"]


def test_hidden_users_are_not_announced(modules):
    _, qq = modules

    class Executor:
        def submit(self, *args):
            raise AssertionError("hidden users must not trigger a broadcast")

    qq._executor = Executor()
    qq.notify_user_solve(SimpleNamespace(id=7, name="U202412345", hidden=True), SimpleNamespace(id=1))
