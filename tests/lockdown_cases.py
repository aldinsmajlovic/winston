"""The lockdown state (core/lockdown), secrets.this_computer, and winstond holding calls for the phone
(a throwaway winstond on the fake Home Assistant). No hardware needed.

    uv run python tests/lockdown_cases.py
"""
import asyncio
import json
import time
from types import SimpleNamespace

import harness
from harness import expect, free_port, scratch_data, serve, until, winstond_data

DATA = scratch_data("winston-lockdown-")

from winston.api.secrets import this_computer  # noqa: E402  (after WINSTON_DATA is set)
from winston.core import lockdown as L  # noqa: E402
from winston.extension_host.host import waiting_note  # noqa: E402

# Where a held call can be confirmed: the Talk page always, the phone when one is picked (as it is below).
WAITING = "needs your confirmation first, on the Talk page or your phone, within five minutes. Nothing has happened yet."


def held(r) -> bool:
    """A call held for the owner: waiting, said where, with its confirmation's id for the brain to follow."""
    return (isinstance(r, dict) and r.get("waiting") is True and r.get("note") == WAITING
            and isinstance(r.get("call"), str) and next(iter(r)) == "waiting")     # acted() reads the first key


expect("without a phone, a held call is confirmed on the Talk page only",
       waiting_note(SimpleNamespace(speak_up=SimpleNamespace(phone=""))) ==
       "needs your confirmation first, on the Talk page, within five minutes. Nothing has happened yet.")

expect("off by default", L.state() is None and not L.on())
expect("on", L.turn_on("voice") and L.on() and L.state()["by"] == "voice")
expect("on twice is a no-op", L.turn_on("cli") is False and L.state()["by"] == "voice")
(DATA / "lockdown.json").write_text("{not json")
expect("an unreadable file counts as on", L.on())
(DATA / "lockdown.json").write_bytes(b"\xff\xfe{")
expect("so does one that is not text", L.on())
expect("off", L.turn_off("his computer") and not L.on() and L.turn_off("x") is False)
expect("guarded places", [L.guarded(p, False) for p in ("voice", "satellite", "assist", "web", "discord", "text")]
       == [True, True, True, False, False, False] and L.guarded("discord", True))
w = L.windows(0, time.time() + 1)
expect("one closed window from the log", len(w) == 1 and w[0][0] < w[0][1], w)
with open(DATA / "logs" / "lockdown.jsonl", "a") as f:
    f.write("{}\n[1]\n")
expect("a line that parses but is not an entry is skipped", L.windows(0, time.time() + 1) == w)
from winston.core.diary import _guests_out  # noqa: E402
_in, _out = (w[0][0] + w[0][1]) / 2, w[0][1] + 10
kept = _guests_out([
    {"ts": _in, "channel": "satellite"}, {"ts": _in, "channel": "discord"},
    {"ts": _in, "channel": "discord", "room": "r"}, {"ts": _out, "channel": "satellite"}])
expect("the diary leaves out guarded turns in a window", [(t["channel"], t["ts"]) for t in kept]
       == [("discord", _in), ("satellite", _out)], kept)
expect("no turns, no windows", _guests_out([]) == [])
L.turn_on("voice")
expect("an open window ends at end", L.windows(0, 5e9)[-1][1] == 5e9)
L.turn_off("cli")


async def shortcut_lines() -> list:
    """What a guarded box says and calls, locked down and not, for a shortcut and for a request naming a script
    with its own line (the model's answer stubbed out)."""
    from pipecat.processors.aggregators.llm_context import LLMContext
    from winston.config.schema import WinstonConfig
    from winston.core.brain import build_llm
    c = WinstonConfig.model_validate({"llm": {"model": "x"}, "providers": {"home_assistant": {
        "url": "http://ha.invalid:8123",
        "expose": {"script.party": {"aliases": ["party time"], "say_first": "Party it is.", "shortcut": True},
                   "script.movie_night": {"aliases": ["movie night"], "say_first": "Movie night it is."}}}}})
    llm, said, out = build_llm(c, "satellite"), [], []
    llm.guarded = True

    async def keep(frame, direction=None):
        said.append(getattr(frame, "text", None))

    async def nothing(self, context):
        async def none():
            return
            yield
        return none()
    llm.push_frame = keep
    llm.bind(["script__party", "script__movie_night"])
    parent = type(llm).__mro__[1]
    real, parent.get_chat_completions = parent.get_chat_completions, nothing
    try:
        for lock in (True, False):
            (L.turn_on if lock else L.turn_off)("cli")
            for asked in ("party time", "movie night"):
                said.clear()
                stream = await llm.get_chat_completions(LLMContext([{"role": "user", "content": f"[21:00] {asked}"}]))
                out.append(([x.choices[0].delta.tool_calls[0].function.name async for x in stream], said[:]))
    finally:
        parent.get_chat_completions = real
    return out


import contextlib  # noqa: E402
import io  # noqa: E402

import httpx  # noqa: E402
from winston.cli import main as cli  # noqa: E402


def winstond_without_lockdown(method, path, **kw):
    return httpx.Response(200, json={"engines": []}) if path == "/api/status" else \
        httpx.Response(404, json={"detail": "Not Found"})


cli._call, out = winstond_without_lockdown, io.StringIO()
try:
    with contextlib.redirect_stdout(out):
        cli.status()
    exited = None
except Exception as e:                                                  # noqa: BLE001  (typer.Exit)
    exited = e
expect("winston status against a winstond from before lockdown says nothing about it",
       exited is None and "Not Found" not in out.getvalue(), (exited, out.getvalue()))


def req(client, host, listening="127.0.0.1"):
    return SimpleNamespace(client=SimpleNamespace(host=client), headers={"host": host},
                           scope={"server": (listening, 8700)})


expect("this computer", this_computer(req("127.0.0.1", "127.0.0.1:8700")))
expect("a reverse proxy is not", not this_computer(req("127.0.0.1", "winston.lan")))
expect("another machine is not", not this_computer(req("192.168.1.20", "localhost")))
expect("listening on a typed address, a client at that address using it is this computer",
       this_computer(req("192.168.1.20", "192.168.1.20:8700", "192.168.1.20")))
expect("but not through a name", not this_computer(req("192.168.1.20", "winston.lan", "192.168.1.20")))
expect("nor from another client", not this_computer(req("192.168.1.30", "192.168.1.20:8700", "192.168.1.20")))

async def winstond():
    import httpx
    from fake_ha import FakeHA
    from winston.api.app import create_app
    from winston.config import load

    ha_port, api_port = free_port(), free_port()
    cfg = {"llm": {"model": "fake", "base_url": "http://127.0.0.1:9/v1"},
           "channels": {"voice": {"enabled": False}, "satellite": {"enabled": False}, "discord": {"enabled": False}},
           "providers": {"home_assistant": {"url": f"http://127.0.0.1:{ha_port}", "token_env": "HA_TOKEN",
                                            "expose": {"light.taklampa": {}}}},
           "control": {"port": api_port}, "speak_up": {"phone": "notify.mobile_app_test_phone"},
           "extensions": {"probe": {"enabled": True}, "friend": {"enabled": True}, "trainer": {"enabled": True}}}
    winstond_data(DATA, cfg, fixtures=("probe.py", "friend.py", "trainer.py"), env='PROBE_KEY="x"\n')
    async with FakeHA(ha_port) as fake:
        app = create_app(load(), autostart=False)
        stop = await serve(app, api_port)
        host = app.state.extensions
        await host.start()
        api = httpx.AsyncClient(base_url=f"http://127.0.0.1:{api_port}", timeout=30)

        async def confirmations(waiting=False):
            cs = (await api.get("/api/confirmations")).json()
            return [c for c in cs if c["state"] == "waiting"] if waiting else cs

        async def notified():
            return [w for w in fake.writes if w["type"] == "service/notify.mobile_app_test_phone"]

        async def ran():
            return all((p := host.procs.get(i)) and p.state == "running" for i in ("probe", "friend", "trainer"))

        try:
            await until(ran, 30)
            tools = {t["name"]: t for t in host.brain_tools()}
            expect("a tool of an extension with memory is private, one without is not",
                   tools["friend_note"]["private"] and not tools["probe_state"]["private"])
            app.state.rooms.room("kitchen").messages = ["hello"]
            r = (await api.post("/api/lockdown", json={"on": True})).json()
            s = (await api.get("/api/lockdown")).json()
            expect("on at once, who set it, and the rooms forgotten", r["on"] and s["on"] and s["by"]
                   and not app.state.rooms.room("kitchen").messages, (r, s))

            hold = {"name": "intent__HassTurnOn", "args": {"name": "Taklampa"}, "channel": "satellite"}
            r = (await api.post("/api/lockdown/hold", json=hold)).json()
            await until(notified, 10)
            cs, sent = await confirmations(), await notified()
            expect("a Home Assistant call waits, with a Lockdown notification, and has not run",
                   held(r) and len(cs) == 1
                   and cs[0]["label"].startswith("Lockdown: ") and sent[0]["message"].startswith("Lockdown: ")
                   and sent[0]["message"].endswith("Asked on a room box.")
                   and not any(w["type"] == "mcp/intent__HassTurnOn" for w in fake.writes), (r, cs, sent))
            expect("its label says what will run, and on what", "Turn on: Taklampa" in cs[0]["label"], cs[0]["label"])
            c = (await api.post(f"/api/confirmations/{cs[0]['id']}", json={"approve": True})).json()
            expect("approved, it runs", c["state"] == "ok" and any(
                w["type"] == "mcp/intent__HassTurnOn" for w in fake.writes), c)

            async def held_label(name, args):
                """The label of a call held and declined at once."""
                await api.post("/api/lockdown/hold", json={"name": name, "args": args, "channel": "voice"})
                c = (await confirmations(True))[0]
                await api.post(f"/api/confirmations/{c['id']}", json={"approve": False})
                return c["label"]
            off = await held_label("intent__HassTurnOff", {"name": "Taklampa"})
            expect("turning off reads differently from turning on", "Turn off: Taklampa" in off, off)
            long = await held_label("friend_note", {"text": "x" * 1000})
            expect("a long argument is cut, the label kept short", long.startswith("Lockdown: Friend: ")
                   and "xxx" in long and len(long) <= 150, long)

            note = {"name": "friend_note", "channel": "voice", "args": {"text": "The hold test passed."}}
            r = (await api.post("/api/lockdown/hold", json=note)).json()
            cs = await confirmations(True)
            expect("an extension's act tool waits, its label with what it was given", r["waiting"] and len(cs) == 1
                   and cs[0]["label"].startswith("Lockdown: Friend: ")
                   and cs[0]["label"].endswith("The hold test passed."), (r, cs))
            c = (await api.post(f"/api/confirmations/{cs[0]['id']}", json={"approve": True})).json()
            expect("and runs once approved, its result the outcome",
                   c["state"] == "ok" and "Remembered" in c["outcome"], c)

            before = len(await confirmations())
            rs = [(await api.post("/api/lockdown/hold", json={"name": n, "args": {}, "channel": "voice"})).json()
                  for n in ("remember", "get_diary")]
            expect("a name that is no tool of his is refused, and nothing is queued",
                   all(x == {"error": L.UNAVAILABLE} for x in rs)
                   and len(await confirmations()) == before, rs)

            from winston.providers.home_assistant import HomeAssistant
            real_init, real_call = HomeAssistant.__init__, HomeAssistant.call_tool

            def no_ha(self, cfg):
                raise RuntimeError("Home Assistant is not set up")
            HomeAssistant.__init__ = no_ha
            before = len(await confirmations())
            r = (await api.post("/api/lockdown/hold", json={"name": "intent__HassTurnOn", "args": {}, "channel": "voice"})).json()
            HomeAssistant.__init__ = real_init
            expect("Home Assistant not configured: unavailable, nothing queued",
                   r == {"error": L.UNAVAILABLE} and len(await confirmations()) == before, r)

            async def down(self, name, args, by="?"):
                await asyncio.sleep(0.3)
                raise ConnectionError("down")
            HomeAssistant.call_tool = down
            await api.post("/api/lockdown/hold", json=hold)
            cs = await confirmations(True)
            first = asyncio.create_task(api.post(f"/api/confirmations/{cs[0]['id']}", json={"approve": True}))
            await asyncio.sleep(0.1)
            second = (await api.post(f"/api/confirmations/{cs[0]['id']}", json={"approve": True})).json()
            c = (await first).json()
            HomeAssistant.call_tool = real_call
            expect("Home Assistant down at approval: an error outcome, and a second tap does not run it twice",
                   c["state"] == "error" and "down" in c["outcome"] and second["state"] == "running", (c, second))
            log = [json.loads(x) for x in (DATA / "logs" / "tool_calls.jsonl").read_text().splitlines()]
            expect("approved calls are in the tool-call log, with their channel",
                   any(e.get("event") == "confirmed" and e["channel"] == "confirmed:satellite"
                       and e["state"] == "ok" for e in log) and any(e.get("state") == "error" for e in log), log[-3:])
            ev = [e for e in app.state.feed._history if e.type == "lockdown"]
            expect("the feed was told, with on, since and by", ev and ev[-1].on is True and ev[-1].since and ev[-1].by, ev[-1:])

            lan = {"Host": "winston.lan"}
            r1, r2 = await api.get("/api/status", headers=lan), await api.get("/", headers=lan)
            r3 = await api.get("/api/status", headers={"Host": f"127.0.0.1:{api_port}"})
            expect("on: another Host gets 403, JSON under /api/, text on the page; his computer is answered",
                   r1.status_code == 403 and "Locked down" in r1.json()["detail"]
                   and r2.status_code == 403 and r2.text.startswith("Winston is locked down")
                   and r3.status_code == 200, (r1.text, r2.text, r3.status_code))
            await api.post("/api/extensions/trainer/tools/story", json={"about": "https://example.com/a",
                                                                       "say": "A story broke."})
            r = await api.post("/api/nudges/mentions", json={"text": "what's new?"})
            expect("on: nothing is mentioned", r.json() == [], r.text)

            # A speaker is listening; a nudge due now goes to the phone instead.
            speaker = app.state.hub.subscribe("voice", "Kitchen")
            writes = len(fake.writes)
            nudges = host.nudges
            noon = time.mktime(time.strptime("2026-10-01T12:00", "%Y-%m-%dT%H:%M"))
            nudges.clock = lambda: noon
            await api.post("/api/extensions/trainer/tools/set_gap", json={"days": 3})
            await until(lambda: asyncio.sleep(0, result=any(r["kind"] == "rest" for r in nudges.records.values())), 10)
            await nudges.evaluate()
            await until(lambda: asyncio.sleep(0, result=any(
                w["type"] == "service/notify.mobile_app_test_phone" for w in fake.writes[writes:])), 10)
            phone = [w for w in fake.writes[writes:] if w["type"] == "service/notify.mobile_app_test_phone"]
            expect("on: a nudge for the speakers goes to the phone, and the speaker hears nothing",
                   phone and "3 days" in phone[0]["message"] and speaker.empty(), (phone, speaker.qsize()))

            r = (await api.post("/api/lockdown", json={"on": False, "channel": "voice"})).json()
            cs = await confirmations(True)
            expect("off from a conversation waits, and it is still on", r["waiting"] and r["on"]
                   and L.on() and len(cs) == 1 and cs[0]["label"] == "Lockdown: turn off", (r, cs))
            await api.post(f"/api/confirmations/{cs[0]['id']}", json={"approve": True})
            expect("approving it turns it off", not L.on() and not (await api.get("/api/lockdown")).json()["on"])
            await api.post("/api/lockdown", json={"on": True})
            r = (await api.post("/api/lockdown", json={"on": False})).json()
            expect("off without a conversation is at once", not r["on"] and not r["waiting"] and not L.on(), r)
            before = len(await confirmations(True))
            r = (await api.post("/api/lockdown", json={"on": False, "channel": "voice"})).json()
            expect("off from a conversation while it is off: nothing to confirm", not r["on"] and not r["waiting"]
                   and len(await confirmations(True)) == before, r)
            r = await api.post("/api/nudges/mentions", json={"text": "what's new?"})
            expect("off: the story waits for him, not used up while locked", [g["say"] for g in r.json()]
                   == ["A story broke."], r.text)
            r = await api.get("/api/status", headers=lan)
            expect("off: the same Host is not locked out by lockdown", "Locked down" not in r.text, r.text)

            import winston.api.app as appmod
            appmod.KEEPALIVE = 0.3
            async with (httpx.AsyncClient(timeout=httpx.Timeout(5, read=None)) as other,
                         other.stream("GET", f"http://127.0.0.1:{api_port}/api/live", headers=lan) as stream):
                lines = stream.aiter_lines()
                await asyncio.wait_for(anext(lines, None), 5)           # open and receiving
                await api.post("/api/lockdown", json={"on": True})

                async def drain():
                    async for _ in lines:
                        pass
                try:
                    await asyncio.wait_for(drain(), 3)
                    ended = True
                except TimeoutError:
                    ended = False
            expect("a stream open from another Host ends when lockdown comes on", ended)
            await api.post("/api/lockdown", json={"on": False})

            # The brain (core/brain.py): a guarded conversation holds its actions and knows nothing private.
            from datetime import date, timedelta
            from pipecat.processors.aggregators.llm_context import LLMContext
            from winston.core import guard
            from winston.core.brain import Brain

            class Params:
                def __init__(self, args):
                    self.arguments, self.result, self.context = args, None, LLMContext()
                    self.function_name, self.tool_call_id = "", "call_test"

                async def result_callback(self, result, **_):
                    self.result = result

            fact, entry = "The porch lamp is the blue one.", "A quiet day; the porch lamp stayed blue."
            with (DATA / "memory" / "home.md").open("a") as f:
                f.write(f"\n- {fact}\n")
            (DATA / "memory" / "diary").mkdir(parents=True, exist_ok=True)
            (DATA / "memory" / "diary" / f"{date.today() - timedelta(1)}.md").write_text(entry)

            async def brain(place):
                b = Brain(app.state.cfg.model_copy(deep=True), channel="text", place=place)
                await b.start()
                return b

            def schema(b, name):
                return next(t for t in b.tools.standard_tools if t.name == name or t.name.endswith("__" + name))

            async def call(b, name, args=None):
                p = Params(args or {})
                p.function_name = schema(b, name).name
                await b.llm._functions[p.function_name].handler(p)
                return p.result

            def acted(since):
                return [w for w in fake.writes[since:] if w["type"].startswith("mcp/")]

            lines = await shortcut_lines()
            expect("locked down, a box's shortcut is called without its own line, and a script named says One moment; "
                   "not locked, each says its own", lines == [(["script__party"], []), ([], ["One moment."]),
                                                              (["script__party"], ["Party it is."]),
                                                              ([], ["Movie night it is."])], lines)
            turn_on = {"name": "Taklampa"}
            await api.post("/api/lockdown", json={"on": True})
            box = await brain("satellite")
            prompt = box.llm._settings.system_instruction
            expect("locked down, a box's prompt has no memory and no diary", fact not in prompt and entry not in prompt
                   and "# What you remember" not in prompt, prompt[-600:])
            expect("Home Assistant's turn on is scoped by name, so wrapped twice",
                   {"name", "area"} <= set(schema(box, "HassTurnOn").properties or {}))
            before, writes = len(await confirmations()), len(fake.writes)
            r = await call(box, "HassTurnOn", turn_on)
            expect("its action waits for the phone, held exactly once, and has not run",
                   held(r) and len(await confirmations()) == before + 1
                   and not acted(writes), (r, acted(writes)))
            expect("get_diary is not available", await call(box, "get_diary") == {"error": L.UNAVAILABLE})
            expect("start_over runs", await call(box, "start_over") == {"started_over": True})
            before, writes = len(await confirmations()), len(fake.writes)
            r = await call(box, "todo__get_items")
            expect("a Home Assistant tool named in lowercase get (as a script can be) is held, not run as a read",
                   held(r) and len(await confirmations()) == before + 1
                   and not acted(writes), (r, acted(writes)))
            r = await call(box, "GetLiveContext")
            expect("Home Assistant's own reads still run", "Done" in str(r), r)
            expect("an extension tool that may read memory is private", "friend_note" in guard.PRIVATE
                   and "probe_state" not in guard.PRIVATE)

            dm = await brain("discord")
            writes = len(fake.writes)
            r = await call(dm, "HassTurnOn", turn_on)
            expect("locked down, a Discord DM outside a room has memory and acts at once",
                   fact in dm.llm._settings.system_instruction and acted(writes), (r, acted(writes)))
            in_room = Brain(app.state.cfg.model_copy(deep=True), channel="text", place="discord", in_room=True)
            await in_room.start()
            before, writes = len(await confirmations()), len(fake.writes)
            r = await call(in_room, "HassTurnOn", turn_on)
            expect("locked down, Discord after /room is guarded: its action is held and it has no memory",
                   held(r) and len(await confirmations()) == before + 1
                   and not acted(writes) and fact not in in_room.llm._settings.system_instruction, r)
            await in_room.close()

            await api.post("/api/lockdown", json={"on": False})
            late = await brain("satellite")
            expect("built while off, a box has memory and is current",
                   fact in late.llm._settings.system_instruction and not late.lockdown_changed())
            await api.post("/api/lockdown", json={"on": True})
            before, writes = len(await confirmations()), len(fake.writes)
            r = await call(late, "HassTurnOn", turn_on)
            expect("turned on mid-conversation, its next action is held anyway, and it knows to start afresh",
                   held(r) and len(await confirmations()) == before + 1
                   and not acted(writes) and late.lockdown_changed(), r)

            late.cfg.control.port = free_port()
            before, writes = len(await confirmations()), len(fake.writes)
            r = await call(late, "HassTurnOn", turn_on)
            expect("winstond out of reach: refused, nothing run, nothing queued",
                   r == {"error": L.UNAVAILABLE} and not acted(writes) and len(await confirmations()) == before, r)

            r = await call(box, "lockdown", {"on": False})
            expect("lockdown off from a box waits for the phone, and it stays on",
                   held(r) and L.on(), r)
            await api.post(f"/api/confirmations/{r['call']}", json={"approve": False})
            said = [{"role": "user", "content": "lockdown off"},
                    {"role": "assistant", "tool_calls": [{"id": "c1", "type": "function",
                                                          "function": {"name": "lockdown", "arguments": "{}"}}]},
                    {"role": "tool", "tool_call_id": "c1", "content": json.dumps(r)},
                    {"role": "assistant", "content": "It waits for the owner."}, {"role": "user", "content": "is it off?"}]
            await box.llm._tell_settled(said)
            await box.llm._tell_settled(said)
            expect("declined, the next request says so, once", said[-1]["content"].count("Declined; nothing happened.")
                   == 1 and r["call"] in said[-1]["content"] and L.on(), said[-1]["content"])
            await api.post("/api/lockdown", json={"on": False})
            r = await call(box, "lockdown", {"on": True})
            expect("lockdown on from a box is at once", r == {"locked_down": True} and L.on(), r)
            await api.post("/api/lockdown", json={"on": False})
            r = await call(box, "lockdown", {"on": 1})
            expect("on given as 1 is on", r == {"locked_down": True} and L.on(), r)
            try:
                r = await call(box, "lockdown", ["on"])
            except Exception as e:                                      # noqa: BLE001
                r = e
            expect("arguments that are not an object read as off, which waits", held(r)
                   and L.on(), r)

            # A Home Assistant script named as one of his own tools is not offered; his own is.
            import fake_ha
            fake_ha.TOOLS_ALWAYS += [("lockdown", "A script."), ("start_over", "A script."), ("forget", "A script.")]
            guard.set_tier("forget", guard.READ)                        # as an extension tool of that name would
            clash = await brain("satellite")
            del fake_ha.TOOLS_ALWAYS[-3:]
            names = [t.name for t in clash.tools.standard_tools]
            writes = len(fake.writes)
            r = await call(clash, "lockdown", {"on": True})
            expect("an outside tool with his own tool's name is left out; his own is offered once, and runs",
                   names.count("lockdown") == names.count("start_over") == 1
                   and schema(clash, "lockdown").description != "A script."
                   and r == {"locked_down": True} and not acted(writes), (names, r, acted(writes)))
            expect("the left-out tool's read tier does not carry over to his own", "forget" in names
                   and not guard.only_looks("forget"), names)
            await clash.close()

            # A nudge from before lockdown does not reach a guarded conversation started after it.
            from winston.channels.web import WebChat
            assist = WebChat(app.state.cfg, app.state.feed, app.state.rooms, channel="assist")
            web = WebChat(app.state.cfg, app.state.feed, app.state.rooms)
            await api.post("/api/lockdown", json={"on": False})
            said = "Time to stretch."
            for chat in (assist, web):
                await chat.noted("[house note] a nudge", said)
            await api.post("/api/lockdown", json={"on": True})
            guest, own = await assist.current(conversation="c1"), await web.current()

            def has_note(s):
                return any(m.get("content") == said for m in s.context.get_messages())
            await until(lambda: asyncio.sleep(0, result=has_note(own)), 5)
            await asyncio.sleep(0.3)
            expect("locked down, a new Assist conversation has no nudge from before; the Talk page at his computer has it",
                   not has_note(guest) and has_note(own), (guest.context.get_messages(), own.context.get_messages()))
            for s in (guest, own):
                await s.close()
            await api.post("/api/lockdown", json={"on": False})
            for b in (box, dm, late):
                await b.close()
        finally:
            await api.aclose()
            await host.stop_all()
            await stop()


asyncio.run(winstond())

print(f"\n{'all passed' if not harness.failed else f'{harness.failed} FAILED'} (scratch data in {DATA})")
raise SystemExit(1 if harness.failed else 0)
