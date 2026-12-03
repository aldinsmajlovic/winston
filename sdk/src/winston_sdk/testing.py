"""Testing an extension without Winston: a clock you move, a fake Home Assistant, recorded HTTP
answers, and a record of what the extension pushed, set and asked for.

    h = Harness("src/winston/extensions/hevy.py", settings={"rest_days": 3},
                http=recorded("tests/fixtures/hevy/one_workout.json"))
    await h.run("poll")
    h.clock.advance(days=3)
    [nudge] = await h.check("rest")

`run_tests(path)` runs every `async def test_*` in a file, which is what `winston ext test` does, so
no test framework is needed; pytest with anyio works too."""
from __future__ import annotations

import asyncio
import importlib.util
import inspect
import itertools
import json
import shutil
import sys
import tempfile
import time as _time
import traceback
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl
from zoneinfo import ZoneInfo

import httpx

from winston_sdk.context import PROGRESS, Clock
from winston_sdk.errors import NotPermitted
from winston_sdk.fields import account_fields, picked
from winston_sdk.loader import load
from winston_sdk.manifest import refusal, tool_refusal
from winston_sdk.nudge import Nudge, NudgeInfo
from winston_sdk.runtime import Runtime

__all__ = ["FakeClock", "FakeHA", "HandlerFailed", "Harness", "recorded", "run_tests", "tests_for"]


class HandlerFailed(AssertionError):
    """A handler raised or returned an error; the message is what the card would show."""


class FakeClock(Clock):
    def __init__(self, start: datetime | str = "2026-01-05T09:00:00", zone: str = "UTC"):
        super().__init__(ZoneInfo(zone))
        at = datetime.fromisoformat(start) if isinstance(start, str) else start
        self._now = at if at.tzinfo else at.replace(tzinfo=self.zone)

    def now(self) -> datetime:
        return self._now.astimezone(self.zone)

    def advance(self, **kwargs: float) -> datetime:
        """`h.clock.advance(days=3, hours=2)`."""
        self._now += timedelta(**kwargs)
        return self.now()

    def set(self, at: datetime | str) -> datetime:
        at = datetime.fromisoformat(at) if isinstance(at, str) else at
        self._now = at if at.tzinfo else at.replace(tzinfo=self.zone)
        return self.now()


class FakeHA:
    """States and service answers for `ctx.ha`, and devices for `ctx.devices()`. `calls` records every
    service call."""

    def __init__(self, states: dict[str, Any] | None = None, services: dict[str, Any] | None = None,
                 devices: list[dict[str, Any]] | None = None):
        self.states: dict[str, dict[str, Any]] = {}
        self.history: dict[str, list[dict[str, Any]]] = {}
        for entity_id, value in (states or {}).items():
            if isinstance(value, dict):
                self.set(entity_id, value.get("state", ""), value.get("attributes"))
            else:
                self.set(entity_id, value)
        self.services = services or {}
        self.devices = devices or []                    # as ctx.devices() gives them: id, name, manufacturer, ...
        self.calls: list[dict[str, Any]] = []

    def set(self, entity_id: str, state: Any, attributes: dict | None = None, at: datetime | None = None) -> None:
        row = {"entity_id": entity_id, "state": str(state), "attributes": attributes or {},
               "last_changed": (at or datetime.now().astimezone()).isoformat()}
        self.states[entity_id] = row
        self.history.setdefault(entity_id, []).append(row)

    def answer(self, domain: str, service: str, data: dict, target: dict) -> Any:
        self.calls.append({"domain": domain, "service": service, "data": data, "target": target})
        found = self.services.get(f"{domain}.{service}")
        return found(data, target) if callable(found) else found


def recorded(source: str | Path | list[dict[str, Any]]) -> httpx.MockTransport:
    """HTTP answers from a list, or a JSON file of one: `[{"method": "GET", "url": "https://...",
    "status": 200, "json": {...}}]`. A url without `?` matches whatever query the request has."""
    rows = source if isinstance(source, list) else json.loads(Path(source).read_text(encoding="utf-8"))

    def matches(want: str, url: httpx.URL) -> bool:
        w = httpx.URL(want)
        if (w.scheme, w.host, w.path) != (url.scheme, url.host, url.path):
            return False
        return "?" not in want or sorted(parse_qsl(w.query.decode())) == sorted(parse_qsl(url.query.decode()))

    def handler(request: httpx.Request) -> httpx.Response:
        for row in rows:
            if row.get("method", "GET").upper() == request.method and matches(row["url"], request.url):
                if "json" in row:
                    return httpx.Response(row.get("status", 200), json=row["json"], headers=row.get("headers"))
                return httpx.Response(row.get("status", 200), text=row.get("text", ""), headers=row.get("headers"))
        raise AssertionError(f"no recorded answer for {request.method} {request.url}")

    return httpx.MockTransport(handler)


class FakeServices:
    """winstond's side, in memory: what a Harness's extension reaches through ctx."""

    def __init__(self, h: Harness):
        self.h = h
        self._ids = itertools.count(1)

    async def call(self, op: str, **p: Any) -> Any:
        h = self.h
        picks = set(picked(h.ext.settings_model.model_json_schema(), h.rt.settings.model_dump(mode="json"),
                           "extension_tool")) if op == "ext.call" else set()
        if (why := refusal(h.ext.manifest.permissions, op, p, {(e, t) for t, e in picks})) is not None:
            raise NotPermitted(why)
        match op:
            case "ha.state":
                return h.ha.states.get(p["entity_id"])
            case "ha.states":
                return [s for eid, s in h.ha.states.items() if eid.split(".")[0] == p["domain"]]
            case "ha.history":
                since = datetime.fromisoformat(p["since"])
                return [s for s in h.ha.history.get(p["entity_id"], [])
                        if datetime.fromisoformat(s["last_changed"]) >= since]
            case "ha.query" | "ha.call":
                return h.ha.answer(p["domain"], p["service"], p["data"], p["target"])
            case "memory.facts":
                return [f for f in h.facts if p.get("topic") in (None, f["topic"])]
            case "memory.diary":
                since = (h.clock.now().date() - timedelta(days=int(p.get("days") or 7))).isoformat()
                return [{"day": d, "text": t} for d, t in sorted(h.diary.items(), reverse=True) if d >= since]
            case "memory.remember":
                h.facts.append({"text": p["text"], "topic": p["topic"], "noted": str(h.clock.now().date()),
                                "until": p.get("until")})
                return f"Remembered: {p['text']}"
            case "devices":
                return h.ha.devices
            case "tools.list":
                return [{"name": n, "tier": t["tier"], "description": t.get("description", "")}
                        for n, t in h.tools.items()]
            case "tools.call":
                t = h.tools.get(p["name"])
                if t is None:
                    raise AssertionError(f"no fake for the tool {p['name']}; give the Harness tools=")
                if (why := tool_refusal(h.ext.manifest.permissions, p["name"], t["tier"])) is not None:
                    raise NotPermitted(why)
                h.tool_calls.append((p["name"], p["args"]))
                answer = t.get("answer", "ok")
                return answer(**p["args"]) if callable(answer) else answer
            case "presence":
                return {"home": h.home, "since": None}
            case "llm.ask":
                if h.llm is None:
                    raise AssertionError("the extension asked the model; give the Harness llm=")
                return h.llm(p["prompt"], p.get("schema"))
            case "ext.call":
                fake = h.others.get(p["extension"], {}).get(p["tool"])
                if fake is None:
                    raise AssertionError(f"no fake for {p['extension']}.{p['tool']}; give the Harness others=")
                return fake(**p["args"]) if callable(fake) else fake
            case "timer.set":
                tid = f"t{next(self._ids)}"
                h.timers[tid] = {"id": tid, "job": p["job"], "at": p["at"], "data": p.get("data")}
                return h.timers[tid]
            case "timer.list":
                return [t for t in h.timers.values() if p.get("job") in (None, t["job"])]
            case "timer.cancel":
                h.timers.pop(p["id"], None)
                return None
            case "account.token":
                if p["field"] not in account_fields(h.ext.settings_model):
                    raise RuntimeError(f"account.token: {p['field']} is not an Account setting")
                return h.accounts.get(p["field"])
            case "quota":
                key = (p["name"], str(h.clock.now().date()))
                h.quota_used[key] = h.quota_used.get(key, 0) + 1
                return h.quota_used[key] <= p["per_day"]
            case "poke":
                h.pokes.append(p["kind"])
                return None
            case "nudge.push":
                h.pushed.append((p["kind"], Nudge.model_validate(p["nudge"])))
                return None
            case "nudge.withdraw":
                h.pushed = [(k, n) for k, n in h.pushed if (k, n.about) != (p["kind"], p["about"])]
                return None
            case "nudge.list":
                return [{**h._info(k, n).model_dump(mode="json"), "state": "waiting"}
                        for k, n in h.pushed if p.get("kind") in (None, k)]
            case "speakers.play":
                h.speakers.append(("play", p["url"], p.get("title")))
                return {"speakers": h.speaker_count}
            case "speakers.volume":
                if h.speaker_volume is not None:
                    level = p.get("level")
                    h.speaker_volume = round(min(1.0, max(0.0, level if level is not None
                                                          else h.speaker_volume + (p.get("change") or 0))), 2)
                return {"volume": h.speaker_volume}
            case "speakers.stop":
                h.speakers.append(("stop", None, None))
                return None
            case "entity.set":
                name = p["key"] if p.get("entry") is None else f"{p['key']}[{p['entry']}]"
                h.entities[name] = p["value"]
                return None
            case "page.send":
                if not h.ext.manifest.page:
                    raise NotPermitted("this extension has no page")
                h.page_sent.append(p["data"])
                return h.pages_open
        raise AssertionError(f"unknown operation {op}")

    async def stream(self, op: str) -> Any:
        if (why := refusal(self.h.ext.manifest.permissions, op, {})) is not None:
            raise NotPermitted(why)
        if op != "voice":
            raise AssertionError(f"unknown stream {op}")
        while True:
            yield await self.h.voice_events.get()


class Harness:
    """One extension, running against fakes. `background=False` leaves its `@ext.background` tasks
    unstarted (a receiver it runs, a websocket), for tests that call what they would."""

    def __init__(self, target: str | Path, *, settings: dict[str, Any] | None = None,
                 secrets: dict[str, str] | None = None, http: httpx.AsyncBaseTransport | None = None,
                 ha: FakeHA | None = None, clock: FakeClock | None = None, home: bool = True,
                 facts: list[dict[str, Any]] | None = None, diary: dict[str, str] | None = None, llm: Any = None,
                 others: dict[str, dict[str, Any]] | None = None, day_parts: dict[str, str] | None = None,
                 tools: dict[str, dict[str, Any]] | None = None, accounts: dict[str, str] | None = None,
                 background: bool = True, language: str = "English"):
        self.ext = load(str(target))
        self.clock = clock or FakeClock()
        self.ha = ha or FakeHA()
        self.home, self.facts, self.llm, self.others = home, list(facts or []), llm, others or {}
        self.diary = dict(diary or {})                                  # {"2026-10-10": "entry text"}
        # The brain's tools, for ctx.tools: {"HassTurnOn": {"tier": "act", "answer": "ok" or a function}}
        self.tools, self.tool_calls = dict(tools or {}), []
        self.entities: dict[str, Any] = {}
        self.accounts = dict(accounts or {})                            # an Account field -> the token it gives
        self.pushed: list[tuple[str, Nudge]] = []
        self.timers: dict[str, dict[str, Any]] = {}
        self.pokes: list[str] = []
        self.speakers: list[tuple[str, str | None, str | None]] = []    # ("play", url, title) or ("stop", ...)
        self.speaker_count = 1                                          # connected speakers, as winstond answers
        self.speaker_volume: float | None = 0.5                         # its own volume (None: unknown)
        self.quota_used: dict[tuple[str, str], int] = {}
        self.voice_events: asyncio.Queue[dict[str, Any]] = asyncio.Queue()   # what ctx.voice.events() reads
        self.page_sent: list[Any] = []                                  # what ctx.page.send sent
        self.pages_open = 1                                             # open copies of its page, as winstond answers
        self.log: list[tuple[str, str]] = []
        self._folder = tempfile.mkdtemp(prefix=f"winston-{self.ext.manifest.id}-")
        self.rt = Runtime(self.ext, services=FakeServices(self), clock=self.clock, state_dir=self._folder,
                          transport=http, log_write=lambda level, msg: self.log.append((level, msg)),
                          background=background)
        self._settings, self._secrets, self._day_parts = settings or {}, secrets or {}, day_parts
        self._language = language                                       # his reply language, ctx.language
        self._started = False

    @property
    def store(self) -> dict[str, Any]:
        return self.rt.store

    async def _start(self) -> None:
        if not self._started:
            result = await self.rt.configure(self._settings, self._connected(self._secrets), day_parts=self._day_parts,
                                             language=self._language)
            if not result["ok"]:
                raise HandlerFailed(f"settings: {result['errors']}")
            self._started = True

    async def configure(self, settings: dict[str, Any], secrets: dict[str, str] | None = None,
                        validate: bool = True) -> list[dict[str, Any]]:
        """Saves new settings as the card would; returns the field errors, empty when they took."""
        await self._start()
        result = await self.rt.configure(settings, self._connected(secrets or self._secrets), validate_first=validate)
        return result.get("errors", [])

    def _connected(self, secrets: dict[str, Any]) -> dict[str, Any]:
        """The keys, and whether each Account field is connected, as winstond sends them."""
        return {**secrets, **{f: f in self.accounts for f in account_fields(self.ext.settings_model)}}

    @staticmethod
    def _ok(result: dict[str, Any]) -> Any:
        if not result.get("ok"):
            raise HandlerFailed(result.get("error") or result.get("errors"))
        return result.get("result")

    async def run(self, job: str, /, **data: Any) -> None:
        await self._start()
        self._ok(await self.rt.run(job, data))

    async def run_due_timers(self) -> int:
        """Runs the timers whose time has come on the fake clock; returns how many ran."""
        await self._start()
        due = [t for t in self.timers.values() if datetime.fromisoformat(t["at"]) <= self.clock.now()]
        for t in due:
            self.timers.pop(t["id"], None)
            await self.run(t["job"], data=t["data"])
        return len(due)

    async def tool(self, name: str, /, **args: Any) -> Any:
        await self._start()
        return await self.rt.call_tool(name, args)

    async def check(self, kind: str) -> list[Nudge]:
        await self._start()
        result = self._ok_nudges(await self.rt.check(kind))
        return [Nudge.model_validate(n) for n in result]

    @staticmethod
    def _ok_nudges(result: dict[str, Any]) -> list[dict[str, Any]]:
        if not result.get("ok"):
            raise HandlerFailed(result.get("error"))
        return result["nudges"]

    def _info(self, kind: str | None, nudge: Nudge | NudgeInfo) -> NudgeInfo:
        """A nudge as the core hands it to the extension's handlers."""
        if isinstance(nudge, NudgeInfo):
            return nudge
        return NudgeInfo(kind=kind or next(iter(self.ext.kinds)), about=nudge.about, level=nudge.level,
                         facts=nudge.facts, links=nudge.links)

    async def act(self, action: str, nudge: Nudge | NudgeInfo, kind: str | None = None) -> Any:
        await self._start()
        return self._ok(await self.rt.act(action, self._info(kind, nudge).model_dump(mode="json")))

    async def nudge_event(self, what: str, nudge: Nudge | NudgeInfo, kind: str | None = None,
                          until: datetime | None = None) -> None:
        await self._start()
        await self.rt.nudge_event(what, self._info(kind, nudge).model_dump(mode="json"),
                                  until.isoformat() if until else None)

    async def press(self, key: str, entry: str | None = None) -> None:
        await self._start()
        self._ok(await self.rt.entity(key, entry, press=True))

    async def set_entity(self, key: str, value: Any, entry: str | None = None) -> None:
        await self._start()
        self._ok(await self.rt.entity(key, entry, value))

    def voice(self, type: str, room: str | None = None, *, state: str | None = None, audio: bytes = b"",
              rate: int = 0, at: float = 0.0, text: str | None = None) -> None:
        """Something for ctx.voice.events() to yield, as winstond would send it (see VoiceEvent)."""
        import base64
        self.voice_events.put_nowait({"type": type, "room": room, "state": state, "rate": rate, "at": at,
                                      "text": text, "audio": base64.b64encode(audio).decode()})

    async def hook(self, name: str, /, json: Any = None, headers: dict[str, str] | None = None) -> Any:
        await self._start()
        return self._ok(await self.rt.hook(name, json, headers or {}))

    async def status(self) -> str | None:
        await self._start()
        return (await self.rt.status())["text"]

    async def status_parts(self) -> dict[str, str | None]:
        """Its line with a `Status`'s warning and note."""
        await self._start()
        return await self.rt.status()

    @property
    def progress(self) -> dict | None:
        """What `ctx.progress` says now, as the page and the notices get it: {"text", "progress"}, or None."""
        try:
            return json.loads((Path(self._folder) / PROGRESS).read_text())
        except OSError:
            return None

    async def context(self) -> str | None:
        await self._start()
        return (await self.rt.context())["text"]

    async def hint_words(self) -> list[str]:
        await self._start()
        return (await self.rt.hint_words())["words"]

    async def choices(self, name: str, /) -> list[dict[str, Any]]:
        """What an `@ext.choices` function offers its settings form, as winstond gets it."""
        await self._start()
        result = await self.rt.choices(name)
        if not result.get("ok"):
            raise HandlerFailed(result.get("error"))
        return result["choices"]

    def describe(self) -> dict[str, Any]:
        return self.rt.describe()

    async def close(self) -> None:
        await self.rt.close()
        shutil.rmtree(self._folder, ignore_errors=True)


def tests_for(target: str | Path) -> list[Path]:
    """An extension's test files: `<name>_test.py` beside a single file, `test_*.py` and `*_test.py` in a
    package folder; a test file is its own."""
    p = Path(target)
    if p.is_file() and (p.name.endswith("_test.py") or p.name.startswith("test_")):
        return [p]
    if p.is_file():
        beside = p.with_name(f"{p.stem}_test.py")
        return [beside] if beside.is_file() else []
    return sorted({*p.rglob("test_*.py"), *p.rglob("*_test.py")}) if p.is_dir() else []


def run_tests(path: str | Path, only: str | None = None) -> int:
    """Runs every `async def test_*` (and plain `def test_*`) in a file; prints one line each.
    Returns the number that failed."""
    path = Path(path).resolve()
    spec = importlib.util.spec_from_file_location(f"winston_tests_{path.stem}", path)
    if spec is None or spec.loader is None:
        raise FileNotFoundError(path)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(path.parent))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(path.parent))
    tests = [(n, f) for n, f in vars(module).items() if n.startswith("test_") and callable(f)
             and (only is None or only in n)]
    failed = 0
    for name, fn in tests:
        t0 = _time.perf_counter()
        try:
            result = fn()
            if inspect.iscoroutine(result):
                asyncio.run(result)
            print(f"ok   {name} ({(_time.perf_counter() - t0) * 1000:.0f} ms)")
        except Exception as e:                          # noqa: BLE001  (a failing test prints and the next one runs)
            failed += 1
            print(f"FAIL {name}: {type(e).__name__}: {e}")
            print("".join(traceback.format_exception(e)[-3:]).rstrip())
    print(f"\n{len(tests) - failed} passed, {failed} failed")
    return failed
