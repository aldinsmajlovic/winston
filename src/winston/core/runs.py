"""Script runs (plan: Scripts track; docs/home-assistant.md): a Home Assistant script started by voice is
something running in the house, not a one-off command. winstond keeps the runs: which script, who started it,
when, the entities it touches and how they were before, so it can be asked whether it is on, stopped, and the
house put back.

- **Start** (`Runs.start`): a `single` script already running is not called again. Otherwise the entities it
  touches (Home Assistant's own `search/related`, plus any entity or area passed in its fields, lights and
  switches and the like only) are saved as they are, then it runs through REST, waiting SCRIPT_WAIT.
  An entity another run holds keeps that run's saved state, so a second show never saves the first one's
  colour as "before".
- **Running or not** is read from the script's traces (`trace/list`), not its state: on 2026-12-02 a cancelled
  run left `script.hallway_rainbow` `on` for 85 minutes. A run started in Home Assistant itself (its dashboard)
  is found the same way, with nothing saved. Without an administrator's token there are no traces, and the
  state is all there is.
- **Stop** (`Runs.stop`): the script is turned off, then the house is put back as the script's setting says
  (`restore` on its row: what it touched, by default, from the saved states through `scene.apply`; a scene; a
  stop script; or nothing).
- **An end it did not reach** (a run cut off mid-delay by someone else, or one that failed) is put back the
  same way; a failure is also said through the speakers. A run that ends by itself is left alone: it ran its
  own ending.
- **Kept in `state/runs.json`**, so a winstond restart loses nothing and the saved states outlive a Home
  Assistant restart (a `scene.create` scene does not).

Channels reach the keeper through winstond (`/api/scripts/...`); `start`, `stop` and `free` below pick the
keeper in this process, winstond, or Home Assistant directly when winstond cannot be reached."""
from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Literal

import aiohttp
import httpx
from loguru import logger
from pydantic import BaseModel, Field

from winston.config import resolve
from winston.config.schema import WinstonConfig
from winston.core.common import key

RESTORABLE = {"light", "switch", "fan", "cover", "input_boolean"}   # what "put back" means; never music or sensors
FOLLOW_SECS = 3         # how often the traces are read while a run is live
IDLE_SECS = 60          # and otherwise, besides Home Assistant's own state changes
KEEP_ENDED = 20         # ended runs kept, for the page and for "what ran?"
SETTLE_SECS = 10        # without traces: how long after a start an `off` script may still be starting
ALREADY = "Already running, since {since}. Not started again."
AGAIN = "Started again. It is still running in Home Assistant."


class Run(BaseModel):
    id: str
    script: str                                     # its entity id
    name: str                                       # Home Assistant's name for it
    by: str                                         # who started it: a channel, "extension:spotify", "Home Assistant"
    started: float
    holds: list[str] = []                           # entities it touches, to put back
    saved: dict[str, dict] = {}                     # entity -> {"state": ..., attributes...} before it started
    names: dict[str, str] = {}                      # entity -> Home Assistant's name, for the stamp and put_back
    known: list[str] = []                           # its script's traces from before it started (not this run's)
    trace: str | None = None                        # its newest trace in Home Assistant
    ended: float | None = None
    how: Literal["finished", "stopped", "cut short", "failed", "not started"] | None = None
    error: str | None = None
    put_back: str | None = None                     # what was put back when it ended, in words
    stopping: bool = False                          # being stopped by Winston: refresh leaves it alone

    @property
    def live(self) -> bool:
        return self.ended is None


class RunView(BaseModel):
    """A run as the page shows it."""
    id: str
    script: str
    name: str
    by: str
    started: float
    holds: list[str]
    ended: float | None = None
    how: str | None = None
    error: str | None = None
    put_back: str | None = None
    can_put_back: bool = Field(description="Something was saved before it started, so a stop can put it back")


def path():
    return resolve("state/runs.json")


def load() -> list[Run]:
    try:
        return [Run(**r) for r in json.loads(path().read_text())]
    except (OSError, ValueError, TypeError):
        return []


def live_runs() -> list[Run]:
    """The runs going on now, as winstond last wrote them; read by channels for the stamp and the light tools."""
    return [r for r in load() if r.live]


def hhmm(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M")


def stamp_text(runs: list[Run] | None = None) -> str:
    """What runs now, for the stamp on a message (brain.Clock): "Hallway rainbow (Hallway taklampa) since
    21:02". Empty when nothing runs."""
    runs = live_runs() if runs is None else runs
    parts = []
    for r in runs:
        held = ", ".join(r.names.get(e, e) for e in r.holds)
        parts.append(f"{r.name}{f' ({held})' if held else ''} since {hhmm(r.started)}")
    return "; ".join(parts)


_names: dict[str, str] = {}        # entity -> Home Assistant's name, as last read; kept on each run (Run.names), since
                                   # the channels' processes read the runs from the file


def _ts(iso: str | None) -> float:
    try:
        return datetime.fromisoformat(iso).timestamp() if iso else 0.0
    except ValueError:
        return 0.0


def restore_setting(cfg: WinstonConfig, script: str) -> str:
    ha = cfg.providers.home_assistant
    ent = ha.expose.get(script) if ha else None
    return (ent.restore if ent else None) or "touched"


class Runs:
    """The keeper, in winstond. `say` speaks a line through the speakers (a failed run)."""

    def __init__(self, cfg: WinstonConfig, say: Callable[[str], None] | None = None):
        self.cfg, self.say = cfg, say
        self.runs = load()
        self._poke = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._uids: dict[str, str] = {}             # script entity -> its registry id, which its traces use
        self.on_change: Callable[[], None] | None = None

    # ------------------------------------------------------------ bookkeeping

    def live(self) -> list[Run]:
        return [r for r in self.runs if r.live]

    def save(self) -> None:
        ended = [r for r in self.runs if not r.live][-KEEP_ENDED:]
        self.runs = [r for r in self.runs if r.live or r in ended]
        p = path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps([r.model_dump() for r in self.runs], indent=1))
        tmp.replace(p)
        if self.on_change:
            self.on_change()

    def views(self) -> list[RunView]:
        return [RunView(**r.model_dump(exclude={"saved", "known", "trace", "stopping"}), can_put_back=bool(r.saved))
                for r in reversed(self.runs)]

    def _end(self, r: Run, how: str, error: str | None = None) -> None:
        r.ended, r.how, r.error, r.stopping = time.time(), how, error, False
        logger.info(f"script run {r.name}: {how}{f' ({error})' if error else ''}{f'; {r.put_back}' if r.put_back else ''}")

    def find(self, which: str | None) -> Run | None:
        """A live run by its script's entity id, Home Assistant's name, or one of the names it is exposed with;
        the newest when which is empty or "that"."""
        live = self.live()
        if not which or key(which) in ("that", "it", "this", "the show"):
            return max(live, key=lambda r: r.started, default=None)
        k = key(which)
        ha = self.cfg.providers.home_assistant
        for r in sorted(live, key=lambda r: -r.started):
            ent = ha.expose.get(r.script) if ha else None
            names = {key(r.script), key(r.script.split(".", 1)[1].replace("_", " ")), key(r.name),
                     *(key(n) for n in ([ent.name] if ent and ent.name else []) + (ent.aliases if ent else []))}
            if k in names or any(k in n or n in k for n in names if len(n) > 3):
                return r
        return None

    # ------------------------------------------------------------ Home Assistant

    def _client(self):
        from winston.providers.home_assistant import HomeAssistant
        return HomeAssistant(self.cfg)

    def _scripts(self) -> list[str]:
        ha = self.cfg.providers.home_assistant
        return sorted(e for e in (ha.expose if ha else {}) if e.startswith("script."))

    async def _service(self, domain: str, service: str, data: dict) -> None:
        c = self._client()
        async with httpx.AsyncClient(timeout=15) as h:
            r = await h.post(f"{c.url}/api/services/{domain}/{service}", json=data,
                             headers={"Authorization": f"Bearer {c.token}"})
        if r.status_code >= 400:
            raise RuntimeError(f"{domain}.{service}: Home Assistant answered {r.status_code}: {r.text[:200]}")

    async def _states(self) -> dict[str, dict]:
        return {s["entity_id"]: s for s in await self._client().get("/api/states")}

    async def _before(self, holds: list[str], at: float) -> dict[str, dict]:
        """The holds' states just before `at`, from Home Assistant's history: the "before" of a run started there,
        which Winston sees only once it runs (2026-12-02: the rainbow started from his dashboard and stopped
        from the page left the lamp on its last colour). Empty without the recorder."""
        if not holds:
            return {}
        from urllib.parse import quote
        when = quote(datetime.fromtimestamp(at - 1, tz=UTC).isoformat())
        try:
            got = await self._client().get(f"/api/history/period/{when}?filter_entity_id={','.join(holds)}"
                                           f"&end_time={when}")
        except Exception as e:                                          # noqa: BLE001  (put back nothing then)
            logger.warning(f"script runs: no history to put back from: {e}")
            return {}
        saved = {}
        for states in got or []:
            if states and (s := states[0]).get("state") not in ("unavailable", "unknown", None):
                saved[s["entity_id"]] = {"state": s["state"], **(s.get("attributes") or {})}
        return saved

    async def _ws(self, calls: Callable):
        from winston.providers.home_assistant import _Socket
        c = self._client()
        async with c._session() as s, _Socket(s, c.url, c.token) as ws:
            return await calls(ws)

    async def _uid(self, ws, script: str) -> str:
        """The script's registry id, which its traces and its service are named by (it stays when renamed)."""
        from winston.providers.home_assistant import HAError
        if script not in self._uids:
            try:
                self._uids[script] = (await ws.call("config/entity_registry/get", entity_id=script) or {}).get(
                    "unique_id") or script.split(".", 1)[1]
            except HAError:
                self._uids[script] = script.split(".", 1)[1]
        return self._uids[script]

    async def _traces(self, ws) -> list[dict] | None:
        from winston.providers.home_assistant import HAError
        try:
            return await ws.call("trace/list", domain="script") or []
        except HAError:                                     # not an administrator's token
            return None

    async def touched(self, ws, script: str, args: dict) -> list[str]:
        """What a run of script changes that can be put back: the entities its config names (Home Assistant's
        `search/related`, one script deep), and the entities and areas passed in its fields."""
        from winston.providers.home_assistant import HAError
        found: set[str] = set()

        async def related(kind: str, item: str) -> dict:
            try:
                return await ws.call("search/related", item_type=kind, item_id=item) or {}
            except HAError:
                return {}
        rel = await related("script", script)
        found |= set(rel.get("entity") or [])
        for inner in rel.get("script") or []:
            if inner != script:
                found |= set((await related("script", inner)).get("entity") or [])
        said = [v for a in args.values() for v in (a if isinstance(a, list) else [a]) if isinstance(v, str)]
        found |= {v for v in said if v.split(".", 1)[0] in RESTORABLE and "." in v}
        if any("." not in v for v in said):
            try:
                areas = await ws.call("config/area_registry/list") or []
            except HAError:
                areas = []
            for a in areas:
                if any(key(v) in {key(a["area_id"]), key(a.get("name") or ""), *map(key, a.get("aliases") or [])}
                       for v in said if "." not in v):
                    found |= set((await related("area", a["area_id"])).get("entity") or [])
        return sorted(e for e in found if e.split(".", 1)[0] in RESTORABLE)

    # ------------------------------------------------------------ start, stop, free

    async def start(self, script: str, args: dict, by: str) -> str:
        """Run a script as a run: the text a tool answers with (as HomeAssistant.call_tool)."""
        from winston.providers.home_assistant import STILL_RUNNING
        client = self._client()
        try:
            st = (await self._states()).get(script)
        except Exception as e:                                          # noqa: BLE001
            return f"Error: Home Assistant not reachable: {e}"
        if st is None:
            return f"Error: Home Assistant has no {script}"
        attrs = st.get("attributes") or {}
        mine = next((r for r in self.live() if r.script == script), None)
        if mine and attrs.get("mode", "single") == "single":   # it may have ended since the last read
            try:
                await self.refresh()
            except Exception as e:                                      # noqa: BLE001
                logger.warning(f"script runs: {e}")
            mine = next((r for r in self.live() if r.script == script), None)
        if attrs.get("mode", "single") == "single" and (mine or (st.get("state") == "on" and attrs.get("current"))):
            since = hhmm(mine.started) if mine else "before"
            return json.dumps({"success": True, "result": ALREADY.format(since=since)})

        async def prepare(ws):
            return await self._uid(ws, script), await self._traces(ws), await self.touched(ws, script, args)
        try:
            uid, traces, holds = await self._ws(prepare)
            states = await self._states()
        except Exception as e:                                          # noqa: BLE001  (runs without saving)
            logger.warning(f"script run {script}: could not read what it touches: {e}")
            uid, traces, holds, states = script.split(".", 1)[1], None, [], {}
        for e in holds:
            _names[e] = (states.get(e) or {}).get("attributes", {}).get("friendly_name") or e
        saved = {}
        for e in holds:
            other = next((r for r in self.live() if e in r.saved), None)
            if other is not None:
                saved[e] = other.saved[e]                   # held by a run already: its "before", not its colour
            elif (s := states.get(e)) and s.get("state") not in ("unavailable", "unknown"):
                saved[e] = {"state": s["state"], **(s.get("attributes") or {})}
        if mine:                                            # restart, queued, parallel: one run goes on
            run = mine
            run.holds = sorted(set(run.holds) | set(holds))
            run.saved = {**saved, **run.saved}
            run.names = {**run.names, **{e: _names[e] for e in holds}}
        else:
            run = Run(id=uuid.uuid4().hex[:12], script=script, name=attrs.get("friendly_name") or script, by=by,
                      started=time.time(), holds=holds, saved=saved, names={e: _names[e] for e in holds},
                      known=[t["run_id"] for t in traces or [] if t.get("item_id") == uid])
            self.runs.append(run)
        self.save()
        try:
            out = await client.run_script(script, args)
        except Exception as e:                                          # noqa: BLE001  (said as the tool's error)
            if mine:
                return f"Error: {e}"
            # A script that failed within the wait answers with its error too, after changing things: a trace
            # of this run says it ran, and then what it left is put back as for a failure seen later.
            async def ran(ws):
                return [t for t in await self._traces(ws) or [] if t.get("item_id") == uid and t["run_id"] not in run.known]
            try:
                started = await self._ws(ran)
            except Exception:                                           # noqa: BLE001  (Home Assistant away)
                started = []
            if started:
                await self._put_back(run)
            self._end(run, "failed" if started else "not started", str(e))
            self.save()
            return f"Error: {e}" + (f". {run.put_back}" if started and run.put_back else "")
        if out is None:
            self._poke.set()
            return json.dumps({"success": True, "result": AGAIN if mine else STILL_RUNNING})
        if not mine:
            # A quick one that failed answers like one that worked (2026-12-02, his Home Assistant 2026.11.3: a stop
            # with an error came back as 200 and an empty response); its trace says which.
            async def ended(ws):
                return [t for t in await self._traces(ws) or [] if t.get("item_id") == uid and t["run_id"] not in run.known]
            try:
                mine_now = await self._ws(ended)
                last = max(mine_now, key=lambda t: _ts((t.get("timestamp") or {}).get("start")), default=None)
                how, error = await self._how(uid, last) if last else ("finished", None)
            except Exception as e:                                      # noqa: BLE001  (it answered: it ran)
                logger.warning(f"script run {script}: could not read how it ended: {e}")
                how, error = "finished", None
            if how == "failed":
                await self._put_back(run)
            self._end(run, "failed" if how == "failed" else "finished", error)
            self.save()
            if how == "failed":
                return f"Error: {error}" + (f". {run.put_back}" if run.put_back else "")
        return json.dumps({"success": True, "result": out})

    async def stop(self, which: str | None, by: str, put_back: bool = True) -> dict:
        """Stop a live run and put the house back: {"ok", "text"}. Refreshes first, so a run started in Home
        Assistant a moment ago is found."""
        run = self.find(which)
        if run is None:
            await self.refresh()
            run = self.find(which)
        if run is None:
            names = ", ".join(r.name for r in self.live())
            return {"ok": False, "text": f"Nothing called {which!r} is running." if which and names else
                    "Nothing is running." if not names else f"Not running. Running now: {names}."}
        run.stopping = True
        self.save()
        try:
            await self._service("script", "turn_off", {"entity_id": run.script})
        except Exception as e:                                          # noqa: BLE001
            run.stopping = False
            self.save()
            return {"ok": False, "text": f"Could not stop {run.name}: {e}"}
        if put_back:
            await self._put_back(run)
        self._end(run, "stopped")
        logger.info(f"script run {run.name}: stopped by {by}")
        self.save()
        return {"ok": True, "text": f"Stopped {run.name}." + (f" {run.put_back}" if run.put_back else "")}

    async def free(self, entities: list[str], by: str) -> list[str]:
        """Stop the runs that hold any of entities, putting the house back, before an action on them: "turn off
        the hallway light" mid-show would otherwise be undone by the next beat. The names of the runs stopped."""
        stopped = []
        for r in [r for r in self.live() if set(r.holds) & set(entities)]:
            got = await self.stop(r.script, by)
            if got["ok"]:
                stopped.append(r.name)
        return stopped

    async def _put_back(self, run: Run) -> None:
        setting = restore_setting(self.cfg, run.script)
        try:
            if setting == "none":
                run.put_back = None
            elif setting == "touched":
                if run.saved:
                    await self._service("scene", "apply", {"entities": run.saved})
                    run.put_back = "Put back " + ", ".join(run.names.get(e, e) for e in run.saved) + " as before."
                elif run.holds:                         # it changes things, but their "before" was not read
                    run.put_back = "Nothing was saved before it started, so nothing was put back."
                else:                                   # it changes nothing Winston can put back: nothing to say
                    run.put_back = None
            else:
                domain = setting.split(".", 1)[0]
                await self._service(domain, "turn_on", {"entity_id": setting})
                run.put_back = f"Ran {setting} to put things back."
        except Exception as e:                                          # noqa: BLE001
            run.put_back = f"Could not put things back: {e}"
            logger.warning(f"script run {run.name}: {run.put_back}")

    # ------------------------------------------------------------ following Home Assistant

    async def refresh(self) -> None:
        """Read the scripts' traces and states: end the runs that ended (putting back what one cut short or
        failed left), and add a run for a script started in Home Assistant itself."""
        scripts = self._scripts()
        if not scripts and not self.live():
            return
        ids = sorted(set(scripts) | {r.script for r in self.live()})

        async def read(ws):
            return {s: await self._uid(ws, s) for s in ids}, await self._traces(ws)
        uids, traces = await self._ws(read)
        states = await self._states()
        changed = False
        for run in [r for r in self.live() if not r.stopping]:
            mine = [t for t in traces or [] if t.get("item_id") == uids.get(run.script) and t["run_id"] not in run.known]
            if traces is not None:
                going = [t for t in mine if t.get("state") == "running"]
                if going:
                    if run.trace != going[-1]["run_id"]:
                        run.trace, changed = going[-1]["run_id"], True
                    continue
                if not mine:                            # not in Home Assistant's traces yet
                    if time.time() - run.started > SETTLE_SECS and (states.get(run.script) or {}).get("state") != "on":
                        self._end(run, "finished")
                        changed = True
                    continue
                last = max(mine, key=lambda t: _ts((t.get("timestamp") or {}).get("start")))
                how, error = await self._how(uids[run.script], last)
            else:
                if (states.get(run.script) or {}).get("state") == "on" or time.time() - run.started < SETTLE_SECS:
                    continue
                how, error = "finished", None
            if how != "finished":
                await self._put_back(run)
            self._end(run, how, error)
            changed = True
            if how == "failed" and self.say:
                self.say(f"{run.name} stopped with an error: {error}." + (f" {run.put_back}" if run.put_back else ""))
        for script in scripts:                         # started in Home Assistant itself
            if any(r.script == script for r in self.live()):
                continue
            s = states.get(script) or {}
            _names[script] = (s.get("attributes") or {}).get("friendly_name") or script
            going = [t for t in traces or [] if t.get("item_id") == uids.get(script) and t.get("state") == "running"]
            if going or (traces is None and s.get("state") == "on"):
                async def held(ws, script=script):
                    return await self.touched(ws, script, {})
                holds = await self._ws(held)
                for e in holds:
                    _names[e] = (states.get(e) or {}).get("attributes", {}).get("friendly_name") or e
                first = min((_ts((t.get("timestamp") or {}).get("start")) for t in going), default=0) or time.time()
                self.runs.append(Run(id=uuid.uuid4().hex[:12], script=script, name=_names[script], by="Home Assistant",
                                     started=first, holds=holds, saved=await self._before(holds, first), names={e: _names[e] for e in holds}, trace=going[-1]["run_id"] if going else None,
                                     known=[t["run_id"] for t in traces or []
                                            if t.get("item_id") == uids.get(script) and t not in going]))
                logger.info(f"script run {_names[script]}: started in Home Assistant")
                changed = True
        if changed:
            self.save()

    async def _how(self, uid: str, t: dict) -> tuple[str, str | None]:
        """How a run's last trace ended: failed (an error), cut short (stopped while a delay or wait was not done:
        turned off or cancelled by someone else, which Home Assistant also calls finished), or finished."""
        if t.get("script_execution") == "cancelled":
            return "cut short", None
        from winston.providers.home_assistant import HAError

        async def last_step(ws):
            try:
                full = await ws.call("trace/get", domain="script", item_id=uid, run_id=t["run_id"])
            except HAError:
                return None
            steps = (full or {}).get("trace", {}).get(t.get("last_step") or "", [])
            return steps[-1] if steps else None
        step = await self._ws(last_step)
        # The list says that it failed; the last step says why ("aborted" on the list, the stop's own words there).
        if t.get("error") or t.get("script_execution") in ("error", "aborted"):
            return "failed", (step or {}).get("error") or t.get("error") or t.get("script_execution")
        if step and (step.get("result") or {}).get("done") is False:
            return "cut short", None
        if step and step.get("error"):
            return "failed", step["error"]
        return "finished", None

    def start_following(self) -> None:
        self._task = asyncio.create_task(self._follow())

    async def close(self) -> None:
        if self._task:
            self._task.cancel()

    def poke(self) -> None:
        self._poke.set()

    async def _follow(self) -> None:
        """Home Assistant's state changes of the exposed scripts (`subscribe_entities`) wake a refresh; while a
        run is live the traces are read every FOLLOW_SECS anyway, since its state can stay `on` after it ended."""
        delay = 2.0
        while True:
            ha = self.cfg.providers.ha
            if ha is None or not os.environ.get(ha.token_env):
                await asyncio.sleep(5)
                continue
            try:
                from winston.providers.home_assistant import _Socket
                c = self._client()
                async with aiohttp.ClientSession() as s, _Socket(s, c.url, c.token) as ws:
                    watched = self._scripts()
                    await ws.ws.send_json({"id": 1, "type": "subscribe_entities", "entity_ids": watched})
                    watch = asyncio.create_task(self._watch(ws.ws))
                    try:
                        while watched == self._scripts():
                            await self.refresh()
                            delay = 2.0
                            try:
                                await asyncio.wait_for(self._poke.wait(), FOLLOW_SECS if self.live() else IDLE_SECS)
                            except TimeoutError:
                                pass
                            self._poke.clear()
                            if watch.done():
                                watch.result()
                    finally:
                        watch.cancel()
            except asyncio.CancelledError:
                raise
            except Exception as e:                                      # noqa: BLE001
                logger.warning(f"script runs: {e or type(e).__name__}; trying again in {delay:.0f} s")
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)

    async def _watch(self, ws) -> None:
        async for m in ws:
            if m.type != aiohttp.WSMsgType.TEXT:
                break
            if json.loads(m.data).get("type") == "event":
                self._poke.set()
        raise ConnectionError("Home Assistant closed the connection")


# ---------------------------------------------------------------- from anywhere: this process's keeper or winstond's

KEEPER: Runs | None = None          # set in winstond


async def _winstond(cfg: WinstonConfig, path: str, body: dict) -> dict | None:
    """winstond's answer, or None when it cannot be reached (a channel run on its own) or keeps another Home
    Assistant's runs (a test with a made-up one, which would otherwise drive the real winstond on its port)."""
    ha = cfg.providers.ha
    try:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(f"{cfg.control.url}/api/scripts/{path}", json={**body, "ha": ha.url if ha else None})
        if r.status_code == 200:
            return r.json()
        if r.status_code == 409:
            return None
        logger.warning(f"script runs: winstond answered {r.status_code} to {path}: {r.text[:200]}")
    except httpx.HTTPError as e:
        logger.warning(f"script runs: winstond not reachable ({e}); Home Assistant directly")
    return None


async def start(cfg: WinstonConfig, script: str, args: dict, by: str) -> str:
    """A script's tool call, as a run: the tool's text."""
    if KEEPER is not None:
        return await KEEPER.start(script, args, by)
    if (got := await _winstond(cfg, "start", {"script": script, "args": args, "by": by})) is not None:
        return got["text"]
    from winston.providers.home_assistant import STILL_RUNNING, HomeAssistant
    try:
        out = await HomeAssistant(cfg).run_script(script, args)
    except Exception as e:                                              # noqa: BLE001
        return f"Error: {e}"
    return json.dumps({"success": True, "result": STILL_RUNNING if out is None else out})


async def stop(cfg: WinstonConfig, which: str | None, by: str) -> dict:
    if KEEPER is not None:
        return await KEEPER.stop(which, by)
    if (got := await _winstond(cfg, "stop", {"which": which, "by": by})) is not None:
        return got
    return {"ok": False, "text": "Winston's service is not reachable, so running scripts cannot be stopped."}


async def free(cfg: WinstonConfig, entities: list[str], by: str) -> list[str]:
    if not any(set(r.holds) & set(entities) for r in (KEEPER.live() if KEEPER else live_runs())):
        return []
    if KEEPER is not None:
        return await KEEPER.free(entities, by)
    got = await _winstond(cfg, "free", {"entities": entities, "by": by})
    return got["stopped"] if got else []
