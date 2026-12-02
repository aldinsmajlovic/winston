"""Pairing another device (src/winston/api/devices.py, docs/web-ui.md, Other devices): its key kept only as a
hash, a code that works once, for ten minutes, void after five wrong tries.

    uv run python tests/devices_cases.py
"""
from harness import check, finish_checks, scratch_data

data = scratch_data("winston-devices-")

from winston.api import devices  # noqa: E402

check("none at first", devices.listed(), [])
code = devices.new_code("Phone")
check("a six-digit code", (len(code), code.isdigit(), devices.code_name()), (6, True, "Phone"))
check("a wrong code pairs nothing", devices.take(str((int(code) + 1) % 10 ** 6).zfill(6)), None)
dev_id, token = devices.take(code)
check("the right one pairs, once", (devices.take(code), [d["name"] for d in devices.listed()]), (None, ["Phone"]))
check("kept only as its hash, mode 600",
      (token in devices.path().read_text(), devices.path().stat().st_mode & 0o777), (False, 0o600))
check("listed without the hash", set(devices.listed()[0]), {"id", "name", "added", "seen"})
check("known by its token", devices.known(token)["id"], dev_id)
check("a wrong or missing token is nobody", (devices.known("x" * 43), devices.known(None), devices.known("")),
      (None, None, None))
check("seen writes at most once an hour", (devices.seen(dev_id), devices.seen(dev_id)), (True, False))
spare = devices.new_code("Panel")
for _ in range(5):
    devices.take("not-it")
check("five wrong tries void the code", devices.take(spare), None)
check("forget", (devices.forget(dev_id), devices.known(token), devices.forget(dev_id)), (True, None, False))
_, kept = devices.add("Tablet")
devices.path().write_text("{not json")
check("an unreadable file knows nobody", devices.known(kept), None)

# A throwaway winstond open to the network. Another device is a client from a second address of this computer's
# (a bridge, a VPN), so it is neither loopback nor the address it reaches him at; from that one address alone it
# would be his computer, as a browser on it is. 127.0.0.1 is his computer.
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

import httpx  # noqa: E402

from harness import free_port, winstond_data  # noqa: E402
from winston import setup  # noqa: E402
from winston.api import setup_link  # noqa: E402

ip = setup.lan_address()
listed_addrs = subprocess.run(["ip", "-4", "-o", "addr"], capture_output=True, text=True,
                              check=False).stdout if shutil.which("ip") else ""
addrs = re.findall(r"inet (\d+\.\d+\.\d+\.\d+)/", listed_addrs)
other = next((a for a in addrs if a != ip and not a.startswith("127.")), None)
if not ip or not other:
    finish_checks("devices: a code pairs once, the key kept as its hash, seen hourly, forgotten, an unreadable file "
                  "knows nobody; the server part skipped, this computer has no second network address to come from")
    sys.exit(0)
port = free_port()
winstond_data(data, {"llm": {"model": "fake", "base_url": "http://127.0.0.1:9/v1", "api_key_env": "LLM_API_KEY"},
                     "channels": {"voice": {"enabled": False}, "satellite": {"enabled": False},
                                  "discord": {"enabled": False}},
                     "providers": {"home_assistant": {"enabled": False, "url": "http://127.0.0.1:9"}},
                     "control": {"host": "0.0.0.0", "port": port}})
WINSTON = str(Path(sys.executable).with_name("winston"))


def up(at: int) -> subprocess.Popen:
    """`winston up --no-start` on port `at`, once it answers."""
    (data / "logs").mkdir(exist_ok=True)
    log = data / "logs" / f"up-{at}.log"
    proc = subprocess.Popen([WINSTON, "up", "--no-start"], stdout=log.open("w"), stderr=subprocess.STDOUT)
    for _ in range(80):
        try:
            if httpx.get(f"http://127.0.0.1:{at}/api/health", timeout=1).status_code == 200:
                return proc
        except httpx.HTTPError:
            pass
        time.sleep(0.25)
    proc.kill()
    sys.exit(f"winstond did not start: {log.read_text()[-2000:]}")


here, there = f"http://127.0.0.1:{port}", f"http://{ip}:{port}"


def device() -> httpx.Client:
    """Another device: a client from the second address, with cookies of its own."""
    return httpx.Client(base_url=there, timeout=10, headers={"Origin": there},
                        transport=httpx.HTTPTransport(local_address=other))


proc = up(port)
try:
    check("his computer needs nothing", httpx.get(f"{here}/api/status").status_code, 200)
    r = device().get("/api/status")
    check("another device is asked to pair, told how",
          (r.status_code, "winston devices add" in r.json().get("detail", "")), (401, True))
    r = device().get("/status")
    check("a page goes to /pair", (r.status_code, r.headers.get("location")), (303, "/pair"))
    # Let through: the UI, or 404 where web/dist is not built (a fresh checkout).
    check("/pair is let through", device().get("/pair").status_code in (200, 404), True)
    check("the device list does not", device().get("/api/devices").status_code, 401)
    check("a reverse proxy on his computer is another device",
          httpx.get(f"{here}/api/status", headers={"Host": "winston.lan"}).status_code, 401)
    code = httpx.post(f"{here}/api/devices/code", json={"name": "Phone"}).json()["code"]
    phone = device()
    check("a wrong code is refused", phone.post("/api/devices/pair", json={"code": "abc"}).status_code, 403)
    r = phone.post("/api/devices/pair", json={"code": code})
    c = r.headers.get("set-cookie", "").lower()
    check("the right one pairs it with a lasting Lax httponly cookie",
          (r.status_code, r.json().get("name"), "httponly" in c, "samesite=lax" in c, "max-age=34560000" in c),
          (200, "Phone", True, True, True))
    check("then it is served", phone.get("/api/status").status_code, 200)
    dev = httpx.get(f"{here}/api/devices").json()["devices"][0]
    check("his computer sees when it was last seen", dev["seen"] is not None, True)
    check("a paired device makes no code", phone.post("/api/devices/code", json={"name": "Spare"}).status_code, 403)
    check("nor forgets one", phone.delete(f"/api/devices/{dev['id']}").status_code, 403)
    check("nor pastes a key", phone.put("/api/secrets/LLM_API_KEY", json={"value": "sk-x"}).status_code, 403)
    check("forgotten, it is asked to pair at once",
          (httpx.delete(f"{here}/api/devices/{dev['id']}").status_code, phone.get("/api/status").status_code),
          (204, 401))
    key = setup_link.new_key()                       # setup mode again; the wizard on a phone
    wiz = device()
    wiz.get("/api/setup", params={"key": key})
    r = wiz.post("/api/setup/finish")
    check("the device that finishes setup over the network is paired",
          (devices.COOKIE in r.cookies, wiz.get("/api/status").status_code, [d["name"] for d in devices.listed()]),
          (True, 200, [devices.SETUP_DEVICE]))
    httpx.post(f"{here}/api/lockdown", json={"on": True, "channel": "cli"})
    check("lockdown still closes a paired device", wiz.get("/api/status").status_code, 403)
    httpx.post(f"{here}/api/lockdown", json={"on": False})
finally:
    proc.terminate()
    proc.wait(10)

finish_checks("devices: a code pairs once, the key kept as its hash, seen hourly, forgotten, an unreadable file "
              "knows nobody; another device asked to pair, a reverse proxy too, paired with a code, managed only "
              "from his computer, forgotten at once, the setup device paired at Finish, lockdown still closing")
