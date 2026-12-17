import os
import sys
import subprocess
import pathlib
import re
import threading
import traceback

import docker
import redis
from flask import request
from flask_restx import Namespace, Resource
from CTFd.utils.user import get_current_user
from CTFd.utils.decorators import authed_only

from ...config import HOST_DATA_PATH, INTERNET_FOR_ALL, SECCOMP, USER_FIREWALL_ALLOWED
from ...models import Dojos, DojoModules, DojoChallenges, import_locked
from ...utils import serialize_user_flag, simple_tar, random_home_path, module_challenges_visible, user_ipv4
from ...utils.dojo import dojo_accessible, get_current_dojo_challenge
from ...utils.workspace import exec_run


docker_namespace = Namespace(
    "docker", description="Endpoint to manage docker containers"
)

CHALLENGE_START_LOCK_TIMEOUT = 30

LOCKED_DOJO_MESSAGE = "This dojo is locked: complete its prerequisite dojos first"
LOCKED_IMPORT_MESSAGE = "This challenge is locked: complete the prerequisite dojos of the dojo it was imported from"


def start_challenge(user, dojo_challenge, practice):
    def setup_home(user):
        homes = pathlib.Path("/var/homes")
        homefs = homes / "homefs"
        user_data = homes / "data" / str(user.id)
        user_nosuid = homes / "nosuid" / random_home_path(user)

        assert homefs.exists()
        user_data.parent.mkdir(exist_ok=True)
        user_nosuid.parent.mkdir(exist_ok=True)

        if not user_data.exists():
            # Shell out to `cp` in order to sparsely copy
            subprocess.run(["cp", homefs, user_data], check=True)

        process = subprocess.run(
            ["findmnt", "--output", "OPTIONS", user_nosuid], capture_output=True
        )
        if b"nosuid" not in process.stdout:
            subprocess.run(
                ["mount", user_data, "-o", "nosuid,X-mount.mkdir", user_nosuid],
                check=True,
            )

    def start_container(user, dojo_challenge, practice):
        docker_client = docker.from_env()
        try:
            container_name = f"user_{user.id}"
            container = docker_client.containers.get(container_name)
            container.remove(force=True)
            container.wait(condition="removed")
        except docker.errors.NotFound:
            pass

        hostname = "~".join((["practice"] if practice else []) + [
            dojo_challenge.module.id,
            re.sub(r"[\s.-]+", "-", re.sub(r"[^a-z0-9\s.-]", "", dojo_challenge.name.lower()))
        ])[:64]

        devices = []
        if os.path.exists("/dev/kvm"):
            devices.append("/dev/kvm:/dev/kvm:rwm")
        if os.path.exists("/dev/net/tun"):
            devices.append("/dev/net/tun:/dev/net/tun:rwm")

        container = docker_client.containers.create(
            dojo_challenge.image,
            entrypoint=["/bin/sleep", "6h"],
            name=f"user_{user.id}",
            hostname=hostname,
            user="hacker",
            working_dir="/home/hacker",
            labels={
                "dojo.dojo_id": dojo_challenge.dojo.reference_id,
                "dojo.module_id": dojo_challenge.module.id,
                "dojo.challenge_id": dojo_challenge.id,
                "dojo.challenge_description": dojo_challenge.description,
                "dojo.user_id": str(user.id),
                "dojo.mode": "privileged" if practice else "standard",
                "dojo.auth_token": os.urandom(32).hex(),
            },
            mounts=[
                docker.types.Mount(
                    "/home/hacker",
                    f"{HOST_DATA_PATH}/homes/nosuid/{random_home_path(user)}",
                    "bind",
                    propagation="shared",
                )
            ],
            devices=devices,
            network=None,
            extra_hosts={
                hostname: "127.0.0.1",
                "vm": "127.0.0.1",
                f"vm_{hostname}"[:64]: "127.0.0.1",
                "challenge.localhost": "127.0.0.1",
                "hacker.localhost": "127.0.0.1",
                "dojo-user": user_ipv4(user),
                **USER_FIREWALL_ALLOWED,
            },
            init=True,
            cap_add=["SYS_PTRACE"],
            security_opt=[f"seccomp={SECCOMP}"],
            cpu_period=100000,
            cpu_quota=400000,
            pids_limit=1024,
            mem_limit="4000m",
            detach=True,
            auto_remove=True,
        )

        user_network = docker_client.networks.get("user_network")
        user_network.connect(container, ipv4_address=user_ipv4(user), aliases=[f"user_{user.id}"])

        default_network = docker_client.networks.get("bridge")
        internet_access = INTERNET_FOR_ALL or any(award.name == "INTERNET" for award in user.awards)
        if not internet_access:
            default_network.disconnect(container)

        container.start()
        return container

    def verify_nosuid_home():
        exit_code, output = exec_run(
            "findmnt --output OPTIONS /home/hacker",
            container=container,
            assert_success=False
        )
        if exit_code != 0:
            container.kill()
            container.wait(condition="removed")
            raise RuntimeError("Home directory failed to mount")
        if b"nosuid" not in output:
            container.kill()
            container.wait(condition="removed")
            raise RuntimeError("Home directory failed to mount as nosuid")

    def grant_sudo():
        exec_run(
            """
            chmod 4755 /usr/bin/sudo
            usermod -aG sudo hacker
            echo 'hacker ALL=(ALL) NOPASSWD:ALL' >> /etc/sudoers
            passwd -d root
            """,
            container=container,
            shell=True
        )

    def insert_challenge(user, dojo_challenge):
        for path in dojo_challenge.challenge_paths(user):
            with simple_tar(path, f"/challenge/{path.name}") as tar:
                container.put_archive("/", tar)
        exec_run("chown -R root:root /challenge", container=container)
        exec_run("chmod -R 4755 /challenge", container=container)

    def insert_flag(flag):
        exec_run(f"echo 'pwn.college{{{flag}}}' > /flag", container=container, shell=True)

    def insert_auth_token(auth_token):
        exec_run(f"echo '{auth_token}' > /.authtoken", container=container, shell=True)

    def initialize_container():
        exec_run(
            f"""
            export DOJO_PRIVILEGED={"1" if practice else "0"}
            /opt/pwn.college/docker-initialize.sh
            touch /opt/pwn.college/.initialized
            """,
            container=container,
            shell=True
        )
        exec_run(
            """
            /opt/pwn.college/docker-entrypoint.sh &
            """,
            shell=True,
            container=container,
            user="hacker"
        )

    setup_home(user)

    container = start_container(user, dojo_challenge, practice)

    verify_nosuid_home()

    if practice:
        grant_sudo()

    insert_challenge(user, dojo_challenge)

    flag = "practice" if practice else serialize_user_flag(user.id, dojo_challenge.challenge_id)
    insert_flag(flag)

    auth_token = container.labels["dojo.auth_token"]
    insert_auth_token(auth_token)

    initialize_container()


@docker_namespace.route("")
class RunDocker(Resource):
    @authed_only
    def post(self):
        data = request.get_json()
        dojo_id = data.get("dojo")
        module_id = data.get("module")
        challenge_id = data.get("challenge")
        practice = data.get("practice")

        user = get_current_user()

        dojo = dojo_accessible(dojo_id)
        if not dojo:
            return {"success": False, "error": "Invalid dojo"}
        if dojo.is_locked(user):
            return {"success": False, "error": LOCKED_DOJO_MESSAGE}

        dojo_challenge = (
            DojoChallenges.query.filter_by(id=challenge_id)
            .join(DojoModules.query.filter_by(dojo=dojo, id=module_id).subquery())
            .first()
        )
        if not dojo_challenge:
            return {"success": False, "error": "Invalid challenge"}

        if not dojo_challenge.visible() and not dojo.is_admin():
            return {"success": False, "error": "Invalid challenge"}
        if import_locked(dojo_challenge, user):
            return {"success": False, "error": LOCKED_IMPORT_MESSAGE}

        redis_client = redis.from_url(os.environ["REDIS_URL"])
        lock = redis_client.lock(
            f"user.{user.id}.docker.lock",
            timeout=CHALLENGE_START_LOCK_TIMEOUT,
            # the renewal thread below extends this lock from another thread,
            # which the default thread-local token storage does not allow
            thread_local=False,
        )
        # CTFd 3.6.0 pins redis-py 4.5.5, which has no raise_on_release_error;
        # release manually so an expired lock cannot discard the start result
        try:
            acquired = lock.acquire(blocking=False)
        except redis.exceptions.RedisError as e:
            # fail closed: without a reachable redis there is no mutual exclusion
            print(f"ERROR: challenge start lock unreachable for {user.id}: {e}", file=sys.stderr, flush=True)
            return {"success": False, "error": "Docker failed"}
        if not acquired:
            return {"success": False, "error": f"Challenge is already starting; try again in {CHALLENGE_START_LOCK_TIMEOUT} seconds"}

        # Renew the lock while the start flow runs so a slow start cannot
        # outlive the timeout and admit a concurrent request; the lock still
        # expires CHALLENGE_START_LOCK_TIMEOUT after the worker dies
        stop_renewal = threading.Event()

        def renew_lock():
            while not stop_renewal.wait(CHALLENGE_START_LOCK_TIMEOUT // 3):
                try:
                    lock.extend(CHALLENGE_START_LOCK_TIMEOUT, replace_ttl=True)
                except redis.exceptions.LockNotOwnedError:
                    # ownership is unrecoverable once the key expired or was retaken
                    print(f"ERROR: lost challenge start lock for {user.id}", file=sys.stderr, flush=True)
                    return
                except redis.exceptions.RedisError:
                    # transient connection/timeout errors: retry on the next tick
                    print(f"WARNING: failed to renew challenge start lock for {user.id}", file=sys.stderr, flush=True)

        renewal = threading.Thread(target=renew_lock, daemon=True)
        renewal.start()
        try:
            start_challenge(user, dojo_challenge, practice)
        except RuntimeError as e:
            print(f"ERROR: Docker failed for {user.id}: {e}", file=sys.stderr, flush=True)
            traceback.print_exc(file=sys.stderr)
            return {"success": False, "error": str(e)}
        except Exception as e:
            print(f"ERROR: Docker failed for {user.id}: {e}", file=sys.stderr, flush=True)
            traceback.print_exc(file=sys.stderr)
            return {"success": False, "error": "Docker failed"}
        finally:
            stop_renewal.set()
            renewal.join(timeout=CHALLENGE_START_LOCK_TIMEOUT)
            try:
                lock.release()
            except redis.exceptions.LockNotOwnedError:
                pass
            except redis.exceptions.RedisError as e:
                # redis-py 4.5.5 has no raise_on_release_error: a transport
                # failure while dropping the lock must not discard a finished start
                print(f"ERROR: failed to release challenge start lock for {user.id}: {e}", file=sys.stderr, flush=True)
        return {"success": True}

    @authed_only
    def delete(self):
        """Stop the current user's challenge container.

        The container is removed, but the persistent home directory stays
        mounted, so files survive into the next challenge. Stopping is
        idempotent: with no running container the call still succeeds.
        """
        user = get_current_user()

        # Same lock as the start path: a stop must not interrupt a start
        # that is still initializing the container.
        redis_client = redis.from_url(os.environ["REDIS_URL"])
        lock = redis_client.lock(
            f"user.{user.id}.docker.lock",
            timeout=CHALLENGE_START_LOCK_TIMEOUT,
            thread_local=False,
        )
        try:
            acquired = lock.acquire(blocking=False)
        except redis.exceptions.RedisError as e:
            # fail closed: without a reachable redis a stop cannot exclude
            # a concurrent start
            print(f"ERROR: docker lock unreachable for {user.id}: {e}", file=sys.stderr, flush=True)
            return {"success": False, "error": "Docker failed"}
        if not acquired:
            return {"success": False, "error": f"Challenge is already starting; try again in {CHALLENGE_START_LOCK_TIMEOUT} seconds"}

        # Renew the lock while the docker calls run: a slow or stalled daemon
        # must not let the lock expire and admit a concurrent start that this
        # call would then remove. Same pattern as the start path.
        stop_renewal = threading.Event()

        def renew_lock():
            while not stop_renewal.wait(CHALLENGE_START_LOCK_TIMEOUT // 3):
                try:
                    lock.extend(CHALLENGE_START_LOCK_TIMEOUT, replace_ttl=True)
                except redis.exceptions.LockNotOwnedError:
                    print(f"ERROR: lost challenge stop lock for {user.id}", file=sys.stderr, flush=True)
                    return
                except redis.exceptions.RedisError:
                    # transient connection/timeout errors: retry on the next tick
                    pass

        renewal = threading.Thread(target=renew_lock, daemon=True)
        renewal.start()
        try:
            try:
                container = docker.from_env().containers.get(f"user_{user.id}")
            except docker.errors.NotFound:
                container = None
            if container is not None:
                try:
                    container.remove(force=True)
                except docker.errors.NotFound:
                    # the container was auto-removed (idle timeout) in between;
                    # the requested state is already reached
                    pass
                else:
                    try:
                        container.wait(condition="removed")
                    except docker.errors.NotFound:
                        pass
        except (docker.errors.APIError, docker.errors.DockerException) as e:
            # DockerException covers a daemon that is unreachable or a
            # transport failure while the client is built; report it like the
            # start path instead of returning a bare HTTP 500
            print(f"ERROR: failed to stop challenge container for {user.id}: {e}", file=sys.stderr, flush=True)
            return {"success": False, "error": "Docker failed"}
        finally:
            stop_renewal.set()
            renewal.join(timeout=CHALLENGE_START_LOCK_TIMEOUT)
            # CTFd 3.6.0 pins redis-py 4.5.5, which has no raise_on_release_error;
            # release manually so an expired lock cannot discard the result
            try:
                lock.release()
            except redis.exceptions.LockNotOwnedError:
                pass
            except redis.exceptions.RedisError as e:
                # the container is already gone: keep the success response and
                # let the lock TTL clean the key up
                print(f"ERROR: failed to release challenge stop lock for {user.id}: {e}", file=sys.stderr, flush=True)
        return {"success": True}


    @authed_only
    def get(self):
        dojo_challenge = get_current_dojo_challenge()
        if not dojo_challenge:
            return {"success": False, "error": "No active challenge"}
        return {
            "success": True,
            "dojo": dojo_challenge.dojo.reference_id,
            "module": dojo_challenge.module.id,
            "challenge": dojo_challenge.id
        }
