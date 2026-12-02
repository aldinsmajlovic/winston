"""Devices other than his computer (docs/web-ui.md, Other devices). Once setup is done, winstond serves another
device only with a key of its own: a random token in the `winston_device` cookie, kept here only as its SHA-256,
in data/state/devices.json. A device gets one by typing a code made on his computer (Status, Devices, or
`winston devices add`): six digits, ten minutes, once, void after five wrong tries."""
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from loguru import logger
from pydantic import BaseModel, Field

from winston.api import secrets as guard
from winston.api.ha_link import Pairing
from winston.config import data_dir

COOKIE = "winston_device"
MAX_AGE = 34_560_000            # 400 days, the longest a browser keeps a cookie
SEEN_EVERY = 3600               # seconds between writes of when a device was last seen

NOT_PAIRED = ("This device is not paired. On the computer Winston runs on, select Add a device on Status (or run "
              "winston devices add), then type the code at /pair.")
WRONG_CODE = ("That code did not work. A code works once, for ten minutes; make a new one on the computer Winston "
              "runs on.")
NOT_HERE = "Devices are added and forgotten on the computer Winston runs on."
SETUP_DEVICE = "The device setup ran on"

pairing = Pairing()
_naming: str | None = None      # the name the open code pairs a device under


def path() -> Path:
    return data_dir() / "state/devices.json"


def _state() -> dict:
    """The file as it is now; read on each request from another device only, and small. Not cached: two writes
    in one tick of the file system's clock keep the same mtime. One that cannot be read knows no device."""
    try:
        s = json.loads(path().read_text())
    except (OSError, ValueError):
        return {}
    return s if isinstance(s, dict) and isinstance(s.get("devices"), list) else {}


def _all() -> list[dict]:
    return [d for d in _state().get("devices", []) if isinstance(d, dict)]


def _write(devices: list[dict]):
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"devices": devices}, indent=1))
    os.chmod(tmp, 0o600)
    tmp.replace(p)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def listed() -> list[dict]:
    return [{"id": d["id"], "name": d["name"], "added": d["added"], "seen": d.get("seen")} for d in _all()]


def add(name: str) -> tuple[str, str]:
    """A new device: its id and its token, which only the device keeps."""
    dev_id, token = secrets.token_hex(4), secrets.token_urlsafe(32)
    _write(_all() + [{"id": dev_id, "name": name, "sha256": _hash(token), "added": _now(), "seen": None}])
    return dev_id, token


def known(token: str | None) -> dict | None:
    if not token:
        return None
    h = _hash(token)
    return next((d for d in _all() if hmac.compare_digest(str(d.get("sha256", "")), h)), None)


def token_of(request) -> str | None:
    return request.cookies.get(COOKIE)


def device_of(request) -> dict | None:
    return known(token_of(request))


def seen(device_id: str) -> bool:
    """Stamps when the device was last seen, at most once every SEEN_EVERY seconds; True when it wrote."""
    devices = _all()
    d = next((d for d in devices if d["id"] == device_id), None)
    if d is None:
        return False
    if d.get("seen"):
        try:
            if datetime.now() - datetime.fromisoformat(d["seen"]) < timedelta(seconds=SEEN_EVERY):
                return False
        except ValueError:
            pass
    d["seen"] = _now()
    _write(devices)
    return True


def forget(device_id: str) -> bool:
    devices = _all()
    kept = [d for d in devices if d["id"] != device_id]
    if len(kept) == len(devices):
        return False
    _write(kept)
    return True


def new_code(name: str) -> str:
    global _naming
    _naming = name
    return pairing.new()


def code_name() -> str | None:
    return _naming if pairing.code else None


def take(code: str) -> tuple[str, str] | None:
    """The open code, right and in time: a device paired under the name it was made for. Else None."""
    name = _naming
    if not name or not pairing.take(code):
        return None
    return add(name)


def open_path(request: Request) -> bool:
    """What a device that is not paired may still reach: the page that pairs it, what that page loads, and the
    route it pairs through."""
    p = request.url.path
    return p in ("/pair", "/favicon.svg") or p.startswith("/assets/") or \
        (p == "/api/devices/pair" and request.method == "POST")


def set_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(COOKIE, token, max_age=MAX_AGE, httponly=True, samesite="lax",
                        secure=request.url.scheme == "https")


class Device(BaseModel):
    id: str
    name: str
    added: str
    seen: str | None = None


class DevicesState(BaseModel):
    devices: list[Device]
    here: bool                      # asked from his computer, where devices are added and forgotten
    open: bool                      # Who can open this page lets other devices reach him
    address: str | None = None      # his computer's address on the network
    port: int
    code: str | None = None         # the open code, to his computer only
    code_until: float | None = None
    code_name: str | None = None


class DeviceName(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class PairCode(BaseModel):
    code: str = Field(max_length=12)


class Paired(BaseModel):
    name: str


def router(app: FastAPI) -> APIRouter:
    r = APIRouter(tags=["devices"])

    def state(request: Request) -> DevicesState:
        from winston.setup import lan_address
        here, control = guard.this_computer(request), app.state.cfg.control
        live = here and pairing.code is not None and time.time() < pairing.until
        return DevicesState(devices=[Device(**d) for d in listed()], here=here, open=not guard.loopback(control.host),
                            address=lan_address(), port=control.port, code=pairing.code if live else None,
                            code_until=pairing.until if live else None, code_name=_naming if live else None)

    def only_here(request: Request):
        if not guard.this_computer(request):
            raise HTTPException(403, NOT_HERE)

    @r.get("/api/devices", response_model=DevicesState, summary="Other devices that can open his pages, and the open code")
    async def get_devices(request: Request):
        return state(request)

    @r.post("/api/devices/code", response_model=DevicesState,
            summary="A code for another device to type at /pair, good for ten minutes, once; his computer only")
    async def make_code(body: DeviceName, request: Request):
        only_here(request)
        new_code(body.name.strip() or "Device")
        logger.info(f"devices: a code made for {body.name.strip()!r}")
        return state(request)

    @r.post("/api/devices/pair", response_model=Paired, summary="Pair this device with the code: sets its cookie")
    async def pair(body: PairCode, request: Request, response: Response):
        got = take(body.code)
        if not got:
            logger.warning(f"devices: a wrong or expired code from {request.client.host if request.client else '?'}")
            raise HTTPException(403, WRONG_CODE)
        dev_id, token = got
        set_cookie(response, request, token)
        name = next(d["name"] for d in listed() if d["id"] == dev_id)
        logger.info(f"devices: {name!r} paired")
        return Paired(name=name)

    @r.delete("/api/devices/{device_id}", status_code=204, summary="Forget a device: it must pair again; his computer only")
    async def forget_device(device_id: str, request: Request):
        only_here(request)
        if not forget(device_id):
            raise HTTPException(404, f"No device {device_id}.")
        logger.info(f"devices: {device_id} forgotten")
        return Response(status_code=204)

    return r
