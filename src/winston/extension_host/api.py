"""winstond's routes for extensions: what the Extensions page, the CLI and the channels' brains use
(/api/extensions..., /api/nudges...), what extensions call back into (/api/ext/v1/<op>, with their own
token), and their hooks (/hooks/<id>/<name>)."""
from __future__ import annotations

import asyncio
import ipaddress
import json
from collections.abc import Callable
from collections import deque
from typing import Any, Literal

from fastapi import APIRouter, Body, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from loguru import logger
from pydantic import BaseModel, Field

from winston.core import lockdown
from winston.core.live import Feed
from winston.extension_host import texts
from winston.extension_host.host import Host, brain_name, tool_title
from winston.extension_host.services import BadCall, Failed, Refused, Services


class ToolView(BaseModel):
    name: str
    brain_name: str
    title: str = Field(description="For people: its own title, else its name in words")
    summary: str = Field("", description="For people: one sentence on what it does; may be empty")
    description: str
    tier: str
    declared_tier: str
    outside: bool
    enabled: bool
    offer: bool


class KindView(BaseModel):
    kind: str
    title: str
    description: str = Field("", description="For people: what he will say and when; may be empty")
    checked: bool
    deliver: Any
    where: Any
    declared_deliver: Any = None
    declared_where: Any = None
    requested: bool
    may_be_urgent: bool
    repeat: float | None = Field(None, description="Seconds after which a checked nudge is said again")
    triggers: list[str] = Field(default_factory=list, description="When its check runs, in words")
    enabled: bool
    muted_until: float | None = Field(None, description="Muted: 0 until switched back on, else when it ends")


class NudgeView(BaseModel):
    id: str
    extension: str
    kind: str
    title: str
    about: str
    level: int
    say: str | None = None
    facts: dict[str, Any] = Field(default_factory=dict)
    source: str = Field(description="checked or pushed")
    state: str = Field(description="waiting, held, said, dismissed or ended")
    why: str | None = Field(None, description="Why it waits or is held")
    via: str | None = Field(None, description="Where it was said: speakers, phone, discord, conversation, silent")
    said_at: str | None = None
    seen_at: str = Field(description="When it came up")
    held_until: str | None = None
    put_off: str | None = Field(None, description="Put off until, as he was told")
    reason: str | None = None


class FollowUp(BaseModel):
    action: str = Field(description="later, dismiss, mute, why, or one of the extension's actions")
    when: str | None = None
    reason: str | None = None
    channel: str | None = Field(None, description="The conversation it comes from; a restricted action from one "
                                                  "waits for your confirmation")


class CheckResult(BaseModel):
    ok: bool
    nudges: list[dict[str, Any]] = Field(default_factory=list)
    error: str | None = None


class EntityValue(BaseModel):
    entry: str | None
    value: Any
    at: float


class EntityView(BaseModel):
    key: str
    kind: str
    name: str
    unit: str | None = None
    per: str | None = None
    values: list[EntityValue] = Field(default_factory=list)


class JobView(BaseModel):
    name: str
    trigger: dict[str, Any]
    next_run: float | None = None


class ExitView(BaseModel):
    at: float
    why: str


class ErrorView(BaseModel):
    at: float
    where: str
    error: str


class ReachView(BaseModel):
    text: str
    risk: Literal["changes", "reads", "connects"]
    online: bool = Field(False, description="It reaches the internet: what he sends it leaves your network")
    hosts: list[str] = Field(default_factory=list, description="The hosts it may reach, this computer as one")


class ExtensionView(BaseModel):
    id: str
    name: str
    description: str = ""
    icon: str = "puzzle"
    origin: str
    target: str
    enabled: bool
    state: str = Field(description="stopped, starting, running, restarting, failed; or problem when it cannot run")
    detail: str = ""
    problem: str | None = None
    api: int | None = None
    sdk: str | None = None
    permissions: dict[str, Any] = Field(default_factory=dict)
    reach: list[ReachView] = Field(default_factory=list,
                                   description="Its permissions in words, what it can change first")
    secrets: dict[str, str] = Field(default_factory=dict, description="Its key fields and the variable each names")
    needs: list[str] = Field(default_factory=list, description="Variables it names that are not set in data/.env")
    status: str | None = None
    status_warning: str | None = Field(None, description="Something wrong it reports, shown as a warning")
    status_note: str | None = Field(None, description="A quieter line under its status")
    preparing: str | None = Field(None, description="What it says it is getting ready before it works (ctx.progress)")
    progress: float | None = Field(None, description="How far that is, 0 to 1, when it says")
    memory_mb: float = 0
    peak_mb: float = 0
    memory_limit_mb: int = 500
    page: str | None = Field(None, description="Where its page opens (/ext/<id>/), when it has one")
    presence: bool = Field(False, description="Its page draws him: the wall display can show it in place of his logo")
    started_at: float | None = None
    tools: list[ToolView] = Field(default_factory=list)
    kinds: list[KindView] = Field(default_factory=list)
    nudges: list[NudgeView] = Field(default_factory=list, description="Its nudges now and those ended lately")
    entities: list[EntityView] = Field(default_factory=list)
    jobs: list[JobView] = Field(default_factory=list)
    prompt_chars: int = 0
    errors: list[ErrorView] = Field(default_factory=list)
    exits: list[ExitView] = Field(default_factory=list, description="Why it stopped lately, newest last")



def preparing(host: Host, ext_id: str) -> dict:
    """What a running extension says it is getting ready (ctx.progress), as `preparing` and `progress`."""
    proc = host.procs.get(ext_id)
    said = texts.progress(ext_id) if proc and proc.state == "running" else None
    return {"preparing": said[0], "progress": said[1]} if said else {}

class BrainTool(BaseModel):
    name: str
    extension: str
    tool: str
    description: str
    parameters: dict[str, Any]
    tier: str
    outside: bool
    filler: str | None = None
    filler_after: float = 1
    title: str = Field("", description="Its extension's name")
    tool_title: str = Field("", description="Its own title for people, for its line on Talk")
    icon: str | None = Field(None, description="Its extension's icon: a lucide name, or simple-icons:<slug> for a maker's logo")
    timeout: float = 10
    shortcut_only: bool = Field(False, description="Run by a shortcut only; the model is not offered it")
    private: bool = Field(False, description="Its extension may read memory: while locked down a guarded conversation "
                                             "asks your phone for it, as for an action")


class ToolResult(BaseModel):
    ok: bool
    result: Any = None
    error: str | None = None
    waiting: bool = Field(False, description="A restricted tool waiting for your confirmation")
    call: str | None = Field(None, description="Its confirmation's id, while it waits")


class Confirmation(BaseModel):
    id: str
    extension: str
    tool: str
    args: dict[str, Any]
    label: str
    channel: str
    created: float
    expires: float
    state: str = Field(description="waiting, ok, error, declined or expired")
    outcome: str | None = None


class JobResult(BaseModel):
    ok: bool
    error: str | None = None


class LogLines(BaseModel):
    lines: list[str]


# What each permission (winston_sdk.manifest.Permissions) lets it do, by its value, and its risk. extensions
# and network name what they reach, so reach() words them. A case test fails on a permission missing here.
PHRASES: dict[str, dict[Any, tuple[str, str]]] = {
    "tools": {"act": ("Can run his actions for you", "changes"),
              "read": ("Can use his read-only actions", "reads")},
    "speakers": {True: ("Plays on your speakers", "changes")},
    "home_assistant": {"act": ("Controls devices in Home Assistant", "changes"),
                       "read": ("Reads Home Assistant", "reads")},
    "memory": {"write": ("Reads and adds to his memory", "changes"), "read": ("Reads his memory", "reads")},
    "presence": {True: ("Knows whether you are home", "reads")},
    "devices": {True: ("Sees the list of your devices", "reads")},
    "voice": {True: ("Hears what he says, as he says it", "reads")},
    "llm": {True: ("Uses his brain for work in the background", "connects")},
    "extensions": {},
    "network": {},
}
RISKS = ("changes", "reads", "connects")


def _loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return host == "localhost"


def _network(hosts: list[str]) -> ReachView:
    if "*" in hosts:
        return ReachView(text="Uses any website", risk="connects", online=True)
    shown = [h for h in hosts if not _loopback(h)] + (["His computer"] if any(map(_loopback, hosts)) else [])
    if not shown[1:] and shown[0] == "His computer":
        return ReachView(text="Connects to programs on his computer", risk="connects", hosts=shown)
    more = f" and {len(shown) - 1} more" if shown[1:] else ""
    return ReachView(text=f"Uses the internet: {shown[0]}{more}", risk="connects", hosts=shown, online=True)


def reach(host: Host, permissions: dict[str, Any]) -> list[ReachView]:
    """What its permissions let it do, in words: what it can change, what it reads, where it connects."""
    out = []
    for name in PHRASES:
        if not (value := permissions.get(name)):
            continue
        if name == "network":
            out.append(_network(value))
        elif name == "extensions":
            names = [host.described.get(i, {}).get("manifest", {}).get("name", i) for i in value]
            listed = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
            out.append(ReachView(text=f"Uses actions of {listed}", risk="reads"))
        elif phrase := PHRASES.get(name, {}).get(value):
            out.append(ReachView(text=phrase[0], risk=phrase[1]))
    return sorted(out, key=lambda r: RISKS.index(r.risk))


def view(host: Host, ext_id: str, status: dict[str, str | None] | None = None) -> ExtensionView:
    src = host.sources.get(ext_id)
    d = host.described.get(ext_id, {})
    m = d.get("manifest") or (src.manifest.model_dump() if src and src.manifest else {})
    ec = host.config(ext_id)
    proc = host.procs.get(ext_id)
    brain = {t["tool"]: t for t in host.brain_tools() if t["extension"] == ext_id}
    tools = []
    mcp = bool(src and src.origin == "mcp")
    # An MCP server's card lists every tool it has, so you can pick which the brain gets; only those
    # named in config are offered.
    for t in (host.mcp_tools.get(ext_id, []) if mcp else host._tools_of(ext_id) if src else []):
        choice = ec.tools.get(t["name"])
        on = (choice is not None and choice.enabled) if mcp else not (choice and not choice.enabled)
        tools.append(ToolView(name=t["name"], brain_name=brain.get(t["name"], {}).get("name", brain_name(ext_id, t["name"])),
                              title=tool_title(t), summary=t.get("summary") or "",
                              description=t["description"],
                              tier=(choice.tier if choice and choice.tier else t["tier"]), declared_tier=t["tier"],
                              outside=t["outside"], enabled=on, offer=bool(choice and choice.offer)))
    kinds = []
    nudges = host.nudges
    for k in d.get("kinds", []):
        choice = ec.kinds.get(k["kind"])
        kinds.append(KindView(kind=k["kind"], title=k["title"], description=k.get("description") or "",
                              checked=k["checked"],
                              deliver=choice.deliver if choice and choice.deliver else k["deliver"],
                              where=choice.where if choice and choice.where else k["where"],
                              declared_deliver=k["deliver"], declared_where=k["where"],
                              requested=k["requested"], may_be_urgent=k["may_be_urgent"], repeat=k.get("repeat"),
                              triggers=nudges._trigger_words(k.get("triggers") or {}) if nudges else [],
                              enabled=not (choice and not choice.enabled),
                              muted_until=nudges.muted_until(ext_id, k["kind"]) if nudges else None))
    entities = []
    for e in d.get("entities", []):
        values = [EntityValue(entry=entry, value=v["value"], at=v["at"])
                  for (i, key, entry), v in host.entities.items() if i == ext_id and key == e["key"]]
        entities.append(EntityView(key=e["key"], kind=e["kind"], name=e["name"], unit=e.get("unit"),
                                   per=(e.get("per") or {}).get("from"), values=values))
    scheduler = getattr(host, "scheduler", None)
    jobs = [JobView(name=j["name"], trigger=j["trigger"],
                    next_run=scheduler.next_run(ext_id, j["name"]) if scheduler else None)
            for j in d.get("jobs", [])]
    problem = host.problems.get(ext_id)
    return ExtensionView(
        id=ext_id, name=m.get("name", ext_id), description=m.get("description", ""), icon=m.get("icon", "puzzle"),
        origin=src.origin if src else "unknown", target=src.target if src else "",
        enabled=ec.enabled, state="problem" if problem else (proc.state if proc else "stopped"),
        detail=proc.detail if proc else "", problem=problem, api=m.get("api"), sdk=d.get("sdk"),
        permissions=m.get("permissions", {}), reach=reach(host, m.get("permissions") or {}),
        secrets=host.secret_fields(ext_id), needs=host.missing_secrets(ext_id),
        status=(status or {}).get("text"), status_warning=(status or {}).get("warning"),
        status_note=(status or {}).get("note"), memory_mb=round(proc.rss_mb, 1) if proc else 0,
        peak_mb=round(proc.peak_mb, 1) if proc else 0, memory_limit_mb=host.memory_limit(ext_id),
        page=f"/ext/{ext_id}/" if host.page_folder(ext_id) else None, presence=bool(m.get("presence")),
        **preparing(host, ext_id),
        started_at=proc.started_at if proc and proc.state == "running" else None,
        tools=tools, kinds=kinds, nudges=[NudgeView(**n) for n in nudges.listing(ext_id)] if nudges else [],
        entities=entities, jobs=jobs, prompt_chars=host.prompt_cost(ext_id),
        errors=[ErrorView(**e) for e in host.errors.get(ext_id, [])],
        exits=[ExitView(**e) for e in proc.exits] if proc else [])


def _sse(request: Request, q: asyncio.Queue, close: Callable[[], object]) -> StreamingResponse:
    """Server-sent events from q, a keepalive every 15 s without one, and close() once the client has gone."""
    async def gen():
        try:
            yield ": open\n\n"
            while not await request.is_disconnected():
                try:
                    item = await asyncio.wait_for(q.get(), timeout=15)
                except TimeoutError:
                    yield ": keepalive\n\n"
                else:
                    yield f"data: {item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)}\n\n"
        finally:
            close()
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


def router(host: Host, services: Services, feed: Feed | None = None) -> APIRouter:
    r = APIRouter()

    def known(ext_id: str):
        if ext_id not in host.sources and ext_id not in host.problems:
            raise HTTPException(404, f"no extension {ext_id}")

    @r.get("/api/extensions", response_model=list[ExtensionView], tags=["extensions"],
           summary="Every extension found: where it comes from, whether it runs, what it offers and may reach")
    async def list_extensions():
        statuses = await host.statuses()
        ids = sorted(set(host.sources) | {k for k in host.problems if "~" in k})
        return [view(host, i, statuses.get(i)) for i in ids]

    @r.get("/api/extensions/tools", response_model=list[BrainTool], tags=["extensions"],
           summary="The tools the brain is offered, in a fixed order, the same for every channel")
    async def brain_tools():
        return host.brain_tools()

    @r.post("/api/extensions/refresh", response_model=list[ExtensionView], tags=["extensions"],
            summary="Look for extensions again and describe what changed (a new file in data/extensions/)")
    async def refresh():
        await host.reload()
        return await list_extensions()

    @r.get("/api/extensions/{ext_id}", response_model=ExtensionView, tags=["extensions"])
    async def one(ext_id: str):
        known(ext_id)
        return view(host, ext_id, (await host.statuses()).get(ext_id))

    @r.post("/api/extensions/{ext_id}/tools/{tool}", response_model=ToolResult, tags=["extensions"],
            summary="Call a tool as the brain would; the answer or an error written for him to say")
    async def call_tool(ext_id: str, tool: str, args: dict[str, Any] = Body(default_factory=dict),
                        channel: str | None = Query(None, description="The conversation calling it; a restricted "
                                                                      "tool called from one waits for your "
                                                                      "confirmation")):
        known(ext_id)
        return await host.call_tool(ext_id, tool, args, channel=channel)

    @r.get("/api/confirmations", response_model=list[Confirmation], tags=["extensions"],
           summary="Restricted calls waiting for you, and ones answered in the last hour")
    async def confirmations():
        host.sweep()
        return [p.view() for p in host.pending.values()]

    @r.post("/api/confirmations/{cid}", response_model=Confirmation, tags=["extensions"],
            summary="Confirm (approve true) or decline a restricted call; confirmed, it runs now")
    async def answer(cid: str, approve: bool = Body(..., embed=True)):
        try:
            return (await host.confirm(cid, approve)).view()
        except KeyError:
            raise HTTPException(404, "no such confirmation (it may have expired)")

    @r.post("/api/extensions/{ext_id}/jobs/{job}", response_model=JobResult, tags=["extensions"],
            summary="Run one of its jobs now")
    async def run_job(ext_id: str, job: str, data: dict[str, Any] = Body(default_factory=dict)):
        known(ext_id)
        res = await host.run_job(ext_id, job, data)
        return JobResult(ok=bool(res.get("ok")), error=res.get("error"))

    @r.post("/api/extensions/{ext_id}/restart", response_model=ExtensionView, tags=["extensions"])
    async def restart(ext_id: str):
        known(ext_id)
        if not host.enabled(ext_id):
            raise HTTPException(409, f"{ext_id} is switched off")
        proc = host.procs.get(ext_id)
        if proc:
            await proc.restart("restarted by hand")
        else:
            host._start(ext_id)
        return view(host, ext_id)

    @r.get("/api/extensions/{ext_id}/log", response_model=LogLines, tags=["extensions"],
           summary="The end of its log: what it printed and every failure with its traceback")
    def log(ext_id: str, lines: int = Query(200, ge=1, le=5000)):      # reads a file: runs in a thread
        known(ext_id)
        path = host.log_path(ext_id)
        if not path.is_file():
            return LogLines(lines=[])
        with open(path, encoding="utf-8", errors="replace") as f:
            return LogLines(lines=[ln.rstrip("\n") for ln in deque(f, maxlen=lines)])

    # speaking up

    def speaking():
        if host.nudges is None:
            raise HTTPException(409, "speaking up is not running in this winstond")
        return host.nudges

    @r.get("/api/nudges", response_model=list[NudgeView], tags=["speaking up"],
           summary="Every nudge: where it stands and why it waits, newest first")
    async def list_nudges(extension: str | None = None):
        return [NudgeView(**n) for n in speaking().listing(extension)]

    @r.get("/api/nudges/kinds", tags=["speaking up"],
           summary="How many kinds of nudges the extensions switched on have (the brain gets follow_up when any)")
    async def nudge_kinds():
        # Switched on and described, running or not yet: a conversation keeps its tools, and one that
        # starts while its extensions are still starting would otherwise have no follow_up all along.
        n = sum(len(d.get("kinds", [])) for i, d in host.described.items() if host.enabled(i))
        return {"kinds": n if host.nudges is not None else 0}

    @r.post("/api/nudges/mentions", response_model=list[dict[str, Any]], tags=["speaking up"],
            summary="What to mention in the conversation going on now (next-talk nudges, the briefing); each once")
    async def mentions(text: str = Body("", embed=True)):
        if host.nudges is None or lockdown.on():
            return []
        return await host.nudges.mentions(text)

    @r.post("/api/nudges/{nid}/follow_up", tags=["speaking up"],
            summary="The follow_up tool: later, dismiss, mute, why, or one of the extension's actions")
    async def follow_up(nid: str, f: FollowUp):
        return await speaking().follow_up(nid, f.action, when=f.when, reason=f.reason, channel=f.channel)

    @r.post("/api/extensions/{ext_id}/kinds/{kind}/check", response_model=CheckResult, tags=["speaking up"],
            summary="What its check would say now, without recording or saying anything")
    async def check_kind(ext_id: str, kind: str):
        known(ext_id)
        res = await speaking().ask_check(ext_id, kind)
        return CheckResult(ok=bool(res.get("ok")), nudges=res.get("nudges", []), error=res.get("error"))

    @r.post("/api/extensions/{ext_id}/kinds/{kind}/unmute", response_model=ExtensionView, tags=["speaking up"],
            summary="Switch a muted kind back on")
    async def unmute(ext_id: str, kind: str):
        known(ext_id)
        speaking().unmute(ext_id, kind)
        return view(host, ext_id)

    @r.post("/api/ext/v1/{op}", include_in_schema=False)
    async def ext_call(op: str, request: Request):
        auth = request.headers.get("authorization", "")
        ext_id = host.tokens.get(auth.removeprefix("Bearer ").strip())
        if ext_id is None:
            raise HTTPException(401, "not an extension's token")
        try:
            params = await request.json()
        except ValueError:
            params = {}
        try:
            return {"result": await services.handle(ext_id, op, params if isinstance(params, dict) else {})}
        except Refused as e:
            raise HTTPException(403, str(e))
        except Failed as e:
            raise HTTPException(502, str(e))
        except (BadCall, KeyError, ValueError, TypeError) as e:
            raise HTTPException(400, str(e))

    @r.get("/api/ext/v1/voice", include_in_schema=False)
    async def voice(request: Request):
        """His state, speech and cuts as they happen (core/live.py), for an extension with `voice`."""
        ext_id = host.tokens.get(request.headers.get("authorization", "").removeprefix("Bearer ").strip())
        src = host.sources.get(ext_id or "")
        if src is None or src.manifest is None:
            raise HTTPException(401, "not an extension's token")
        if not src.manifest.permissions.voice:
            raise HTTPException(403, "this extension has no voice permission")
        if feed is None:
            raise HTTPException(503, "this winstond has no voice")
        q = feed.subscribe_voice()
        q2: asyncio.Queue = asyncio.Queue(maxsize=1)            # _sse reads strings: encode as they come
        logger.info(f"extension {ext_id}: listening to his voice")

        async def pump():
            while True:
                ev = await q.get()
                await q2.put(ev.model_dump_json(exclude_none=True, include={"type", "room", "state", "audio", "rate",
                                                                            "at", "text"}))
        task = asyncio.create_task(pump())

        def close():
            task.cancel()
            feed.unsubscribe_voice(q)
        return _sse(request, q2, close)

    @r.get("/ext/{ext_id}/events", tags=["extensions"],
           summary="What an extension sends its page (ctx.page.send), as server-sent events")
    async def page_events(ext_id: str, request: Request):
        known(ext_id)
        if host.page_folder(ext_id) is None or not host.enabled(ext_id):
            raise HTTPException(404, "this extension has no page, or it is off")
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        host.pages.setdefault(ext_id, set()).add(q)
        return _sse(request, q, lambda: host.pages.get(ext_id, set()).discard(q))

    @r.get("/ext/{ext_id}/{path:path}", tags=["extensions"], summary="An extension's page and its files")
    async def page_file(ext_id: str, path: str = ""):
        known(ext_id)
        folder = host.page_folder(ext_id)
        if folder is None or not host.enabled(ext_id):
            raise HTTPException(404, "this extension has no page, or it is off")
        f = (folder / (path or "index.html")).resolve()
        if not f.is_relative_to(folder) or not f.is_file():
            raise HTTPException(404, "no such file in its page")
        return FileResponse(f, headers={"Cache-Control": "no-cache"})

    @r.post("/hooks/{ext_id}/{name}", tags=["extensions"],
            summary="A hook of an extension; reachable wherever winstond is, never opened to the internet by Winston")
    async def hook(ext_id: str, name: str, request: Request):
        known(ext_id)
        try:
            body = await request.json()
        except ValueError:
            body = (await request.body()).decode(errors="replace")
        headers = {k: v for k, v in request.headers.items() if k.lower() not in ("authorization", "cookie")}
        res = await host.hook(ext_id, name, body, headers)
        if not res.get("ok"):
            raise HTTPException(502, res.get("error") or "the hook failed")
        return res.get("result")

    return r
