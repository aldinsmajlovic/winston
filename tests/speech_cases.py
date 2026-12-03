"""A hosted voice end to end against a made-up OpenRouter (core/speech.py, docs/voices.md#hosted-voice): audio at
another rate and in stereo comes out at tts.sample_rate in mono, through the voice channel and /api/speak; a
model with no voices speaks its own; a model that clones gets the clip; a friend's voice is never sent; the Voice
page tries an unsaved hosted server, with a key only where one may go; the Model and Voice lists say what the
provider says. No hardware, no network.

    uv run python tests/speech_cases.py
"""
import asyncio
import json
import os
import wave

import numpy as np

from harness import check, finish_checks, free_port, scratch_data, serve, winstond_data

data = scratch_data("winston-speech-")
API = free_port()
winstond_data(data, {"llm": {"model": "fake", "base_url": "http://127.0.0.1:9/v1"},
                     "tts": {"base_url": "http://127.0.0.1:9/v1", "voice": "onyx", "sample_rate": 24000},
                     "channels": {"voice": {"enabled": False}, "satellite": {"enabled": False},
                                  "discord": {"enabled": False}},
                     "control": {"host": "127.0.0.1", "port": API}},
              env='TTS_API_KEY="secret-k"\n')
os.environ["TTS_API_KEY"] = "secret-k"


def write_wav(path, secs=1.0, rate=24000):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes((np.sin(np.arange(int(rate * secs)) / 9) * 6000).astype("<i2").tobytes())


write_wav(data / "voices" / "smoke" / "butler.wav")                       # a clip of his own
write_wav(data / "voices" / "friends" / "erik.wav")                       # a friend's clone, with its consent
write_wav(data / "voices" / "friends" / "erik.consent.wav")
(data / "voices" / "friends" / "erik.json").write_text(json.dumps(
    {"slug": "erik", "name": "Erik", "created": 0, "consent_text": "yes", "seconds": 1.0}))

from winston.core import speech  # noqa: E402

# One second of 48 kHz stereo, as a provider might send it: left a tone, right silent.
SRC_RATE = 48000
tone = (np.sin(np.arange(SRC_RATE) / 9) * 8000).astype("<i2")
STEREO = np.stack([tone, np.zeros_like(tone)], axis=1).reshape(-1).astype("<i2").tobytes()

# --- the conversion alone, in the uneven pieces a network gives
p = speech.Pcm("audio/pcm;rate=48000;channels=2", 24000)
out = b"".join(p.feed(STEREO[i:i + 1001]) for i in range(0, len(STEREO), 1001)) + p.feed(b"", last=True)
check("48 kHz stereo becomes one second of 24 kHz mono", len(out) // 2, 24000)
x = np.frombuffer(out, "<i2").astype(float)
check("the stereo is mixed down, not one channel dropped or doubled", round(np.abs(x[2000:-2000]).max() / 4000, 1), 1.0)
same = speech.Pcm("audio/pcm", 24000)
check("a server that does not say its rate is taken as it is", same.feed(b"\1\0\2\0\3"), b"\1\0\2\0")

# --- a made-up OpenRouter
seen: list[dict] = []


def provider():
    from aiohttp import web
    flash = {"id": "el/flash", "description": "Fast.",
             "output_modalities": [{"type": "speech", "supported_parameters": {"voice": {"values": ["george", "sarah"]}}}]}
    fish = {"id": "fish/s2", "description": "Clones.",
            "input_modalities": [{"type": "text"}, {"type": "audio", "supported_inputs": {"references": {"min": 1, "max": 1}}}],
            "output_modalities": [{"type": "speech", "supported_parameters": {"voice": {"type": "unknown"}}}]}
    mai = {"id": "ms/mai", "output_modalities": [{"type": "speech", "supported_parameters": {
        "voice": {"values": ["en-US-Harper:MAI-Voice-2", "sv-SE-Grant:MAI-Voice-2"]}}}]}
    models = {m["id"]: m for m in (flash, fish, mai)}
    ends = {"el/flash": {"pricing": {"prompt": "0.00004", "completion": "0"},
                         "perf_last_30m_by_workload": {"tts": {"latency": {"p50": 269.4}}}},
            "fish/s2": {"pricing": {"prompt": "0", "completion": "0.0025"}}}

    async def speak(r):
        seen.append({"body": await r.json(), "auth": r.headers.get("authorization")})
        resp = web.StreamResponse(headers={"content-type": "audio/pcm;rate=48000;channels=2"})
        await resp.prepare(r)
        for i in range(0, len(STEREO), 4099):           # pieces that split frames
            await resp.write(STEREO[i:i + 4099])
        return resp

    app = web.Application()
    app.router.add_get("/v1/audio/speech/models", lambda r: web.json_response({"data": list(models.values())}))
    app.router.add_get("/v1/audio/speech/models/{a}/{b}",
                       lambda r: web.json_response(models[f"{r.match_info['a']}/{r.match_info['b']}"])
                       if f"{r.match_info['a']}/{r.match_info['b']}" in models else web.json_response({}, status=404))
    app.router.add_get("/v1/models/{a}/{b}/endpoints", lambda r: web.json_response(
        {"data": {"endpoints": [ends[k]]}}) if (k := f"{r.match_info['a']}/{r.match_info['b']}") in ends
        else web.json_response({}, status=404))
    app.router.add_post("/v1/audio/speech", speak)
    return app


async def main():
    from aiohttp import web
    import httpx
    runner = web.AppRunner(provider())
    await runner.setup()
    port = free_port()
    await web.TCPSite(runner, "::1", port).start()
    hosted = f"http://[::1]:{port}/v1"          # [::1] is not an address taken as a local speech server

    # --- what is sent
    async with httpx.AsyncClient() as c:
        body = await speech.request(c, hosted, "el/flash", "george", "Hi.")
        check("a listed voice is sent by name", (body.get("voice"), "input_references" in body), ("george", False))
        body = await speech.request(c, hosted, "fish/s2", speech.DEFAULT, "Hi.")
        check("a model with no voices speaks its own: no voice sent", "voice" in body, False)
        body = await speech.request(c, hosted, "fish/s2", "smoke/butler", "Hi.")
        ref = body["input_references"][0]["input_audio"]["data"]
        check("a clip is cloned by a model that clones: the clip itself, no voice name",
              (ref.startswith("data:audio/wav;base64,"), "voice" in body), (True, False))
        try:
            await speech.request(c, hosted, "fish/s2", "friends/erik", "Hi.")
            check("a friend's voice is refused for a hosted model", "sent", "refused")
        except speech.Refused:
            check("a friend's voice is refused for a hosted model", "refused", "refused")
        body = await speech.request(c, "http://127.0.0.1:9/v1", "x", "friends/erik", "Hi.")
        check("a local server gets the friend's voice by name, as before", body.get("voice"), "friends/erik")

    # --- the voice channel: frames at the pipeline's rate, whatever the provider sends
    from winston.channels import voice as vp
    cfg = vp.CFG.model_copy(deep=True)
    cfg.tts.base_url, cfg.tts.model, cfg.tts.voice, cfg.tts.api_key_env = hosted, "fish/s2", "smoke/butler", "TTS_API_KEY"
    tts = vp.build_tts(cfg)
    tts._sample_rate = 24000                                     # a pipeline's StartFrame sets it
    frames = [f async for f in tts.run_tts("Of course, sir.", "c")]
    audio = [f for f in frames if hasattr(f, "audio")]
    check("the voice channel speaks a clone at 24 kHz mono, in whole pieces of its chunk size",
          (sum(len(f.audio) for f in audio) // 2, {f.sample_rate for f in audio},
           all(len(f.audio) <= tts.chunk_size and len(f.audio) % 2 == 0 for f in audio)),
          (24000, {24000}, True))
    check("with the key and the clip", (seen[-1]["auth"], "input_references" in seen[-1]["body"]),
          ("Bearer secret-k", True))
    tts._settings.voice = "friends/erik"
    frames = [f async for f in tts.run_tts("Of course, sir.", "c")]
    check("a friend's voice on a hosted model is an error, and nothing is sent",
          ([type(f).__name__ for f in frames], len(seen)), (["ErrorFrame"], 1))
    await tts._http.aclose()

    # --- /api/speak on a throwaway winstond, its saved voice a local one
    from winston.api.app import create_app
    from winston.api.options import speech_key
    from winston.config import load
    stop = await serve(create_app(load(), autostart=False), API)
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{API}", timeout=30) as api:
            r = await api.post("/api/speak", json={"text": "Hello.", "base_url": hosted, "api_key_env": "TTS_API_KEY",
                                                   "model": "el/flash", "voice": "george"})
            check("an unsaved hosted voice is tried: one second of mono at the saved rate",
                  (r.status_code, r.headers.get("x-sample-rate"), len(r.content) // 2), (200, "24000", 24000))
            check("an address that is neither saved nor a preset's gets no key", seen[-1]["auth"], "Bearer local")
            listed = {s["name"]: s["set"] for s in (await api.get("/api/secrets")).json()}
            check("the hosted preset's key reads set while the saved voice is still local", listed.get("TTS_API_KEY"), True)
            r = await api.post("/api/speak", json={"text": "Hello.", "base_url": hosted, "model": "fish/s2",
                                                   "voice": "friends/erik"})
            check("a friend's voice to a hosted model: 422 with why", (r.status_code, "consent" in r.text), (422, True))
    finally:
        await stop()
    cfg = load()
    check("a voice preset's own address and key variable get the key",
          speech_key(cfg, "https://openrouter.ai/api/v1", "TTS_API_KEY"), "secret-k")
    check("not under another variable's name", speech_key(cfg, "https://openrouter.ai/api/v1", "HA_TOKEN"), "")
    check("not at another address", speech_key(cfg, "https://example.com/v1", "TTS_API_KEY"), "")
    check("unnamed, the variable that belongs to a preset's address (the page's lists name none)",
          (speech_key(cfg, "https://openrouter.ai/api/v1"), speech_key(cfg, "https://example.com/v1")), ("secret-k", ""))

    # --- the lists the Voice page shows
    from winston.api import options as o
    q = {"base_url": hosted}
    models = {c.value: c for c in (await o.options("tts_models", cfg, q)).choices}
    f, g = models["el/flash"].facts, models["fish/s2"].facts
    check("a model's price, time to first sound and voices",
          (f.cost, f.first_sound_ms, models["el/flash"].hint, f.tags), ("$40 per million characters", 269, "2 voices", []))
    check("a model priced by speech, that clones", (g.cost, g.first_sound_ms, g.tags),
          ("$0.15 per minute of speech", None, ["clones"]))
    v = (await o.options("voices", cfg, {**q, "model": "fish/s2"})).choices
    check("a cloning model with no voices: its own, the clips, and a friend's shown but not offered",
          [(c.value, c.disabled) for c in v],
          [("onyx", False), ("smoke/butler", False), ("friends/erik", True)])
    v = (await o.options("voices", cfg, {**q, "model": "ms/mai"})).choices
    check("voices named by language are grouped by it", [(c.label, c.group) for c in v],
          [("Harper", "en-US"), ("Grant", "sv-SE")])
    await runner.cleanup()


asyncio.run(main())
finish_checks("speech: hosted rates and channels converted, the model's own voice, clones, friends kept here, "
              "unsaved hosted previews and the lists ok")
