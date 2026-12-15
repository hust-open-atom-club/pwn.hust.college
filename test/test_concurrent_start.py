import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

#pylint:disable=redefined-outer-name,use-dict-literal,missing-timeout,unspecified-encoding,consider-using-with,unused-argument

from utils import PROTO, HOST, CONTAINER_NAME, login, dojo_run


def docker_ps_q(filter):
    result = subprocess.run(
        [shutil.which("docker"), "exec", CONTAINER_NAME, "docker", "ps", "-q", "--filter", filter],
        capture_output=True, text=True, check=True,
    )
    return [line for line in result.stdout.splitlines() if line.strip()]


def get_user_id(user_name):
    db_result = dojo_run("db", input=f"SELECT id FROM users WHERE name = '{user_name}'")
    return int(db_result.stdout.split()[1])


def test_concurrent_start_single_container(example_dojo, random_user):
    user_name, session = random_user
    second_session = login(user_name, user_name)

    barrier = threading.Barrier(2)

    def synchronized_start(start_session):
        barrier.wait(timeout=30)
        return start_session.post(
            f"{PROTO}://{HOST}/pwncollege_api/v1/docker",
            json=dict(dojo=example_dojo, module="world", challenge="earth"),
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(synchronized_start, start_session)
            for start_session in (session, second_session)
        ]
        responses = [future.result(timeout=120) for future in futures]

    results = [response.json() for response in responses]
    assert all(response.status_code == 200 for response in responses)
    assert sum(1 for result in results if result["success"]) == 1, \
        f"Expected exactly one of the concurrent starts to succeed: {results}"

    rejected = next(result for result in results if not result["success"])
    assert "already starting" in rejected["error"].lower(), rejected

    user_id = get_user_id(user_name)
    containers = docker_ps_q(f"name=user_{user_id}")
    assert len(containers) == 1, f"Expected a single user_{user_id} container: {containers}"

    active = session.get(f"{PROTO}://{HOST}/pwncollege_api/v1/docker").json()
    assert active["success"], active
    assert active["dojo"] == example_dojo
    assert active["module"] == "world"
    assert active["challenge"] == "earth"


def test_stop_challenge_removes_container_and_is_idempotent(example_dojo, random_user):
    user_name, session = random_user

    started = session.post(
        f"{PROTO}://{HOST}/pwncollege_api/v1/docker",
        json=dict(dojo=example_dojo, module="world", challenge="earth"),
    )
    assert started.status_code == 200
    assert started.json()["success"], started.json()

    user_id = get_user_id(user_name)
    assert len(docker_ps_q(f"name=user_{user_id}")) == 1

    # json={} makes the request carry Content-Type: application/json; a
    # bodyless DELETE would take the form-nonce CSRF path and get 403
    stopped = session.delete(f"{PROTO}://{HOST}/pwncollege_api/v1/docker", json={})
    assert stopped.status_code == 200
    assert stopped.json()["success"], stopped.json()

    assert docker_ps_q(f"name=user_{user_id}") == [], "the container should be removed"
    # A stale tab can keep forwarding requests after a successful stop.
    for path in ("vscode/", "vscode/update/check", "desktop/"):
        response = session.get(f"{PROTO}://{HOST}/workspace/{path}", allow_redirects=False)
        assert response.status_code == 404, (path, response.status_code)

    active = session.get(f"{PROTO}://{HOST}/pwncollege_api/v1/docker").json()
    assert not active["success"], active

    # stopping again is a no-op, not an error
    again = session.delete(f"{PROTO}://{HOST}/pwncollege_api/v1/docker", json={})
    assert again.status_code == 200
    assert again.json()["success"], again.json()


def test_stop_during_start_never_leaves_half_initialized_container(example_dojo, random_user):
    user_name, session = random_user
    second_session = login(user_name, user_name)

    barrier = threading.Barrier(2)

    def synchronized_start():
        barrier.wait(timeout=30)
        return session.post(
            f"{PROTO}://{HOST}/pwncollege_api/v1/docker",
            json=dict(dojo=example_dojo, module="world", challenge="earth"),
        )

    def synchronized_stop():
        barrier.wait(timeout=30)
        return second_session.delete(f"{PROTO}://{HOST}/pwncollege_api/v1/docker", json={})

    with ThreadPoolExecutor(max_workers=2) as executor:
        start_future = executor.submit(synchronized_start)
        stop_future = executor.submit(synchronized_stop)
        start_response = start_future.result(timeout=120)
        stop_response = stop_future.result(timeout=120)

    assert start_response.status_code == 200
    assert stop_response.status_code == 200
    start_result = start_response.json()
    stop_result = stop_response.json()

    user_id = get_user_id(user_name)
    containers = docker_ps_q(f"name=user_{user_id}")
    active = session.get(f"{PROTO}://{HOST}/pwncollege_api/v1/docker").json()

    if containers:
        # the start won the race: the challenge must be running and usable
        assert start_result["success"], start_result
        assert len(containers) == 1, containers
        assert active["success"], active
    else:
        # the stop won the race: no container may be left behind
        assert stop_result["success"], stop_result
        assert not active["success"], active
