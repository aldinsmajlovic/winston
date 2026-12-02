"""Devices other than his computer (docs/web-ui.md, Other devices). Once setup is done, winstond serves another
device only with a key of its own: a random token in the `winston_device` cookie, kept here only as its SHA-256,
in data/state/devices.json. A device gets one by typing a code made on his computer (Status, Devices, or
`winston devices add`): six digits, ten minutes, once, void after five wrong tries."""
import hashlib
import hmac
import json
import os
import secrets
from datetime import datetime, timedelta
from pathlib import Path

from winston.api.ha_link import Pairing
from winston.config import data_dir

COOKIE = "winston_device"
MAX_AGE = 34_560_000            # 400 days, the longest a browser keeps a cookie
SEEN_EVERY = 3600               # seconds between writes of when a device was last seen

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
