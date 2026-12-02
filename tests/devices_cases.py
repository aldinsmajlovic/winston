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

finish_checks("devices: a code pairs once, the key kept as its hash, seen hourly, forgotten, an unreadable file "
              "knows nobody")
