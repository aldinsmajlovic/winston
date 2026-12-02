# Device Pairing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Another device opens Winston's pages and API only once paired with a one-time code made on his computer; his computer and his own processes need nothing.

**Architecture:** A device key is a random token the browser keeps in an httponly cookie and winstond keeps only as its SHA-256, in `data/state/devices.json` (`api/devices.py`, shaped like `api/setup_link.py`). The `who_may_open` middleware in `api/app.py` gains one branch: a request that is not `secrets.this_computer(request)`, outside setup mode, without a known device, gets 401 (API) or a redirect to `/pair` (pages). Codes reuse `ha_link.Pairing`. Same port, no second listener.

**Tech Stack:** Python 3 (FastAPI, httpx, pydantic, typer), `uv`; web UI in React + shadcn (`web/`), typed client from `pnpm api`; checks are script-style `tests/*_cases.py` with `harness.check`, and Playwright in `web/tests/`.

**Spec:** None separate. The design is below, from the 2026-12-02 investigation of winstond's guards.

## Design

- **Why.** With Who can open this page set to Every device on your network (`control.host: 0.0.0.0`), every device there has the whole API: memory, every tool, and `PATCH /api/config`, where a changed engine command runs at that engine's next start. A reverse proxy on his computer has it even with `127.0.0.1`, since it arrives from loopback. `same_site` stops other web pages, not other devices.
- **Who needs nothing:** `secrets.this_computer(request)`. The CLI, voice, satellites, Discord and extensions all call `control.url` from his computer.
- **Everyone else, once setup is done:** a paired device. In setup mode the setup key rules as today. Lockdown still closes everything but his computer, paired devices included.
- **Pairing:** on his computer, Status, Devices, Add a device (a name), or `winston devices add NAME`, makes a six-digit code: ten minutes, once, void after five wrong tries. On the device, `/pair` takes it and the answer sets the cookie.
- **Managing** (making a code, forgetting) only from his computer, so a stolen panel cannot mint itself a spare key before it is forgotten. Listing from any served client.
- **The device that finishes setup over the network** is paired at Finish, so the phone that ran the wizard keeps working.
- **Scripts on another machine** pair with curl and a cookie jar; no extra code.
- **Not in this plan:** a key limited to the wall (UI track step 4); the Home Assistant Webpage card when Home Assistant is on another address (a cross-site iframe does not send a Lax cookie; it would need a token in the card's URL); Assist's Wyoming port, which has no auth by protocol; a login for his computer itself.

## Global Constraints

- Work on a branch or worktree (`superpowers:using-git-worktrees`). Others commit to `main`: never stage files this plan does not name.
- Commits are signed off: `git commit -s`. End each message with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- No em dashes anywhere; `just lint` checks. No personal data in code, tests, docs or screenshots.
- "His computer" means `secrets.this_computer(request)`, unchanged. Do not use `secrets.loopback(client)` for the device check: that lets a reverse proxy through.
- Cookie: `winston_device`, httponly, `samesite="lax"`, `max_age=34_560_000` (400 days, Chrome's cap), `secure=request.url.scheme == "https"`.
- Code: `ha_link.Pairing`, so six digits, `CODE_SECS = 600`, `CODE_TRIES = 5`.
- Stored: SHA-256 hex of the token only, compared with `hmac.compare_digest`; file mode 600, written atomically as `setup_link._write` does. A file that cannot be read knows no device (fail closed).
- Open without a device: `GET /pair`, `/assets/*`, `/favicon.svg`, `POST /api/devices/pair`. Nothing else.
- Keys are still pasted on his computer only: `secrets.guard` does not change.
- The next release's CHANGELOG entry says that after updating, other devices pair once (Status, Devices).
- A change is not done until the docs say it exists (`docs/writing-docs.md`); each task carries its own docs.

## Review Focus

1. **A reverse proxy on his computer** (loopback client, `Host: winston.lan`) is another device and is asked to pair. Pinned in Task 2.
2. **An existing install open to the network, after updating:** each other device gets words that say how to pair (an API 401 detail naming `winston devices add`, a page redirected to `/pair`), never a bare error or blank page. Pinned in Task 2 and Task 4.
3. **A device forgotten while its page is open** is refused at its next request, and the open page goes to `/pair`. Pinned in Task 2 (401 at once) and Task 4 (the client's redirect).
4. **A paired device** cannot make a code, forget a device or paste a key. Pinned in Task 2.
5. **The phone that ran setup over the network** is still served after Finish, and lockdown still closes it. Pinned in Task 2.

---

### Task 1: Device keys

**Files:**
- Create: `src/winston/api/devices.py`
- Test: `tests/devices_cases.py` (new; `winston check unit` picks up `*_cases.py`)

**Interfaces:**
- Produces, in `winston.api.devices`:
  - `COOKIE = "winston_device"`, `MAX_AGE = 34_560_000`, `SEEN_EVERY = 3600`
  - `pairing = Pairing()` (from `winston.api.ha_link`)
  - `path() -> Path`: `data_dir() / "state/devices.json"`, holding `{"devices": [{"id", "name", "sha256", "added", "seen"}]}`
  - `listed() -> list[dict]`: each `{"id", "name", "added", "seen"}`, never the hash. `added` and `seen` are `datetime.now().isoformat(timespec="seconds")`; `seen` is None until first seen
  - `add(name: str) -> tuple[str, str]`: `(id, token)`; id `secrets.token_hex(4)`, token `secrets.token_urlsafe(32)`
  - `known(token: str | None) -> dict | None`: the stored device (with `id`, `name`) whose hash matches, else None
  - `token_of(request) -> str | None`: the cookie. `device_of(request) -> dict | None`: `known(token_of(request))`
  - `seen(device_id: str) -> bool`: stamps `seen` when it is None or older than `SEEN_EVERY`; True when it wrote
  - `forget(device_id: str) -> bool`
  - `new_code(name: str) -> str`: `pairing.new()`, keeping the name for `take`. `code_name() -> str | None`
  - `take(code: str) -> tuple[str, str] | None`: the right code in time adds a device under the kept name and returns `add`'s answer; else None

- [ ] **Step 1: Write the failing test.** Top of `tests/devices_cases.py`, harness style (`data = scratch_data("winston-devices-")` before importing winston):

```python
from winston.api import devices
check("none at first", devices.listed(), [])
code = devices.new_code("Phone")
check("a six-digit code", (len(code), code.isdigit()), (6, True))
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
```

- [ ] **Step 2: Run it to see it fail.** `uv run python tests/devices_cases.py`. Expected: `ModuleNotFoundError` or `ImportError` for `winston.api.devices`.
- [ ] **Step 3: Implement `src/winston/api/devices.py`.** Read with an mtime cache and write atomically, as `setup_link.state()` and `_write()` do. `known` hashes the token once and compares it with every stored hash.
- [ ] **Step 4: Run it to see it pass.** Same command; every check passes and `finish_checks` prints its line.
- [ ] **Step 5: Commit.** `git add src/winston/api/devices.py tests/devices_cases.py && git commit -s -m "Devices: keys for other devices, kept as their hash"`

### Task 2: winstond asks other devices to pair

**Files:**
- Modify: `src/winston/api/devices.py` (router, copy, `open_path`, `set_cookie`)
- Modify: `src/winston/api/app.py`: `include_router` beside `lockdown_router(app)` (~line 891); `who_may_open` (~939-967); `setup_finish` (~1021)
- Test: `tests/devices_cases.py` (second part)
- Docs: `docs/architecture.md` (Keys list ~213; Setup mode ~111), `docs/decisions.md`, `docs/plan.md` (a Status line under UI track step 4)

**Interfaces:**
- Consumes: Task 1.
- Produces, in `winston.api.devices`:
  - Copy constants, exact:
    - `NOT_PAIRED = "This device is not paired. On the computer Winston runs on, select Add a device on Status (or run winston devices add), then type the code at /pair."`
    - `WRONG_CODE = "That code did not work. A code works once, for ten minutes; make a new one on the computer Winston runs on."`
    - `NOT_HERE = "Devices are added and forgotten on the computer Winston runs on."`
    - `SETUP_DEVICE = "The device setup ran on"`
  - `open_path(request) -> bool`: the open paths in Global Constraints
  - `set_cookie(response, request, token: str) -> None`: the cookie as Global Constraints pins it
  - Models: `Device(id: str, name: str, added: str, seen: str | None)`; `DevicesState(devices: list[Device], here: bool, open: bool, address: str | None, port: int, code: str | None, code_until: float | None, code_name: str | None)`, where `open` is the saved `control.host` not loopback, `address` is `winston.setup.lan_address()`, and the code fields are filled only when `here`; `DeviceName(name: str)` (stripped, 1 to 60 characters); `PairCode(code: str)` (at most 12 characters); `Paired(name: str)`
  - `devices_router(app: FastAPI) -> APIRouter`:
    - `GET /api/devices` -> `DevicesState`
    - `POST /api/devices/code` (`DeviceName`) -> `DevicesState`; 403 `NOT_HERE` unless `this_computer`
    - `POST /api/devices/pair` (`PairCode`) -> `Paired` and the cookie; 403 `WRONG_CODE`
    - `DELETE /api/devices/{device_id}` -> 204; 403 `NOT_HERE` unless `this_computer`; 404 when unknown

- [ ] **Step 1: Write the failing test.** Append to `tests/devices_cases.py`. Start a throwaway winstond as `tests/setup_link_cases.py` does (copy its `up()`; skip with a printed line when `setup.lan_address()` is None), configured with `"control": {"host": "0.0.0.0", "port": port}` and voice, satellite, Discord and Home Assistant off. `here, there = f"http://127.0.0.1:{port}", f"http://{ip}:{port}"`.

```python
check("his computer needs nothing", httpx.get(f"{here}/api/status").status_code, 200)
r = httpx.get(f"{there}/api/status")
check("another device is asked to pair, told how", (r.status_code, "winston devices add" in r.json()["detail"]), (401, True))
r = httpx.get(f"{there}/status")
check("a page goes to /pair", (r.status_code, r.headers.get("location")), (303, "/pair"))
check("/pair opens", httpx.get(f"{there}/pair").status_code, 200)
check("the device list does not", httpx.get(f"{there}/api/devices").status_code, 401)
check("a reverse proxy on his computer is another device",
      httpx.get(f"{here}/api/status", headers={"Host": "winston.lan"}).status_code, 401)
code = httpx.post(f"{here}/api/devices/code", json={"name": "Phone"}).json()["code"]
phone = httpx.Client(base_url=there, timeout=10, headers={"Origin": there})
check("a wrong code is refused", phone.post("/api/devices/pair", json={"code": "abc"}).status_code, 403)
r = phone.post("/api/devices/pair", json={"code": code})
c = r.headers.get("set-cookie", "").lower()
check("the right one pairs it with a lasting Lax httponly cookie",
      (r.status_code, r.json()["name"], "httponly" in c, "samesite=lax" in c, "max-age=34560000" in c),
      (200, "Phone", True, True, True))
check("then it is served", phone.get("/api/status").status_code, 200)
dev = httpx.get(f"{here}/api/devices").json()["devices"][0]
check("his computer sees when it was last seen", dev["seen"] is not None, True)
check("a paired device makes no code", phone.post("/api/devices/code", json={"name": "Spare"}).status_code, 403)
check("nor forgets one", phone.delete(f"/api/devices/{dev['id']}").status_code, 403)
check("nor pastes a key", phone.put("/api/secrets/LLM_API_KEY", json={"value": "sk-x"}).status_code, 403)
check("forgotten, it is asked to pair at once",
      (httpx.delete(f"{here}/api/devices/{dev['id']}").status_code, phone.get("/api/status").status_code), (204, 401))
key = setup_link.new_key()                       # setup mode again; the wizard on a phone
wiz = httpx.Client(base_url=there, timeout=10, headers={"Origin": there})
wiz.get("/api/setup", params={"key": key})
r = wiz.post("/api/setup/finish")
check("the device that finishes setup over the network is paired",
      (devices.COOKIE in r.cookies, wiz.get("/api/status").status_code, [d["name"] for d in devices.listed()]),
      (True, 200, [devices.SETUP_DEVICE]))
httpx.post(f"{here}/api/lockdown", json={"on": True, "channel": "cli"})
check("lockdown still closes a paired device", wiz.get("/api/status").status_code, 403)
httpx.post(f"{here}/api/lockdown", json={"on": False})
```

- [ ] **Step 2: Run it to see it fail.** `uv run python tests/devices_cases.py`. Expected: the first unpaired check fails (200, not 401).
- [ ] **Step 3: Add the router, copy, `open_path` and `set_cookie` to `devices.py`**, and include the router in `app.py` beside `lockdown_router(app)`.
- [ ] **Step 4: Add the branch to `who_may_open`**, after the existing `if why:` refusal and before `call_next`. The order matters (lockdown, then setup, then devices), so:

```python
device = None
if not setup_link.active() and not secrets.this_computer(request) and not devices.open_path(request):
    device = devices.device_of(request)
    if not device:
        return (JSONResponse({"detail": devices.NOT_PAIRED}, status_code=401) if request.url.path.startswith("/api/")
                else RedirectResponse("/pair", status_code=303))
# ... after `response = await call_next(request)`:
if device and devices.seen(device["id"]):
    devices.set_cookie(response, request, devices.token_of(request))   # slides the 400 days
```

- [ ] **Step 5: Pair the setup device at Finish.** In `setup_finish`, take `response: Response`. Before `setup_link.finish()`, note `pair = setup_link.key_of(request) and not secrets.loopback(app.state.cfg.control.host)`. After it, when `pair`: `_, token = devices.add(devices.SETUP_DEVICE)` and `devices.set_cookie(response, request, token)`.
- [ ] **Step 6: Run it to see it pass**, then `uv run python tests/setup_link_cases.py` and `tests/lockdown_cases.py`, unchanged and passing.
- [ ] **Step 7: Docs.**
  - `architecture.md`, Keys: one bullet saying another device than his computer, once setup is done, needs a device key, with the cookie, where the hash is kept, the three routes, the code's limits, 401 and `/pair`, and that codes and forgetting are his computer's only.
  - `architecture.md`, Setup mode: the device that finishes it over the network is paired.
  - `decisions.md`: `- 2026-12-02: Other devices pair with a code and keep a device key in a cookie, on winstond's own port, in place of the panel endpoint's second listener with per-panel tokens (UI track step 4). Why: open to the network, any device there had the whole API, an engine's command included, and a reverse proxy on his computer had it with the page open to his computer alone; one check in the middleware covers every route, pages and live feeds included, and 8710 went to the Home Assistant integration. A key limited to the wall waits for the panel.`
  - `plan.md`, under UI track step 4: `- **Status 2026-12-02: pairing done in its place, on the same port** (Hardening track step 2); a key limited to the wall is still open.`
- [ ] **Step 8: Commit.** `git add src/winston/api/devices.py src/winston/api/app.py tests/devices_cases.py docs/architecture.md docs/decisions.md docs/plan.md && git commit -s -m "winstond: another device pairs with a code before it is served"`

### Task 3: `winston devices`

**Files:**
- Modify: `src/winston/cli/main.py` (a `devices_app` Typer with `invoke_without_command=True`, as `diary_app` is; calls through `_call` and `_ok`)
- Test: `tests/devices_cases.py` (third part, while its winstond runs)
- Docs: `docs/running.md` (the command block at the top, after `winston lockdown`)

**Interfaces:**
- Consumes: Task 2's routes.
- Output, exact:
  - `winston devices`: one line each, `{id}  {name}  added {added[:10]}  seen {seen[:16] with T as a space, or "never"}`. With none: `No devices paired. Add one with: winston devices add NAME`
  - `winston devices add NAME`: `Type {code} at http://{address}:{port}/pair on the device. Works until {HH:MM}, once.` When `open` is false, a second line: `Only this computer opens his pages now: set Who can open this page on Status to Every device on your network first.` With no `address`, `his computer's address` in its place.
  - `winston devices forget ID`: `Forgot {name}.`; unknown: `No device {id}.` and exit code 1

- [ ] **Step 1: Write the failing test.**

```python
out = subprocess.run([WINSTON, "devices", "add", "Laptop"], capture_output=True, text=True).stdout
m = re.search(rf"Type (\d{{6}}) at http://\S+:{port}/pair on the device", out)
check("winston devices add prints a code and where to type it", bool(m), True)
check("which pairs", httpx.post(f"{there}/api/devices/pair", json={"code": m and m.group(1)},
                                headers={"Origin": there}).status_code, 200)
out = subprocess.run([WINSTON, "devices"], capture_output=True, text=True).stdout
check("winston devices lists it", "Laptop" in out, True)
lap = next(d for d in devices.listed() if d["name"] == "Laptop")
r = subprocess.run([WINSTON, "devices", "forget", lap["id"]], capture_output=True, text=True)
check("forget", (r.returncode, "Forgot Laptop." in r.stdout), (0, True))
r = subprocess.run([WINSTON, "devices", "forget", "nope"], capture_output=True, text=True)
check("an unknown one says so", (r.returncode, "No device nope." in r.stdout + r.stderr), (1, True))
```

- [ ] **Step 2: Run it to see it fail.** Expected: `winston devices` is not a command (the regex check fails).
- [ ] **Step 3: Implement** the three commands with the output above.
- [ ] **Step 4: Run it to see it pass.**
- [ ] **Step 5: Docs.** `running.md`: `uv run winston devices add NAME  # a code another device types at /pair; also forget ID, and none lists them`.
- [ ] **Step 6: Commit.** `git add src/winston/cli/main.py tests/devices_cases.py docs/running.md && git commit -s -m "CLI: winston devices adds, lists and forgets other devices"`

### Task 4: The pages

**Files:**
- Create: `web/src/pages/pair.tsx`
- Modify: `web/src/App.tsx` (route `/pair` outside `SettingsLayout` and without `SetupFirst`; `EngineToasts` left out on `/pair` as on `/wall`)
- Modify: `web/src/api/client.ts` (export `Device`, `DevicesState`; the 401 redirect)
- Modify: `web/src/pages/status.tsx` (`DevicesCard` after `LockdownCard`, ~line 618; the Web address warning ~line 622)
- Modify: `web/src/pages/setup.tsx` (~line 410)
- Modify: `src/winston/config/schema.py:873` (the `control` section's help)
- Regenerate: `web/src/api/schema.d.ts` (`pnpm api`)
- Test: `web/tests/settings.spec.ts` (after the Status test at ~line 451)
- Docs: `docs/web-ui.md`, `docs/setup.md` (step 5), `docs/lockdown.md`, `docs/announcements.md`, `docs/plan.md`; screenshots `status`, `setup-who` and a new `pair`, light and dark

**Interfaces:**
- Consumes: Task 2's routes and models.
- Copy, exact (`{name}` is `assistant.name`, as elsewhere on Status):
  - Pair page, which cannot read the config: title `Pair this device`; line `On the computer Winston runs on, select Add a device under Devices on Status, or run winston devices add there. Type the code it shows.`; field label `Code` (`inputMode="numeric"`, `autoComplete="one-time-code"`); button `Pair`. Paired: `window.location.assign('/')`. Refused: `errorText(error)` under the field.
  - Devices card: title `Devices`; description `Other devices that can open these pages. One you forget is asked for a new code at once.`; a row per device, its name, `Added {date}` and `Last seen {time}` or `Not yet`; row menu `Forget` (destructive, confirmed: `Forget {device}?`, line `It is asked for a new code the next time it opens a page.`); button `Add a device` opens `ItemDialog` with key label `Name`, placeholder `Kitchen panel`. While a code is open, as Ways to talk shows its code (~line 433): `Type this code at http://{address}:{port}/pair on the device:`, the code large, `Works until {time}, once.`
  - When `here` is false: no Add or Forget, and `Devices are added and forgotten on the computer {name} runs on.`
  - When `open` is false: muted `Only his computer opens these pages now. Set Who can open this page to Every device on your network for a device to pair.`
  - Web address warning: `Every device on your network can reach these pages, and one you pair under Devices can control {name}{haSetUp ? ' and your home' : ''}.`
  - `schema.py` section help: `Where this page and Winston's API are served. Another device opens them once paired, under Devices on Status.`
  - Setup step 5, after the address sentence: ` This one is paired when you finish; other devices pair with a code from Status.`
- `client.ts`: `fetchClient.use({ onResponse })` sends the window to `/pair` on a 401, unless already there.

- [ ] **Step 1: Write the failing smoke test** (the smoke winstond is this computer, so `/pair` takes a code there too):

```ts
test('Status adds a device with a code, /pair takes it, and Forget removes it', async ({ page }) => {
  await page.goto('/status')
  await page.getByRole('button', { name: 'Add a device' }).click()
  await page.getByLabel('Name').fill('Phone')
  await page.getByRole('dialog').getByRole('button').last().click()
  const code = (await page.getByText(/^\d{6}$/).textContent())!
  await page.goto('/pair')
  await page.getByLabel('Code').fill(code)
  await page.getByRole('button', { name: 'Pair' }).click()
  await expect(page).not.toHaveURL(/\/pair/)
  await page.goto('/status')
  await expect(page.getByText('Phone')).toBeVisible()
  await page.getByRole('row', { name: /Phone/ }).getByRole('button').click()
  await page.getByRole('menuitem', { name: 'Forget' }).click()
  await page.getByRole('alertdialog').getByRole('button', { name: 'Forget' }).click()
  await expect(page.getByText('Phone')).toHaveCount(0)
})

test('a page whose device was forgotten goes to /pair', async ({ page }) => {
  await page.route('**/api/status', (r) => r.fulfill({ status: 401, contentType: 'application/json', body: '{"detail":"x"}' }))
  await page.goto('/status')
  await expect(page).toHaveURL(/\/pair$/)
})
```

- [ ] **Step 2: Run it to see it fail.** `cd web && pnpm smoke -g "adds a device"`. Expected: no `Add a device` button.
- [ ] **Step 3: Implement** the files above, then `pnpm api`.
- [ ] **Step 4: Run it to see it pass**, then the whole `pnpm smoke`, `uv run python tests/schema_copy_cases.py` and `just lint`.
- [ ] **Step 5: Docs.**
  - `web-ui.md`, lines 7-10: another device opens the pages once paired. A new section, `## Other devices`, holds pairing, forgetting, scripts (`curl -c jar -H 'content-type: application/json' -d '{"code":"123456"}' http://<address>:8700/api/devices/pair`, then `-b jar`), the `pair` shot, and what it does not cover (the wall limited to its own page; a Webpage card in a Home Assistant on another address, whose frame does not get the cookie). Line ~99 points the Webpage card at that limit. Status: a Devices bullet and the new Web address wording.
  - `setup.md`, step 5: the finishing device is paired; others pair.
  - `lockdown.md`: line 36 says paired devices too; "Settings while it is off" says a paired device keeps them.
  - `announcements.md` line 60: from another machine, pair it first (link to the new section).
  - `plan.md`, Hardening track: `2. **Other devices pair (added 2026-12-02).**` with one sentence of what it is, an **Accept** line (Task 5's checks), and `**Status 2026-12-02: built, waiting for the on-hardware check.**` with the counts from `devices_cases.py` and the smoke run.
  - Screenshots, 1400x860 per `writing-docs.md`, against a throwaway winstond with made-up device names: `status`, `setup-who`, `pair`.
- [ ] **Step 6: Commit.** `git add web/src src/winston/config/schema.py web/tests/settings.spec.ts docs && git commit -s -m "UI: pair this device, and Devices on Status"`

### Task 5: On hardware

**Files:**
- Modify: `docs/plan.md` (the Status line Task 4 added)

- [ ] **Step 1:** `uv run winston check unit`, `pnpm smoke` and `just lint` pass on the branch.
- [ ] **Step 2:** A winstond from the branch with a throwaway data directory, open to the network. From a phone on the network: its address goes to `/pair`; a code from Status pairs it; Talk answers a typed line; Forget on Status sends its next action to `/pair`; `winston devices add` pairs it again.
- [ ] **Step 3:** If a reverse proxy runs on the computer, a page through it asks to pair.
- [ ] **Step 4:** The Status line in `plan.md` says what passed, with the phone's browser named and anything not checked. Commit: `git add docs/plan.md && git commit -s -m "Plan: device pairing checked on hardware"`
