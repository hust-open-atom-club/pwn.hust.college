import datetime
import docker
import pytz

from flask import Blueprint, render_template, redirect, abort
from CTFd.models import db, Solves, Challenges, Users
from CTFd.utils.user import get_current_user,is_admin
from CTFd.utils.decorators.visibility import check_challenge_visibility
from CTFd.utils.helpers import get_infos
from CTFd.cache import cache

from ..utils import render_markdown, module_visible, module_challenges_visible, is_dojo_admin
from ..utils.container_time import container_created_at
from ..utils.dojo import dojo_route, get_current_dojo_challenge
from ..models import Dojos, DojoUsers, DojoStudents, import_locked
from ..models.config import DOJO_PREREQUISITES

dojo = Blueprint("pwncollege_dojo", __name__)


@cache.memoize(timeout=60)
def get_stats(dojo):
    docker_client = docker.from_env()
    filters = {
        "name": "user_",
        "label": f"dojo.dojo_id={dojo.reference_id}"
    }
    containers = docker_client.containers.list(filters=filters, ignore_removed=True)

    now = datetime.datetime.now(datetime.timezone.utc)
    active = 0.0
    for container in containers:
        uptime = now - container_created_at(container)
        hours = max(uptime.total_seconds() // 3600, 1)
        active += 1 / hours

    # TODO: users and solves query is slow, so we'll just leave it out for now
    # TODO: we need to index tables for this to be fast
    return {
        "active": int(active),
        "users": "-", # int(dojo.solves().group_by(Solves.user_id).count()),
        "challenges": int(len(dojo.challenges)),
        "solves": "-", # int(dojo.solves().count()),
    }


def render_locked_dojo(dojo, user):
    """The lock page, shared by every view that prerequisites close off."""
    prerequisite_dojos = [
        Dojos.query.filter(Dojos.id == prerequisite).first()
        for prerequisite in DOJO_PREREQUISITES.get(dojo.id, [])
    ]
    return render_template(
        "dojo_error.html",
        prerequisite_dojo_sub=prerequisite_dojos,
        user=user,
        dojo_user=DojoUsers.query.filter_by(dojo=dojo, user=user).first(),
        stats=get_stats(dojo),
        infos=get_infos(),
        dojo_locked=dojo,
    )


@dojo.route("/<dojo>")
@dojo.route("/<dojo>/")
@dojo_route
@check_challenge_visibility
def listing(dojo):
    user = get_current_user()
    if dojo.is_locked(user):
        return render_locked_dojo(dojo, user)

    return render_template(
        "dojo.html",
        dojo=dojo,
        user=user,
        dojo_user=DojoUsers.query.filter_by(dojo=dojo, user=user).first(),
        stats=get_stats(dojo),
        infos=get_infos(),
    )


@dojo.route("/<dojo>/<module>")
@dojo_route
@check_challenge_visibility
def view_module(dojo, module):
    user = get_current_user()
    if dojo.is_locked(user):
        return render_locked_dojo(dojo, user)

    user_solves = set(solve.challenge_id for solve in (
        module.solves(user=user, ignore_visibility=True, ignore_admins=False) if user else []
    ))
    total_solves = dict(module.solves()
                        .group_by(Solves.challenge_id)
                        .with_entities(Solves.challenge_id, db.func.count()))
    current_dojo_challenge = get_current_dojo_challenge()

    student = DojoStudents.query.filter_by(dojo=dojo, user=user).first()
    assessments = []
    if student or dojo.is_admin(user):
        now = datetime.datetime.now(datetime.timezone.utc)
        for assessment in module.assessments:
            date = datetime.datetime.fromisoformat(assessment["date"])
            until = date.astimezone(datetime.timezone.utc) - now
            if until < datetime.timedelta(0):
                continue
            date = str(date)
            until = " ".join(
                f"{count} {unit}{'s' if count != 1 else ''}" for count, unit in zip(
                    (until.days, *divmod(until.seconds // 60, 60)),
                    ("day", "hour", "minute")
                ) if count
            ) or "now"
            assessments.append(dict(
                name=assessment["type"].title(),
                date=date,
                until=until,
            ))

    return render_template(
        "module.html",
        dojo=dojo,
        module=module,
        challenges=[challenge for challenge in module.visible_challenges() if not import_locked(challenge, user)],
        resources=[resource for resource in module.visible_resources() if not import_locked(resource, user)],
        user_solves=user_solves,
        total_solves=total_solves,
        user=user,
        current_dojo_challenge=current_dojo_challenge,
        assessments=assessments,
    )