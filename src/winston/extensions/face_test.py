"""Tests for Face: `winston ext test face`. A made-up model stands in for wav2arkit_cpu (no 400 MB
download): its jaw follows the audio's loudness, so the curves can be checked against the speech."""
import asyncio
from pathlib import Path

import numpy as np
from winston_sdk.testing import Harness

HERE = Path(__file__).parent / "face.py"
NAMES = ["jawOpen", "eyeBlinkLeft", "mouthSmileLeft"]
RATE = 24000


class FakeModel:
    def run(self, _out, feed):
        x = feed["audio_waveform"][0]
        n = int(np.ceil(len(x) / 16000 * 30))
        loud = [float(np.abs(x[int(i * 16000 / 30):int((i + 1) * 16000 / 30)]).mean()) * 4 for i in range(n)]
        out = np.zeros((1, n, len(NAMES)), np.float32)
        out[0, :, 0] = np.clip(loud, 0, 1)
        return [out]


def tone(secs: float, loud: float = 0.3) -> bytes:
    t = np.arange(int(secs * RATE)) / RATE
    return (np.sin(2 * np.pi * 120 * t) * loud * 32767).astype("<i2").tobytes()


async def started(settings: dict | None = None, load=None) -> Harness:
    h = Harness(HERE, settings=settings or {})
    h.ext.jobs["follow"].fn.__globals__["load_model"] = load or (lambda folder, report: (FakeModel(), NAMES))
    h.ext.jobs["follow"].fn.__globals__["_face"] = None
    await h.configure(settings or {})
    return h


async def sent(h: Harness, n: int, kind: str = "curves") -> list[dict]:
    for _ in range(200):
        got = [m for m in h.page_sent if m["type"] == kind]
        if len(got) >= n:
            return got
        await asyncio.sleep(0.01)
    raise AssertionError(f"wanted {n} {kind}, the page got {h.page_sent}")


async def test_his_speech_reaches_the_page_as_curves_timed_to_when_it_plays():
    h = await started({"delay_ms": 200})
    h.voice("state", "living_room", state="speaking")
    h.voice("speech", "living_room", audio=tone(0.5), rate=RATE, at=1000.0, text="[laugh] I walked into that one.")
    h.voice("speech", "living_room", audio=tone(0.5, 0.0), rate=RATE, at=1000.5)
    curves = await sent(h, 1)
    c = curves[0]
    assert c["room"] == "living_room" and c["at"] == 1000.2 and c["fps"] == 30, c
    assert c["text"] == "[laugh] I walked into that one." and c["sounds"] == ["laugh"], c
    assert c["frames"] == 30 and len(c["shapes"]["jawOpen"]) == 30, c       # 1 s of speech, 30 frames
    assert "eyeBlinkLeft" not in c["shapes"]                                   # what never moves is left out
    jaw = c["shapes"]["jawOpen"]
    assert min(jaw[:15]) > 0.5 and max(jaw[16:]) < 0.05, jaw                   # open while he speaks, then shut
    assert len(c["emphasis"]["brow"]) == 30 and all(m["now"] > 0 for m in h.page_sent)
    assert [m["state"] for m in h.page_sent if m["type"] == "state"] == ["speaking"]
    await h.close()


async def test_a_new_sentence_and_the_end_of_speech_each_bake_what_waits():
    h = await started()
    h.voice("speech", "kitchen", audio=tone(0.2), rate=RATE, at=50.0, text="Done.")
    h.voice("speech", "kitchen", audio=tone(0.2), rate=RATE, at=50.2, text="Anything else?")
    first, second = await sent(h, 2)                    # the second waits for the quiet after it
    assert (first["at"], first["text"], first["frames"]) == (50.0, "Done.", 6), first
    assert (second["at"], second["text"]) == (50.2, "Anything else?"), second
    await h.close()


async def test_cut_short_the_page_is_told_and_nothing_waits():
    h = await started()
    h.voice("speech", None, audio=tone(0.3), rate=RATE, at=10.0)
    h.voice("cut", None)
    await sent(h, 1, "cut")
    await asyncio.sleep(0.2)
    assert not [m for m in h.page_sent if m["type"] == "curves"], h.page_sent
    await h.close()


async def test_sounds_are_found_in_the_order_written():
    face = Harness(HERE).ext.jobs["follow"].fn.__globals__
    assert face["sounds"]("[Clears throat] Well. [laugh]") == ["throat", "laugh"]
    assert face["sounds"]("No sounds here.") == [] and face["sounds"](None) == []


async def test_the_first_start_shows_the_download_and_clears_it_once_ready():
    during = []

    def load(folder, report):
        report(0, 404e6)
        during.append(h.progress)
        report(101e6, 404e6)                # within half a second: not written
        during.append(h.progress)
        report(404e6, 404e6)                # the last always is
        during.append(h.progress)
        return FakeModel(), NAMES
    h = await started(load=load)
    await h.status()        # started, so the job has run
    for _ in range(200):
        if during and h.progress is None:
            break
        await asyncio.sleep(0.01)
    assert during == [{"text": "Downloading the mouth model, 0 of 404 MB", "progress": 0.0}] * 2 + [
        {"text": "Downloading the mouth model, 404 of 404 MB", "progress": 1.0}], during
    assert h.progress is None and await h.status() == "Ready"
