"""Winston TTS engine: Breeze TTS 2 on Breeze-TTS-2.cpp behind the OpenAI speech protocol (../speech_server.py).

    .venv/bin/python server.py --binary /path/breeze-server --gguf /path/breeze-tts-2-q8_0.gguf \\
        --voice /path/voices/librivox/minter_card2_aged.wav --voices-dir /path/voices --port 8880

Breeze-TTS-2.cpp (HoppouAI, Apache-2.0; the weights keep BreezeBlue's non-commercial license) is a C++
port on ggml. This engine starts its `breeze-server` on a private port and does what ../tts-breeze2's
engine does around the model: Chatterbox's "[laugh]" becomes "(laugh)", a sentence within --chain-secs
of the last one in its voice gets that sentence's words and audio appended to the clip as its
reference, and --pause-secs of silence follows each sentence. The .cpp server takes a reference as audio,
not codec frames, so a chained sentence costs a fresh reference encode (the clip plus the last sentence).
"""
import io
import logging
import re
import subprocess
import sys
import time
import wave
from pathlib import Path

import httpx
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import speech_server as ss  # noqa: E402

log = logging.getLogger("tts-breeze2cpp")
_TAG = re.compile(r"\[([a-z][a-z ]*)\]")
RATE = 24000


def wav_bytes(a: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE)
        w.writeframes((np.clip(a, -1, 1) * 32767).astype(np.int16).tobytes())
    return buf.getvalue()


def _die_with_parent():
    """breeze-server goes when this process does, however it ends (Linux prctl PR_SET_PDEATHSIG)."""
    import ctypes, signal
    ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)


class Breeze2CppEngine:
    builtin_voices: tuple[str, ...] = ()
    sample_rate = RATE

    def __init__(self, binary: str, gguf: str, port: int, cfg: float, seed: int, chain_secs: float,
                 pause_secs: float, extra: list[str]):
        self.model = f"Breeze-TTS-2.cpp {Path(gguf).name}"
        self.url = f"http://127.0.0.1:{port}"
        self.proc = subprocess.Popen([binary, gguf, "--host", "127.0.0.1", "--port", str(port), "--ws-port", "-1",
                                      *extra], stdout=sys.stderr, stderr=sys.stderr, preexec_fn=_die_with_parent)
        self.pid = self.proc.pid           # /health reports it, so the benchmark samples the right process
        self.http = httpx.Client(timeout=120)
        t0 = time.monotonic()
        while True:
            if self.proc.poll() is not None:
                raise SystemExit(f"breeze-server exited with {self.proc.returncode}")
            try:
                if self.http.get(f"{self.url}/health").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if time.monotonic() - t0 > 300:
                raise SystemExit("breeze-server did not answer in 5 minutes")
            time.sleep(0.5)
        self.cfg, self.seed, self.chain_secs = cfg, seed, chain_secs
        self._last: dict[str, tuple[str, np.ndarray, float]] = {}   # clip -> last sentence, its audio, when
        self._pause = np.zeros(int(pause_secs * RATE), np.float32)

    def prepare(self, clip: Path):
        a, sr = ss.read_clip(clip)
        if sr != RATE:                     # chaining appends 24 kHz audio to it
            import torch, torchaudio
            a = torchaudio.functional.resample(torch.from_numpy(a), sr, RATE).numpy()
        return str(clip), ss.transcript(clip), a.astype(np.float32)

    def stream_for(self, req: ss.SpeechRequest, on: bool) -> bool:
        return on

    def synth(self, text: str, voice, stream: bool):
        path, words, ref = voice
        said = _TAG.sub(r"(\1)", text)
        last = self._last.get(path)
        if last and time.monotonic() - last[2] < self.chain_secs:
            words, ref = f"{words} {last[0]}", np.concatenate([ref, last[1]])
        data = {"text": said, "ref_text": words, "cfg_scale": str(self.cfg), "seed": str(self.seed)}
        made, odd, done = [], b"", False
        with self.http.stream("POST", f"{self.url}/v1/audio/speech", data=data,
                              files={"ref_audio": ("ref.wav", wav_bytes(ref), "audio/wav")}) as r:
            if r.status_code != 200:
                r.read()
                raise RuntimeError(f"breeze-server {r.status_code}: {r.text[:200]}")
            for c in r.iter_bytes():
                c, odd = odd + c, b""
                if len(c) % 2:
                    c, odd = c[:-1], c[-1:]
                if c:
                    a = np.frombuffer(c, np.int16).astype(np.float32) / 32768
                    made.append(a)
                    if stream:
                        yield a
            done = True
        if not stream:
            yield np.concatenate([*made, self._pause]) if made else self._pause
        else:
            yield self._pause
        if done and made:                  # a cut-off sentence is not kept as the reference
            self._last[path] = (said, np.concatenate(made), time.monotonic())


def main():
    ap = ss.arg_parser(__doc__.splitlines()[0])
    ap.add_argument("--binary", required=True, help="Breeze-TTS-2.cpp's breeze-server")
    ap.add_argument("--gguf", required=True, help="the model file, e.g. breeze-tts-2-q8_0.gguf")
    ap.add_argument("--cpp-port", type=int, default=0, help="breeze-server's private port (0: --port + 100)")
    ap.add_argument("--cfg", type=float, default=1.0, help="guidance scale; above 1 runs two branches")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--chain-secs", type=float, default=30.0,
                    help="a sentence this soon after the last one in its voice carries on from it (0: never)")
    ap.add_argument("--pause-secs", type=float, default=0.25, help="silence after each sentence")
    ap.add_argument("--cpp-arg", action="append", default=[], help="passed on to breeze-server (repeatable)")
    args = ap.parse_args()
    ss.setup_logging()
    t0 = time.perf_counter()
    engine = Breeze2CppEngine(args.binary, args.gguf, args.cpp_port or args.port + 100, args.cfg, args.seed,
                              args.chain_secs, args.pause_secs, args.cpp_arg)
    log.info("%s up in %.1f s (pid %d)", engine.model, time.perf_counter() - t0, engine.pid)
    try:
        ss.serve(engine, args)
    finally:
        engine.proc.terminate()


if __name__ == "__main__":
    main()
