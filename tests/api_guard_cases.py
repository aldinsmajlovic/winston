"""Three holes a web page could use (docs/architecture.md, Keys): an option list asked about another address
(`/api/options/llm_models?base_url=...`) must not send it the key saved for the brain, voice, hearing or
Home Assistant, since any page can make the browser GET that; and the web UI's fallback route must serve
only files under web/dist, never `//etc/passwd` or `/..%2f..`; and no request, read or write, may be
addressed to a public name (DNS rebinding). A recording server on two ports stands in
for the saved server and someone else's; nothing reaches the network.

    uv run python tests/api_guard_cases.py
"""
import asyncio
import os
import tempfile
from pathlib import Path

import httpx
from aiohttp import web

from harness import check, finish_checks, free_port, scratch_data

scratch_data("winston-api-guard-")

from winston.api import options  # noqa: E402
from winston.config.schema import WinstonConfig  # noqa: E402

saved_port, other_port = free_port(), free_port()
SAVED, OTHER = f"http://127.0.0.1:{saved_port}", f"http://127.0.0.1:{other_port}"
seen: list[tuple[int, str, str]] = []          # (port, path, Authorization)


odd = False                                    # answer every path with an object, as a server that is not HA


async def record(request):
    seen.append((request.url.port, request.path, request.headers.get("Authorization", "")))
    return web.json_response([] if request.path == "/api/states" and not odd else {"data": []})


def heard(port: int) -> set[str]:
    return {auth for p, _, auth in seen if p == port}


cfg = WinstonConfig.model_validate({
    "llm": {"provider": "openai_compatible", "base_url": f"{SAVED}/v1/", "api_key_env": "T_LLM",
            "model": "m"},
    "stt": {"provider": "openai_transcription", "base_url": f"{SAVED}/v1", "api_key_env": "T_STT"},
    "tts": {"base_url": f"{SAVED}/v1", "api_key_env": "T_TTS"},
    "providers": {"home_assistant": {"url": SAVED, "token_env": "T_HA"}},
})
os.environ.update(T_LLM="llm-key", T_STT="stt-key", T_TTS="tts-key", T_HA="ha-key")


async def keys():
    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", record)
    runner = web.AppRunner(app)
    await runner.setup()
    for port in (saved_port, other_port):
        await web.TCPSite(runner, "127.0.0.1", port).start()
    try:
        for name, fn, key in (("llm_models", options._llm_models, "llm-key"),
                              ("stt_models", options._stt_models, "stt-key"),
                              ("tts_models", options._tts_models, "tts-key")):
            seen.clear()
            await fn(cfg, {"base_url": f"{OTHER}/v1"})
            check(f"{name}: another address gets no key", heard(other_port) - {""}, set())
            seen.clear()
            await fn(cfg, {"base_url": f"{SAVED}/v1"})          # the draft names the saved server: a trailing / or not
            check(f"{name}: the saved server gets its key", heard(saved_port), {f"Bearer {key}"})

        seen.clear()
        got = await options._ha_entities(cfg, {"base_url": OTHER})
        check("ha_entities: another address is not asked", [p for p, _, _ in seen], [])
        check("ha_entities: says to save it", got.source.startswith("Save the new address first"), True)
        seen.clear()
        await options._ha_entities(cfg, {"base_url": SAVED})
        check("ha_entities: the saved Home Assistant gets its token", heard(saved_port), {"Bearer ha-key"})
        check("an address with a port that is no number is another server",
              options._same_server(SAVED, "http://127.0.0.1:x"), False)

        # Something else at Home Assistant's address answers with an object, not a list: each list says so
        # instead of a 500 (found 2026-12-02).
        global odd
        odd = True
        for name in ("ha_entities", "ha_domains", "ha_notify"):
            got = await options.options(name, cfg, {})
            check(f"{name}: an answer of another shape is a list that says so", (got.ok, bool(got.source)), (False, True))
        check("ha_entities: says the address is not Home Assistant",
              "not as Home Assistant does" in (await options.options("ha_entities", cfg, {})).source, True)
        odd = False
    finally:
        await runner.cleanup()


async def files():
    from winston.api import app as app_module
    root = Path(tempfile.mkdtemp(prefix="winston-api-guard-"))
    (root / "web/dist/assets").mkdir(parents=True)
    (root / "web/dist/index.html").write_text("<html>ui</html>")
    (root / "web/dist/favicon.svg").write_text("<svg/>")
    (root / "secret.txt").write_text("not for the web")
    app_module.repo_root = lambda: root
    app = app_module.create_app(cfg, autostart=False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8700") as c:
        async def body(path: str) -> str:
            r = await c.get(httpx.URL(f"http://127.0.0.1:8700{path}"))
            return r.text
        check("a file under dist is served", await body("/favicon.svg"), "<svg/>")
        check("an unknown page gets the UI", await body("/talk"), "<html>ui</html>")
        for path in (f"/{root}/secret.txt", f"/%2F{str(root).lstrip('/')}/secret.txt", "//etc/hostname",
                     "/..%2f..%2fsecret.txt", "/assets/..%2f..%2f..%2fsecret.txt"):
            check(f"{path} stays inside dist", (await body(path)) in ("<html>ui</html>", "Not Found",
                                                                       '{"detail":"Not Found"}'), True)

        # DNS rebinding: a page on evil.example whose name now resolves to this computer. Reads are refused
        # as writes are, so it cannot read config, memory or the live feed as its own.
        async def status(path: str, host: str) -> int:
            return (await c.get(path, headers={"Host": host})).status_code
        for path in ("/api/health", "/api/config", "/api/memory", "/api/live", "/", "/favicon.svg"):
            check(f"{path} refused under a foreign name", await status(path, "evil.example:8700"), 403)
        # The live feed takes from a local client only what a channel process posts, not a confirmation card,
        # lockdown banner or nudge winstond did not make (found 2026-12-02).
        async def post_live(kind: str) -> int:
            return (await c.post("/api/live", json=[{"channel": "voice", "type": kind, "text": "x"}])).status_code
        for kind in ("confirm", "lockdown", "nudge", "announcement"):
            check(f"a posted {kind} is refused", await post_live(kind), 422)
        check("a posted state is taken", await post_live("state"), 200)

        # A memory topic's title, a fact and a description are one plain line (memory.clean, which the titles now
        # go through too): a NUL or an escape went into the file and the prompt as sent.
        from winston.core import memory
        check("a title keeps no control characters", memory.clean("pets\u0000\u001b[2J\nand more"), "pets [2J and more")

        # A config string is capped (schema.STR_MAX): a pasted 5 MB name would go into every request's prompt.
        async def save_name(name: str) -> int:
            return (await c.patch("/api/config?dry_run=true", json={"changes": [
                {"path": ["assistant", "name"], "value": name}]})).status_code
        check("a 5 MB name is refused", await save_name("W" * 5_000_000), 422)
        check("an ordinary name is taken", await save_name("Jeeves"), 200)

        # Past the Host guard: localhost is his computer; an address or a local name from loopback is a reverse
        # proxy, another device, so it is asked to pair (401), never refused as foreign (403).
        for host in ("localhost:8700", "127.0.0.1:8700", "[::1]:8700"):
            check(f"{host} is served", await status("/api/health", host), 200)
        for host in ("192.168.1.20:8700", "winston:8700", "winston.local:8700", "winston.lan", "winston.home.arpa"):
            check(f"{host} passes the Host guard and is asked to pair", await status("/api/health", host), 401)


async def main():
    await keys()
    await files()


asyncio.run(main())
finish_checks("api guard: keys go only to their own server, the UI serves only its own files, "
              "a foreign Host is refused, an odd answer is no 500, config strings are capped, the feed takes only what channels post, titles are plain")
