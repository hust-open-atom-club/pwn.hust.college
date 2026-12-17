import datetime
import sys
import traceback
import sqlalchemy
import subprocess
import tempfile
import logging
import pathlib
import shutil
import docker
import pathlib
import yaml
import os
import re

from ...utils.awards import update_awards
from flask import request
from flask_restx import Namespace, Resource
from sqlalchemy.exc import IntegrityError
from sqlalchemy.sql import and_, or_
from CTFd.models import db, Solves, Challenges
from CTFd.cache import cache
from CTFd.utils.decorators import authed_only, admins_only
from CTFd.utils.user import get_current_user, is_admin, get_ip
from CTFd.utils.modes import get_model
from CTFd.utils.security.sanitize import sanitize_html
from CTFd.models import db, Users, Challenges, Solves

from ...models import (
    Dojos, DojoMembers, DojoAdmins, DojoUsers, Emojis,
    DojoModules, DojoChallenges, DojoResources, import_locked,
)
from ...utils.dojo import dojo_accessible, dojo_clone, dojo_from_dir, dojo_from_spec, dojo_route, dojo_admins_only


dojo_namespace = Namespace(
    "dojo", description="Endpoint to manage dojos"
)

def create_dojo_yml(user, spec):
    DOJO_EXISTS = "This repository already exists as a dojo"
    try:
        dojo = dojo_from_spec(spec)
        dojo.admins = [DojoAdmins(user=user)]

        db.session.add(dojo)
        db.session.commit()
    except IntegrityError as e:
        return {"success": False, "error": DOJO_EXISTS}, 400

    except AssertionError as e:
        return {"success": False, "error": str(e)}, 400

    except Exception:
        print("ERROR: Dojo from spec failed", file=sys.stderr, flush=True)
        traceback.print_exc(file=sys.stderr)
        return {"success": False, "error": "Dojo creation failed"}, 400

    return {"success": True, "dojo": dojo.reference_id}, 200

def create_dojo(user, repository_type, repository, public_key, private_key):
    DOJO_EXISTS = "This repository already exists as a dojo"

    try:
        repository_re = r"[\w\-]+/[\w\-]+"
        assert re.fullmatch(repository_re, repository), f"Invalid repository, expected format: {repository_re}"

        assert not Dojos.query.filter_by(repository=repository).first(), DOJO_EXISTS

        dojo_dir = dojo_clone(repository_type, repository, private_key)
        dojo_path = pathlib.Path(dojo_dir.name)

        dojo = dojo_from_dir(dojo_path)
        dojo.repository_type = repository_type
        dojo.repository = repository
        dojo.public_key = public_key
        dojo.private_key = private_key
        dojo.admins = [DojoAdmins(user=user)]

        db.session.add(dojo)
        db.session.commit()

        dojo.path.parent.mkdir(exist_ok=True)
        dojo_path.rename(dojo.path)
        dojo_path.mkdir()  # TODO: ignore_cleanup_errors=True

    except subprocess.CalledProcessError as e:
        print(f"ERROR: Dojo failed to clone for {repository}", file=sys.stderr, flush=True)
        traceback.print_exc(file=sys.stderr)
        print(str(e.stderr), file=sys.stderr, flush=True)
        deploy_url = f"https://{repository_type}.com/{repository}/settings/keys"
        return {"success": False, "error": "Failed to clone: add a deploy key", "deploy_url": deploy_url}, 400

    except IntegrityError as e:
        return {"success": False, "error": DOJO_EXISTS}, 400

    except AssertionError as e:
        return {"success": False, "error": str(e)}, 400

    except Exception:
        print(f"ERROR: Dojo failed for {repository}", file=sys.stderr, flush=True)
        traceback.print_exc(file=sys.stderr)
        return {"success": False, "error": "Dojo creation failed"}, 400

    return {"success": True, "dojo": dojo.reference_id}, 200

@dojo_namespace.route("/<dojo>/prune-awards")
class PruneAwards(Resource):
    @authed_only
    @dojo_route
    @dojo_admins_only
    def post(self, dojo):
        all_completions = set(user for user,_ in dojo.completions())
        num_pruned = 0
        for award in Emojis.query.where(Emojis.category==dojo.hex_dojo_id):
            if award.user not in all_completions:
                num_pruned += 1
                db.session.delete(award)
        db.session.commit()
        return {"success": True, "pruned_awards": num_pruned}

@dojo_namespace.route("/<dojo>/update-award")
class UpdateAward(Resource):
    @authed_only
    @dojo_route
    @dojo_admins_only
    def get(self, dojo):
        users = Users.query.all()
        for user in users:
            if dojo.completed(user):
                update_awards(user, dojo.challenges[-1].challenge)
        return {"success": True}

@dojo_namespace.route("/<dojo>/promote-dojo")
class PromoteDojo(Resource):
    @admins_only
    @dojo_route
    def post(self, dojo):
        dojo.official = True
        db.session.commit()
        return {"success": True}

@dojo_namespace.route("/<dojo>/promote-admin")
class PromoteAdmin(Resource):
    @authed_only
    @dojo_route
    @dojo_admins_only
    def post(self, dojo):
        data = request.get_json()
        if 'user_id' not in data:
            return {"success": False, "error": "User not specified."}, 400
        new_admin_id = data['user_id']
        u = DojoUsers.query.filter_by(dojo=dojo, user_id=new_admin_id).first()
        if u:
            u.type = 'admin'
        else:
            return {"success": False, "error": "User is not currently a dojo member."}, 400
        db.session.commit()
        return {"success": True}

@dojo_namespace.route("/create-spec")
class CreateDojoSpec(Resource):
    @admins_only
    def post(self):
        return create_dojo_yml(get_current_user(), yaml.safe_load(request.get_json()["spec"]))

@dojo_namespace.route("/create")
class CreateDojo(Resource):
    @authed_only
    def post(self):
        data = request.get_json()
        user = get_current_user()

        repository_type = data.get("repository_type", "github")
        repository = data.get("repository", "")
        public_key = data.get("public_key", "")
        private_key = data.get("private_key", "").replace("\r\n", "\n")

        key = f"rl:{get_ip()}:{request.endpoint}"
        timeout = int(datetime.timedelta(days=1).total_seconds())

        if not is_admin() and cache.get(key) is not None:
            return {"success": False, "error": "You can only create 1 dojo per day."}, 429

        result = create_dojo(user, repository_type, repository, public_key, private_key)
        if result[0]["success"]:
            cache.set(key, 1, timeout=timeout)

        return result

@dojo_namespace.route("/<dojo>/modules")
class GetDojoModules(Resource):
    @dojo_route
    def get(self, dojo):
        query = DojoModules.query.filter_by(dojo=dojo)
        if dojo.is_locked():
            return {"success": True, "modules": []}

        if not dojo.is_admin():
            # Module schedules are stored on their challenges and resources.
            query = query.filter(or_(
                DojoModules.challenges.any(DojoChallenges.visible()),
                DojoModules.resources.any(DojoResources.visible),
            ))

        modules = [
            dict(id=module.id,
                 module_index=module.module_index,
                 name=module.name,
                 description=module.description)
            for module in query.order_by(DojoModules.module_index)
        ]
        return {"success": True, "modules": modules}


@dojo_namespace.route("/<dojo>/<module>/challenges")
class GetDojoModuleChallenges(Resource):
    @dojo_route
    def get(self, dojo, module):
        user = get_current_user()
        if dojo.is_locked(user):
            return {"success": True, "challenges": []}

        challenges = [
            dict(id=challenge.id,
                 challenge_id=challenge.challenge_id,
                 module_index=challenge.module_index,
                 challenge_index=challenge.challenge_index,
                 name=challenge.name,
                 description=challenge.description)
            for challenge in module.visible_challenges()
            if not import_locked(challenge, user)
        ]
        return {"success": True, "challenges": challenges}
