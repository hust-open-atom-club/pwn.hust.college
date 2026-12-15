from uuid import uuid4

from utils import HOST, PROTO, create_dojo_yml


def test_module_listing_respects_content_visibility(admin_session, random_user):
    _, session = random_user
    dojo = create_dojo_yml(f"""
id: modules-{uuid4().hex[:12]}
type: public
modules:
  - id: intro
    name: Introduction
    description: Start here
    challenges:
      - id: first
  - id: upcoming
    visibility:
      start: "2099-01-01T00:00:00+00:00"
    challenges:
      - id: later
  - id: notes
    resources:
      - type: markdown
        name: Notes
        content: Read this
  - id: expired
    resources:
      - type: markdown
        name: Old
        content: Archived
        visibility:
          stop: "2000-01-01T00:00:00+00:00"
""", session=admin_session)
    url = f"{PROTO}://{HOST}/pwncollege_api/v1/dojo/{dojo}/modules"
    response = session.get(url)
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert [(m["id"], m["module_index"]) for m in data["modules"]] == [
        ("intro", 0), ("notes", 2)
    ]
    assert data["modules"][0]["name"] == "Introduction"
    assert data["modules"][0]["description"] == "Start here"

    response = admin_session.get(url)
    assert response.status_code == 200
    assert [m["id"] for m in response.json()["modules"]] == [
        "intro", "upcoming", "notes", "expired"
    ]


def test_module_listing_requires_prerequisites(admin_session, random_user):
    # This non-official dojo has a unique reference but shares the configured
    # prerequisite for the pwntools slug. A new user has no welcome solves.
    _, session = random_user
    dojo = create_dojo_yml("""
id: pwntools
type: public
modules:
  - id: gated
    challenges:
      - id: first
""", session=admin_session)
    url = f"{PROTO}://{HOST}/pwncollege_api/v1/dojo/{dojo}/modules"
    response = session.get(url)
    assert response.status_code == 200
    assert response.json() == {"success": True, "modules": []}

    response = admin_session.get(url)
    assert response.status_code == 200
    assert [m["id"] for m in response.json()["modules"]] == ["gated"]
