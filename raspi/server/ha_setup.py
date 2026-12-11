"""Explicit, engine-local Home Assistant setup. No overrides or external Compose files."""
import os
import shutil
import socket
import subprocess

import requests
from fastapi import APIRouter, HTTPException, Request
from server.ha_config import get_ha_config

router = APIRouter(prefix="/ha/setup")
LOCAL = "http://127.0.0.1:8123"
COMPOSE = """services:
  homeassistant:
    image: ghcr.io/home-assistant/home-assistant:stable
    ports: ["127.0.0.1:8123:8123"]
    volumes: ["ha_config:/config"]
volumes:
  ha_config: {}
"""


def docker(args, *, config=None, timeout=5):
    endpoint = "npipe:////./pipe/docker_engine" if os.name == "nt" else "unix:///var/run/docker.sock"
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("DOCKER_", "COMPOSE_"))}
    try:
        return subprocess.run([shutil.which("docker"), "--host", endpoint, *args], env=env,
                              input=config, text=True, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=timeout).returncode == 0
    except (OSError, subprocess.TimeoutExpired, TypeError):
        return False


def state():
    url, token = get_ha_config()
    if url or token:
        try:
            with requests.get(url.rstrip("/") + "/api/", timeout=2, allow_redirects=False, stream=True) as r:
                return "configured_reachable" if r.status_code in (200, 401) else "configured_unconfirmed"
        except requests.RequestException:
            return "configured_unconfirmed"
    try:
        with socket.create_connection(("127.0.0.1", 8123), timeout=1):
            return "local_service"
    except ConnectionRefusedError:
        pass
    except OSError:
        return "local_unconfirmed"
    if not shutil.which("docker"):
        return "missing_docker"
    if not docker(["info"]):
        return "daemon_unavailable"
    return "ready" if docker(["compose", "version"]) else "missing_compose"


@router.get("")
def check():
    return {"state": state()}


@router.post("/start")
def start(request: Request):
    if request.client.host not in ("127.0.0.1", "::1") or request.url.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise HTTPException(403, "Open Sensee on localhost on the engine PC to start setup.")
    if state() != "ready":
        raise HTTPException(409, "Setup conditions changed. Check again.")
    args = ["compose", "--env-file", os.devnull, "-p", "sensee-guided-ha", "-f", "-",
            "up", "-d", "--no-deps", "--no-recreate", "homeassistant"]
    if not docker(args, config=COMPOSE, timeout=180):
        raise HTTPException(503, "Compose could not confirm startup. Check Docker Desktop, then retry.")
    return {"state": "started"}
