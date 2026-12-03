"""What every place he speaks sends to the speech server (OpenAI's /audio/speech), and its audio back as 16-bit
mono PCM at tts.sample_rate whatever the server sends: the voice channel, the lines read ahead and /api/speak.

A hosted server that describes its models (OpenRouter's /audio/speech/models/<model>) is asked once per model:
a model that lists no voices speaks its own default for DEFAULT, and one that takes reference clips speaks a
clip in voices/ by cloning it, the clip sent with each request. A friend's clone never leaves this computer:
their consent was to being cloned here. A local server gets the voice name as before and resolves clips itself."""
import base64
from pathlib import Path

import httpx
import numpy as np
import soxr

from winston.config import data_dir

DEFAULT = "onyx"        # the server's own default voice; for a hosted model with no voices, the model's
FRIENDS = "friends/"    # a cloned friend's voice (core/voices)

_models: dict[tuple[str, str], dict] = {}
_clips: dict[tuple[Path, float], str] = {}


class Refused(Exception):
    """A voice that must not be sent where it was asked to go; the text says why, in his words."""


def is_local(url: str) -> bool:
    return url.startswith(("http://127.", "http://localhost"))


def voices(info: dict) -> list[str]:
    """A hosted speech model's voices, as OpenRouter's /audio/speech/models lists them."""
    return [v for o in info.get("output_modalities") or [] if isinstance(o, dict)
            for v in (((o.get("supported_parameters") or {}).get("voice") or {}).get("values") or [])]


def clones(info: dict) -> bool:
    """Whether a hosted speech model speaks in the voice of a clip sent with the request."""
    return any(isinstance(i, dict) and i.get("type") == "audio" and (i.get("supported_inputs") or {}).get("references")
               for i in info.get("input_modalities") or [])


def clip(voice: str) -> Path | None:
    """The clip in voices/ a voice name stands for, if there is one; a consent recording is no voice."""
    if ".." in voice or voice.startswith("/") or voice.endswith(".consent"):
        return None
    p = data_dir() / "voices" / f"{voice}.wav"
    return p if p.is_file() else None


async def model_info(client: httpx.AsyncClient, base_url: str, model: str) -> dict | None:
    """What a hosted server says of a speech model, None for a local one or one that says nothing. Kept for the
    process once read; a failure to reach the server is not kept, so the next request asks again."""
    if is_local(base_url):
        return None
    key = (base_url.rstrip("/"), model)
    if key not in _models:
        try:
            r = await client.get(f"{key[0]}/audio/speech/models/{model}")
        except httpx.HTTPError:
            return None
        info = r.json() if r.status_code == 200 and "json" in r.headers.get("content-type", "") else {}
        _models[key] = info if isinstance(info, dict) else {}
    return _models[key] or None


def _data_url(path: Path) -> str:
    k = (path, path.stat().st_mtime)
    if k not in _clips:
        _clips[k] = "data:audio/wav;base64," + base64.b64encode(path.read_bytes()).decode()
    return _clips[k]


async def request(client: httpx.AsyncClient, base_url: str, model: str, voice: str, text: str) -> dict:
    """The /audio/speech body for one line. Raises Refused for a friend's voice to a hosted model."""
    body: dict = {"model": model, "input": text, "response_format": "pcm"}
    info = await model_info(client, base_url, model)
    if info is None:
        return body | {"voice": voice}
    if clones(info) and (path := clip(voice)):
        if voice.startswith(FRIENDS):
            raise Refused("A friend's voice stays on this computer: their consent was to cloning here, so it is "
                          "never sent to a hosted service.")
        # ponytail: the clip goes with every line (about 1 MB for 20 s); a provider's saved voice when it has one
        return body | {"input_references": [{"type": "input_audio", "input_audio": {"data": _data_url(path)}}]}
    if voice == DEFAULT and not voices(info):
        return body
    return body | {"voice": voice}


class Pcm:
    """A speech server's PCM as 16-bit mono at `rate`. Its own rate and channels come from Content-Type
    (OpenRouter: audio/pcm;rate=44100;channels=1); a server that does not say is taken to send `rate` mono."""

    def __init__(self, content_type: str, rate: int):
        params = dict(p.strip().split("=", 1) for p in content_type.split(";")[1:] if "=" in p)
        self.src, self.channels = int(params.get("rate", rate)), int(params.get("channels", 1))
        self._resample = soxr.ResampleStream(self.src, rate, 1, dtype="int16") if self.src != rate else None
        self._rest = b""

    def feed(self, data: bytes, last: bool = False) -> bytes:
        data = self._rest + data
        n = len(data) - len(data) % (2 * self.channels)     # whole frames only; the rest waits for the next piece
        self._rest = data[n:]
        x = np.frombuffer(data[:n], dtype="<i2")
        if self.channels > 1:
            x = x.reshape(-1, self.channels).mean(axis=1).astype("<i2")
        if self._resample is not None:
            x = self._resample.resample_chunk(x, last=last)
        return x.astype("<i2").tobytes()
