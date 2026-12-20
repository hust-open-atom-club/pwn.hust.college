import re

from flask import request
from flask_restx import Namespace, Resource
from sqlalchemy.exc import IntegrityError
from CTFd.models import db
from CTFd.utils.decorators import authed_only
from CTFd.utils.user import get_current_user

from ...models import SSHKeys


ssh_key_namespace = Namespace(
    "keys", description="Endpoint to manage users' public SSH keys"
)


@ssh_key_namespace.route("")
class UpdateKey(Resource):
    @authed_only
    def post(self):
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return {"success": False, "error": "Invalid JSON payload"}, 400

        key_value = data.get("ssh_key")
        key_re = "ssh-(rsa|ed25519|dss) AAAA[0-9A-Za-z+/]+[=]{0,2}"
        if not isinstance(key_value, str):
            return (
                {
                    "success": False,
                    "error": f"Invalid SSH Key, expected format: {key_re}",
                },
                400,
            )

        key_match = re.match(key_re, key_value.strip())
        if not key_match:
            return (
                {
                    "success": False,
                    "error": f"Invalid SSH Key, expected format: {key_re}",
                },
                400,
            )
        key_value = key_match.group()
        if len(key_value) > 512:
            return {"success": False, "error": "SSH Key is too long"}, 400

        user = get_current_user()

        try:
            key = SSHKeys(user_id=user.id, value=key_value)
            db.session.add(key)
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return (
                {"success": False, "error": "SSH Key already in use"},
                400,
            )

        return {"success": True}

    @authed_only
    def delete(self):
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return {"success": False, "error": "Invalid JSON payload"}, 400

        key_value = data.get("ssh_key")
        if not isinstance(key_value, str) or not key_value:
            return (
                {"success": False, "error": "SSH Key does not exist"},
                400,
            )

        user = get_current_user()

        key = SSHKeys.query.filter_by(user=user, value=key_value).first()
        if not key:
            return (
                {"success": False, "error": "SSH Key does not exist"},
                400,
            )

        db.session.delete(key)
        db.session.commit()

        return {"success": True}
