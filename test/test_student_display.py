"""HTTP regression for a synthetic SSO profile on the isolated test stack."""
import requests

from utils import HOST, PROTO, db_sql, get_user_id


def test_student_display_permissions(random_user, admin_session):
    name, session = random_user
    uid = get_user_id(name)
    db_sql(f"UPDATE user_profiles SET is_sso=1 WHERE user_id={uid}")
    base = f"{PROTO}://{HOST}"
    try:
        for client, path in [(requests, f"/hacker/{uid}"), (session, "/hacker/")]:
            response = client.get(base + path)
            assert response.status_code == 200
            assert f"Hacker-{uid}" in response.text
            assert name not in response.text

        profile = session.get(base + "/api/v1/users/me").json()["data"]
        assert profile["name"] == f"Hacker-{uid}"
        assert not profile.get("email")
        response = admin_session.get(f"{base}/hacker/{uid}")
        assert response.status_code == 200
        assert f"Hacker-{uid} ({name})" in response.text
        assert "no-store" in response.headers["Cache-Control"]

        # Saving unrelated settings must not persist blank masked fields.
        saved = session.patch(base + "/api/v1/users/me", json={"name": "", "email": ""})
        assert saved.status_code == 200 and saved.json()["success"]
        assert get_user_id(name) == uid
    finally:
        db_sql(f"UPDATE user_profiles SET is_sso=0 WHERE user_id={uid}")
