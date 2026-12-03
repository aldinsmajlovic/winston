"""Live choices for the web UI's dropdowns. A config field names its list in the schema
(`options: "<name>"`) and the UI asks `/api/options/<name>`; every list is fetched from where the
truth lives (the brain's server, Home Assistant, the data directory, a provider's model list), so
nothing is typed by hand that a machine already knows. Secrets never leave: no list holds a key's
value. Every provider answers with a reason in `source` rather than an error, so a dropdown still takes
a typed value when its source is down."""
import asyncio
import html
import inspect
import json
import os
import re
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import get_args
from urllib.parse import urlparse

import httpx
from loguru import logger
from pydantic import BaseModel

from winston.config import data_dir, repo_root
from winston.config.presets import LLM
from winston.config.schema import WinstonConfig, server_root
from winston.core import memory, speech
from winston.core.common import ascii_letters, failure_words
from winston.core.voices import clones
from winston.providers.home_assistant import HomeAssistant, state_text

TIMEOUT = 4

class ModelFacts(BaseModel):
    """What the brain's model picker shows of a model (llm_models only); a fact not known is None."""
    source: str | None = None       # where it comes from: "Hugging Face" or "Ollama"
    link: str | None = None         # its page there
    description: str | None = None
    params: str | None = None       # its parameters: "27.3B"
    bytes: int | None = None        # its weights: the download, or what is on the disk
    context: int | None = None      # the longest context it takes, in tokens
    license: str | None = None
    downloads: int | None = None    # the Hub's last 30 days, Ollama's all time
    likes: int | None = None
    updated: str | None = None      # ISO date
    tags: list[str] = []            # vision, tools, thinking, MoE
    sizes: list[str] = []           # a GGUF repo's quants (listed with their sizes by searching `repo`); Ollama's tags
    repo: str | None = None         # the Hub repo
    points: list[list[int]] | None = None   # MiB by K tokens of context (config/memory.py), measured or from bytes
    measured: bool = False
    price: list[float] | None = None    # a hosted model's dollars per million tokens, in and out
    cost: str | None = None             # a price not by token, in words: "$40 per million characters"
    first_sound_ms: int | None = None   # a hosted speech model's median time to first sound, the last half hour


class Choice(BaseModel):
    value: str
    label: str
    hint: str | None = None
    icon: str | None = None     # a brand or kind the UI draws, such as an HA domain
    group: str | None = None
    disabled: bool = False      # listed for the record but not pickable, the hint says why
    searched: bool = False      # found by the server for the typed text, so the page shows it unfiltered
    image: str | None = None    # a picture's address (an extension's own list: a playlist's cover)
    facts: ModelFacts | None = None  # llm_models: what the model picker shows of it


class Options(BaseModel):
    name: str
    choices: list[Choice]
    source: str = ""            # where the list came from, or why it is empty
    ok: bool = True             # False when the source could not be reached
    served_by: str | None = None  # llm_models: the engine the Downloaded group was read for, if known


class BrainCheck(BaseModel):
    ok: bool
    text: str                   # "Works, answered in 640 ms", or why not ("Key refused (401)")
    ms: int | None = None


class HomeAssistantCheck(BaseModel):
    ok: bool
    detail: str = ""
    version: str | None = None
    location: str | None = None


def _secret(name: str | None) -> str:
    return os.environ.get(name, "") if name else ""


def _same_server(a: str | None, b: str | None) -> bool:
    """Whether two addresses reach one server: scheme, host and port."""
    try:
        pa, pb = urlparse(a or ""), urlparse(b or "")
        ports = {"http": 80, "https": 443}
        return bool(pa.hostname) and (pa.scheme, pa.hostname, pa.port or ports.get(pa.scheme)) == \
            (pb.scheme, pb.hostname, pb.port or ports.get(pb.scheme))
    except ValueError:                                                  # a port that is no number
        return False


def _key_for(env: str | None, saved: str | None, url: str) -> str:
    """A saved key, only for the server it was saved for. An option list may be asked about any address (an
    unsaved draft), and a GET can come from any web page the browser has open: an <img> pointed at
    /api/options/llm_models?base_url=<theirs> would otherwise hand them the key."""
    return _secret(env) if _same_server(saved, url) else ""


def speech_key(cfg: WinstonConfig, url: str, env: str | None = None) -> str:
    """The key for a speech server the Voice page tries before saving: the saved server's own, or a voice
    preset's (its address and key variable are this code's, not the request's). Any other address or variable
    gets none until saved, so a draft cannot send a secret elsewhere. With no variable named, the one that
    belongs to the address."""
    from winston.config.presets import presets
    known = [(cfg.tts.base_url, cfg.tts.api_key_env)] + [
        ((s := p.get("settings", {}).get("tts", {})).get("base_url"), s.get("api_key_env")) for p in presets("tts")]
    for u, e in known:
        if e and _same_server(u, url) and env in (None, e):
            return _secret(e)
    return ""


def _control_hosts(cfg: WinstonConfig, params: dict) -> Options:
    """Who can open the web UI, in his words; the field still takes a typed address."""
    return Options(name="control_hosts", choices=[Choice(value="127.0.0.1", label="Only his computer"),
                                                  Choice(value="0.0.0.0", label="Every device on your network")])


def _sounds(cfg: WinstonConfig, params: dict) -> Options:
    choices = [Choice(value="", label="None")]
    for base, token in ((repo_root() / "assets/sounds", "{repo}/assets/sounds"), (data_dir() / "sounds", "{data}/sounds")):
        for f in sorted(base.glob("*.wav")) if base.is_dir() else []:
            choices.append(Choice(value=f"{token}/{f.name}", label=f.stem.capitalize(),
                                  group="Bundled" if token.startswith("{repo}") else "Yours"))
    return Options(name="sounds", choices=choices, source="assets/sounds and the data directory's sounds/")


# Hub repos in onnx-asr's layout that the Parakeet adapter loads (docs/voices.md#hearing-engines)
HUB_PARAKEETS = [("FluidVoice-Labs/fluid-speech-pro-onnx", "Fluid Speech Pro (retrained Parakeet v3)")]


async def _stt_models(cfg: WinstonConfig, params: dict) -> Options:
    """A speech-to-text server's models (base_url, the draft's or the saved one), else onnx-asr's for Parakeet.
    A hosted one that lists what it hears with (OpenRouter's /audio/transcriptions/models) is grouped under its
    name; else the server's /models, as Running, since a hosted one lists its chat models there too."""
    saved = cfg.stt.base_url if cfg.stt.provider == "openai_transcription" else None
    if url := (params.get("base_url") or saved or "").rstrip("/"):
        headers = {"Authorization": f"Bearer {key}"} if (key := _key_for(cfg.stt.api_key_env, saved, url)) else {}
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT) as c:
                r = await c.get(url + "/audio/transcriptions/models", headers=headers)
                group = urlparse(url).hostname if r.is_success else "Running"
                if not r.is_success:
                    r = await c.get(url + "/models", headers=headers)
            r.raise_for_status()
            models = sorted((m for m in r.json().get("data", []) if m.get("id")), key=lambda m: m["id"])
            return Options(name="stt_models", source=url, choices=[
                Choice(value=m["id"], label=m.get("name") or m["id"], group=group) for m in models])
        except Exception as e:                                          # noqa: BLE001
            return Options(name="stt_models", source=f"Can't list the hearing server's models: {failure_words(e)}", ok=False,
                           choices=[Choice(value=cfg.stt.model, label=cfg.stt.model)])
    try:
        from onnx_asr.loader import AsrNames
        names = list(get_args(AsrNames))
    except Exception:                                                   # noqa: BLE001
        names = [cfg.stt.model]
    cache = hf_cache(None)
    cached = [p.name.lower() for p in cache.glob("models--*")] if cache.is_dir() else []
    choices = []
    for n in sorted(names, key=lambda n: ("parakeet" not in n, n)):
        stem = n.removeprefix("nemo-").removeprefix("onnx-community/").lower()
        here = any(stem in c for c in cached)
        choices.append(Choice(value=n, label=n, hint="downloaded" if here else None,
                              group="Parakeet" if "parakeet" in n else "Other"))
    # Parakeet fine-tunes on the Hub, kept as real files by the adapter (plugins/stt/parakeet.py: local_repo)
    for repo, label in HUB_PARAKEETS:
        here = (cache.parent / "onnx-asr" / repo.replace("/", "--") / "config.json").is_file()
        choices.insert(0, Choice(value=repo, label=label, hint="downloaded" if here else None, group="Parakeet"))
    if cfg.stt.model not in {c.value for c in choices}:                  # a repo typed into config.yaml
        choices.insert(0, Choice(value=cfg.stt.model, label=cfg.stt.model, group="Parakeet"))
    return Options(name="stt_models", choices=choices, source="onnx-asr")


HINT_ICONS = {"assistant": "assistant", "voice": "voice", "contact": "discord", "home_assistant": "homeassistant",
              "extension": "extension"}


def _hint_words(cfg: WinstonConfig, params: dict) -> Options:
    """The hint words Winston adds by himself (core/hints.py), grouped by where they come from: an
    extension's words under `extension:<id>`, with its name as the hint and its icon. Common words are
    left out, since the correction never touches them. `source` says what hearing does with the words, for the
    draft's hearing and Correct misheard names when given (`provider`, `fix`), else the saved ones."""
    from winston.config.registry import get as get_adapter
    from winston.core.hints import SOURCES, automatic, is_common
    try:
        takes = bool(getattr(get_adapter("stt", params.get("provider") or cfg.stt.provider), "supports_hints", False))
    except Exception:                                                   # noqa: BLE001
        takes = False
    fix = cfg.stt.fix_misspellings if params.get("fix") is None else params["fix"]
    note = ("Hearing is given these words before it listens." if takes else
            "" if fix else "Correct misheard names is off, so these names are not used.")
    host = params.get("extensions")
    seen: set[str] = set()
    choices = []
    for h in automatic(cfg):
        if h.word.lower() in seen or is_common(h.word):
            continue
        seen.add(h.word.lower())
        manifest = host.described.get(h.origin, {}).get("manifest", {}) if host and h.origin else {}
        choices.append(Choice(value=h.word, label=h.word, icon=manifest.get("icon") or HINT_ICONS[h.source],
                              hint=manifest.get("name") or h.origin or SOURCES[h.source],
                              group=f"extension:{h.origin}" if h.origin else h.source))
    return Options(name="hint_words", choices=choices, source=note)


# The brain's engines by what they load: llama.cpp and Ollama serve GGUF files, vLLM safetensors repos.
GGUF_ENGINES = {"llamacpp", "ollama"}
ENGINE_NAMES = {"llamacpp": "llama.cpp", "ollama": "Ollama", "vllm": "vLLM"}
# A GGUF file's quant: the last part of its name, after the model's name (Qwen3.8-27B-UD-Q4_K_S, x.Q4_K_M,
# huihui's UD-DW-Q4_K_S).
QUANT = re.compile(r"[-._]((?:(?:UD|DW)-)*(?:[IT]?Q\d+(?:_[A-Z0-9]+)*|B?F16|F32|MXFP4(?:_MOE)?))$", re.IGNORECASE)
SPLIT = re.compile(r"-\d{5}-of-(\d{5})$")                 # model-Q4_K_M-00001-of-00003.gguf is one quant
LLM_ARCH = ("ForCausalLM", "ForConditionalGeneration", "LMHeadModel")
# Speech models built on an LLM (a TTS on Qwen) have an LLM config; their model card says what they are.
PIPELINE = re.compile(r"^pipeline_tag:\s*[\"']?([\w-]+)", re.MULTILINE)
SPEECH = {"text-to-speech", "text-to-audio", "automatic-speech-recognition", "audio-to-audio", "audio-classification",
          "voice-activity-detection"}


def llm_engine(engine: dict | None) -> str | None:
    """Which server the brain's engine block runs, from its image, command or URL: "llamacpp", "vllm",
    "ollama", or None for a hosted API or a server this does not know."""
    if not engine:
        return None
    text = " ".join([str(engine.get("image") or ""), *map(str, engine.get("args") or []),
                     *map(str, engine.get("cmd") or []), str(engine.get("url") or "")]).lower()
    if any(k in text for k in ("llama.cpp", "llama-server", "llama_cpp")):
        return "llamacpp"
    if "vllm" in text:
        return "vllm"
    if "ollama" in text or ":11434" in text:
        return "ollama"
    return None


COPY = re.compile(r"-\d+k$")        # his copies' suffix: granite4.2:8b-16k


def ollama_copy(model: str, context: int = 16384) -> str:
    """The copy of an Ollama model he talks to: the same weights with llm.context. Ollama's OpenAI API cannot
    set the context per request, and gives cards under 24 GB 4K, less than his prompt."""
    return (model if ":" in model.rsplit("/", 1)[-1] else f"{model}:latest") + f"-{context // 1024}k"


def served_model(cfg: WinstonConfig) -> str:
    """The model name the brain's requests carry: llm.model, or its copy when Winston runs Ollama."""
    e = cfg.engine_at("llm")
    return ollama_copy(cfg.llm.model, cfg.llm.context) if e and e.enabled and llm_engine(e.model_dump()) == "ollama" \
        else cfg.llm.model


def hf_cache(engine: dict | None) -> Path:
    """The Hugging Face hub cache the engine reads: the host side of a container's huggingface volume,
    else HF_HOME, else the default."""
    for host, inside in ((engine or {}).get("volumes") or {}).items():
        if str(inside).rstrip("/").endswith("huggingface"):
            return Path(host).expanduser() / "hub"
    return Path(os.environ.get("HF_HOME") or Path.home() / ".cache/huggingface").expanduser() / "hub"


def _size(n: int) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{max(1, round(n / 1e6))} MB"


def _snapshot(repo: Path) -> Path | None:
    """The snapshot refs/main names, else the newest one."""
    ref = repo / "refs" / "main"
    if ref.is_file() and (snap := repo / "snapshots" / ref.read_text().strip()).is_dir():
        return snap
    snaps = sorted((repo / "snapshots").glob("*"), key=lambda p: p.stat().st_mtime) if (repo / "snapshots").is_dir() else []
    return snaps[-1] if snaps else None


def _bytes(files: list[Path]) -> int:
    """Size on disk of files that are really there (a snapshot links to blobs; a broken link is not)."""
    seen: set[Path] = set()
    total = 0
    for f in files:
        try:
            real = f.resolve(strict=True)
        except OSError:
            continue
        if real not in seen:
            seen.add(real)
            total += real.stat().st_size
    return total


def _is_llm(snap: Path) -> bool:
    try:
        arch = json.loads((snap / "config.json").read_text()).get("architectures") or []
    except Exception:                                                   # noqa: BLE001
        return False
    return any(str(a).endswith(LLM_ARCH) for a in arch)


def _speech(snap: Path) -> bool:
    try:
        with open(snap / "README.md", encoding="utf-8", errors="replace") as f:
            m = PIPELINE.search(f.read(4096))
    except OSError:
        return False
    return bool(m) and m.group(1) in SPEECH


def _complete(snap: Path) -> bool:
    """Every weight file is there: the shards the index names, and no link to a missing blob."""
    try:
        shards = set(json.loads((snap / "model.safetensors.index.json").read_text())["weight_map"].values())
    except Exception:                                                   # noqa: BLE001
        shards = set()
    return (all((snap / s).exists() for s in shards)
            and all(f.exists() for f in snap.rglob("*.safetensors")))


def downloaded(cache: Path) -> list[tuple[str, str, int]]:
    """Language models in the Hugging Face cache, no network: ("gguf", "repo:quant", bytes) for each
    quant present (split files as one), ("safetensors", "repo", bytes) for a repo with an LLM config.
    Speech models (no LLM config and no GGUF, or a model card that says speech) are left out."""
    out: list[tuple[str, str, int]] = []
    for repo in sorted(cache.glob("models--*")) if cache.is_dir() else []:
        name = repo.name.removeprefix("models--").replace("--", "/")
        if not (snap := _snapshot(repo)) or _speech(snap):
            continue
        quants: dict[str, list[Path]] = {}
        parts: dict[str, int] = {}             # how many files a split quant has; one when it is not split
        for f in snap.rglob("*.gguf"):
            split = SPLIT.search(f.name[:-5])
            stem = SPLIT.sub("", f.name[:-5])
            if "mmproj" in stem.lower():
                continue                       # a vision projector, not a model
            m = QUANT.search(stem)
            quant = m.group(1) if m else stem
            quants.setdefault(quant, []).append(f)
            parts[quant] = max(parts.get(quant, 1), int(split.group(1)) if split else 1)
        for quant, files in sorted(quants.items()):
            # A quant half downloaded (a split part missing, a link to no blob) is not on disk yet.
            if len(files) >= parts[quant] and all(f.exists() for f in files) and (size := _bytes(files)):
                out.append(("gguf", f"{name}:{quant}", size))
        if (not quants and any(snap.rglob("*.safetensors")) and _is_llm(snap) and _complete(snap)
                and (size := _bytes([f for f in snap.rglob("*") if f.is_file()]))):
            out.append(("safetensors", name, size))
    return out


# ponytail: a guess at what vLLM needs beside the weights (activations, CUDA graphs, a short context); the real
# need grows with --max-model-len (Granite 4.2 8B at 32K: 5 GB more), so a model that passes can still not fit.
VLLM_HEADROOM = 2e9


async def vllm_share(engine: dict | None) -> float | None:
    """Bytes of graphics memory vLLM may use: its --gpu-memory-utilization (vLLM's default 0.9) of the card,
    None when no single NVIDIA card answers."""
    from winston.api.app import gpu_status          # lazy: the app imports this module
    from winston.config.memory import vllm_share as share
    if not (gpu := await asyncio.to_thread(gpu_status)):
        return None
    return share((engine or {}).get("args")) * gpu.total_mb * 2 ** 20


def _fits(c: Choice, size: int, share: float | None) -> Choice:
    """The choice greyed, its hint saying why, when its weights leave vLLM no room for a context."""
    if share and size + VLLM_HEADROOM > share:
        c.disabled = True
        c.hint = f"{_size(size)}, too big for the {_size(share)} of graphics memory vLLM may use, with its context"
    return c


def _downloaded_choices(kind: str, cache: Path, share: float | None = None) -> list[Choice]:
    ok, greyed = [], []
    for fmt, value, size in downloaded(cache):
        serves = (fmt == "gguf") == (kind in GGUF_ENGINES)
        facts = ModelFacts(bytes=size)
        if not serves:
            only = "vLLM only" if fmt == "safetensors" else "llama.cpp or Ollama"
            greyed.append(Choice(value=value, label=value, hint=f"{_size(size)}, {only}", group="Downloaded",
                                 disabled=True, facts=facts))
        elif kind == "ollama":
            # Ollama keeps its own store: it pulls the same file again from the Hub under hf.co/.
            ok.append(Choice(value=f"hf.co/{value}", label=value, hint=f"{_size(size)}, Ollama pulls its own copy",
                             group="Downloaded", facts=facts))
        else:
            c = _fits(Choice(value=value, label=value, hint=_size(size), group="Downloaded", facts=facts), size, share)
            (greyed if c.disabled else ok).append(c)
    return ok + greyed


async def _llm_models(cfg: WinstonConfig, params: dict) -> Options:
    """What the brain's server serves now (Running), what the engine could load from the Hugging
    Face cache without a download (Downloaded), and the presets' models for that engine (Suggested), so a
    stopped engine with nothing downloaded still offers a pick. `engine` is the draft engine block as JSON,
    else the saved one. `served_by` names the engine the downloads were read for; None when the engine is
    hosted or unknown, so nothing can be said about downloads."""
    url = (params.get("base_url") or cfg.llm.base_url).rstrip("/")
    try:
        engine = json.loads(params["engine"]) if params.get("engine") else None
    except ValueError:
        engine = None
    if not isinstance(engine, dict):
        engine = None
    elif not isinstance(engine.get("volumes") or {}, dict):
        engine = {**engine, "volumes": {}}
    saved = cfg.engine_at("llm").model_dump() if "llm" in cfg.engines else None
    if engine is None:
        engine = saved
    elif engine.get("driver") == "external" and not engine.get("url"):
        engine = {**engine, "url": server_root(url)}          # a server on your network: the address on the card
    kind = llm_engine(engine)
    # The folder read is the saved engine's, never one a request names: a GET must not list host paths.
    cache = hf_cache(saved)
    share = await vllm_share(engine) if kind == "vllm" else None
    local = _downloaded_choices(kind, cache, share) if kind else []
    sizes = {c.value: c for c in local if not c.disabled}
    key = _key_for(cfg.llm.api_key_env, cfg.llm.base_url, url)
    # Claude's API (saved, or the draft's address) takes its key in its own header, and lists 20 models a page.
    claude = cfg.llm.provider == "anthropic" or urlparse(url).hostname == "api.anthropic.com"
    headers = ({"x-api-key": key, "anthropic-version": "2023-06-01"} if claude else
               {"Authorization": f"Bearer {key}"}) if key else {}
    running: list[Choice] = []
    pulled: dict[str, dict] = {}            # Ollama's models with their size and parameters
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as c:
            r = await c.get(url + "/models", headers=headers, params={"limit": 1000} if claude else None)
            if kind == "ollama":
                pulled = {t["name"]: t for t in (await c.get(server_root(url) + "/api/tags")).json().get("models") or []}
        r.raise_for_status()
        running = sorted((_served(m, sizes.get(i), pulled, urlparse(url).hostname) for m in r.json().get("data", [])
                          if (i := m.get("id")) and not (kind == "ollama" and COPY.search(i))),   # his copies, not a pick
                         key=lambda c: (c.disabled, c.value))
        source, ok = url, True
    except Exception as e:                                              # noqa: BLE001
        source, ok = f"Can't list the brain's models: {failure_words(e)}", False
    here = {c.value for c in running}
    choices = running + [c for c in local if c.value not in here]
    have = {c.value for c in choices}
    for p in LLM:
        m = p["settings"]["llm"]["model"]
        if kind and llm_engine(p.get("engine")) == kind and m not in have:
            have.add(m)                     # llama.cpp's NVIDIA and AMD presets name the same model
            choices.append(Choice(value=m, label=m, hint="not downloaded yet", group="Suggested"))
    if kind and ok:
        source += f"; {ENGINE_NAMES[kind]} models in {cache}"
    if kind:
        have = {c.value for c in choices}
        choices += [c for c in await _find(kind, (params.get("q") or "").strip(), params.get("model") or cfg.llm.model, share)
                    if c.value not in have]
        await _add_facts(kind, choices, pulled)
    return Options(name="llm_models", source=source, choices=choices, ok=ok, served_by=kind)


def _price(p: dict) -> list[float] | None:
    """A provider's price per token (OpenRouter's, as text) as dollars per million tokens, in and out; nothing
    when it varies (-1)."""
    try:
        i, o = float(p["prompt"]) * 1e6, float(p["completion"]) * 1e6
    except (KeyError, TypeError, ValueError):
        return None
    return None if i < 0 or o < 0 else [round(i, 6), round(o, 6)]


def _served(m: dict, local: Choice | None, pulled: dict[str, dict], host: str | None) -> Choice:
    """One model a brain's server lists, as downloaded here if it is, else with what the server says of it.
    OpenRouter says the most: price, context, what it takes in, whether it thinks and whether it takes tools.
    One that does not is greyed, as he acts through tools. A server that prices its models (a hosted one)
    groups them under its name; a server that does not, as Running."""
    i, takes = m["id"], m.get("supported_parameters")
    no_tools = isinstance(takes, list) and "tools" not in takes
    images = "image" in ((m.get("architecture") or {}).get("input_modalities") or [])
    facts = local.facts if local else ModelFacts(
        bytes=pulled.get(i, {}).get("size"), description=m.get("description") or None, context=m.get("context_length"),
        tags=[t for t, on in (("vision", images), ("thinking", "reasoning" in (takes or []))) if on],
        price=_price(m.get("pricing") or {}))
    return Choice(value=i, label=i, facts=facts, disabled=no_tools, group=host if "pricing" in m else "Running",
                  hint="can't use actions" if no_tools else local.hint if local else None)


async def _add_facts(kind: str, choices: list[Choice], pulled: dict[str, dict]) -> None:
    """Fills in what the model picker shows: the Hub's or Ollama's facts for the models listed by name (those
    found by a search have theirs), and each model's memory by context, measured or estimated from its weights.
    vLLM takes its share of the card whatever the model, so its models have none."""
    from winston.config import memory as vram
    named = [c for c in choices if not c.searched]
    found = await asyncio.gather(*(_facts(kind, c.value, c.facts and c.facts.bytes, c.group == "Downloaded")
                                   for c in named))
    for c, f in zip(named, found, strict=True):
        if (t := pulled.get(c.value)) and f:
            f.bytes, f.params = f.bytes or t.get("size"), f.params or (t.get("details") or {}).get("parameter_size")
        c.facts = f
    if kind == "vllm":
        return
    table = vram.BRAINS_CPU if (await asyncio.to_thread(vram.here)).kind == "ram" else vram.BRAINS
    for c in choices:
        if c.facts and (points := table.get(c.value) or (vram.estimate(c.facts.bytes) if c.facts.bytes else None)):
            c.facts.points, c.facts.measured = [list(p) for p in points], c.value in table


# A model page pasted for its name: huggingface.co/<repo>/..., hf.co/<repo>, ollama.com/library/<name>.
LINK = re.compile(r"^(?:https?://)?(?:www\.)?(?:(?:huggingface|hf)\.co/(?P<repo>[\w.-]+/[\w.-]+)"
                  r"|ollama\.com/(?:library/)?(?P<ollama>[\w.-]+(?:/[\w.-]+)?))", re.IGNORECASE)
REPO = re.compile(r"^[\w.-]+/[\w.-]+$")
# The size a GGUF search result is offered at: the usual 4-bit one, else the first there is.
FOUR_BIT = ("Q4_K_M", "UD-Q4_K_XL", "Q4_K_S", "UD-Q4_K_S", "IQ4_XS", "Q4_0")
OLLAMA_SEARCH = "https://ollama.com/search"
OLLAMA_REGISTRY = "registry.ollama.ai"


def _quants(files) -> list[str]:
    """The quants among a GGUF repo's file names, split files as one, vision projectors left out."""
    out = set()
    for f in files:
        name = Path(f).name
        if name.endswith(".gguf") and "mmproj" not in name.lower() and (m := QUANT.search(SPLIT.sub("", name[:-5]))):
            out.add(m.group(1))
    return sorted(out)


def _params(n: int | None) -> str | None:
    """ "27.3B", "270M"."""
    return None if not n else f"{n / 1e9:.1f}B".replace(".0B", "B") if n >= 1e9 else f"{round(n / 1e6)}M"


def _hub_facts(repo: str, info: dict, size: int | None = None, quants: list[str] | None = None) -> ModelFacts:
    """A Hub repo's facts from its model API answer (engines.install.repo_info, or a search's row), its weights'
    `size` when the caller knows it."""
    card = info.get("cardData") or {}
    base = card.get("base_model")
    base = (base[0] if base else None) if isinstance(base, list) else base
    words = {str(t).lower() for t in [*(info.get("tags") or []), *(card.get("tags") or []),
                                      info.get("pipeline_tag") or card.get("pipeline_tag") or ""]}
    tags = [t for t, w in (("vision", {"vision", "image-text-to-text", "multimodal"}), ("MoE", {"moe"})) if words & w]
    gguf = info.get("gguf") or {}
    return ModelFacts(source="Hugging Face", link=f"https://huggingface.co/{repo}",
                      description=f"Made from {base}" if base and base != repo else None,
                      params=_params(gguf.get("total") or (info.get("safetensors") or {}).get("total")), bytes=size,
                      context=gguf.get("context_length"), license=card.get("license"), downloads=info.get("downloads"),
                      likes=info.get("likes"), updated=info.get("lastModified"), tags=tags, sizes=quants or [],
                      repo=repo)


async def _info(repo: str) -> dict | None:
    """The Hub's answer for a repo, None offline or for no such repo."""
    from winston.engines.install import repo_info
    try:
        return await asyncio.wait_for(repo_info(repo), TIMEOUT)
    except Exception:                                                   # noqa: BLE001
        return None


def _top_weights(files: dict[str, int]) -> int:
    """Bytes of a safetensors repo's weights: its top-level shards, a consolidated copy of the same weights left
    out."""
    top = {f: n for f, n in files.items() if "/" not in f and f.endswith(".safetensors")}
    return sum(({f: n for f, n in top.items() if not f.startswith("consolidated")} or top).values())


async def _facts(kind: str, value: str, size: int | None = None, hub: bool = False) -> ModelFacts | None:
    """What the picker shows of a model listed by name: a Hub repo's facts (a quant's size from the Hub when the
    disk's is not given), an Ollama library name's page; None for a name neither knows. `hub`: from the Hub
    whatever the engine (a download Ollama cannot load is listed by its repo, not as hf.co/)."""
    from winston.engines.install import _gguf, info_files
    name = value.removeprefix("hf.co/")
    repo, _, quant = name.partition(":")
    if (hub or name != value or kind != "ollama") and REPO.match(repo):
        info = await _info(repo) or {}
        files = info_files(info)
        if not size and files:
            size = sum(files[f] for f in _gguf(list(files), quant)) if quant else _top_weights(files)
        return _hub_facts(repo, info, size or None, _quants(files))
    if kind == "ollama" and repo:
        return ModelFacts(source="Ollama", link=f"https://ollama.com/{'' if '/' in repo else 'library/'}{repo}",
                          bytes=size)
    return None


def _gguf_value(kind: str, repo: str, quant: str) -> str:
    return f"hf.co/{repo}:{quant}" if kind == "ollama" else f"{repo}:{quant}"     # Ollama pulls from the Hub so


async def _sizes(kind: str, repo: str, group: str, skip: str = "") -> list[Choice]:
    """Every quant of one GGUF repo with its size, from the Hub."""
    from winston.engines.install import _gguf, info_files
    if not (info := await _info(repo)):
        return []                                                       # offline, or no such repo
    files = info_files(info)
    quants = _quants(files)
    sizes = {q: sum(files[f] for f in _gguf(list(files), q)) for q in quants}
    return [Choice(value=v, label=f"{repo}:{q}", group=group, searched=True, hint=_size(n),
                   facts=_hub_facts(repo, info, n))          # no sizes of its own: they are the list
            for q, n in sorted(sizes.items(), key=lambda x: x[1]) if (v := _gguf_value(kind, repo, q)) != skip]


async def _find(kind: str, q: str, model: str, share: float | None = None) -> list[Choice]:
    """Models this engine can download, found as you type: the Hub's GGUF repos for llama.cpp and Ollama (each
    at its 4-bit quant) and Ollama's library, or the Hub's safetensors repos for vLLM. A repo named exactly, by
    its name or a pasted link, lists every quant with its size, as does the GGUF repo picked now ("Other sizes").
    A safetensors repo shows its weights' size, greyed when vLLM's share of the card (`share`) cannot hold it."""
    link = LINK.match(q)
    if link and link["ollama"]:
        return [Choice(value=link["ollama"], label=link["ollama"], group="Ollama library", searched=True)]
    named = q.removeprefix("hf.co/").partition(":")[0]
    repo = link["repo"] if link else named if REPO.match(named) else ""
    if kind not in GGUF_ENGINES:
        if repo:
            info = await _info(repo) or {}
            n = _top_weights(_files(info))
            return [_fits(Choice(value=repo, label=repo, group="Hugging Face", searched=True,
                                 hint=_size(n) if n else None, facts=_hub_facts(repo, info, n or None)), n, share)]
        return await _hub(kind, q, share) if len(q) >= 2 else []
    if repo:
        return await _sizes(kind, repo, f"Sizes of {repo}") or await _hub(kind, repo)
    if len(q) < 2:
        picked = model.removeprefix("hf.co/").partition(":")[0]
        return await _sizes(kind, picked, "Other sizes of this model", skip=model) if REPO.match(picked) else []
    found = await asyncio.gather(_hub(kind, q), _ollama_library(q) if kind == "ollama" else asyncio.sleep(0, []))
    return found[1] + found[0]


def _files(info: dict) -> dict[str, int]:
    from winston.engines.install import info_files
    return info_files(info)


async def _hub(kind: str, q: str, share: float | None = None) -> list[Choice]:
    """The Hub's most downloaded repos matching every word, in the format the engine loads."""
    from huggingface_hub import constants
    from huggingface_hub.utils import build_hf_headers
    params = {"search": q, "filter": "gguf" if kind in GGUF_ENGINES else "safetensors", "sort": "downloads",
              "limit": 12, "expand[]": ["siblings", "downloads", "tags"]}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as c:
            r = await c.get(f"{constants.ENDPOINT}/api/models", params=params, headers=build_hf_headers())
        models = r.raise_for_status().json()
    except Exception:                                                   # noqa: BLE001  (offline: typing still works)
        return []
    models = [m for m in models if "mlx" not in (m.get("tags") or [])]     # Apple's format, which no engine here loads
    if kind not in GGUF_ENGINES:
        infos = await asyncio.gather(*(_info(m["id"]) for m in models))
        out = []
        for m, info in zip(models, infos, strict=True):
            n = _top_weights(_files(info or {}))
            out.append(_fits(Choice(value=m["id"], label=m["id"], group="Hugging Face", searched=True,
                                    hint=", ".join([_size(n)] * bool(n) + [_count(m.get("downloads") or 0)]),
                                    facts=_hub_facts(m["id"], info or m, n or None)), n, share))
        return out
    from winston.engines.install import _gguf
    hits = [(m, quants) for m in models if (quants := _quants(s["rfilename"] for s in m.get("siblings") or []))]
    out = []
    for (m, quants), info in zip(hits, await asyncio.gather(*(_info(m["id"]) for m, _ in hits)), strict=True):
        repo, downloads = m["id"], _count(m.get("downloads") or 0)
        q4 = next((x for x in FOUR_BIT if x in quants), quants[0])
        files = _files(info or {})
        out.append(Choice(value=_gguf_value(kind, repo, q4), label=f"{repo}:{q4}", group="Hugging Face",
                          hint=f"{downloads}, {len(quants)} size{'s' * (len(quants) > 1)}", searched=True,
                          facts=_hub_facts(repo, info or m, sum(files[f] for f in _gguf(list(files), q4)) or None,
                                           quants)))
    return out


def _count(n: int) -> str:
    """ "2.3M downloads", "41k downloads", "12 downloads"."""
    return f"{n / 1e6:.1f}M downloads" if n >= 1e6 else f"{n // 1000}k downloads" if n >= 1000 else f"{n} downloads"


async def _ollama_library(q: str) -> list[Choice]:
    """Ollama's library: its search page's links, as it has no search API, with what each result says of itself
    and the size of its latest from Ollama's registry."""
    # ponytail: reads the page's /library/<name> links; if the page changes this finds nothing, the Hub still does.
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True) as c:
            r = await c.get(OLLAMA_SEARCH, params={"q": q})
        text = r.raise_for_status().text
    except Exception:                                                   # noqa: BLE001
        return []
    names = list(dict.fromkeys(re.findall(r'href="/library/([\w.-]+)"', text)))[:8]
    blocks = {m[1]: m[0] for m in re.finditer(r'<li\b.*?href="/library/([\w.-]+)".*?</li>', text, re.DOTALL)}
    from winston.engines.install import _manifest_size
    sizes = await asyncio.gather(*(asyncio.wait_for(_manifest_size(OLLAMA_REGISTRY, f"library/{n}", "latest", "ollama"),
                                                    TIMEOUT) for n in names), return_exceptions=True)
    return [Choice(value=n, label=n, group="Ollama library", searched=True,
                   facts=_ollama_facts(n, blocks.get(n, ""), s if isinstance(s, int) else None))
            for n, s in zip(names, sizes, strict=True)]


def _ollama_facts(name: str, block: str, size: int | None) -> ModelFacts:
    """A library model's facts from its search result: description, pulls, last update, what it does besides
    text (tools, vision, thinking) and its sizes (Ollama's tags)."""
    desc = re.search(r'<p class="[^"]*line-clamp[^"]*">\s*([^<]+?)\s*</p>', block)
    pulls = re.search(r'title="([\d,]+) downloads"', block)
    when = re.search(r'title="Updated ([^"]+)"', block)
    chips = re.findall(r'<span\s+class="inline-flex items-center rounded-md[^"]*">\s*([^<]+?)\s*</span', block)
    sizes = [c for c in chips if re.fullmatch(r"[a-z]?[\d.x]+[bm]", c)]
    try:
        updated = datetime.strptime(when[1], "%B %d, %Y").date().isoformat() if when else None
    except ValueError:
        updated = None
    return ModelFacts(source="Ollama", link=f"https://ollama.com/library/{name}", bytes=size, updated=updated,
                      description=html.unescape(desc[1]) if desc else None,
                      downloads=int(pulls[1].replace(",", "")) if pulls else None,
                      tags=[c for c in chips if c not in sizes], sizes=sizes)


async def _speech_get(cfg: WinstonConfig, path: str, params: dict):
    """GET a path under the speech server's API address (the draft's or the saved one), with its key if set."""
    url = (params.get("base_url") or cfg.tts.base_url).rstrip("/")
    key = speech_key(cfg, url, params.get("api_key_env"))
    async with httpx.AsyncClient(timeout=TIMEOUT) as c:
        r = await c.get(url + path, headers={"Authorization": f"Bearer {key}"} if key else None)
    r.raise_for_status()
    return r.json()


def _dollars(x: float) -> str:
    """ "$40", "$0.15", "$0.0023"."""
    return f"${x:,.2f}".removesuffix(".00") if x >= 0.01 else f"${x:.2g}"


def _speech_cost(p: dict) -> str | None:
    """A hosted speech model's price in words, from OpenRouter's per-unit prices: by character of text when only
    the text is priced, by second of speech when only the speech is (Seed Audio), else by token (Gemini)."""
    try:
        i, o = float(p.get("prompt") or 0), float(p.get("completion") or 0)
    except (TypeError, ValueError):
        return None
    if i < 0 or o < 0:
        return None
    if i == o == 0:
        return "Free"
    if not o:
        return f"{_dollars(i * 1e6)} per million characters"
    if not i:
        return f"{_dollars(o * 60)} per minute of speech"
    return f"{_dollars(i * 1e6)} in, {_dollars(o * 1e6)} out per million tokens"


# A speech model's endpoint as OpenRouter describes it (price, live latency), by API address and model, with
# when it was read: kept ten minutes, as the latency is the last half hour's.
_endpoints: dict[tuple[str, str], tuple[float, dict | None]] = {}
ENDPOINT_SECS = 600


async def _speech_endpoints(cfg: WinstonConfig, params: dict, ids: list[str]) -> dict[str, dict | None]:
    """Each model's first endpoint from <API address>/models/<id>/endpoints, where the server has that
    (OpenRouter); None where it does not."""
    url = (params.get("base_url") or cfg.tts.base_url).rstrip("/")
    key = speech_key(cfg, url, params.get("api_key_env"))
    now = time.monotonic()
    stale = [i for i in ids if now - _endpoints.get((url, i), (-ENDPOINT_SECS, None))[0] >= ENDPOINT_SECS]

    async def read(c: httpx.AsyncClient, i: str):
        try:
            r = await c.get(f"{url}/models/{i}/endpoints")
            r.raise_for_status()
            _endpoints[(url, i)] = (now, (r.json()["data"]["endpoints"] or [None])[0])
        except Exception:                                               # noqa: BLE001
            _endpoints[(url, i)] = (now, None)
    if stale:
        async with httpx.AsyncClient(timeout=TIMEOUT, headers={"Authorization": f"Bearer {key}"} if key else None) as c:
            await asyncio.gather(*(read(c, i) for i in stale))
    return {i: _endpoints[(url, i)][1] for i in ids}


def _first_sound_ms(e: dict) -> int | None:
    """OpenRouter's median time to first sound over the last half hour, when anyone used the model in it."""
    p50 = ((((e.get("perf_last_30m_by_workload") or {}).get("tts") or {}).get("latency")) or {}).get("p50")
    return round(p50) if isinstance(p50, int | float) else None


async def _tts_models(cfg: WinstonConfig, params: dict) -> Options:
    """A hosted voice's models, for the model picker: how many voices each has, whether it clones a clip, and
    where the server says (OpenRouter) its price and how soon it starts. OpenRouter lists them at
    /audio/speech/models; a server that does not leaves the field a text box."""
    try:
        models = [m for m in (await _speech_get(cfg, "/audio/speech/models", params))["data"] if m.get("id")]
    except Exception as e:                                              # noqa: BLE001
        return Options(name="tts_models", choices=[], ok=False,
                       source=f"Can't list the speech server's models: {failure_words(e)}")
    url = params.get("base_url") or cfg.tts.base_url
    ends = await _speech_endpoints(cfg, params, [m["id"] for m in models])
    choices = []
    for m in models:
        n, e = len(speech.voices(m)), ends[m["id"]] or {}
        choices.append(Choice(
            value=m["id"], label=m["id"], group=urlparse(url).hostname, hint=f"{n} voices" if n else None,
            facts=ModelFacts(description=m.get("description") or None, tags=["clones"] if speech.clones(m) else [],
                             cost=_speech_cost(e.get("pricing") or {}) if e else None,
                             first_sound_ms=_first_sound_ms(e) if e else None)))
    return Options(name="tts_models", choices=choices, source=url)


def _voice_label(v: str) -> tuple[str, str | None]:
    """A provider's voice name as a label and a group: "en-US-Harper:MAI-Voice-2.1" is Harper under en-US,
    "george" is George, "Zephyr" stays."""
    name = v.split(":", 1)[0]
    if m := re.fullmatch(r"([a-z]{2,3}-[A-Z]{2})-(.+)", name):
        return m[2], m[1]
    return (name.capitalize() if name.islower() else name), None


def _clips() -> list[tuple[str, str, str]]:
    """The clips in voices/ that are voices, as (name, folder, file name): a friend's clone and its consent
    recording are not among them (a clone is listed by the friend's name, a consent recording never)."""
    voices = data_dir() / "voices"
    cloned = {c.voice for c in clones()}
    out = []
    for wav in sorted(voices.rglob("*.wav")) if voices.is_dir() else []:
        rel = wav.relative_to(voices).with_suffix("").as_posix()
        if rel in cloned or (rel.startswith(speech.FRIENDS) and rel.endswith(".consent")):
            continue
        folder, _, stem = rel.rpartition("/")
        out.append((rel, folder, stem))
    return out


def _hosted_voices(info: dict, model: str, url: str) -> Options:
    """A hosted model's voices: its own (grouped by language where the name says it), its default when it names
    none, and when it clones, the clips here, each sent with every line. A friend's clone is shown but not
    offered: their consent was to cloning on this computer."""
    names = speech.voices(info)
    choices = [] if names else [Choice(value=speech.DEFAULT, label="The model's own voice")]
    for v in names:
        label, group = _voice_label(v)
        choices.append(Choice(value=v, label=label, group=group))
    if speech.clones(info):
        clone_group = "Cloned from your clips"
        choices += [Choice(value=rel, label=f"{folder}/{stem}" if folder else stem, group=clone_group,
                           hint="sent with each line") for rel, folder, stem in _clips()]
        choices += [Choice(value=c.voice, label=c.name, group=clone_group, disabled=True,
                           hint="a friend's voice stays on this computer") for c in clones()]
    return Options(name="voices", source=f"{model} at {url}", choices=choices)


async def _voices(cfg: WinstonConfig, params: dict) -> Options:
    url = (params.get("base_url") or cfg.tts.base_url).rstrip("/").removesuffix("/v1")
    local = speech.is_local(url)
    health: dict = {}
    trouble = None
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as c:
            r = await c.get(url + "/health")
        health = r.json() if r.status_code == 200 else {}
    except Exception as e:                                              # noqa: BLE001
        trouble = f"Can't reach the voice server: {failure_words(e)}"
    if not local and not trouble and not health:
        # A hosted voice: what the provider says of the model. A clip here is a voice there only to clone.
        model = params.get("model") or cfg.tts.model
        try:
            info = await _speech_get(cfg, f"/audio/speech/models/{model}", params)
        except Exception:                                               # noqa: BLE001
            info = None
        if isinstance(info, dict) and info.get("id"):
            return _hosted_voices(info, model, url)
    default = health.get("default_voice") if local else None
    voices = data_dir() / "voices"
    cloned = {c.voice: c for c in clones()}
    # A clip in a folder is listed by its file name under the folder's name.
    choices = [Choice(value=rel, label=stem, group=folder or "Your clips", hint="server default" if rel == default else None)
               for rel, folder, stem in _clips()]
    for v, c in cloned.items():
        choices.append(Choice(value=v, label=c.name, group="Your voices",
                              hint="server default" if v == default else None))
    if local:
        # Local servers map OpenAI's voice names to their default clip.
        builtin = health.get("builtin_voices", [])
        name = cloned[default].name if default in cloned else \
            default.capitalize() if default in builtin else default and default.rpartition("/")[2]
        choices.insert(0, Choice(value=speech.DEFAULT, label=f"Server default: {name}" if name else "Server default"))
    for v in health.get("builtin_voices", []):
        choices.append(Choice(value=v, label=v.capitalize(), group="Built in",
                              hint="server default" if v == default else None))
    return Options(name="voices", choices=choices, source=trouble or f"{voices} and {url}", ok=trouble is None)


def _ha(cfg: WinstonConfig):
    """The Home Assistant settings, or None when there are none or they are switched off."""
    return cfg.providers.ha


def _ha_off(cfg: WinstonConfig) -> bool:
    return cfg.providers.home_assistant is not None and cfg.providers.ha is None


def _ha_unset(cfg: WinstonConfig) -> str:
    return "Home Assistant is switched off" if _ha_off(cfg) else "Connect Home Assistant on its page first."


class HAUnset(Exception):
    """Home Assistant is switched off or not set up; the text says which."""


def _ha_trouble(e: Exception) -> str:
    """Why a Home Assistant list could not be read, as what to do about it."""
    if isinstance(e, HAUnset):
        return str(e)
    if str(e).endswith(" is not set"):                                  # HomeAssistant(): no token
        return "Paste the access token on the Home Assistant page first."
    if str(e) == "Token rejected":
        return "Home Assistant refused the access token. Make a new one and paste it on the Home Assistant page."
    return f"Can't reach Home Assistant: {failure_words(e)}"


async def _ha_states(cfg: WinstonConfig, params: dict) -> tuple[list[dict], str]:
    # Switched off, the saved URL is not used; a URL the UI passes for a draft still is.
    url = params.get("base_url") or (cfg.providers.ha.url if _ha(cfg) else "")
    if not url:
        raise HAUnset(_ha_unset(cfg))
    saved = cfg.providers.home_assistant
    if not _same_server(saved.url if saved else None, url):            # the saved token is for that one only
        raise HAUnset("Save the new address first: his token goes only to the Home Assistant it was made for.")
    ha = HomeAssistant(cfg, url)
    states = await ha.get("/api/states")
    if not isinstance(states, list) or not all(isinstance(s, dict) and isinstance(s.get("entity_id"), str)
                                               for s in states):
        raise HAUnset(f"{ha.url} answers, but not as Home Assistant does. Check the address.")
    return states, ha.url


async def _ha_entities(cfg: WinstonConfig, params: dict) -> Options:
    domains = {d for d in (params.get("domain") or "").split(",") if d}
    try:
        states, url = await _ha_states(cfg, params)
    except Exception as e:                                              # noqa: BLE001
        return Options(name="ha_entities", choices=[], source=_ha_trouble(e), ok=False)
    choices = []
    for s in sorted(states, key=lambda s: s["entity_id"]):
        domain = s["entity_id"].split(".")[0]
        if domains and domain not in domains:
            continue
        choices.append(Choice(value=s["entity_id"], label=s.get("attributes", {}).get("friendly_name") or s["entity_id"],
                              hint=state_text(s) or "", icon=domain, group=domain))
    return Options(name="ha_entities", choices=choices, source=url)


async def _ha_restore(cfg: WinstonConfig, params: dict) -> Options:
    """What a stopped script puts back (ExposedEntity.restore): what it touched, nothing, or a scene or a script."""
    fixed = [Choice(value="touched", label="What it changed, as it was before", icon="history"),
             Choice(value="none", label="Nothing", icon="ban")]
    got = await _ha_entities(cfg, {**params, "domain": "scene,script"})
    return Options(name="ha_restore", choices=fixed + got.choices, source=got.source, ok=got.ok)


def _ha_slug(name: str) -> str:
    """Home Assistant's slugify: "Galaxy S24" is "galaxy_s24", as in the companion app's notify service."""
    return re.sub(r"[^a-z0-9]+", "_", ascii_letters(name).lower()).strip("_")


async def _ha_notify(cfg: WinstonConfig, params: dict) -> Options:
    """Home Assistant's notify services (the companion app's is the phone), from its service list. A phone is
    named as its device is in Home Assistant ("Galaxy S24") when the token may read the device registry, else
    by its service's name in words."""
    ha = _ha(cfg)
    if ha is None:
        return Options(name="ha_notify", choices=[], source=_ha_unset(cfg), ok=False)
    try:
        listing = await HomeAssistant(cfg).get("/api/services")
    except Exception as e:                                              # noqa: BLE001
        return Options(name="ha_notify", choices=[], source=_ha_trouble(e), ok=False)
    try:
        devices, _ = await HomeAssistant(cfg).devices()
    except Exception:                                                   # noqa: BLE001  (not an admin token)
        devices = []
    # The app's service is named after the device as it registered (`name`); a rename in HA is `name_by_user`.
    phones = {f"mobile_app_{_ha_slug(d['name'])}": d.get("name_by_user") or d["name"] for d in devices
              if d.get("name") and any(i[0] == "mobile_app" for i in d.get("identifiers") or [])}
    # Home Assistant's own notifications panel is no way to reach a person.
    names = sorted(s for d in listing if d.get("domain") == "notify" for s in d.get("services", {})
                   if s != "persistent_notification")
    return Options(name="ha_notify", source=ha.url, choices=[
        Choice(value=f"notify.{n}", label=phones.get(n) or n.removeprefix("mobile_app_").replace("_", " ").capitalize(),
               hint=f"notify.{n}", icon="phone" if n.startswith("mobile_app_") else "notify") for n in names])


# Domains as a person names them where the id in words is not that, as the Home Assistant page (kindName) does.
DOMAIN_NAMES = {"person": "People", "todo": "To-do lists", "zone": "Zones"}


async def _ha_domains(cfg: WinstonConfig, params: dict) -> Options:
    try:
        states, url = await _ha_states(cfg, params)
    except Exception as e:                                              # noqa: BLE001
        return Options(name="ha_domains", choices=[], source=_ha_trouble(e), ok=False)
    counts = Counter(s["entity_id"].split(".")[0] for s in states)
    return Options(name="ha_domains", source=url,
                   choices=[Choice(value=d, label=DOMAIN_NAMES.get(d) or d.replace("_", " ").capitalize(),
                                   hint=str(n), icon=d) for d, n in sorted(counts.items())])


async def _ha_areas(cfg: WinstonConfig, params: dict) -> Options:
    """Home Assistant's areas, from its registry (needs an admin token), with how many exposed entities each has."""
    ha = _ha(cfg)
    if ha is None:
        return Options(name="ha_areas", choices=[], ok=False, source=_ha_unset(cfg))
    try:
        snap = await HomeAssistant(cfg).snapshot()
    except Exception as e:                                              # noqa: BLE001
        return Options(name="ha_areas", choices=[], source=_ha_trouble(e), ok=False)
    if snap.registry is None:
        return Options(name="ha_areas", choices=[], source="Needs an administrator's token to read rooms.", ok=False)
    exposed = Counter(aid for eid in snap.exposed or () if (aid := snap.area(eid)[0]))
    return Options(name="ha_areas", source=ha.url, choices=[
        Choice(value=name, label=name, hint=f"{exposed[aid]} exposed")
        for aid, name in sorted(snap.areas.items(), key=lambda a: a[1].casefold())])


DISCORD_API = "https://discord.com/api/v10"
DISCORD_TIMEOUT = 3
REFUSED = "Discord refused the bot token. Reset it in the Developer Portal and paste it again."


def _discord_user_choice(u: dict, nick: str | None = None, group: str | None = None) -> Choice:
    username = u.get("username") or u.get("id", "")
    return Choice(value=str(u.get("id", "")), label=nick or u.get("global_name") or username, hint=username,
                  icon="discord", group=group)


async def _discord_users(cfg: WinstonConfig, params: dict) -> Options:
    """People the bot shares a server with (needs Server Members Intent), or with q a user id looked up alone.
    Every failure is a reason in `source`, never an error: the field still takes a pasted id."""
    name = "discord_users"
    env = cfg.channels.discord.token_env
    if not (token := _secret(env).strip()):
        return Options(name=name, choices=[], ok=False, source="Paste the bot token first, so Discord can list people.")
    headers = {"Authorization": f"Bot {token}"}
    q = (params.get("q") or "").strip()
    try:
        async with httpx.AsyncClient(base_url=DISCORD_API, timeout=DISCORD_TIMEOUT, headers=headers) as c:
            if q:
                if not (q.isascii() and q.isdigit()):
                    return Options(name=name, choices=[], ok=False,
                                   source="A Discord user ID is a number. Copy it from their profile.")
                r = await c.get(f"/users/{q}")
                if r.status_code == 404:
                    return Options(name=name, choices=[], ok=False,
                                   source=f"Discord knows no user {q}. Copy the id from their profile again.")
                if r.status_code == 401:
                    return Options(name=name, choices=[], ok=False, source=REFUSED)
                r.raise_for_status()
                return Options(name=name, choices=[_discord_user_choice(r.json())], source="Discord")
            r = await c.get("/users/@me/guilds")
            if r.status_code == 401:
                return Options(name=name, choices=[], ok=False, source=REFUSED)
            r.raise_for_status()
            guilds = r.json()
            choices: dict[str, Choice] = {}
            closed: list[str] = []
            for g in guilds:
                m = await c.get(f"/guilds/{g['id']}/members", params={"limit": 1000})
                if m.status_code == 403:
                    closed.append(g.get("name", g["id"]))
                    continue
                m.raise_for_status()
                for member in m.json():
                    u = member.get("user") or {}
                    if u.get("bot") or not u.get("id"):
                        continue
                    choices.setdefault(str(u["id"]), _discord_user_choice(u, member.get("nick"), g.get("name")))
    except Exception:                                                   # noqa: BLE001
        return Options(name=name, choices=[], ok=False, source="Discord did not answer. Try again in a moment.")
    if not guilds:
        return Options(name=name, choices=[], ok=False, source="Invite the bot to a server first, so Discord can list people.")
    source = "Discord servers: " + ", ".join(g.get("name", g["id"]) for g in guilds)
    if closed:
        source = (f"Turn on Server Members Intent in the Developer Portal, so the bot can list people in "
                  f"{', '.join(closed)}."
                  if not choices else source + f" (no member list from {', '.join(closed)}: Server Members Intent)")
    return Options(name=name, choices=sorted(choices.values(), key=lambda c: (c.group or "", c.label.lower())),
                   source=source, ok=not closed or bool(choices))


def _memory_topics(cfg: WinstonConfig, params: dict) -> Options:
    """His memory's topics (core/memory.py): the file's name is the value, its title the label."""
    return Options(name="memory_topics", source=str(memory.vault(cfg)), choices=[
        Choice(value=t, label=memory.title(cfg, t), hint=memory.description(cfg, t) or None)
        for t in memory.topics(cfg)])


def _extension_tools(cfg: WinstonConfig, params: dict) -> Options:
    """The switched-on extensions and MCP servers with a read tool named `tool` (at the tier you gave it),
    for an extension's `Extensions(tool=...)` setting. An MCP server lists its tools once it runs."""
    host, tool = params.get("extensions"), params.get("tool") or ""
    if host is None or not tool:
        return Options(name="extension_tools", choices=[], source="no tool named", ok=False)
    choices = []
    for ext_id in sorted(host.sources):
        if host.enabled(ext_id) and host.tier(ext_id, tool) == "read":
            name = host.described.get(ext_id, {}).get("manifest", {}).get("name") or ext_id
            choices.append(Choice(value=ext_id, label=name, hint=ext_id if name != ext_id else None))
    return Options(name="extension_tools", choices=choices, source=f"switched on, with a read tool {tool}")


async def _extension_choices(cfg: WinstonConfig, params: dict) -> Options:
    """An extension's own list for one of its settings (`Field(choices=...)`), from its `@ext.choices` function
    while it runs. Stopped or failing, `source` says so and the field takes a typed value."""
    host, ext_id, name = params.get("extensions"), params.get("extension") or "", params.get("choices") or ""
    if host is None or not ext_id or not name:
        return Options(name="extension_choices", choices=[], source="no extension or list named", ok=False)
    r = await host.choices(ext_id, name)
    if not r["ok"]:
        return Options(name="extension_choices", choices=[], source=r["error"], ok=False)
    return Options(name="extension_choices", source=ext_id, choices=[Choice.model_validate(c) for c in r["choices"]])


PROVIDERS = {
    "control_hosts": _control_hosts, "sounds": _sounds, "stt_models": _stt_models,
    "hint_words": _hint_words, "memory_topics": _memory_topics, "extension_tools": _extension_tools,
    "extension_choices": _extension_choices,
    "llm_models": _llm_models, "voices": _voices, "tts_models": _tts_models,
    "ha_entities": _ha_entities, "ha_restore": _ha_restore, "ha_domains": _ha_domains, "ha_notify": _ha_notify, "ha_areas": _ha_areas, "discord_users": _discord_users,
}


async def options(name: str, cfg: WinstonConfig, params: dict) -> Options | None:
    fn = PROVIDERS.get(name)
    if fn is None:
        return None
    try:
        out = fn(cfg, params)
        return await out if inspect.isawaitable(out) else out
    except Exception as e:                                              # noqa: BLE001  (an answer of an odd shape)
        logger.exception(f"options {name} failed")
        return Options(name=name, choices=[], ok=False, source=f"Can't read this list: {failure_words(e)}")


async def check_home_assistant(cfg: WinstonConfig, url: str | None,
                               token: str | None = None) -> HomeAssistantCheck:
    """Can Winston reach Home Assistant with its token (or `token`, pasted and not saved yet), and which one
    is it."""
    url = url or (cfg.providers.ha.url if _ha(cfg) else "")
    if not url:
        return HomeAssistantCheck(ok=False, detail="Turned off" if _ha_off(cfg) else "No URL")
    try:
        j = await HomeAssistant(cfg, url, token).ping()
    except RuntimeError as e:                                           # the token: not set, or rejected
        return HomeAssistantCheck(ok=False, detail=str(e))
    except Exception as e:                                              # noqa: BLE001
        return HomeAssistantCheck(ok=False, detail=f"Not reachable: {failure_words(e)}")
    return HomeAssistantCheck(ok=True, version=j["version"], location=j["location"],
                              detail=f"{j['location']}, Home Assistant {j['version']}")
