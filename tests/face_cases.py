"""The Face extension end to end, on a throwaway winstond: his voice reaches an extension with the `voice`
permission and no other, and the face's page gets curves for it timed to when it plays.

A spoken line (tests/fixtures/speech.wav, the Pocket voice) is posted to the live feed in 0.1 s pieces,
as a channel posts what its voice says; the real wav2arkit_cpu bakes it (downloaded into the Hugging Face
cache on the first run, about 400 MB). Checked: the page and its files are served and nothing outside
its folder; the voice stream refuses no token and an extension without the permission; the speech never
reaches the live feed's pages; the curves cover the line, start when it plays plus the Mouth delay, and
the jaw baked in pieces follows a bake of the whole line; the extension's page says what it reaches and its memory floor holds.

    uv run python tests/face_cases.py
"""
import asyncio
import base64
import itertools
import json
import subprocess
import sys
import time
import wave
from pathlib import Path

import httpx
import numpy as np
from harness import REPO, check, finish_checks, free_port, scratch_data, winstond_data

data = scratch_data("winston-face-")
CLIP = REPO / "tests" / "fixtures" / "speech.wav"
PIECE = 0.1


def whole_jaw(pcm: bytes, rate: int) -> np.ndarray:
    """jawOpen from wav2arkit_cpu run on the whole line at once, from the cache the extension filled."""
    import onnxruntime as ort
    import soxr
    from huggingface_hub import snapshot_download
    folder = Path(snapshot_download("myned-ai/wav2arkit_cpu", allow_patterns=["config.json", "wav2arkit_cpu.onnx*"]))
    names = json.loads((folder / "config.json").read_text())["blendshape_names"]
    x = soxr.resample(np.frombuffer(pcm, "<i2").astype(np.float32) / 32768, rate, 16000).astype(np.float32)
    sess = ort.InferenceSession(str(folder / "wav2arkit_cpu.onnx"), providers=["CPUExecutionProvider"])
    return sess.run(None, {"audio_waveform": x.reshape(1, -1)})[0][0][:, names.index("jawOpen")]


async def main():
    port = free_port()
    winstond_data(data, {"llm": {"model": "fake", "base_url": "http://127.0.0.1:9/v1"},
                         "channels": {"voice": {"enabled": False}, "satellite": {"enabled": False},
                                      "discord": {"enabled": False}},
                         "providers": {"home_assistant": {"enabled": False, "url": "http://127.0.0.1:9"}},
                         "control": {"host": "127.0.0.1", "port": port},
                         "extensions": {"face": {"enabled": True, "settings": {"delay_ms": 250}},
                                        "sensors": {"enabled": True}}})
    (data / "logs").mkdir(exist_ok=True)
    proc = subprocess.Popen([str(Path(sys.executable).with_name("winston")), "up"],  # noqa: ASYNC220  (no engines: starts the extensions)
                            stdout=(data / "logs" / "up.log").open("w"), stderr=subprocess.STDOUT)
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=60) as c:
            for _ in range(240):                                    # the first run downloads the model
                try:
                    face = (await c.get("/api/extensions/face")).json()
                    if face.get("state") == "running" and face.get("status", "").startswith("Ready"):
                        break
                except (httpx.HTTPError, ValueError):
                    pass
                await asyncio.sleep(0.5)
            check("face running and ready", (face.get("state"), face.get("status")), ("running", "Ready"))
            if face.get("status") != "Ready":
                print({k: face.get(k) for k in ("state", "detail", "problem", "enabled", "errors", "exits")})
                finish_checks("")
            check("what it reaches", [r["text"] for r in face["reach"]],
                  ["Hears what he says, as he says it", "Uses the internet: huggingface.co"])
            check("its page and memory floor", (face["page"], face["memory_limit_mb"]), ("/ext/face/", 800))

            page = await c.get("/ext/face/")
            check("the page", (page.status_code, "<title>Winston's face</title>" in page.text), (200, True))
            check("its three.js", (await c.get("/ext/face/three.min.js")).status_code, 200)
            check("nothing outside its folder", [(await c.get(p)).status_code for p in
                                                 ("/ext/face/..%2Fface.py", "/ext/face/%2e%2e/face.py")], [404, 404])
            check("no page for one without", (await c.get("/ext/sensors/")).status_code, 404)
            check("the voice stream wants a token", (await c.get("/api/ext/v1/voice")).status_code, 401)

            got: list[dict] = []

            async def read_page():
                async with c.stream("GET", "/ext/face/events", timeout=httpx.Timeout(10, read=None)) as r:
                    async for line in r.aiter_lines():
                        if line.startswith("data: "):
                            got.append(json.loads(line[6:]))
            reader = asyncio.create_task(read_page())
            await asyncio.sleep(0.5)

            with wave.open(str(CLIP)) as w:
                rate, pcm = w.getframerate(), w.readframes(w.getnframes())
            step = int(rate * PIECE) * 2
            start = round(time.time() + 0.5, 3)
            events = [{"channel": "voice", "type": "state", "state": "speaking", "room": "test"}]
            for i in range(0, len(pcm), step):
                events.append({"channel": "voice", "type": "speech", "room": "test", "rate": rate,
                               "at": round(start + i / 2 / rate, 3), "audio": base64.b64encode(pcm[i:i + step]).decode(),
                               "text": "Good evening, sir. Shall I put the kettle on?" if i == 0 else None})
            events.append({"channel": "voice", "type": "state", "state": "idle", "room": "test"})
            t0 = time.perf_counter()
            check("posted", (await c.post("/api/live", json=events)).status_code, 200)
            for _ in range(100):
                if any(m["type"] == "state" and m["state"] == "idle" for m in got):
                    break
                await asyncio.sleep(0.1)
            took = time.perf_counter() - t0
            reader.cancel()

            curves = [m for m in got if m["type"] == "curves"]
            check("states in order", [m["state"] for m in got if m["type"] == "state"], ["speaking", "idle"])
            check("every piece of the line is curves", sum(m["frames"] for m in curves) >= int(len(pcm) / 2 / rate * 30), True)
            check("the first starts when it plays, plus the delay", curves and curves[0]["at"], round(start + 0.25, 3))
            check("the sentence with it", curves and curves[0]["text"], "Good evening, sir. Shall I put the kettle on?")
            check("in order, back to back", all(abs(b["at"] - (a["at"] + a["frames"] / 30)) < 0.05
                                                for a, b in itertools.pairwise(curves)), True)
            # Baked in pieces as it arrives, the jaw follows the model's bake of the whole line. (Not loudness
            # frame by frame: the model opens the jaw about 100 ms before the sound, as a mouth does, so a
            # correct jaw scores 0.38 against same-frame loudness and 0.62 three frames early.)
            jaw = np.concatenate([m["shapes"].get("jawOpen", [0] * m["frames"]) for m in curves])
            whole = whole_jaw(pcm, rate)
            n = min(len(jaw), len(whole))
            r = float(np.corrcoef(jaw[:n], whole[:n])[0, 1])
            check("the jaw follows a bake of the whole line (r >= 0.9)", r >= 0.9, True)
            check("as many frames as the whole line", abs(len(jaw) - len(whole)) <= 1, True)

            head: list[str] = []                                   # what a page of the live feed gets on opening

            async def read_live():
                async with c.stream("GET", "/api/live") as rl:
                    async for line in rl.aiter_lines():
                        if line.startswith("data: "):
                            head.append(json.loads(line[6:])["type"])
            try:
                await asyncio.wait_for(read_live(), 2)
            except TimeoutError:
                pass
            check("the live feed has the states", "state" in head, True)
            check("no speech on the live feed", "speech" in head, False)
            face = (await c.get("/api/extensions/face")).json()
            print(f"  {len(curves)} pieces, {len(jaw)} frames, jaw against the whole bake r {r:.2f}; all baked "
                  f"{took:.2f} s after posting {len(pcm) / 2 / rate:.2f} s of speech; {face['status']}; "
                  f"memory {face['memory_mb']:.0f} MB, peak {face['peak_mb']:.0f} MB")
            check("within its memory floor", face["peak_mb"] < 800, True)
    finally:
        proc.terminate()
        proc.wait(timeout=20)
    finish_checks("face cases pass")


asyncio.run(main())
