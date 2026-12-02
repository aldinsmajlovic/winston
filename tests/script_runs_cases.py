"""Script run cases (plan: Scripts track, steps 2 to 5): a script started by voice is a run winstond keeps. Each case
is what a person does, against a fake Home Assistant that runs scripts as the real one does (tests/fake_ha.py), with
the keeper in this process as winstond has it; never the real Home Assistant.

    uv run python tests/script_runs_cases.py
"""
import asyncio
import contextlib
import json
import os
import time
from types import SimpleNamespace

from harness import REPO, expect, finish, free_port, scratch_data, until

data = scratch_data("winston-runs-")
(data / "persona.md").write_text((REPO / "examples" / "persona.md").read_text())
os.environ["WINSTON_RUNS_TEST_TOKEN"] = "fake-ha-token"

from fake_ha import FakeHA  # noqa: E402
from pipecat.frames.frames import LLMContextFrame  # noqa: E402
from pipecat.processors.aggregators.llm_context import LLMContext  # noqa: E402
from pipecat.processors.frame_processor import FrameDirection  # noqa: E402
from pipecat.services.llm_service import FunctionCallParams  # noqa: E402

from winston.config.schema import WinstonConfig  # noqa: E402
from winston.core import runs  # noqa: E402
from winston.core.brain import Brain, Clock  # noqa: E402
from winston.core.live import tool_label  # noqa: E402
from winston.extension_host.services import Services  # noqa: E402
from winston.providers.home_assistant import STILL_RUNNING, HomeAssistant  # noqa: E402

WAIT = 1.0
HomeAssistant.run_script.__defaults__ = (WAIT,)     # the 5 s wait, shorter for the test
RED = {"state": "on", "hs_color": [0, 100], "brightness": 255}
WARM = {"state": "on", "brightness": 128, "color_temp_kelvin": 2700}


def lamp(ha, eid="light.taklampa"):
    s = ha.states[eid]
    return {"state": s["state"], **{k: v for k, v in s["attributes"].items() if k != "friendly_name"}}


async def call(brain, name, args):
    got = []

    async def back(result, properties=None):
        got.append(result)
    await brain.llm._functions[name].handler(FunctionCallParams(
        function_name=name, tool_call_id="c", arguments=args, llm=brain.llm, pipeline_worker=None, context=None,
        result_callback=back))
    return got[-1] if got else None


def stamped(cfg) -> str:
    """What the brain sees on the next message: its stamp (brain.Clock)."""
    ctx = LLMContext([{"role": "user", "content": "is the show on?"}])
    clock = Clock(cfg=cfg)

    async def push(frame, direction=None):
        pass
    clock.push_frame = push
    return ctx, clock


async def stamp_now(cfg) -> str:
    ctx, clock = stamped(cfg)
    clock._FrameProcessor__started = True
    with contextlib.suppress(Exception):                                # pipecat's own checks, outside a pipeline
        await clock.process_frame(LLMContextFrame(ctx), FrameDirection.DOWNSTREAM)
    return ctx.get_messages()[-1]["content"]


async def main():
    async with FakeHA(free_port()) as ha:
        ha.states["light.taklampa"]["attributes"].update(brightness=128, color_temp_kelvin=2700)
        ha.states["light.kok"]["state"] = "off"
        ha.add_script("script.hall_show", "Hallway show", seconds=30, mode="restart",
                      touches={"light.taklampa": RED}, restores_itself=True)
        ha.add_script("script.movie_night", "Movie night", touches={"light.kok": WARM}, response={"ok": 1},
                      restores_itself=False)
        ha.add_script("script.disco", "Disco", seconds=30, touches={"light.kok": RED})
        ha.add_script("script.broken", "Broken show", seconds=1.5, touches={"light.kok": RED}, fail="Light not found")
        ha.add_script("script.bare_fail", "Bare fail", seconds=1.5, fail="Failed on purpose")
        ha.add_script("script.quick_fail", "Quick fail", seconds=0.2, touches={"light.kok": RED}, fail="Lamp offline")
        ha.add_script("script.party", "Party", seconds=30, calls=["script.hall_show"])
        ha.add_script("script.room_show", "Room show", seconds=30,
                      fields={"room": {"selector": {"area": {}}}})
        ha.add_script("script.stuck", "Stuck show", seconds=30, touches={"light.taklampa": RED}, stale=True)
        cfg = WinstonConfig.model_validate({"llm": {"model": "x"}, "providers": {"home_assistant": {
            "url": ha.url, "token_env": "WINSTON_RUNS_TEST_TOKEN", "expose": {
                "light.taklampa": {"name": "Hall lamp"}, "light.kok": {},
                "script.hall_show": {"aliases": ["rainbow mode"]}, "script.movie_night": {}, "script.disco": {},
                "script.broken": {}, "script.quick_fail": {}, "script.bare_fail": {}, "script.party": {"restore": "none"}, "script.room_show": {},
                "script.stuck": {}}}}})
        said: list[str] = []
        keeper = runs.Runs(cfg, say=said.append)
        runs.KEEPER = keeper
        keeper.start_following()
        brain = Brain(cfg, channel="satellite", place="living room")
        await brain.start()

        # --- start, "is it on?", stop
        before = lamp(ha)
        t0 = time.monotonic()
        got = await call(brain, "script__hall_show", {})
        expect("a show says it still runs after the wait", STILL_RUNNING in got and time.monotonic() - t0 < WAIT + 1.5, got)
        live = keeper.live()
        expect("and is a run, started by the room", len(live) == 1 and live[0].by == "living room", live)
        expect("what it touches is saved as it was before", live[0].saved.get("light.taklampa", {}).get("color_temp_kelvin") == 2700,
               live[0].saved)
        expect("the lamp is the show's now", lamp(ha)["hs_color"] == [0, 100], lamp(ha))
        stamp = await stamp_now(cfg)
        expect("the brain's next message says it runs", "running: Hallway show (Taklampa) since" in stamp, stamp)
        got = await call(brain, "stop_running", {"name": "the hallway show"})
        expect("stop_running stops it by its name", "Stopped Hallway show" in json.dumps(got), got)
        expect("the script is off in Home Assistant", not ha.running("script.hall_show"), ha.traces[-1])
        expect("and the lamp is as it was before", lamp(ha) == before, (lamp(ha), before))
        expect("the run ended as stopped", keeper.runs[-1].how == "stopped", keeper.runs[-1])
        expect("and the stamp says nothing runs", "running:" not in await stamp_now(cfg))

        # --- turn on and turn off by name go through runs too (Assist's intents, as the box did on 2026-12-02)
        got = await call(brain, "intent__HassTurnOn", {"name": "Rainbow mode"})
        expect("'turn on rainbow mode' starts the run", STILL_RUNNING in str(got) and keeper.live(), got)
        expect("its line on the Talk page", tool_label("intent__HassTurnOn", {"name": "Rainbow mode"}, "ok",
                                                       STILL_RUNNING in str(got)) == "Started Rainbow mode, still running")
        got = await call(brain, "intent__HassTurnOff", {"name": "rainbow mode"})
        expect("'deactivate it' stops it and puts the lamp back", "Stopped" in str(got) and lamp(ha) == before, (got, lamp(ha)))
        mcp_calls = [w for w in ha.writes if w["type"].startswith("mcp/intent__HassTurn")]
        expect("neither went to Home Assistant's own intent", not mcp_calls, mcp_calls)

        # --- a quick script answers and is not left running
        got = json.loads(await call(brain, "script__movie_night", {}))
        expect("a quick script answers with its response", got == {"success": True, "result": {"ok": 1}}, got)
        expect("and its run has ended", not any(r.script == "script.movie_night" for r in keeper.live()))
        ha.states["light.kok"]["state"] = "off"

        # --- a single script asked twice is not run twice; a restart one is, and keeps the first "before"
        await call(brain, "script__disco", {})
        got = await call(brain, "script__disco", {})
        expect("a single script asked again says it already runs", "Already running, since" in str(got), got)
        expect("and Home Assistant ran it once", len(ha.running("script.disco")) == 1)
        await keeper.stop("disco", "test")
        await call(brain, "script__hall_show", {})
        got = await call(brain, "script__hall_show", {})
        expect("a restart script asked again starts again", "Started again" in str(got), got)
        expect("one run, still holding the first 'before'", len(keeper.live()) == 1 and
               keeper.live()[0].saved["light.taklampa"].get("color_temp_kelvin") == 2700, keeper.live())

        # --- a second show on the same lamp saves the first's "before", not its colour
        await call(brain, "script__stuck", {})
        stuck = next(r for r in keeper.live() if r.script == "script.stuck")
        expect("a show on a held lamp keeps the first run's 'before'",
               stuck.saved["light.taklampa"].get("color_temp_kelvin") == 2700, stuck.saved)

        # --- "turn off the hall lamp" mid-show: the shows holding it stop first, then the lamp goes off
        got = await call(brain, "intent__HassTurnOff", {"name": "Hall lamp"})
        expect("the shows holding the lamp are stopped", not keeper.live(), keeper.live())
        order = [w["type"] for w in ha.writes]
        expect("put back, then the lamp's own action", order.index("mcp/intent__HassTurnOff") > max(
            i for i, w in enumerate(order) if w == "service/scene.apply"), order[-6:])

        # --- started in Home Assistant itself (its dashboard): found, and he knows
        before_dash = lamp(ha)
        await ha._start_script("script.hall_show", {})
        found = await until(lambda: _live(keeper, "script.hall_show"), 5)
        expect("a run started in Home Assistant is found", found and keeper.live()[0].by == "Home Assistant", keeper.live())
        expect("and is in the stamp", "Hallway show" in await stamp_now(cfg))

        # --- Winston restarted mid-show: the run is still known
        await keeper.close()
        keeper = runs.Runs(cfg, say=said.append)
        runs.KEEPER = keeper
        keeper.start_following()
        await keeper.refresh()
        expect("after a restart the run is still live", _sync_live(keeper, "script.hall_show"), keeper.runs)
        runs._names.clear()                 # a channel's process, which never read the names itself (box, 2026-12-02)
        expect("its lamp is named by name, not id, from the run itself", "(Taklampa)" in runs.stamp_text(),
               runs.stamp_text())
        got = await call(brain, "stop_running", {})
        expect("'stop that' stops the newest", "Stopped Hallway show" in str(got), got)
        expect("one found in Home Assistant is put back from its history (his dashboard's rainbow, 2026-12-02)",
               "Put back Taklampa" in str(got) and lamp(ha) == before_dash, (got, lamp(ha)))

        # --- Home Assistant's state lies: stopped elsewhere, it stays on; the traces say it ended, and the lamp goes back
        ha.states["light.taklampa"]["attributes"].update(brightness=128, color_temp_kelvin=2700)
        ha.states["light.taklampa"]["attributes"].pop("hs_color", None)
        before = lamp(ha)
        await call(brain, "script__stuck", {})
        for r in ha.running("script.stuck"):
            r["task"].cancel()
        ended = await until(lambda: _gone(keeper, "script.stuck"), 8)
        expect("a run stopped elsewhere ends though its state still says on",
               ended and ha.states["script.stuck"]["state"] == "on", ha.states["script.stuck"])
        expect("as cut short, and the lamp is put back", keeper.runs[-1].how == "cut short" and lamp(ha) == before,
               (keeper.runs[-1], lamp(ha)))

        # --- a show that ends by itself is left alone
        ha.scripts["script.hall_show"]["seconds"] = 1.5
        await call(brain, "script__hall_show", {})
        ended = await until(lambda: _gone(keeper, "script.hall_show"), 8)
        expect("a show that ends by itself ends as finished, nothing put back by Winston",
               ended and keeper.runs[-1].how == "finished" and keeper.runs[-1].put_back is None, keeper.runs[-1])

        # --- a failure is heard, and what it left is put back
        await call(brain, "script__broken", {})
        ended = await until(lambda: _gone(keeper, "script.broken"), 8)
        expect("a failing script is said through the speakers", ended and said and "Light not found" in said[-1], said)
        expect("and its lamp is put back", ha.states["light.kok"]["state"] == "off", ha.states["light.kok"])
        await keeper.start("script.bare_fail", {}, "test")
        await until(lambda: _gone(keeper, "script.bare_fail"), 8)
        expect("one that changes nothing says only its error (his HA, 2026-12-02: 'Nothing was saved...')",
               said[-1], "Bare fail stopped with an error: Failed on purpose.")

        # --- one that fails within the wait answers with its error; it ran, so what it left is put back too
        # (seen on the demo: it was "not started", and the floor lamp stayed as the script left it)
        got = await call(brain, "script__quick_fail", {})
        last = next(r for r in reversed(keeper.runs) if r.script == "script.quick_fail")
        expect("a quick failure: the error, failed, put back", ("Lamp offline" in str(got), last.how,
               ha.states["light.kok"]["state"], "Put back" in str(got)) == (True, "failed", "off", True), (got, last))
        bad = await keeper.start("script.nope", {}, "test")
        expect("one Home Assistant does not have: not started", (bad.startswith("Error"), keeper.runs[-1].how),
               (True, "not started"))

        # --- what a stop puts back follows the script's setting; a script calling another holds its lamps
        await call(brain, "script__party", {})
        party = _sync_live(keeper, "script.party")
        expect("a script that runs another holds that one's lamps", party and party.holds == ["light.taklampa"], party)
        got = await keeper.stop("party", "test")
        expect("set to put back nothing, it puts back nothing", got["ok"] and "Put back" not in got["text"], got)

        # --- a room passed by name: its lamps are what it touches
        await call(brain, "script__room_show", {"room": "Kitchen"})
        room = _sync_live(keeper, "script.room_show")
        expect("a room said by name holds that room's lamps", room and "light.kok" in room.holds, room)
        await keeper.stop("room show", "test")

        # --- an extension starting and stopping a script (the Spotify party's lights) makes a run
        svc = Services(SimpleNamespace(cfg=cfg))
        ha.states["light.taklampa"]["attributes"]["color_temp_kelvin"] = 2700
        before = lamp(ha)
        await svc._script_run("spotify", "turn_on", ["script.hall_show"], {})
        r = _sync_live(keeper, "script.hall_show")
        expect("an extension's script.turn_on is a run, by it", r and r.by == "extension:spotify", r)
        await svc._script_run("spotify", "turn_off", ["script.hall_show"], {})
        expect("and its turn_off puts the room back", lamp(ha) == before and not keeper.live(), lamp(ha))

        # --- a lockdown approval and an extension calling his tool go the same way
        await HomeAssistant(cfg).call_tool("script__disco", {}, by="lockdown approval")
        expect("a lockdown approval's script is a run", _sync_live(keeper, "script.disco").by == "lockdown approval")
        await keeper.stop(None, "test")

        # --- winstond keeps only its own Home Assistant's runs: a caller with another one is refused, and falls back
        # (2026-12-02: a test with a made-up Home Assistant reached his real Winston on the default port)
        import httpx
        from fastapi import FastAPI
        from winston.api.scripts import router
        app = FastAPI()
        app.include_router(router(keeper))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://w") as c:
            other = await c.post("/api/scripts/start", json={"script": "script.disco", "ha": "http://elsewhere:8123"})
            mine = await c.post("/api/scripts/stop", json={"which": "nothing", "ha": ha.url})
            page = await c.post("/api/scripts/stop", json={"which": "nothing"})
        expect("another Home Assistant's caller: refused, nothing run",
               (other.status_code, _sync_live(keeper, "script.disco")), (409, None))
        expect("its own, or the page (no address): served", (mine.status_code, page.status_code), (200, 200))

        await keeper.close()
        await brain.close()
    finish()


async def _live(keeper, script):
    return any(r.script == script for r in keeper.live())


def _sync_live(keeper, script):
    return next((r for r in keeper.live() if r.script == script), None)


async def _gone(keeper, script):
    return not any(r.script == script for r in keeper.live())


asyncio.run(main())
