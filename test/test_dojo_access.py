"""Dojo content must stay behind its access checks on every path that reaches it."""
import json
from uuid import uuid4

import pytest
import requests

from utils import HOST, PROTO, db_sql, get_user_id, make_dojo_official

BASE = f"{PROTO}://{HOST}"
CREATE_SPEC = f"{BASE}/pwncollege_api/v1/dojo/create-spec"
LOCK_HEADING = "前置神奇宝贝道馆"
# pewter is gated behind both of these dojos (models/config.py)
PREREQUISITES = ("linux-basic", "pwntools")

LOCKED_DOJO = """
id: pewter
type: public
modules:
  - id: module
    resources:
      - type: markdown
        name: Notes
        content: LOCKED_NOTES
    challenges:
      - id: challenge
        description: LOCKED_CHALLENGE
"""


@pytest.fixture
def created_dojos(admin_session):
    """Create dojos as a platform administrator and delete them afterwards."""
    references = []

    def create(spec, official=False):
        response = admin_session.post(CREATE_SPEC, json={"spec": spec})
        assert response.status_code == 200, response.text[:300]
        # `id~hex` stays unique after a promotion; deleting by bare id could hit a
        # pre-existing official dojo that shares the slug
        reference = response.json()["dojo"]
        references.append(reference)
        if official:
            make_dojo_official(reference, admin_session)
        return reference

    yield create
    for reference in reversed(references):
        assert admin_session.post(f"{BASE}/dojo/{reference}/delete/", json={}).status_code == 200


def dojo_modules(admin_session, dojo):
    response = admin_session.get(f"{BASE}/pwncollege_api/v1/dojo/{dojo}/modules")
    assert response.status_code == 200, response.text[:300]
    return [module["id"] for module in response.json()["modules"]]


def ensure_prerequisite_dojos(admin_session, create):
    # An official dojo without challenges counts as completed by everyone.
    for dojo_id in PREREQUISITES:
        if admin_session.get(f"{BASE}/pwncollege_api/v1/dojo/{dojo_id}/modules").status_code == 404:
            create(f"""
id: {dojo_id}
type: public
modules:
  - id: module
    challenges:
      - id: challenge
""", official=True)


def complete_prerequisites(admin_session, user_id):
    # the user is locked out of these dojos as well, so an administrator lists their challenges
    for dojo_id in PREREQUISITES:
        for module in dojo_modules(admin_session, dojo_id):
            challenges = admin_session.get(f"{BASE}/pwncollege_api/v1/dojo/{dojo_id}/{module}/challenges").json()["challenges"]
            for challenge_id in (challenge["challenge_id"] for challenge in challenges):
                db_sql(
                    "INSERT INTO submissions (challenge_id, user_id, ip, provided, type) "
                    f"VALUES ({challenge_id}, {user_id}, '127.0.0.1', 'flag', 'correct'); "
                    "INSERT INTO solves (id, challenge_id, user_id) "
                    f"VALUES (LAST_INSERT_ID(), {challenge_id}, {user_id});"
                )


def module_ids(session, dojo):
    response = session.get(f"{BASE}/pwncollege_api/v1/dojo/{dojo}/modules")
    assert response.status_code == 200
    return [module["id"] for module in response.json()["modules"]]


def module_challenges(session, dojo, module="module"):
    response = session.get(f"{BASE}/pwncollege_api/v1/dojo/{dojo}/{module}/challenges")
    assert response.status_code == 200
    return [challenge["description"] for challenge in response.json()["challenges"]]


def start(session, dojo, module, challenge):
    response = session.post(f"{BASE}/pwncollege_api/v1/docker",
                            json=dict(dojo=dojo, module=module, challenge=challenge))
    assert response.status_code == 200
    return response.json()


def test_module_page_hides_invisible_resources(admin_session, created_dojos):
    dojo = created_dojos(f"""
id: resources-{uuid4().hex[:12]}
type: public
modules:
  - id: notes
    resources:
      - type: markdown
        name: Current notes
        content: CURRENT_NOTES
      - type: markdown
        name: Upcoming notes
        content: UPCOMING_NOTES
        visibility:
          start: "2099-01-01T00:00:00+00:00"
      - type: markdown
        name: Expired notes
        content: EXPIRED_NOTES
        visibility:
          stop: "2000-01-01T00:00:00+00:00"
""")
    url = f"{BASE}/{dojo}/notes"

    page = requests.get(url)
    assert page.status_code == 200
    assert "Current notes" in page.text and "CURRENT_NOTES" in page.text
    assert "Upcoming notes" not in page.text and "UPCOMING_NOTES" not in page.text
    assert "Expired notes" not in page.text and "EXPIRED_NOTES" not in page.text

    # Administrators preview unscheduled material just like hidden challenges.
    page = admin_session.get(url)
    assert "UPCOMING_NOTES" in page.text and "EXPIRED_NOTES" in page.text


def test_locked_dojo_closes_direct_paths_to_its_modules(admin_session, random_user, created_dojos):
    user, session = random_user
    ensure_prerequisite_dojos(admin_session, created_dojos)  # the lock page lists them
    dojo = created_dojos(LOCKED_DOJO)  # a non-official dojo sharing the gated id

    page = session.get(f"{BASE}/{dojo}/module")
    assert page.status_code == 200 and LOCK_HEADING in page.text
    assert "LOCKED_NOTES" not in page.text and "LOCKED_CHALLENGE" not in page.text
    assert LOCK_HEADING in session.get(f"{BASE}/{dojo}").text
    assert module_ids(session, dojo) == []
    # anonymous visitors, who make up most of the traffic to a public dojo, are closed off too
    assert "LOCKED_CHALLENGE" not in requests.get(f"{BASE}/{dojo}/module").text
    assert module_challenges(session, dojo) == []
    assert "locked" in start(session, dojo, "module", "challenge")["error"]

    # The same paths stay open to administrators and to users who meet the prerequisites.
    assert "LOCKED_CHALLENGE" in admin_session.get(f"{BASE}/{dojo}/module").text
    assert "locked" not in start(admin_session, dojo, "module", "challenge").get("error", "")

    complete_prerequisites(admin_session, get_user_id(user))
    assert module_ids(session, dojo) == ["module"]
    page = session.get(f"{BASE}/{dojo}/module")
    assert "LOCKED_NOTES" in page.text and "LOCKED_CHALLENGE" in page.text
    assert LOCK_HEADING not in session.get(f"{BASE}/{dojo}").text
    assert module_challenges(session, dojo) == ["LOCKED_CHALLENGE"]
    assert "locked" not in start(session, dojo, "module", "challenge").get("error", "")


def test_imports_only_reference_official_dojos(admin_session, created_dojos):
    source = created_dojos(f"""
id: unlisted-source-{uuid4().hex[:8]}
type: private
modules:
  - id: module
    resources:
      - type: markdown
        name: Notes
        content: PRIVATE_NOTES
    challenges:
      - id: challenge
        description: PRIVATE_CHALLENGE
""")
    attempts = (
        {"import": {"dojo": source}},
        {"modules": [{"import": {"dojo": source, "module": "module"}}]},
        {"modules": [{"id": "own", "challenges": [{"id": "copied", "import": {
            "dojo": source, "module": "module", "challenge": "challenge"}}]}]},
    )
    for extra in attempts:
        # JSON is valid YAML, so structured specs can be sent as-is
        spec = {"id": f"import-{uuid4().hex[:12]}", "type": "public", **extra}
        response = admin_session.post(CREATE_SPEC, json={"spec": json.dumps(spec)})
        assert response.status_code == 400, response.json()
        assert "does not exist" in response.json()["error"]

    # Once the source is official, importing its module copies the content as before.
    make_dojo_official(source, admin_session)
    wrap = created_dojos(f"""
id: wrap-{uuid4().hex[:8]}
type: public
modules:
  - import:
      dojo: {source}
      module: module
""")
    page = admin_session.get(f"{BASE}/{wrap}/module")
    assert "PRIVATE_NOTES" in page.text and "PRIVATE_CHALLENGE" in page.text


def test_imported_content_keeps_source_prerequisites(admin_session, random_user, created_dojos):
    user, session = random_user
    ensure_prerequisite_dojos(admin_session, created_dojos)
    gated = created_dojos(LOCKED_DOJO, official=True)
    wrap = created_dojos(f"""
id: wrap-{uuid4().hex[:8]}
type: public
modules:
  - import:
      dojo: {gated}
      module: module
  - id: own
    challenges:
      - id: borrowed
        import:
          dojo: {gated}
          module: module
          challenge: challenge
  - id: open
    resources:
      - type: markdown
        name: Open notes
        content: OPEN_NOTES
    challenges:
      - id: challenge
        description: OPEN_CHALLENGE
""")

    # Both ways of importing stay gated for a user the source dojo is locked for.
    for module, challenge in (("module", "challenge"), ("own", "borrowed")):
        assert module_challenges(session, wrap, module) == []
        page = session.get(f"{BASE}/{wrap}/{module}")
        assert page.status_code == 200
        assert "LOCKED_NOTES" not in page.text and "LOCKED_CHALLENGE" not in page.text
        assert "locked" in start(session, wrap, module, challenge)["error"]

    # Only the copied content is gated; the importing dojo's own module is not.
    assert module_challenges(session, wrap, "open") == ["OPEN_CHALLENGE"]
    assert "OPEN_NOTES" in session.get(f"{BASE}/{wrap}/open").text
    assert module_challenges(requests, wrap) == []
    assert "LOCKED_CHALLENGE" in admin_session.get(f"{BASE}/{wrap}/module").text

    complete_prerequisites(admin_session, get_user_id(user))
    assert module_challenges(session, wrap) == ["LOCKED_CHALLENGE"]
    assert module_challenges(session, wrap, "own") == ["LOCKED_CHALLENGE"]
    page = session.get(f"{BASE}/{wrap}/module")
    assert "LOCKED_NOTES" in page.text and "LOCKED_CHALLENGE" in page.text
    assert "locked" not in start(session, wrap, "own", "borrowed").get("error", "")


def test_import_chain_keeps_every_sources_prerequisites(admin_session, random_user, created_dojos):
    user, session = random_user
    tag = uuid4().hex[:8]
    ensure_prerequisite_dojos(admin_session, created_dojos)
    origin = created_dojos(f"""
id: open-source-{tag}
type: public
modules:
  - id: material
    challenges:
      - id: challenge
        description: OPEN_SOURCE_CHALLENGE
""", official=True)  # ungated
    gated = created_dojos(f"""
id: pewter
type: public
modules:
  - id: module
    challenges:
      - id: challenge
        description: LOCKED_CHALLENGE
  - import:
      dojo: {origin}
      module: material
""", official=True)  # gated, but itself importing from an ungated dojo
    review = created_dojos(f"""
id: review-{tag}
type: public
modules:
  - import:
      dojo: {gated}
      module: module
""", official=True)  # ungated, but importing from a gated dojo
    wrap = created_dojos(f"""
id: wrap-{tag}
type: public
modules:
  - import:
      dojo: {review}
      module: module
  - import:
      dojo: {gated}
      module: material
""")

    # A gated dojo stays gating behind an ungated intermediary, and an ungated
    # dojo's content stays gated in front of one.
    for module, description in (("module", "LOCKED_CHALLENGE"), ("material", "OPEN_SOURCE_CHALLENGE")):
        assert module_challenges(session, wrap, module) == []
        assert description not in session.get(f"{BASE}/{wrap}/{module}").text
        assert "locked" in start(session, wrap, module, "challenge")["error"]

    complete_prerequisites(admin_session, get_user_id(user))
    assert module_challenges(session, wrap) == ["LOCKED_CHALLENGE"]
    assert module_challenges(session, wrap, "material") == ["OPEN_SOURCE_CHALLENGE"]
