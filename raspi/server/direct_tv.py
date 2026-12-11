"""One user-paired Android TV Remote v2 target, owned by the dashboard event loop."""
import asyncio
import hashlib
import ipaddress
import json
import logging
import os
import re
import secrets
import threading
from pathlib import Path

from androidtvremote2 import AndroidTVRemote, InvalidAuth
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, SecretStr
from zeroconf import ServiceBrowser, ServiceListener, Zeroconf

from gesture_engine import control

router = APIRouter(prefix="/direct-tv")
SERVICE = "_androidtvremote2._tcp.local."
PREFIX = "sensee_androidtv."
KEYS = {"Increase volume": "VOLUME_UP", "Decrease volume": "VOLUME_DOWN"}
# Upstream debug output includes pairing inputs and protocol frames.
logging.getLogger("androidtvremote2").setLevel(logging.CRITICAL)


def lan_address(value):
    try:
        ip = ipaddress.IPv4Address(value)
        if any(ip in net for net in LAN_NETWORKS):
            return str(ip)
    except ValueError:
        pass
    raise ValueError("Enter the TV's private LAN IPv4 address.")


LAN_NETWORKS = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def discover():
    names = set()
    class Listener(ServiceListener):
        def add_service(self, zc, kind, name):
            names.add(name)
        update_service = add_service
        def remove_service(self, zc, kind, name):
            names.discard(name)
    with Zeroconf() as zc:
        browser = ServiceBrowser(zc, SERVICE, Listener())
        threading.Event().wait(1.5)
        browser.cancel()
        devices = []
        for name in sorted(names)[:12]:
            info = zc.get_service_info(SERVICE, name, timeout=250)
            for address in info.parsed_addresses() if info else ():
                try:
                    host = lan_address(address)
                except ValueError:
                    continue
                devices.append({"host": host, "name": name.removesuffix("." + SERVICE)})
                break
        return devices


def fingerprint(transport):
    return hashlib.sha256(transport.get_extra_info("ssl_object").getpeercert(True)).hexdigest()


class DirectTV:
    def __init__(self, directory):
        self.directory = directory
        self.lock = asyncio.Lock()
        self.loop = asyncio.get_running_loop()
        self.pending = self.remote = self.timer = None
        self.flow = None
        try:
            saved = json.loads((directory / "paired.json").read_text())
            self.host = lan_address(saved["host"])
            self.pin = saved["fingerprint"]
            if not re.fullmatch("[0-9a-f]{64}", self.pin):
                raise ValueError("Invalid saved TV fingerprint")
        except (OSError, ValueError, KeyError, TypeError):
            self.host = self.pin = None

    @property
    def entity(self):
        return PREFIX + self.pin if self.pin else None

    async def warm_connection(self):
        async with self.lock:
            if self.remote or not self.entity:
                return
            client = self.client(self.host)
            try:
                await self.connect(client, self.pin)
            except asyncio.CancelledError:
                client.disconnect()
                raise
            except Exception:
                client.disconnect()
                return
            self.remote = client

    def client(self, host):
        return AndroidTVRemote("Sensee", str(self.directory / "client.crt"),
                               str(self.directory / "client.key"), host, enable_ime=False)

    def cancel(self):
        if self.timer:
            self.timer.cancel()
        if self.pending:
            self.pending.disconnect()
        self.pending = self.timer = self.flow = None

    def close(self):
        self.cancel()
        if self.remote:
            self.remote.disconnect()
            self.remote = None

    async def start(self, host):
        async with self.lock:
            self.cancel()
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.pending = self.client(host)
            try:
                await self.pending.async_generate_cert_if_missing()
                await asyncio.wait_for(self.pending.async_start_pairing(), 7)
            except BaseException:
                self.cancel()
                raise
            self.flow = secrets.token_urlsafe(24)
            self.timer = self.loop.call_later(120, self.cancel)
            return self.flow

    async def finish(self, flow, code):
        async with self.lock:
            if not self.flow or self.flow != flow:
                raise HTTPException(409, "Pairing expired. Request a new code.")
            client = self.pending
            host = client.host
            # Pinned library exposes TLS transports on its pairing and control protocols.
            pin = fingerprint(client._pairing_message_protocol.transport)
            self.timer.cancel()
            try:
                await asyncio.wait_for(client.async_finish_pairing(code), 7)
                await self.connect(client, pin)
                temp = self.directory / "paired.tmp"
                temp.write_text(json.dumps({"host": host, "fingerprint": pin}))
                temp.replace(self.directory / "paired.json")
            except InvalidAuth:
                self.cancel()
                raise HTTPException(400, "Code rejected. Request a new code from this TV.") from None
            except BaseException:
                self.cancel()
                raise
            if self.remote:
                self.remote.disconnect()
            self.remote = client
            self.pending = self.timer = self.flow = None
            self.host, self.pin = host, pin
            return self.entity

    async def connect(self, client, pin):
        await asyncio.wait_for(client.async_connect(), 5)
        if fingerprint(client._transport) != pin:
            client.disconnect()
            raise ValueError("TV identity changed")

    async def send(self, entity, action, current):
        async with self.lock:
            if entity != self.entity or action not in KEYS or not current():
                return False
            try:
                if self.remote and self.remote._transport.is_closing():
                    self.remote.disconnect()
                    self.remote = None
                if not self.remote:
                    self.remote = self.client(self.host)
                    await self.connect(self.remote, self.pin)
                with control.lock:
                    if control.test_mode or not current():
                        return False
                    self.remote.send_key_command(KEYS[action])
                return True
            except Exception:
                if self.remote:
                    self.remote.disconnect()
                self.remote = None
                return False


service = None


def activate():
    global service
    root = Path(os.environ["LOCALAPPDATA"]) if os.name == "nt" else Path.home() / ".local/share"
    service = DirectTV(root / "Sensee" / "androidtv")


def dispatch(entity, action, current):
    if service is None or not service.loop.is_running():
        return False
    future = asyncio.run_coroutine_threadsafe(service.send(entity, action, current), service.loop)
    try:
        return future.result(timeout=7)
    except (TimeoutError, RuntimeError):
        future.cancel()
        return False


class Target(BaseModel):
    host: str


class PairCode(BaseModel):
    flow: str
    code: SecretStr


@router.get("/devices")
async def devices():
    try:
        found = await asyncio.to_thread(discover)
    except OSError:
        found = []
    return {"devices": found, "paired": service.entity, "host": service.host}


@router.post("/pair")
async def pair(target: Target):
    try:
        host = lan_address(target.host)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    try:
        return {"flow": await service.start(host)}
    except Exception:
        raise HTTPException(503, "Could not request a code. Check the TV address and Android TV Remote Service.") from None


@router.post("/confirm")
async def confirm(payload: PairCode):
    code = payload.code.get_secret_value().strip()
    if not re.fullmatch("[0-9A-Fa-f]{6}", code):
        raise HTTPException(400, "Enter the six hexadecimal characters shown on the TV.")
    try:
        return {"entity": await service.finish(payload.flow, code)}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "Pairing could not be confirmed. Request a new code.") from None
