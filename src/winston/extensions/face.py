# /// script
# dependencies = ["numpy", "onnxruntime", "huggingface_hub", "soxr"]
# [tool.winston]
# id = "face"
# name = "Face"
# description = "A wireframe head for a wall tablet that listens, thinks and speaks with his voice."
# icon = "scan-face"
# api = 1
# page = "face_page"
# presence = true
# memory_mb = 800
# permissions = { voice = true, network = ["huggingface.co"] }
# ///
"""His face: a low-poly head on a page (face_page/) that follows his state in a room and moves its mouth
with his voice as it plays. Each piece of his speech is baked on the CPU into the 52 ARKit face shapes
by wav2arkit_cpu (Apache-2.0, from LAM Audio2Expression, about 400 MB, downloaded on its first start with
its progress shown),
with the brows and nods from the voice's pitch and loudness, and sent to the page timed to when it plays."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import numpy as np

from winston_sdk import Extension, Field, Settings

ext = Extension()

MODEL = "myned-ai/wav2arkit_cpu"
SR, FPS = 16000, 30
WINDOW = 0.6            # s of speech baked at once; a shorter one reaches the page sooner, a longer one bakes better
CONTEXT = 0.5           # s of the speech before a window that the model hears too, so its start is not cut cold
GAP = 0.12              # s with no new piece before what is waiting is baked anyway (the end of a sentence)
SOUNDS = {"laugh": "laugh", "sigh": "sigh", "cough": "cough", "clears throat": "throat"}


class FaceSettings(Settings):
    delay_ms: int = Field(0, ge=-1000, le=3000, title="Mouth delay", unit="ms",
                          help="Move the mouth later (or earlier, below 0) until it matches his voice as you "
                                      "hear it from the speakers.")


ext.settings(FaceSettings)


def emphasis(x: np.ndarray, n: int, usual_f0: float | None, usual_db: float | None) -> tuple[np.ndarray, np.ndarray,
                                                                                               np.ndarray, np.ndarray]:
    """Per frame of 16 kHz audio x: brow (0..1, the pitch above his usual) and nod (0..1, stressed
    syllables), and the frames' pitch and loudness so the usual can be kept across a reply. Plain
    autocorrelation for a male voice, 70 to 300 Hz."""
    hop, win, lo, hi = SR / FPS, 640, SR // 300, SR // 70
    db, f0 = np.full(n, -90.0), np.zeros(n)
    for i in range(n):
        c = int(i * hop + hop / 2)
        seg = x[max(0, c - win // 2):c + win // 2]
        if len(seg) < win // 2:
            continue
        seg = seg - seg.mean()
        db[i] = 20 * np.log10(np.sqrt(np.mean(seg ** 2)) + 1e-9)
        ac = np.correlate(seg, seg, "full")[len(seg) - 1:]
        k = lo + int(np.argmax(ac[lo:hi]))
        if db[i] > -40 and ac[k] > 0.45 * ac[0]:
            f0[i] = SR / k

    def smooth(v, w):
        h = np.hanning(w + 2)[1:-1]
        return np.convolve(v, h / h.sum(), "same")
    voiced = f0 > 0
    usual_f0 = usual_f0 or (float(np.median(f0[voiced])) if voiced.any() else None)
    usual_db = usual_db or (float(np.median(db[voiced])) if voiced.any() else None)
    if usual_f0 is None or usual_db is None:
        return np.zeros(n), np.zeros(n), f0, db
    # Brows: pitch above his usual, in semitones; only clear rises count.
    st = np.where(voiced, 12 * np.log2(np.maximum(f0, 1) / usual_f0), 0)
    brow = smooth(np.clip((np.clip(st, -8, 8) - 1.5) / 5, 0, 1), 7)
    # Nods: loudness peaks well above the valley before them, at most one per 0.3 s, each a small dip of
    # the head that starts just before the syllable and returns in 0.4 s.
    loud = smooth(db, 5)
    peaks = [i for i in range(1, n - 1) if loud[i] >= loud[i - 1] and loud[i] > loud[i + 1]
             and loud[i] > usual_db + 1 and loud[i] - loud[max(0, i - 8):i].min() > 6]
    kept: list[int] = []
    for i in sorted(peaks, key=lambda i: -loud[i]):
        if all(abs(i - j) >= 9 for j in kept):
            kept.append(i)
    nod, bump = np.zeros(n), np.sin(np.linspace(0, np.pi, 12)) ** 2
    for i in kept:
        s, a = np.clip((loud[i] - usual_db) / 8, 0.3, 1), max(0, i - 2)
        nod[a:a + 12] += s * bump[:len(nod[a:a + 12])]
    return np.clip(brow, 0, 1), np.clip(nod, 0, 1), f0, db


def sounds(text: str | None) -> list[str]:
    """The sounds a sentence holds, in order: [laugh], [sigh], [cough], [clears throat]."""
    low = (text or "").lower()
    found = [(low.find(f"[{tag}]"), name) for tag, name in SOUNDS.items() if f"[{tag}]" in low]
    return [name for _, name in sorted(found)]


class Room:
    """One room's speech on its way to the page: pieces wait until a window's worth is in, then are baked
    with the speech before them as context."""

    def __init__(self, name: str | None):
        self.name = name
        self.rate = 0
        self.waiting = bytearray()          # 16-bit pieces not baked yet, at self.rate
        self.at = 0.0                       # when the first of them plays
        self.text: str | None = None        # the sentence they start, if they start one
        self.context = np.zeros(0, np.float32)  # the 16 kHz speech just before them
        self.f0: list[float] = []           # this reply's voiced pitch and loudness so far, for his usual
        self.db: list[float] = []
        self.timer: asyncio.TimerHandle | None = None

    def end(self) -> float:
        return self.at + len(self.waiting) / 2 / self.rate if self.rate else 0.0

    def reset(self):
        """A new reply, or he was cut short: nothing carries over."""
        self.waiting.clear()
        self.context = np.zeros(0, np.float32)
        self.f0.clear()
        self.db.clear()
        self.text = None


class Face:
    def __init__(self, session, names: list[str], send, delay: float = 0.0):
        self.session, self.names, self.send, self.delay = session, names, send, delay
        self.rooms: dict[str | None, Room] = {}
        self.lock = asyncio.Lock()          # one bake at a time, in order
        self.baked = 0                      # windows baked, and their time, for the status line
        self.bake_ms = 0.0

    def room(self, name: str | None) -> Room:
        return self.rooms.setdefault(name, Room(name))

    async def event(self, ev):
        r = self.room(ev.room)
        if ev.type == "state":
            if ev.state in ("idle", "listening"):
                await self.flush(r)
                r.reset()
            await self.send({"type": "state", "room": ev.room, "state": ev.state})
        elif ev.type == "cut":
            r.reset()
            await self.send({"type": "cut", "room": ev.room})
        elif ev.type == "speech" and ev.audio and ev.rate:
            # A new sentence, another rate or a gap in the speech starts a window of its own.
            if r.waiting and (ev.text or ev.rate != r.rate or abs(ev.at - r.end()) > 0.05):
                await self.flush(r)
                if ev.rate != r.rate or abs(ev.at - r.end()) > 1:
                    r.context = np.zeros(0, np.float32)
            if not r.waiting:
                r.at, r.text = ev.at, ev.text
            r.rate = ev.rate
            r.waiting += ev.audio
            if r.timer:
                r.timer.cancel()
            if len(r.waiting) / 2 / r.rate >= WINDOW:
                await self.flush(r)
            else:
                r.timer = asyncio.get_running_loop().call_later(GAP, lambda: asyncio.ensure_future(self.flush(r)))

    async def flush(self, r: Room):
        if r.timer:
            r.timer.cancel()
            r.timer = None
        if not r.waiting:
            return
        pcm, at, text, rate = bytes(r.waiting), r.at, r.text, r.rate
        r.waiting.clear()
        r.text = None
        async with self.lock:                  # baked and sent in the order spoken
            msg = await asyncio.to_thread(self.bake, r, pcm, rate)
            msg.update(type="curves", room=r.name, at=round(at + self.delay, 3), text=text, sounds=sounds(text))
            await self.send(msg)

    def bake(self, r: Room, pcm: bytes, rate: int) -> dict:
        """One window to curves at FPS: the shapes that move, and brow and nod."""
        import soxr
        t0 = time.perf_counter()
        new = np.frombuffer(pcm, "<i2").astype(np.float32) / 32768
        new = soxr.resample(new, rate, SR) if rate != SR else new
        x = np.concatenate([r.context, new]).astype(np.float32)
        shapes = self.session.run(None, {"audio_waveform": x.reshape(1, -1)})[0][0]
        skip, n = round(len(r.context) / SR * FPS), int(np.ceil(len(new) / SR * FPS))
        usual_f0 = float(np.median(r.f0)) if len(r.f0) >= 5 else None
        usual_db = float(np.median(r.db)) if len(r.db) >= 5 else None
        brow, nod, f0, db = emphasis(x, skip + n, usual_f0, usual_db)
        voiced = f0[skip:] > 0
        r.f0 += f0[skip:][voiced].tolist()
        r.db += db[skip:][voiced].tolist()
        r.context = x[-int(CONTEXT * SR):]
        shapes = shapes[skip:skip + n]

        def q(v):
            return [round(float(a), 3) for a in v]
        used = {self.names[i]: q(shapes[:, i]) for i in range(len(self.names)) if shapes[:, i].max() > 0.02}
        self.baked += 1
        self.bake_ms += (time.perf_counter() - t0) * 1000
        return {"fps": FPS, "frames": len(shapes), "shapes": used,
                "emphasis": {"brow": q(brow[skip:skip + n]), "nod": q(nod[skip:skip + n])}}


_face: Face | None = None
_status = "Getting ready"


FILES = ("config.json", "wav2arkit_cpu.onnx")     # the model's files are these and the .onnx's .data beside it


def download(folder: Path, report) -> None:
    """The model's files into `folder` as plain files, calling report(done, total) in bytes as they come. Not
    Hugging Face's cache: it keeps each file under a folder of its own (blobs/a4/...), and onnxruntime refuses
    weights stored outside the model's folder. Xet opens two bars per file, bytes written (in big batches) and
    bytes on the wire (steady): the larger counts."""
    from huggingface_hub import HfApi, hf_hub_download
    from tqdm.auto import tqdm
    sizes = {f.rfilename: f.size or 0 for f in HfApi().model_info(MODEL, files_metadata=True).siblings or []
             if f.rfilename.startswith(FILES)}
    total, done, seen = sum(sizes.values()), 0, {"file": 0, "wire": 0}

    class Bytes(tqdm):
        def __init__(self, *a, **k):
            self.kind = "wire" if str(k.get("desc", "")).endswith("downloading bytes") else "file"
            super().__init__(*a, **{**k, "disable": True})
            self.update(k.get("initial") or 0)

        def update(self, n=1):
            seen[self.kind] += n or 0
            report(done + max(seen.values()), total)

    for name, size in sizes.items():
        hf_hub_download(MODEL, name, local_dir=folder, tqdm_class=Bytes)
        done, seen["file"], seen["wire"] = done + size, 0, 0
        report(done, total)


def load_model(folder: Path, report=lambda done, total: None) -> tuple[object, list[str]]:
    """wav2arkit_cpu, downloaded into `folder` once, and its shape names. Offline, the copy already there."""
    import onnxruntime as ort
    try:
        download(folder, report)
    except Exception:
        if not (folder / "wav2arkit_cpu.onnx.data").is_file():         # offline with a copy: use it
            raise
    names = json.loads((folder / "config.json").read_text())["blendshape_names"]
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2           # a window takes about 50 ms; leave the rest of the CPU to him
    return ort.InferenceSession(str(folder / "wav2arkit_cpu.onnx"), opts, providers=["CPUExecutionProvider"]), names


@ext.background
async def follow(ctx):
    """Listens to his voice for as long as the extension runs, and keeps its pages in step."""
    global _face, _status
    if _face is None:
        _status = "Getting the mouth model ready"
        said = [0.0]

        def report(done: float, total: float):
            if time.monotonic() - said[0] >= 0.5 or done >= total:     # twice a second is enough for a bar
                said[0] = time.monotonic()
                ctx.progress(f"Downloading the mouth model, {done / 1e6:.0f} of {total / 1e6:.0f} MB", done, total)
        try:
            session, names = await ctx.run_sync(load_model, ctx.folder / "model", report)
        finally:
            ctx.progress(None)
        _face = Face(session, names, lambda m: ctx.page.send({**m, "now": round(time.time(), 3)}))
    _face.delay = ctx.settings.delay_ms / 1000
    _status = "Ready"
    async for ev in ctx.voice.events():
        _face.delay = ctx.settings.delay_ms / 1000
        await _face.event(ev)


@ext.status
async def status(ctx) -> str:
    if _face and _face.baked:
        return f"{_status}: {_face.baked} pieces of speech baked, {_face.bake_ms / _face.baked:.0f} ms each"
    return _status
