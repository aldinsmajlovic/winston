"""Script tool cases (plan: Scripts track, step 1): a Home Assistant script that ends quickly answers with its
response; one that runs on (a light show) answers "still running" after SCRIPT_WAIT instead of holding the
turn, and Home Assistant finishes it. The call names the script's service by its registry id, so a renamed
script runs, and turns area and floor names into ids as Home Assistant's own script tool does. Against a
fake Home Assistant (tests/fake_ha.py) in this process; never the real one.

    uv run python tests/ha_script_cases.py
"""
import asyncio
import json
import os
import time

from harness import REPO, expect, finish, free_port, scratch_data

data = scratch_data("winston-script-")
(data / "persona.md").write_text((REPO / "examples" / "persona.md").read_text())     # the brain's instructions
os.environ["WINSTON_SCRIPT_TEST_TOKEN"] = "fake-ha-token"

from aiohttp import web  # noqa: E402
from fake_ha import FakeHA  # noqa: E402
from pipecat.services.llm_service import FunctionCallParams  # noqa: E402

from winston.config.schema import WinstonConfig  # noqa: E402
from winston.core.brain import Brain  # noqa: E402
from winston.providers.home_assistant import SCRIPT_WAIT, STILL_RUNNING, HomeAssistant  # noqa: E402

AREA, MANY = {"selector": {"area": {}}}, {"selector": {"area": {"multiple": True}}}


class ScriptHA(FakeHA):
    """Scripts as Home Assistant runs them: each is the service of its registry id (`unique_id`), the REST call
    answers when the script ends, and a dropped connection does not stop it (the call is shielded)."""
    SERVICES = {**FakeHA.SERVICES, "script": {  # noqa: RUF012
        "quick": {}, "show": {}, "rainbow_v1": {},
        "room_lights": {"fields": {"room": AREA, "rooms": MANY, "level": {"selector": {"floor": {}}}, "note": {}}}}}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.ran: list[tuple[str, dict]] = []           # (service, data) as each run started
        self.ended: list[str] = []
        # Renamed in Home Assistant: the entity is script.hallway_party, its service still rainbow_v1.
        self.registry["script.hallway_party"] = {"entity_id": "script.hallway_party", "id": "reg_party",
                                                 "unique_id": "rainbow_v1", "area_id": None, "platform": "script"}
        self.registry["script.room_lights"] = {"entity_id": "script.room_lights", "id": "reg_room",
                                               "unique_id": "room_lights", "area_id": None, "platform": "script"}
        self.areas[0]["aliases"] = ["Lounge"]
        self.floors = [{"floor_id": "ground", "name": "Ground floor", "aliases": ["downstairs"]}]

    def _tools(self) -> list[dict]:
        return [*super()._tools(), {"name": "script__show", "description": "Light show",
                                    "inputSchema": {"type": "object", "properties": {"seconds": {"type": "number"}}}}]

    async def call_service(self, request):
        if request.match_info["domain"] != "script":
            return await super().call_service(request)
        await self._gate(request)
        service = request.match_info["service"]
        if service not in self.SERVICES["script"]:
            return web.json_response({"message": f"Service script.{service} not found."}, status=400)
        body = await request.json()
        self.ran.append((service, body))

        async def run():
            await asyncio.sleep(body.get("seconds", 0))
            self.ended.append(service)
            return {k: v for k, v in body.items() if k != "seconds"}
        return web.json_response({"changed_states": [], "service_response": await asyncio.shield(asyncio.ensure_future(run()))})


async def main():
    async with ScriptHA(free_port()) as ha:
        cfg = WinstonConfig.model_validate({"llm": {"model": "x"}, "providers": {"home_assistant": {
            "url": ha.url, "token_env": "WINSTON_SCRIPT_TEST_TOKEN"}}})
        client = HomeAssistant(cfg)

        # Quick, long, failing.
        got = json.loads(await client.call_tool("script__quick", {"lamps": ["light.a"]}))
        expect("a quick script answers with its response", got == {"success": True, "result": {"lamps": ["light.a"]}}, got)
        expect("one not in the registry runs by its entity id", ha.ran[-1][0] == "quick", ha.ran)

        t0 = time.monotonic()
        got = json.loads(await client.call_tool("script__show", {"seconds": SCRIPT_WAIT + 2}))
        took = time.monotonic() - t0
        expect("a long script says it still runs", got == {"success": True, "result": STILL_RUNNING}, got)
        expect("after SCRIPT_WAIT, not when it ends", SCRIPT_WAIT - 0.5 < took < SCRIPT_WAIT + 1.5, f"{took:.1f} s")
        expect("it has not ended yet", "show" not in ha.ended, ha.ended)
        await asyncio.sleep(3)
        expect("Home Assistant finishes it", "show" in ha.ended, ha.ended)

        got = await client.call_tool("script__missing", {})
        expect("an unknown script is an error", got.startswith("Error") and "not found" in got, got)

        # Renamed: the tool is named after the entity, the service after the registry id.
        await client.call_tool("script__hallway_party", {})
        expect("a renamed script runs as its registry id", ha.ran[-1][0] == "rainbow_v1", ha.ran[-1])

        # Rooms and floors said by name, alias or id, case ignored, as HA's own script tool takes them.
        got = json.loads(await client.call_tool("script__room_lights", {
            "room": "living ROOM", "rooms": ["Lounge", "kitchen", "Living room"], "level": "Downstairs", "note": "Kitchen"}))
        expect("area and floor names become ids, other fields as said", ha.ran[-1] == ("room_lights", {
            "room": "living_room", "rooms": ["living_room", "kitchen"], "level": "ground", "note": "Kitchen"}), ha.ran[-1])
        expect("and it answers", got.get("success") is True, got)
        before = len(ha.ran)
        got = await client.call_tool("script__room_lights", {"room": "attic"})
        expect("a room Home Assistant does not have is an error", got == "Error: No area named 'attic'", got)
        expect("and the script does not run", len(ha.ran) == before, ha.ran[before:])

        # The brain's script tools go the same way, not through its MCP session (a shortcut runs them too).
        brain = Brain(cfg)
        await brain.start()
        heard = []

        async def model_gets(result, properties=None):
            heard.append(result)
        t0 = time.monotonic()
        await brain.llm._functions["script__show"].handler(FunctionCallParams(
            function_name="script__show", tool_call_id="c1", arguments={"seconds": SCRIPT_WAIT + 2}, llm=brain.llm,
            pipeline_worker=None, context=None, result_callback=model_gets))
        expect("the brain's script tool says it still runs", heard and STILL_RUNNING in heard[-1], heard)
        expect("and answers after SCRIPT_WAIT", time.monotonic() - t0 < SCRIPT_WAIT + 1.5)
        expect("through REST", ha.ran[-1][0] == "show", ha.ran[-1])
        await brain.close()
        await asyncio.sleep(3)
    finish()


asyncio.run(main())
