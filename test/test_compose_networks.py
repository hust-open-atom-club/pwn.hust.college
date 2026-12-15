"""Check the resolved Compose model without starting or recreating services."""
import json
import os
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]


def test_sshd_and_database_share_default_network():
    result = subprocess.run(
        ["docker", "compose", "--env-file", os.devnull, "-f", "docker-compose.yml",
         "config", "--format", "json"],
        cwd=ROOT,
        env={"PATH": os.environ["PATH"], "ARCH": "amd64", "DOCKER_PSLR": "test",
             "MYSQL_ROOT_PASSWORD": "test-only", "MYSQL_PASSWORD": "test-only"},
        capture_output=True, text=True, check=True,
    )
    services = json.loads(result.stdout)["services"]
    assert "default" in services["sshd"]["networks"]
    assert {"default", "user_network"} <= set(services["db"]["networks"])
    assert all(port.get("host_ip") == "127.0.0.1" for port in services["db"].get("ports", []))
