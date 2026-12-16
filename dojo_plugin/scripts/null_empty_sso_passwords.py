"""One-off: give legacy SSO accounts a NULL (unusable) local password.

Accounts created by register_sso before the fix were stored with the hash of
an empty string, which CTFd accepts as a login password. Run once inside the
ctfd container after deploying:

    docker exec ctfd python /opt/CTFd/CTFd/plugins/dojo_plugin/scripts/null_empty_sso_passwords.py
"""
import os
import sys

# The container's default `python` does not use CTFd's virtualenv (setuptools/
# distutils are only available there), so re-exec with the venv interpreter.
VENV_PYTHON = "/opt/venv/bin/python"
if os.path.exists(VENV_PYTHON) and sys.prefix != "/opt/venv":
    os.execv(VENV_PYTHON, [VENV_PYTHON] + sys.argv)

CTFD_ROOT = "/opt/CTFd"
if os.path.isdir(CTFD_ROOT) and CTFD_ROOT not in sys.path:
    sys.path.insert(0, CTFD_ROOT)

from CTFd import create_app
from CTFd.models import Users, db
from CTFd.utils.crypto import verify_password


def main():
    app = create_app()
    with app.app_context():
        updated = 0
        users = Users.query.filter(
            Users.oauth_id.isnot(None), Users.password.isnot(None)
        ).all()
        for user in users:
            if user.password and verify_password("", user.password):
                db.session.execute(
                    Users.__table__.update()
                    .where(Users.id == user.id)
                    .values(password=None)
                )
                updated += 1
        db.session.commit()
        print(f"Cleared empty-password hashes for {updated} SSO account(s)")


if __name__ == "__main__":
    main()
