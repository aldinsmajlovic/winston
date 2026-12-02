"""A fake Home Assistant for tests that must not touch the real one. It speaks the subset Winston uses:
REST (/api/config, /api/states, /api/services and calls to them, /api/history), the websocket API (auth; entity, area and device registry lists;
entity_registry/get_entries and /update; expose_entity, expose_entity/list, expose_new_entities/get
and /set; subscribe_events) and the MCP server's Streamable HTTP endpoint (initialize, tools/list), whose
tools follow the exposed domains as the real one's do. And signing in as Home Assistant's login does it:
/auth/authorize signs its one user in at once and sends the browser back with a code (refusing a
redirect_uri on another address than the client_id, as Home Assistant does), /auth/token and /auth/revoke,
the websocket's auth/current_user, auth/refresh_tokens, auth/delete_refresh_token and
auth/long_lived_access_token (a name once), and the MCP server's config flow for an administrator, which
switches it on (`mcp_on`, off with --no-mcp). `admin` makes its user an administrator or not. And a Voice PE in
its ESPHome integration, as far as Winston's wizard shares one (`add_box`): an entry with a key, reloading it, the
key prompt Home Assistant opens when the box's key no longer matches (reauth_confirm), adding the box with its key,
and the box's entities, available once its entry has the box's key. And scripts as Home Assistant runs them
(`add_script`): each run a trace (`trace/list`, `trace/get`), what it touches (`search/related`), `script.turn_on`,
`turn_off` and the script's own service (which answers when it ends, and is not stopped by a dropped call), its mode,
the states it sets while it runs, `scene.apply`, and `subscribe_entities` for its state.

Every write is recorded, so a test can check exactly what Winston sent (for example that it never sent
a "name"). GET /fake/log returns the writes so far, in order.

Run it alone:  .venv/bin/python tests/fake_ha.py [--port 18123] [--token fake-ha-token] [--seed test|home]
Or in-process: `async with FakeHA(port) as ha: ...` (ha.url, ha.writes, ha.reset(), await ha.change(...),
await ha.fire(...))."""
import argparse
import asyncio
import copy
import time
import json
from datetime import datetime
from urllib.parse import urlencode, urlsplit

from aiohttp import WSMsgType, web

TOKEN = "fake-ha-token"
VERSION = "2026.9.3"

# A small generic home: Swedish names on the Home Assistant side, as a household would have them.
AREAS = [{"area_id": "living_room", "name": "Living room", "aliases": []},
         {"area_id": "kitchen", "name": "Kitchen", "aliases": []}]
# Makers, models and firmware are made up; addresses and serials are there to check they are never passed on.
DEVICES = [
    {"id": "dev_ceiling", "name": "TAKLAMPA E27", "name_by_user": None, "area_id": "living_room",
     "manufacturer": "Glimt Lighting", "model": "Ceiling E27", "model_id": "GL-E27", "sw_version": "1.4.2",
     "hw_version": "2", "serial_number": "GL-SERIAL-0001", "connections": [["mac", "02:00:00:00:00:01"]],
     "identifiers": [["fake", "ceiling"]], "config_entries": ["entry_glimt"], "entry_type": None},
    {"id": "dev_shelf", "name": "HYLLA E27", "name_by_user": "Hyllan", "area_id": "living_room",
     "manufacturer": "Glimt Lighting", "model": "Shelf E27", "sw_version": "1.3.0"},
    {"id": "dev_kitchen", "name": "Kitchen spots", "name_by_user": None, "area_id": "kitchen"},
    {"id": "dev_phone", "name": "Phone", "name_by_user": None, "area_id": None},
    {"id": "dev_plex", "name": "Plex client", "name_by_user": None, "area_id": None,
     "manufacturer": "Plexus Media", "sw_version": "9.1", "entry_type": "service"},
    # Home Assistant's own voice satellites (Assist): one in an area, and an old box gone unavailable.
    {"id": "dev_satellite", "name": "Kitchen satellite", "name_by_user": None, "area_id": "kitchen"},
    {"id": "dev_old_box", "name": "Old box", "name_by_user": None, "area_id": "living_room"},
]
# entity_id, friendly name, state, attributes, registry (None: not in the registry), exposed
ENTITIES = [
    ("light.taklampa", "Taklampa", "on", {"brightness": 128},
     {"device_id": "dev_ceiling", "name": None, "aliases": ["taket"]}, True),
    ("light.hylla", "Hyllan", "unavailable", {}, {"device_id": "dev_shelf", "name": None, "aliases": []}, True),
    ("light.kok", "Köksspotlights", "off", {}, {"device_id": "dev_kitchen", "name": "Köksspotlights",
                                                "aliases": [], "area_id": "kitchen"}, False),
    ("sensor.taklampa_signal", "Taklampa signal", "-62", {"unit_of_measurement": "dBm"},
     {"device_id": "dev_ceiling", "name": None, "aliases": [], "entity_category": "diagnostic"}, False),
    ("sensor.phone_battery", "Phone battery", "81", {"unit_of_measurement": "%"},
     {"device_id": "dev_phone", "name": None, "aliases": []}, False),
    ("media_player.plex_1", "Plex client", "unavailable", {}, {"device_id": "dev_plex", "name": None, "aliases": []}, True),
    ("switch.adaptive_lighting", "Adaptive lighting", "on", {}, {"device_id": None, "name": None, "aliases": []}, False),
    ("button.wake_pc", "Wake PC", "2026-09-24T07:12:00+00:00", {}, {"device_id": None, "name": None, "aliases": []}, False),
    ("person.someone", "Someone", "home", {}, {"device_id": None, "name": None, "aliases": []}, True),
    ("weather.forecast_home", "Forecast", "sunny", {"temperature": 14}, {"device_id": None, "name": None, "aliases": []}, True),
    ("todo.shopping_list", "Shopping list", "2", {}, {"device_id": None, "name": None, "aliases": []}, True),
    ("sun.sun", "Sun", "above_horizon", {}, None, False),       # a state with no registry entry
    ("assist_satellite.kitchen_satellite", "Kitchen satellite", "idle", {},
     {"device_id": "dev_satellite", "name": None, "aliases": []}, False),
    ("assist_satellite.old_box", "Old box", "unavailable", {}, {"device_id": "dev_old_box", "name": None, "aliases": []},
     False),
]

# A home shaped like a real one, for docs screenshots (--seed home): a room light group with three
# lamps, a phone battery and a button that wakes the PC. Every name here is made up.
HOME_AREAS = [{"area_id": "main_room", "name": "Main room", "aliases": []},
              {"area_id": "hallway", "name": "Hallway", "aliases": []}]
HOME_DEVICES = [
    {"id": "dev_tak", "name": "TAKLAMPA E27 WS", "name_by_user": "Taklampa", "area_id": "main_room"},
    {"id": "dev_golv", "name": "GOLVLAMPA E27 CWS", "name_by_user": "Golvlampa", "area_id": "main_room"},
    {"id": "dev_hylla", "name": "HYLLA KAJPLATS E27 WS G95 clear 806lm", "name_by_user": None,
     "area_id": "main_room"},
    {"id": "dev_phone", "name": "Telefon", "name_by_user": None, "area_id": None},
    {"id": "dev_pc", "name": "Dator", "name_by_user": None, "area_id": "main_room"},
    {"id": "dev_door", "name": "Ytterdörr", "name_by_user": None, "area_id": "hallway"},
]
_no = {"device_id": None, "name": None, "aliases": []}
HOME_ENTITIES = [
    ("light.main_room", "Main room lights", "on",
     {"brightness": 128, "entity_id": ["light.taklampa", "light.golvlampa", "light.hylla_kajplats"]},
     {**_no, "area_id": "main_room", "aliases": ["vardagsrummet"]}, True),
    ("light.taklampa", "Taklampa", "on", {"brightness": 128}, {**_no, "device_id": "dev_tak"}, True),
    ("sensor.taklampa_signal", "Taklampa signal", "-62", {"unit_of_measurement": "dBm"},
     {**_no, "device_id": "dev_tak", "entity_category": "diagnostic"}, False),
    ("light.golvlampa", "Golvlampa", "on", {"brightness": 128, "color_temp_kelvin": 2700},
     {**_no, "device_id": "dev_golv"}, True),
    ("light.hylla_kajplats", "HYLLA KAJPLATS E27 WS G95 clear 806lm", "unavailable", {},
     {**_no, "device_id": "dev_hylla"}, True),
    ("sensor.phone_battery", "Telefon batteri", "81", {"unit_of_measurement": "%"},
     {**_no, "device_id": "dev_phone"}, True),
    ("button.wake_pc", "PC", "2026-09-24T07:12:00+00:00", {}, {**_no, "device_id": "dev_pc"}, True),
    ("binary_sensor.ytterdorr", "Ytterdörr", "off", {"device_class": "door"}, {**_no, "device_id": "dev_door"}, False),
    ("sensor.ficus_moisture", "Ficus moisture", "22", {"unit_of_measurement": "%", "device_class": "moisture"}, _no, False),
    ("person.someone", "Someone", "home", {}, _no, True),
    ("weather.forecast_home", "Forecast", "cloudy", {"temperature": 12}, _no, True),
    ("todo.shopping_list", "Shopping list", "3", {}, _no, True),
    ("calendar.home", "Home", "off", {}, _no, False),
    ("update.home_assistant_core", "Home Assistant Core Update", "off", {}, _no, False),
    ("sun.sun", "Sun", "above_horizon", {}, None, False),
]
SEEDS = {"test": (AREAS, DEVICES, ENTITIES), "home": (HOME_AREAS, HOME_DEVICES, HOME_ENTITIES)}

# MCP tools by the domain that brings them; Assist's own are always there.
TOOLS_ALWAYS = [("homeassistant__GetLiveContext", "Provides real-time information about the CURRENT state"),
                ("intent__HassTurnOn", "Turns on/opens/presses a device or entity."),
                ("intent__HassTurnOff", "Turns off/closes a device or entity."),
                ("llm__GetDateTime", "Provides the current date and time.")]
TOOLS_BY_DOMAIN = {"light": [("light__HassLightSet", "Sets the brightness percentage or color of a light")],
                   "todo": [("todo__get_items", "Query a to-do list"), ("todo__HassListAddItem", "Add item to a todo list"),
                            ("todo__HassListCompleteItem", "Complete item on a todo list")],
                   "media_player": [("media_player__HassMediaPause", "Pauses a media player")]}

INTENT_ARGS = {"type": "object", "properties": {"name": {"type": "string"}, "area": {"type": "string"},
                                             "domain": {"type": "array", "items": {"type": "string"}}}}
WRITES = {"config/entity_registry/update", "homeassistant/expose_entity", "homeassistant/expose_new_entities/set",
          "config_entries/disable"}
UPDATE_KEYS = {"aliases", "name", "area_id", "icon", "new_entity_id", "disabled_by", "hidden_by"}


def _between(events: list[dict], body: dict) -> list[dict]:
    """The events overlapping get_events' range, as Home Assistant answers; a whole day is local midnight."""
    lo, hi = (datetime.fromisoformat(body[k]) for k in ("start_date_time", "end_date_time"))

    def at(v: str) -> datetime:
        return datetime.fromisoformat(v) if "T" in v else datetime.fromisoformat(v).replace(tzinfo=lo.tzinfo)
    return [e for e in events if at(e["start"]) < hi and at(e["end"]) > lo]


class FakeHA:
    def __init__(self, port: int = 18123, token: str = TOKEN, seed: str = "test", mcp_on: bool = True):
        self.port, self.token = port, token
        self.areas, self.devices, self.entities = SEEDS[seed]
        self.user = {"id": "user_1", "name": "Someone", "is_owner": True, "is_admin": True}
        self.floors: list[dict] = []
        self.mcp_on = mcp_on
        self.winston_installed = True       # Winston's integration downloaded there (HACS, the Marketplace)
        self.winston_reachable = True       # false: a firewall drops its connection to Winston's port
        self.reset()
        self.app = web.Application()
        self.app.add_routes([
            web.get("/api/", self.api_root), web.get("/api/config", self.get_config), web.get("/api/states", self.get_states),
            web.get("/api/states/{eid}", self.get_state), web.get("/api/websocket", self.websocket),
            web.get("/api/services", self.get_services), web.post("/api/services/{domain}/{service}", self.call_service),
            web.get("/api/history/period/{since}", self.get_history),
            web.post("/api/mcp", self.mcp), web.get("/api/mcp", self.mcp_get), web.delete("/api/mcp", self.mcp_delete),
            web.get("/fake/log", self.fake_log), web.get("/manifest.json", self.manifest),
            web.get("/auth/authorize", self.authorize), web.post("/auth/token", self.auth_token),
            web.post("/auth/revoke", self.revoke), web.post("/api/config/config_entries/flow", self.flow_start),
            web.post("/api/config/config_entries/flow/{flow_id}", self.flow_step),
            web.delete("/api/config/config_entries/flow/{flow_id}", self.flow_delete),
            web.post("/api/config/config_entries/entry/{entry_id}/reload", self.entry_reload),
        ])
        self.subscribers: dict[web.WebSocketResponse, dict[int, str]] = {}
        self.runner: web.AppRunner | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def reset(self):
        self.states = {eid: {"entity_id": eid, "state": st, "attributes": {"friendly_name": fn, **attrs},
                             "last_changed": "2026-09-24T07:00:00+00:00"} for eid, fn, st, attrs, _, _ in self.entities}
        self.registry = {eid: {"entity_id": eid, "id": f"reg_{i}", "area_id": None, "platform": "fake",
                               "has_entity_name": False, "original_name": fn, **copy.deepcopy(reg)}
                         for i, (eid, fn, _, _, reg, _) in enumerate(self.entities) if reg is not None}
        self.exposed = {eid for eid, *_, ex in self.entities if ex}
        self.expose_new = True
        self.writes: list[dict] = []
        self.events: dict[str, list[dict]] = {}       # calendar.get_events answers, by calendar
        self.tokens = {self.token}                    # every access token it takes
        self.codes: dict[str, str] = {}               # sign-in code -> client_id
        self.refresh: dict[str, dict] = {}            # refresh token id -> {token, access, client_name, type}
        self.n = 0
        self.config_entries: list[dict] = []          # config_entries/get; a check adds an ESPHome box's own
        self.box: dict | None = None                  # a Voice PE: {mac, host, key, reachable}; add_box
        self.flows: dict[str, dict] = {}              # config flows in progress, by flow_id
        self.scripts: dict[str, dict] = {}            # entity id -> how it runs (add_script)
        self.traces: list[dict] = []                  # every script run, oldest first (trace/list)
        self.entity_subs: dict[web.WebSocketResponse, dict[int, set[str]]] = {}
        self.history: list[tuple[float, str, dict]] = []

    # ------------------------------------------------------------ REST

    async def _gate(self, request: web.Request):
        if request.headers.get("Authorization", "").removeprefix("Bearer ") not in self.tokens:
            raise web.HTTPUnauthorized()

    # ------------------------------------------------------------ signing in

    def _new(self, kind: str) -> str:
        self.n += 1
        return f"fake-{kind}-{self.n}"

    async def manifest(self, request):
        return web.json_response({"name": "Home Assistant", "short_name": "Home Assistant"})

    async def authorize(self, request):
        """Its login, signed in at once: back to redirect_uri with a code and the state."""
        q = request.query
        client, back = urlsplit(q.get("client_id", "")), urlsplit(q.get("redirect_uri", ""))
        if q.get("response_type") != "code" or not client.netloc or (client.scheme, client.netloc) != (back.scheme, back.netloc):
            return web.Response(status=400, text="Invalid redirect URI")
        code = self._new("code")
        self.codes[code] = q["client_id"]
        self.writes.append({"type": "auth/authorize", "client_id": q["client_id"], "redirect_uri": q["redirect_uri"]})
        raise web.HTTPFound(f"{q['redirect_uri']}?{urlencode({'code': code, 'state': q.get('state', '')})}")

    async def auth_token(self, request):
        form = await request.post()
        if form.get("grant_type") != "authorization_code" or self.codes.pop(form.get("code", ""), None) != form.get("client_id"):
            return web.json_response({"error": "invalid_request", "error_description": "Invalid code"}, status=400)
        access, token = self._new("session"), self._new("refresh")
        self.tokens.add(access)
        self.refresh[self._new("rid")] = {"token": token, "access": access, "client_name": None, "type": "normal",
                                          "client_id": form["client_id"]}
        return web.json_response({"access_token": access, "token_type": "Bearer", "refresh_token": token,
                                  "expires_in": 1800, "ha_auth_provider": "homeassistant"})

    async def revoke(self, request):
        form = await request.post()
        for rid, r in list(self.refresh.items()):
            if r["token"] == form.get("token"):
                self._drop(rid)
                self.writes.append({"type": "auth/revoke", "client_id": r.get("client_id")})
        return web.Response(status=200)

    def _drop(self, rid: str):
        self.tokens.discard(self.refresh.pop(rid)["access"])

    # ------------------------------------------------------------ ESPHome: a Voice PE's key

    BOX_ENTITIES = ("assist_satellite.voice_box", "update.voice_box_firmware", "media_player.voice_box")

    def add_box(self, mac: str, host: str, key: str, entry_psk: str | None = None, disabled: bool = False):
        """The box at `host` with its key, and, given entry_psk, Home Assistant's entry for it with that key."""
        self.box = {"mac": mac, "host": host, "key": key, "reachable": True}
        if entry_psk is not None:
            self._box_entry(entry_psk, "user" if disabled else None)

    def _box_entry(self, psk: str, disabled_by: str | None = None):
        self.devices = [d for d in self.devices if d["id"] != "dev_box"] + [
            {"id": "dev_box", "name": "Voice box", "name_by_user": None, "area_id": None,
             "connections": [["mac", self.box["mac"].lower()]], "config_entries": ["entry_box"]}]
        self.config_entries = [e for e in self.config_entries if e["entry_id"] != "entry_box"] + [
            {"entry_id": "entry_box", "domain": "esphome", "title": "Voice box", "disabled_by": disabled_by, "psk": psk}]
        for eid in self.BOX_ENTITIES:
            self.registry[eid] = {"entity_id": eid, "id": f"reg_{eid}", "area_id": None, "platform": "esphome",
                                  "has_entity_name": True, "original_name": eid, "device_id": "dev_box",
                                  "disabled_by": None, "aliases": []}
            self.states[eid] = {"entity_id": eid, "state": "unavailable", "attributes": {},
                                "last_changed": "2026-09-24T07:00:00+00:00"}
        self._box_connect()

    def _box_connect(self):
        """Home Assistant connecting to the box with its entry's key: its entities come back, or it asks for the key."""
        entry = next((e for e in self.config_entries if e["entry_id"] == "entry_box"), None)
        if not self.box or not entry or entry["disabled_by"] or not self.box["reachable"]:
            return
        on = entry["psk"] == self.box["key"]
        for eid in self.BOX_ENTITIES:
            self.states[eid]["state"] = ("idle" if on else "unavailable")
        if not on and not any(f["context"].get("entry_id") == "entry_box" for f in self.flows.values()):
            fid = self._new("flow")
            self.flows[fid] = {"flow_id": fid, "handler": "esphome", "step_id": "reauth_confirm",
                               "context": {"source": "reauth", "entry_id": "entry_box"}}

    async def entry_reload(self, request):
        await self._gate(request)
        self.writes.append({"type": "config_entries/reload", "entry_id": request.match_info["entry_id"]})
        self._box_connect()
        return web.json_response({"require_restart": False})

    def _esphome_step(self, fid: str, body: dict):
        flow = self.flows[fid]
        if flow["step_id"] == "user":
            if not self.box or body.get("host") != self.box["host"]:
                return {"type": "form", "flow_id": fid, "step_id": "user", "errors": {"base": "connection_error"}}
            flow["step_id"] = "encryption_key"
            return {"type": "form", "flow_id": fid, "step_id": "encryption_key", "errors": {}}
        if body.get("noise_psk") != self.box["key"]:
            return {"type": "form", "flow_id": fid, "step_id": flow["step_id"], "errors": {"base": "invalid_psk"}}
        del self.flows[fid]
        self.writes.append({"type": "config_entries/esphome", "step_id": flow["step_id"]})
        if flow["step_id"] == "reauth_confirm":
            next(e for e in self.config_entries if e["entry_id"] == "entry_box")["psk"] = body["noise_psk"]
            self._box_connect()
            return {"type": "abort", "flow_id": fid, "reason": "reauth_successful"}
        self._box_entry(body["noise_psk"])
        return {"type": "create_entry", "flow_id": fid, "title": "Voice box"}

    async def flow_start(self, request):
        await self._gate(request)
        if not self.user["is_admin"]:
            raise web.HTTPUnauthorized()
        body = await request.json()
        if body.get("handler") == "esphome":
            if self.box and any(f["context"].get("unique_id") == self.box["mac"].lower() for f in self.flows.values()):
                return web.json_response({"type": "abort", "flow_id": "x", "reason": "already_in_progress"})
            fid = self._new("flow")
            self.flows[fid] = {"flow_id": fid, "handler": "esphome", "step_id": "user", "context": {"source": "user"}}
            return web.json_response({"type": "form", "flow_id": fid, "handler": "esphome", "step_id": "user", "errors": {}})
        if body.get("handler") == "winston" and self.winston_installed:
            return web.json_response({"type": "form", "flow_id": "flow_w", "handler": "winston", "step_id": "user",
                                      "errors": {}})
        if body.get("handler") != "mcp_server":
            return web.json_response({"message": "Invalid handler specified"}, status=404)
        if self.mcp_on:
            return web.json_response({"type": "abort", "flow_id": "flow_1", "reason": "single_instance_allowed"})
        return web.json_response({"type": "form", "flow_id": "flow_1", "handler": "mcp_server", "step_id": "user",
                                  "data_schema": [{"name": "llm_hass_api", "default": ["assist"]}]})

    async def flow_step(self, request):
        await self._gate(request)
        body = await request.json()
        if request.match_info["flow_id"] in self.flows:
            return web.json_response(self._esphome_step(request.match_info["flow_id"], body))
        if request.match_info["flow_id"] == "flow_w":
            return await self._winston_step(body)
        if request.match_info["flow_id"] != "flow_1" or not body.get("llm_hass_api"):
            return web.json_response({"message": "Invalid flow"}, status=400)
        self.mcp_on = True
        self.writes.append({"type": "config_entries/mcp_server", **body})
        return web.json_response({"type": "create_entry", "flow_id": "flow_1", "title": "Assist"})

    async def _winston_step(self, body: dict):
        """Winston's integration's user step, as custom_components/winston does it: pairs at the address given."""
        import aiohttp
        if not self.winston_reachable:
            return web.json_response({"type": "form", "flow_id": "flow_w", "errors": {"base": "cannot_connect"}})
        try:
            async with aiohttp.ClientSession() as c, c.post(f"http://{body['host']}:{body['port']}/pair",
                                                             json={"code": body["code"]}) as r:
                if r.status == 403:
                    return web.json_response({"type": "form", "flow_id": "flow_w", "errors": {"base": "invalid_code"}})
                paired = await r.json()
        except aiohttp.ClientError:
            return web.json_response({"type": "form", "flow_id": "flow_w", "errors": {"base": "cannot_connect"}})
        self.writes.append({"type": "config_entries/winston", "host": body["host"], "port": body["port"],
                            "token": paired["token"]})
        return web.json_response({"type": "create_entry", "flow_id": "flow_w", "title": paired["name"]})

    async def flow_delete(self, request):
        await self._gate(request)
        self.writes.append({"type": "config_entries/flow_delete", "flow_id": request.match_info["flow_id"]})
        self.flows.pop(request.match_info["flow_id"], None)
        return web.json_response({})

    async def api_root(self, request):
        await self._gate(request)
        return web.json_response({"message": "API running."})

    async def get_config(self, request):
        await self._gate(request)
        return web.json_response({"version": VERSION, "location_name": "Fake home", "country": "SE",
                                  "currency": "SEK", "time_zone": "Europe/Stockholm", "language": "en",
                                  "unit_system": {"temperature": "°C", "length": "km"},
                                  "components": ["http", "websocket_api", "conversation", "light"]
                                  + (["mcp_server"] if self.mcp_on else [])})

    async def get_states(self, request):
        await self._gate(request)
        return web.json_response(list(self.states.values()))

    async def get_state(self, request):
        await self._gate(request)
        s = self.states.get(request.match_info["eid"])
        return web.json_response(s) if s else web.json_response({"message": "Entity not found."}, status=404)

    # Services: a few that change things, and the response-only ones Home Assistant has for reading.
    SERVICES = {"light": {"turn_on": {}, "turn_off": {}}, "switch": {"turn_on": {}, "turn_off": {}},  # noqa: RUF012  (a test may shadow it)
                "weather": {"get_forecasts": {"response": {"optional": False}}},
                "calendar": {"get_events": {"response": {"optional": False}}},
                "todo": {"get_items": {"response": {"optional": False}}, "add_item": {}},
                "notify": {"mobile_app_test_phone": {}, "persistent_notification": {}},
                "assist_satellite": {"announce": {}}}

    async def get_services(self, request):
        await self._gate(request)
        services = dict(self.SERVICES)
        if self.scripts:
            services["script"] = {**services.get("script", {}), "turn_on": {}, "turn_off": {},
                                  **{s["uid"]: {"fields": s["fields"]} for s in self.scripts.values()}}
            services["scene"] = {**services.get("scene", {}), "apply": {}, "turn_on": {}}
        return web.json_response([{"domain": d, "services": s} for d, s in services.items()])

    async def call_service(self, request):
        await self._gate(request)
        domain, service = request.match_info["domain"], request.match_info["service"]
        if self.scripts and domain in ("script", "scene"):
            return await self._script_service(request, domain, service)
        if service not in self.SERVICES.get(domain, {}):
            return web.json_response({"message": f"Service {domain}.{service} not found."}, status=400)
        body = await request.json() if request.can_read_body else {}
        self.writes.append({"type": f"service/{domain}.{service}", **body})
        ids = body.get("entity_id") or []
        for eid in [ids] if isinstance(ids, str) else ids:
            if eid in self.states and service in ("turn_on", "turn_off"):
                self.states[eid]["state"] = service.removeprefix("turn_")
        if "return_response" in request.query:
            response = {eid: {"forecast": [{"condition": "sunny", "temperature": 14}]} if domain == "weather"
                        else {"events": _between(self.events.get(eid, []), body)} if domain == "calendar" else {"items": []}
                        for eid in ([ids] if isinstance(ids, str) else ids)}
            return web.json_response({"changed_states": [], "service_response": response})
        return web.json_response([self.states[e] for e in ([ids] if isinstance(ids, str) else ids) if e in self.states])

    # ------------------------------------------------------------ scripts

    def add_script(self, eid: str, name: str, *, seconds: float = 0, mode: str = "single", touches: dict | None = None,
                   uid: str | None = None, fields: dict | None = None, fail: str | None = None,
                   restores_itself: bool = True, calls: list[str] | None = None, exposed: bool = True,
                   stale: bool = False, response: dict | None = None):
        """A script: running `seconds`, setting `touches` ({entity: {"state": ..., attributes}}) as it starts and,
        ending by itself, putting them back (`restores_itself`); failing with `fail` at the end; `calls` other
        scripts (search/related lists their entities as theirs). `stale` leaves its state `on` after it is
        stopped, as Home Assistant did on 2026-12-02."""
        self.scripts[eid] = {"uid": uid or eid.split(".", 1)[1], "seconds": seconds, "mode": mode,
                             "touches": touches or {}, "fields": fields or {}, "fail": fail, "stale": stale,
                             "restores_itself": restores_itself, "calls": calls or [], "response": response or {}}
        self.states[eid] = {"entity_id": eid, "state": "off", "last_changed": "2026-09-24T07:00:00+00:00",
                            "attributes": {"friendly_name": name, "mode": mode, "current": 0, "last_triggered": None}}
        self.registry[eid] = {"entity_id": eid, "id": f"reg_{eid}", "unique_id": self.scripts[eid]["uid"],
                              "area_id": None, "platform": "script", "has_entity_name": False, "original_name": name,
                              "name": None, "aliases": []}
        if exposed:
            self.exposed.add(eid)

    async def get_history(self, request):
        """The recorder, only as far as scripts need it: each entity's last state recorded at or before end_time
        (the states saved as a script started), else its state now."""
        await self._gate(request)
        try:
            end = datetime.fromisoformat(request.query.get("end_time") or "").timestamp()
        except ValueError:                              # no end: up to now (ctx.ha.history)
            end = time.time()
        out = []
        for e in request.query.get("filter_entity_id", "").split(","):
            seen = [st for ts, eid, st in self.history if eid == e and ts <= end + 1]
            if seen or e in self.states:
                out.append([seen[-1] if seen else self.states[e]])
        return web.json_response(out)

    def _by_uid(self, uid: str) -> str | None:
        return next((e for e, s in self.scripts.items() if s["uid"] == uid), None)

    def running(self, eid: str) -> list[dict]:
        return [r for r in self.traces if r["eid"] == eid and r["state"] == "running"]

    async def _set_script_state(self, eid: str) -> None:
        n = len(self.running(eid))
        st = self.states[eid]
        if n or not self.scripts[eid]["stale"] or st["state"] == "off":
            st["state"] = "on" if n else "off"
        st["attributes"]["current"] = n
        for ws, subs in list(self.entity_subs.items()):
            for sub_id, ids in subs.items():
                if eid in ids:
                    await ws.send_json({"id": sub_id, "type": "event",
                                        "event": {"c": {eid: {"+": {"s": st["state"]}}}}})

    async def _start_script(self, eid: str, data: dict) -> dict:
        """A run: its trace, its task. A `restart` script's running run is cut short first."""
        s = self.scripts[eid]
        if s["mode"] == "restart":
            for r in self.running(eid):
                r["task"].cancel()
                try:
                    await r["task"]
                except asyncio.CancelledError:
                    pass
        run = {"eid": eid, "uid": s["uid"], "run_id": f"run{len(self.traces) + 1}", "state": "running",
               "start": datetime.now().astimezone().isoformat(), "finish": None, "script_execution": None,
               "last_step": "sequence/0", "done": None, "error": None, "data": data}
        self.traces.append(run)
        self.states[eid]["attributes"]["last_triggered"] = run["start"]
        before = {e: copy.deepcopy(self.states[e]) for e in s["touches"] if e in self.states}
        for e, st in before.items():                    # the recorder: what history says each was before the run
            self.history.append((time.time() - 0.001, e, copy.deepcopy(st)))
        for e, st in s["touches"].items():
            self.states[e] = {"entity_id": e, "state": st["state"], "last_changed": run["start"],
                              "attributes": {**(self.states.get(e) or {}).get("attributes", {}),
                                             **{k: v for k, v in st.items() if k != "state"}}}

        async def go():
            try:
                await asyncio.sleep(s["seconds"])
                if s["fail"]:
                    # as Home Assistant 2026.11 records a stop with an error: "aborted" on the list, no error
                    # there; the reason only on the last step
                    run.update(script_execution="aborted", error=s["fail"], last_step="sequence/1", done=None)
                else:
                    if s["restores_itself"]:
                        self.states.update(before)
                    run.update(script_execution="finished", last_step="sequence/2", done=True)
            except asyncio.CancelledError:   # turned off: Home Assistant calls it finished, at a delay not done
                run.update(script_execution="finished", last_step="sequence/1", done=False)
            finally:
                run.update(state="stopped", finish=datetime.now().astimezone().isoformat())
                await self._set_script_state(eid)
        run["task"] = asyncio.ensure_future(go())
        await self._set_script_state(eid)
        return run

    async def _script_service(self, request, domain: str, service: str):
        body = await request.json() if request.can_read_body else {}
        self.writes.append({"type": f"service/{domain}.{service}", **body})
        ids = body.get("entity_id") or []
        ids = [ids] if isinstance(ids, str) else ids
        if domain == "scene" and service == "apply":
            for e, st in (body.get("entities") or {}).items():
                st = st if isinstance(st, dict) else {"state": st}
                self.states[e] = {"entity_id": e, "state": st["state"], "last_changed": "2026-09-24T07:10:00+00:00",
                                  "attributes": {k: v for k, v in st.items() if k != "state"}}
            return web.json_response([])
        if domain == "scene" and service == "turn_on":
            for e in ids:
                for m, st in ((self.states.get(e) or {}).get("attributes", {}).get("entities") or {}).items():
                    self.states[m] = {**self.states.get(m, {"entity_id": m, "attributes": {}}), "state": st}
            return web.json_response([])
        if service == "turn_on":
            for e in ids:
                if e in self.scripts and not (self.scripts[e]["mode"] == "single" and self.running(e)):
                    await self._start_script(e, body.get("variables") or {})
            return web.json_response([])
        if service == "turn_off":
            for e in ids:
                for r in self.running(e):
                    r["task"].cancel()
                    try:
                        await r["task"]
                    except asyncio.CancelledError:
                        pass
            return web.json_response([])
        eid = self._by_uid(service)
        if eid is None:
            return web.json_response({"message": f"Service script.{service} not found."}, status=400)
        if self.scripts[eid]["mode"] == "single" and self.running(eid):
            return web.json_response({"changed_states": [], "service_response": None})    # HA logs "Already running"
        run = await self._start_script(eid, body)
        await asyncio.shield(run["task"])                       # a dropped call does not stop it
        if run["error"]:                                        # as his Home Assistant 2026.11.3 answers a stop with
            return web.json_response({"changed_states": [], "service_response": {}})  # an error: as if it worked
        return web.json_response({"changed_states": [], "service_response": self.scripts[eid]["response"]})

    def _summary(self, r: dict) -> dict:
        return {"run_id": r["run_id"], "domain": "script", "item_id": r["uid"], "state": r["state"],
                "script_execution": r["script_execution"], "last_step": r["last_step"],
                "timestamp": {"start": r["start"], "finish": r["finish"]}}

    def _related(self, kind: str, item: str) -> dict:
        if kind == "script" and item in self.scripts:
            s = self.scripts[item]
            return {"entity": sorted(s["touches"]), **({"script": s["calls"]} if s["calls"] else {})}
        if kind == "area":
            return {"entity": sorted(e for e, r in self.registry.items() if (r.get("area_id") or
                    next((d["area_id"] for d in self.devices if d["id"] == r.get("device_id")), None)) == item)}
        return {}

    # ------------------------------------------------------------ websocket

    def _entry(self, eid: str) -> dict:
        e = copy.deepcopy(self.registry[eid])
        e["options"] = {"conversation": {"should_expose": eid in self.exposed}}
        return e

    def _command(self, msg: dict):
        t = msg.get("type")
        if t in WRITES:
            self.writes.append({k: v for k, v in msg.items() if k != "id"})
        if t == "config/entity_registry/list":
            return [{k: v for k, v in self._entry(eid).items() if k != "aliases"} for eid in self.registry]
        if t == "config/entity_registry/get_entries":
            return {eid: self._entry(eid) if eid in self.registry else None for eid in msg["entity_ids"]}
        if t == "config/entity_registry/get":
            if msg["entity_id"] not in self.registry:
                raise LookupError("Entity not found")
            return self._entry(msg["entity_id"])
        if t == "config/area_registry/list":
            return copy.deepcopy(self.areas)
        if t == "config/floor_registry/list":
            return copy.deepcopy(self.floors)
        if t == "config/device_registry/list":
            return copy.deepcopy(self.devices)
        if t == "config_entries/get":
            return [copy.deepcopy(e) for e in self.config_entries if msg.get("domain") in (None, e["domain"])]
        if t == "config_entries/disable":
            entry = next((e for e in self.config_entries if e["entry_id"] == msg["entry_id"]), None)
            if entry is None:
                raise LookupError("Config entry not found")
            entry["disabled_by"] = msg["disabled_by"]
            if entry["entry_id"] == "entry_box":
                self._box_connect()
            return {"require_restart": False}
        if t == "config_entries/flow/progress":
            return copy.deepcopy(list(self.flows.values()))
        if t == "homeassistant/expose_entity/list":
            return {"exposed_entities": {eid: {"conversation": True} for eid in sorted(self.exposed)}}
        if t == "homeassistant/expose_entity":
            unknown = [e for e in msg["entity_ids"] if e not in self.states and e not in self.registry]
            if unknown:
                raise LookupError(f"can't expose unknown entity {unknown[0]}")
            if "conversation" in msg["assistants"]:
                (self.exposed.update if msg["should_expose"] else self.exposed.difference_update)(msg["entity_ids"])
            return None
        if t == "homeassistant/expose_new_entities/get":
            return {"expose_new": self.expose_new}
        if t == "homeassistant/expose_new_entities/set":
            self.expose_new = bool(msg["expose_new"])
            return None
        if t == "config/entity_registry/update":
            eid = msg["entity_id"]
            if eid not in self.registry:
                raise LookupError("Entity not found")
            for k in UPDATE_KEYS & msg.keys():
                self.registry[eid][k] = msg[k]
            if "name" in msg:
                self.states[eid]["attributes"]["friendly_name"] = msg["name"] or self.registry[eid]["original_name"]
            return {"entity_entry": self._entry(eid)}
        if t == "subscribe_events":
            return None
        if t == "trace/list" and msg.get("domain") == "script":
            return [self._summary(r) for r in self.traces if msg.get("item_id") in (None, r["uid"])]
        if t == "trace/get":
            r = next((r for r in self.traces if r["run_id"] == msg["run_id"]), None)
            if r is None:
                raise LookupError("The trace could not be found")
            step = {"path": r["last_step"], "timestamp": r["start"]}
            if r["done"] is not None:
                step["result"] = {"delay": 1, "done": r["done"]}
            if r["error"]:
                step.update(error=r["error"], result={"stop": r["error"], "error": True})
            return {**self._summary(r), "trace": {r["last_step"]: [step]}}
        if t == "search/related":
            return self._related(msg["item_type"], msg["item_id"])
        if t == "get_config":
            return {"version": VERSION}
        if t == "auth/current_user":
            return dict(self.user)
        if t == "auth/refresh_tokens":
            return [{"id": rid, "client_name": r["client_name"], "type": r["type"], "client_id": r.get("client_id")}
                    for rid, r in self.refresh.items()]
        if t == "auth/delete_refresh_token":
            if msg["refresh_token_id"] not in self.refresh:
                raise LookupError("Refresh token not found")
            self.writes.append({"type": t, "client_name": self.refresh[msg["refresh_token_id"]]["client_name"]})
            self._drop(msg["refresh_token_id"])
            return {}
        if t == "auth/long_lived_access_token":
            if any(r["client_name"] == msg["client_name"] for r in self.refresh.values()):
                raise LookupError(f"{msg['client_name']} already exists")
            access = self._new("llat")
            self.tokens.add(access)
            self.refresh[self._new("rid")] = {"token": self._new("refresh"), "access": access,
                                              "client_name": msg["client_name"], "type": "long_lived_access_token"}
            self.writes.append({"type": t, "client_name": msg["client_name"], "lifespan": msg["lifespan"]})
            return access
        raise KeyError(t)

    async def websocket(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"type": "auth_required", "ha_version": VERSION})
        first = await ws.receive_json()
        if first.get("type") != "auth" or first.get("access_token") not in self.tokens:
            await ws.send_json({"type": "auth_invalid", "message": "Invalid access token or password"})
            await ws.close()
            return ws
        await ws.send_json({"type": "auth_ok", "ha_version": VERSION})
        self.subscribers[ws] = {}
        try:
            await self._serve(ws)
        finally:
            self.subscribers.pop(ws, None)
            self.entity_subs.pop(ws, None)
        return ws

    async def _serve(self, ws):
        async for m in ws:
            if m.type != WSMsgType.TEXT:
                break
            msg = json.loads(m.data)
            if msg.get("type") == "subscribe_events":
                self.subscribers[ws][msg["id"]] = msg.get("event_type") or "*"
            if msg.get("type") == "subscribe_entities":
                self.entity_subs.setdefault(ws, {})[msg["id"]] = set(msg.get("entity_ids") or [])
                await ws.send_json({"id": msg["id"], "type": "result", "success": True, "result": None})
                await ws.send_json({"id": msg["id"], "type": "event", "event": {"a": {
                    e: {"s": self.states[e]["state"]} for e in msg.get("entity_ids") or [] if e in self.states}}})
                continue
            out = {"id": msg.get("id"), "type": "result"}
            try:
                out |= {"success": True, "result": self._command(msg)}
            except LookupError as e:
                out |= {"success": False, "error": {"code": "not_found", "message": str(e).strip("'")}}
            except KeyError as e:
                out |= {"success": False, "error": {"code": "unknown_command", "message": f"Unknown command {e}"}}
            await ws.send_json(out)

    async def fire(self, event_type: str, data: dict):
        """Sends an event to every subscription that asked for it (or for all events)."""
        for ws, subs in list(self.subscribers.items()):
            for sub_id, wanted in subs.items():
                if wanted in (event_type, "*"):
                    await ws.send_json({"id": sub_id, "type": "event",
                                        "event": {"event_type": event_type, "data": data, "origin": "LOCAL",
                                                  "time_fired": "2026-09-24T07:00:00+00:00"}})

    async def change(self, entity_id: str, state: str):
        """Changes a state and sends state_changed, as Home Assistant does."""
        old = copy.deepcopy(self.states.get(entity_id))
        new = {**(old or {"entity_id": entity_id, "attributes": {}}), "state": state,
               "last_changed": "2026-09-24T07:05:00+00:00"}
        self.states[entity_id] = new
        await self.fire("state_changed", {"entity_id": entity_id, "old_state": old, "new_state": new})

    # ------------------------------------------------------------ MCP (Streamable HTTP, JSON answers)

    def _tools(self) -> list[dict]:
        domains = {eid.split(".")[0] for eid in self.exposed}
        tools = TOOLS_ALWAYS + [t for d, ts in TOOLS_BY_DOMAIN.items() if d in domains for t in ts]
        tools += [(f"script__{e.split('.', 1)[1]}", self.states[e]["attributes"]["friendly_name"])
                  for e in sorted(self.scripts) if e in self.exposed]
        return [{"name": n, "description": d, "inputSchema": INTENT_ARGS if "__Hass" in n else
                 {"type": "object", "properties": {}}} for n, d in tools]

    async def mcp(self, request):
        await self._gate(request)
        if not self.mcp_on:
            raise web.HTTPNotFound()
        msg = await request.json()
        if "id" not in msg:                     # a notification
            return web.Response(status=202)
        method, params = msg.get("method"), msg.get("params") or {}
        if method == "initialize":
            result = {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                      "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": "home-assistant", "version": "fake"}}
        elif method == "tools/list":
            result = {"tools": self._tools()}
        elif method == "tools/call":
            name, args = params.get("name"), params.get("arguments") or {}
            known = name in {t["name"] for t in self._tools()}
            if known:
                self.writes.append({"type": f"mcp/{name}", **args})
            result = {"content": [{"type": "text", "text": f"Done: {name}" if known else f"Error: no tool {name}"}],
                      "isError": not known}
        elif method == "ping":
            result = {}
        else:
            return web.json_response({"jsonrpc": "2.0", "id": msg["id"],
                                      "error": {"code": -32601, "message": f"no method {method}"}})
        return web.json_response({"jsonrpc": "2.0", "id": msg["id"], "result": result},
                                 headers={"mcp-session-id": "fake-session"})

    async def mcp_get(self, request):
        return web.Response(status=405)

    async def mcp_delete(self, request):
        return web.Response(status=200)

    # ------------------------------------------------------------ control

    async def fake_log(self, request):
        return web.json_response(self.writes)

    # ------------------------------------------------------------ running

    async def __aenter__(self):
        self.runner = web.AppRunner(self.app)
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", self.port).start()
        return self

    async def __aexit__(self, *exc):
        await self.runner.cleanup()


async def _main(port: int, token: str, seed: str, mcp_on: bool):
    async with FakeHA(port, token, seed, mcp_on) as ha:
        print(f"fake Home Assistant on {ha.url}", flush=True)
        await asyncio.Event().wait()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--port", type=int, default=18123)
    ap.add_argument("--token", default=TOKEN)
    ap.add_argument("--seed", choices=sorted(SEEDS), default="test",
                    help="test: the fixture the checks use; home: a made-up home for docs screenshots")
    ap.add_argument("--no-mcp", action="store_true", help="the MCP server not set up, for signing in to switch on")
    a = ap.parse_args()
    asyncio.run(_main(a.port, a.token, a.seed, not a.no_mcp))
