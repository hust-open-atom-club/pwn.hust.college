"""Regression: CTFd account endpoints are visible to platform administrators only."""
import requests

from utils import HOST, PROTO, get_user_id


def test_account_visibility_is_administrators_only(random_user, admin_session):
    name, session = random_user
    uid = get_user_id(name)
    base = f"{PROTO}://{HOST}"

    anonymous = requests.Session()
    for path in (
        "/api/v1/users",
        f"/api/v1/users/{uid}",
        f"/api/v1/users/{uid}/solves",
        f"/api/v1/users/{uid}/fails",
        f"/api/v1/users/{uid}/awards",
        "/api/v1/scoreboard",
        "/api/v1/scoreboard/top/10",
    ):
        assert anonymous.get(base + path).status_code == 404, path

    # Logged-in non-administrators are denied as well.
    for path in ("/api/v1/users", f"/api/v1/users/{uid}", "/api/v1/scoreboard"):
        assert session.get(base + path).status_code == 404, path

    # Self-service endpoints and the public profile page keep working.
    me = session.get(base + "/api/v1/users/me")
    assert me.status_code == 200 and me.json()["data"]["id"] == uid
    assert session.get(base + "/api/v1/users/me/solves").status_code == 200
    assert anonymous.get(base + f"/hacker/{uid}").status_code == 200

    # Administrators keep full access.
    assert admin_session.get(base + "/api/v1/users").status_code == 200
    assert admin_session.get(base + f"/api/v1/users/{uid}").status_code == 200
    assert admin_session.get(base + "/api/v1/scoreboard").status_code == 200
