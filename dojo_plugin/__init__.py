import sys
import os
import re
import datetime
from email.message import EmailMessage
from email.utils import formatdate
from urllib.parse import urlparse, urlunparse
from flask import Response, request, redirect, render_template
from prometheus_client import make_wsgi_app
from werkzeug.middleware.dispatcher import DispatcherMiddleware
from .prometheus_metrics import (
    init_metrics, before_request, after_request,
    CHALLENGE_SOLVES, USER_REGISTRATIONS, LOGIN_ATTEMPTS
)
from flask.json import JSONEncoder
from itsdangerous.exc import BadSignature
from sqlalchemy import event
from marshmallow_sqlalchemy import field_for
from CTFd.models import db, Challenges, Users
from CTFd.utils.user import get_current_user
from CTFd.plugins import register_admin_plugin_menu_bar
from CTFd.plugins.challenges import CHALLENGE_CLASSES, BaseChallenge
from CTFd.plugins.flags import FLAG_CLASSES, BaseFlag, FlagException

from .models import Dojos, DojoChallenges, Belts, Emojis, UserProfiles
from .identity import contains_student_id, profiles_for, protect_account_responses
from .account_security import is_sso_email, looks_like_student_id
from .config import DOJO_HOST, bootstrap
from .utils import unserialize_user_flag, render_markdown
from .utils.awards import update_awards
from .qq_notify import qq_notify, QQGroup, QQGroupBinding, notify_user_solve
from .pages.dojos import dojos, dojos_override
from .pages.dojo import dojo
from .pages.workspace import workspace
from .pages.desktop import desktop
from .pages.users import users
from .pages.sso_login import sso
from .pages.settings import settings_override
from .pages.course import course
from .pages.belts import belts
from .pages.index import static_html_override
from .pages.kook import kook
from .pages.discord import discord
from .api import api
from .bot_readonly import bot_readonly


class DojoChallenge(BaseChallenge):
    id = "dojo"
    name = "dojo"
    templates = {
        "create": "/plugins/challenges/assets/create.html",
        "update": "/plugins/challenges/assets/update.html",
        "view": "/plugins/challenges/assets/view.html",
    }
    scripts = {
        "create": "/plugins/challenges/assets/create.js",
        "update": "/plugins/challenges/assets/update.js",
        "view": "/plugins/challenges/assets/view.js",
    }
    challenge_model = Challenges

    @classmethod
    def solve(cls, user, team, challenge, request):
        super().solve(user, team, challenge, request)
        try:
            notify_user_solve(user, challenge)
        except Exception:
            from flask import current_app
            current_app.logger.exception('QQ solve notification failed')
        update_awards(user, challenge)
        # 记录挑战解决指标
        CHALLENGE_SOLVES.labels(
            challenge_name=challenge.name,
            category=challenge.category
        ).inc()


class DojoFlag(BaseFlag):
    name = "dojo"

    @staticmethod
    def compare(chal_key_obj, provided):
        current_account_id = get_current_user().account_id
        current_challenge_id = chal_key_obj.challenge_id

        try:
            account_id, challenge_id = unserialize_user_flag(provided)
        except BadSignature:
            return False

        if account_id != current_account_id:
            raise FlagException("This flag is not yours!")

        if challenge_id != current_challenge_id:
            raise FlagException("This flag is not for this challenge!")

        return True


def shell_context_processor():
    import CTFd.models as ctfd_models
    import CTFd.plugins.dojo_plugin.models as dojo_models
    result = dict()
    result.update(ctfd_models.__dict__.items())
    result.update(dojo_models.__dict__.items())
    return result


# TODO: CTFd should include "Date" header
def DatedEmailMessage():
    msg = EmailMessage()
    msg["Date"] = formatdate()
    return msg
import CTFd.utils.email.smtp
CTFd.utils.email.smtp.EmailMessage = DatedEmailMessage


# Patch CTFd to allow users to hide their profiles
import CTFd.schemas.users
CTFd.schemas.users.UserSchema.hidden = field_for(Users, "hidden")
CTFd.schemas.users.UserSchema.views["self"].append("hidden")


def redirect_dojo():
    if "X-Forwarded-For" in request.headers:
        parsed_url = urlparse(request.url)
        if parsed_url.netloc.split(':')[0] != DOJO_HOST:
            netloc = DOJO_HOST
            if ':' in parsed_url.netloc:
                netloc += ':' + parsed_url.netloc.split(':')[1]
            redirect_url = urlunparse((
                parsed_url.scheme,
                netloc,
                parsed_url.path,
                parsed_url.params,
                parsed_url.query,
                parsed_url.fragment,
            ))
            return redirect(redirect_url, code=301)


NAME_PATTERN = re.compile(r"[^\s\x00-\x1f\x7f]{1,32}")


@event.listens_for(Users, "after_insert", propagate=True)
def create_user_profile(mapper, connection, target):
    # every new account gets a row: SSO registration stores the student id,
    # public registration / bulk import store the registration name
    connection.execute(
        UserProfiles.__table__.insert().values(
            user_id=target.id, original_stu_id=target.name,
            is_sso=target.oauth_id is not None
        )
    )


def protect_student_id_and_validate_name():
    try:
        if request.method != "PATCH" or request.path != "/api/v1/users/me":
            return None

        user = get_current_user()
        if user is None:
            return None

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return None

        # strip identity fields: users must not change their student id / sso flag
        data.pop("original_stu_id", None)
        data.pop("is_sso", None)

        # Masked settings fields are intentionally blank until edited.
        blank = [field for field in ("name", "email") if data.get(field) == ""]
        if blank:
            profile = profiles_for([user.id]).get(user.id)
            for field in blank:
                if profile is None or contains_student_id(getattr(user, field), profile):
                    data.pop(field)

        # The hust.edu.cn email domain is reserved for CAS/SSO accounts.
        email = data.get("email")
        if isinstance(email, str) and is_sso_email(email):
            if email.strip().lower() != (user.email or "").strip().lower():
                return "Email addresses in the hust.edu.cn domain are reserved for university SSO accounts.", 400

        # validate name format only when it actually changes
        name = data.get("name")
        if name is not None and name != user.name:
            if looks_like_student_id(name):
                return "This user name is reserved for university accounts.", 400
            if not NAME_PATTERN.fullmatch(name):
                return "Invalid name: must be 1-32 characters with no whitespace or control characters.", 400
        return None
    except Exception:
        # fail open: guard errors must not break profile updates
        return None


def block_empty_password_login():
    if request.method == "POST" and request.path == "/login":
        if not request.form.get("password"):
            return render_template(
                "login.html",
                errors=["Your username or password is incorrect"],
            ), 200
    return None


def guard_registration_identifiers():
    if request.method == "POST" and request.path == "/register":
        errors = []
        if is_sso_email(request.form.get("email", "")):
            errors.append(
                "The hust.edu.cn email domain is reserved for university SSO accounts; "
                "please sign in with the university SSO."
            )
        if looks_like_student_id(request.form.get("name", "")):
            errors.append("This user name is reserved for university accounts.")
        if errors:
            return render_template(
                "register.html",
                errors=errors,
                name=request.form.get("name", ""),
                email=request.form.get("email", ""),
                password=request.form.get("password", ""),
            ), 200
    return None


def load(app):
    db.create_all()

    CHALLENGE_CLASSES["dojo"] = DojoChallenge
    FLAG_CLASSES["dojo"] = DojoFlag

    app.view_functions["views.static_html"] = static_html_override
    app.view_functions["views.settings"] = settings_override
    app.view_functions["challenges.listing"] = dojos_override
    del app.view_functions["scoreboard.listing"]
    del app.view_functions["users.private"]
    del app.view_functions["users.public"]
    del app.view_functions["users.listing"]

    if not app.debug:
        app.before_request(redirect_dojo)
    app.before_request(protect_student_id_and_validate_name)
    app.before_request(block_empty_password_login)
    app.before_request(guard_registration_identifiers)

    app.register_blueprint(dojos)
    app.register_blueprint(dojo)
    app.register_blueprint(workspace)
    app.register_blueprint(desktop)
    app.register_blueprint(sso)
    app.register_blueprint(users)
    app.register_blueprint(course)
    app.register_blueprint(belts)
    app.register_blueprint(kook)
    app.register_blueprint(discord)
    app.register_blueprint(qq_notify)
    app.register_blueprint(api, url_prefix="/pwncollege_api/v1")
    app.register_blueprint(bot_readonly)

    # 初始化 Prometheus 指标
    init_metrics()
    
    # 添加请求监控中间件
    app.before_request(before_request)
    app.after_request(after_request)
    app.after_request(protect_account_responses)
    
    # 添加 Prometheus 指标端点
    app.wsgi_app = DispatcherMiddleware(app.wsgi_app, {
        '/metrics': make_wsgi_app()
    })
    
    app.jinja_env.filters["markdown"] = render_markdown

    register_admin_plugin_menu_bar("Dojos", "/admin/dojos")
    register_admin_plugin_menu_bar("Desktops", "/admin/desktops")
    register_admin_plugin_menu_bar("QQ Notifications", "/admin/qq-notify")

    if os.path.basename(sys.argv[0]) != "manage.py":
        bootstrap()

    app.shell_context_processor(shell_context_processor)
