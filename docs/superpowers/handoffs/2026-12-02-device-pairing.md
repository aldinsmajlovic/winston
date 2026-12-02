# Handoff: device pairing

2026-12-02. For the next session, on any computer. Read this, then the plan.

- **Plan (approved by Aldin, half built):** `docs/superpowers/plans/2026-12-02-device-pairing.md`, on the
  branch below. Another device opens his pages only once paired with a one-time code made on his computer.
- **Branch:** `device-pairing`, built in the worktree `.claude/worktrees/device-pairing` on the main desktop.
  On another computer: `git fetch origin && git switch device-pairing`. Not merged into `main`.
- **How to run it:** Aldin picked native (`superpowers:executing-plans`): one session builds the tasks, one
  fresh reviewer on the most capable model checks the whole branch at the end. Work in a worktree: another
  session builds the face on `main` (`2026-12-02-face-live.md`).

## Where it stands

- **Task 1, device keys: done** (`api/devices.py`, `tests/devices_cases.py`).
- **Task 2, winstond asks other devices to pair: done.** The middleware branch in `who_may_open`, the four
  routes, the setup device paired at Finish, docs (architecture, decisions, plan's UI track step 4).
  `tests/devices_cases.py`, `setup_link_cases.py`, `lockdown_cases.py` and `api_guard_cases.py` pass;
  `winston check unit` passed before the commit.
- **Task 3, `winston devices`: not started.**
- **Task 4, the pages: half done, in one commit marked WIP.** In it: `web/src/pages/pair.tsx`, the `/pair`
  route, the client's 401 redirect, the Devices card and the new Web address wording on Status and in the
  wizard, the regenerated `schema.d.ts`, and two smoke tests in `web/tests/settings.spec.ts`, both watched
  failing before the UI existed. `tsc -b` passes. Not yet: run the two smoke tests (`pnpm build`, then
  `pnpm smoke -g "adds a device|forgotten goes"`), the whole smoke run, the `control` section's help in
  `config/schema.py`, the docs and screenshots the plan lists, and the plan's Hardening step 2. Then fold
  the WIP commit into Task 4's own (`UI: pair this device, and Devices on Status`).
- **Task 5, on hardware; then the final review; then `superpowers:finishing-a-development-branch`.**

## Rulings so far

The executor's ledger (`.superpowers/sdd/`) is gitignored and stays on the main desktop; these are its rulings.
Start a new ledger and mark Tasks 1 and 2 complete.

- `devices.json` is read on every call, not through an mtime cache as `setup_link` does: two writes in one
  tick of the file system's clock kept the same mtime, and a forgotten device was still known.
- The test's other device connects from a second address of the computer (a Docker bridge, Tailscale), not
  from its own LAN address: from that one, client, server and Host addresses match, which `this_computer`
  rightly calls his computer. On a computer with one address the server part skips and says so.
- "/pair opens" accepts 200 or 404: a worktree has no built `web/dist`, and 404 still shows it was let through.
- `tests/api_guard_cases.py`: an address or local name reached from loopback now gets 401 (a reverse proxy
  is another device, asked to pair); only localhost names get 200. A browser on his computer at
  `http://winston:8700` pairs once.
- The device branch leaves a foreign Host to `same_site`, which runs after `who_may_open` and refuses it with
  its 403 and reason.
- The router is `devices.router`, imported as `devices_router`, as lockdown's is.
- Task 4: `ItemDialog` takes no placeholder, so the Name field has none (the plan said "Kitchen panel"); the
  wizard's "Anyone on your network can control" warning gets the same new wording as Status's.

## Things the next session will not know otherwise

- **Who decides what:** the plan's Design section is the spec (there is no separate one). Its "Not in this
  plan" list (a key limited to the wall, the Home Assistant Webpage card on another address, Assist's
  Wyoming port) stays out unless Aldin asks.
- **Updating breaks other devices once:** after this ships, every device but his computer pairs once. The
  next CHANGELOG entry must say so.
- **The main desktop** runs a release install (data in `~/.local/share/winston`, no graphics card, hosted
  models only). `pnpm smoke` copies that config to a throwaway winstond; Task 5 uses a winstond from the
  branch on a throwaway data folder, never the running instance.
