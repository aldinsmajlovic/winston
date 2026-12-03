"""What each brain and hearing call used, and what it cost where that is known: one line per call in
data/logs/usage.jsonl, written by whichever process made the call (winstond, the voice channel, the extension
host), read back by winstond for Status and `winston usage` (docs/usage.md).

A line holds the time, the slot (brain, hearing), who asked (a channel, the diary, an extension), the server's
host, whether that is a server here (local), the model, the tokens in (cached and cache-written among them) and
out, or the seconds heard, and the cost in USD when the provider bills it in its reply (OpenRouter's usage.cost).
Claude's API sends no cost: its calls are priced when read, from OpenRouter's public price list (estimated).
Any other hosted call without one counts as not reported, never as free.

    client = Metered(AsyncOpenAI(...), base_url, who="diary")   # in place of the client, every reply noted
"""
import json
import time
from datetime import datetime
from ipaddress import ip_address
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlparse

import httpx
from loguru import logger

from winston.config import data_dir

# Where Claude's prices are read: OpenRouter lists Anthropic's models at Anthropic's own prices, cache included.
PRICES_URL = "https://openrouter.ai/api/v1/models"
PRICES_SECS = 24 * 3600
ACCOUNT_SECS = 300


def ledger():
    return data_dir() / "logs" / "usage.jsonl"


def is_local(url: str) -> bool:
    """A server on this computer or the home network: loopback or a private address, or a name with no dot or
    one under .local, .lan or .home.arpa. Anything else is a provider's."""
    host = (urlparse(url).hostname or "").lower()
    try:
        ip = ip_address(host)
        return ip.is_private or ip.is_loopback
    except ValueError:
        return host == "localhost" or "." not in host or host.endswith((".local", ".lan", ".home.arpa"))


def note(slot: str, who: str, url: str, model: str, **counts: Any) -> None:
    """One call in the ledger. Never fails the call: a ledger that cannot be written is a warning."""
    row = {"t": round(time.time(), 1), "slot": slot, "who": who, "host": urlparse(url).hostname or url,
           "local": is_local(url), "model": model, **{k: v for k, v in counts.items() if v}}
    try:
        ledger().parent.mkdir(parents=True, exist_ok=True)
        with ledger().open("a") as f:      # one short line per write: appends from several processes stay whole
            f.write(json.dumps(row) + "\n")
    except OSError as e:
        logger.warning(f"usage: not noted: {e}")


def _get(o: Any, name: str) -> Any:
    return o.get(name) if isinstance(o, dict) else getattr(o, name, None)


def note_usage(who: str, url: str, model: str, u: Any) -> None:
    """A chat reply's usage (OpenAI's shape; anthropic_chat maps Claude's to it) in the ledger."""
    details = _get(u, "prompt_tokens_details")
    cost = _get(u, "cost")
    note("brain", who, url, model, tokens_in=_get(u, "prompt_tokens") or 0,
         cached=_get(details, "cached_tokens") or 0, wrote=_get(details, "cache_write_tokens") or 0,
         tokens_out=_get(u, "completion_tokens") or 0,
         cost=cost if isinstance(cost, int | float) and not isinstance(cost, bool) else None)


class _Stream:
    """A streamed reply as it was, its usage noted when the chunk carrying it passes."""

    def __init__(self, stream: Any, noted):
        self._stream, self._noted = stream, noted

    def __aiter__(self):
        return self

    async def __anext__(self):
        chunk = await self._stream.__anext__()
        if u := getattr(chunk, "usage", None):
            self._noted(u)
        return chunk

    async def close(self):
        if close := getattr(self._stream, "close", None) or getattr(self._stream, "aclose", None):
            await close()

    def __getattr__(self, name: str):
        return getattr(self._stream, name)


class Metered:
    """A brain client (AsyncOpenAI or AnthropicChat) whose chat.completions.create notes every reply's usage,
    streamed or not; everything else is the client's own."""

    def __init__(self, client: Any, url: str, who: str):
        self._inner, self._url, self.who = client, url, who
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    async def create(self, **params):
        model = str(params.get("model") or "")
        reply = await self._inner.chat.completions.create(**params)
        noted = lambda u: note_usage(self.who, self._url, model, u)     # noqa: E731
        if params.get("stream"):
            return _Stream(reply, noted)
        if u := getattr(reply, "usage", None):
            noted(u)
        return reply


# Reading it back

def rows(since: float = 0) -> list[dict]:
    try:
        lines = ledger().read_text().splitlines()
    except OSError:
        return []
    out = []
    # ponytail: reads the whole file per summary; a year of a busy home is about 10 MB, split by month past that
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("t", 0) >= since:
            out.append(r)
    return out


def _key(model: str) -> str:
    """A model's name to match on across providers: claude-haiku-4-5-20251001 and anthropic/claude-haiku-4.5 are
    both claudehaiku45."""
    name = model.rsplit("/", 1)[-1].lower()
    if len(name) > 9 and name[-9] == "-" and name[-8:].isdigit():       # a dated snapshot
        name = name[:-9]
    return "".join(c for c in name if c.isalnum())


_prices: tuple[float, dict[str, dict]] = (-PRICES_SECS, {})


async def prices() -> dict[str, dict]:
    """Claude's models' per-token prices by _key, from OpenRouter's list, read once a day; {} when it cannot be read."""
    global _prices
    if time.monotonic() - _prices[0] < (PRICES_SECS if _prices[1] else ACCOUNT_SECS):
        return _prices[1]
    _prices = (time.monotonic(), _prices[1])          # a failed read is tried again in five minutes, not each time
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(PRICES_URL)
            r.raise_for_status()
        listed = {_key(m["id"]): m.get("pricing") or {} for m in r.json()["data"]
                  if str(m.get("id", "")).startswith("anthropic/")}
        _prices = (time.monotonic(), listed)
    except Exception as e:                                                  # noqa: BLE001
        logger.warning(f"usage: Claude's prices not read: {e}")
    return _prices[1]


def estimate(r: dict, listed: dict[str, dict]) -> float | None:
    """What a Claude call cost at its model's listed prices: fresh input, cache reads, cache writes and output
    each at their own. None when the model is not listed."""
    p = listed.get(_key(r.get("model", "")))
    if not p:
        return None
    try:
        price = {k: float(p[k]) for k in ("prompt", "completion")}
        read, write = float(p.get("input_cache_read") or price["prompt"]), float(p.get("input_cache_write") or price["prompt"])
    except (KeyError, TypeError, ValueError):
        return None
    cached, wrote = r.get("cached", 0), r.get("wrote", 0)
    fresh = max(r.get("tokens_in", 0) - cached - wrote, 0)
    return fresh * price["prompt"] + cached * read + wrote * write + r.get("tokens_out", 0) * price["completion"]


def month_start(now: float | None = None) -> float:
    d = datetime.fromtimestamp(now or time.time())
    return d.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()


def day_start(now: float | None = None) -> float:
    d = datetime.fromtimestamp(now or time.time())
    return d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def summary(listed: dict[str, dict], now: float | None = None) -> dict:
    """This month's calls (local time) by slot, model and host, and by who asked, with today's and the month's
    cost: billed where the reply said, estimated for Claude, and how many hosted calls said nothing."""
    today = day_start(now)
    groups: dict[tuple, dict] = {}
    asked: dict[str, dict] = {}
    totals = {"today": 0.0, "month": 0.0, "estimated": False, "unreported": 0}
    for r in rows(month_start(now)):
        cost, how = r.get("cost"), "billed"
        if cost is None and r.get("host") == "api.anthropic.com":
            cost, how = estimate(r, listed), "estimated"
        if cost is None:
            how = "local" if r.get("local") else "unreported"
        g = groups.setdefault((r.get("slot"), r.get("model"), r.get("host")), {
            "slot": r.get("slot", ""), "model": r.get("model", ""), "host": r.get("host", ""),
            "local": bool(r.get("local")), "calls": 0, "tokens_in": 0, "cached": 0, "tokens_out": 0, "secs": 0.0,
            "cost": None, "how": how})
        w = asked.setdefault(r.get("who", "?"), {"who": r.get("who", "?"), "calls": 0, "tokens": 0, "cost": None})
        g["calls"] += 1
        w["calls"] += 1
        for k in ("tokens_in", "cached", "tokens_out", "secs"):
            g[k] += r.get(k, 0)
        w["tokens"] += r.get("tokens_in", 0) + r.get("tokens_out", 0)
        if how == "unreported":
            g["how"] = "unreported"
            totals["unreported"] += 1
        if cost is not None:
            g["cost"] = (g["cost"] or 0) + cost
            w["cost"] = (w["cost"] or 0) + cost
            totals["month"] += cost
            totals["today"] += cost if r["t"] >= today else 0
            totals["estimated"] |= how == "estimated"
            if g["how"] == "local":                 # a server here that billed after all
                g["how"] = how
    order = lambda x: (-(x["cost"] or 0), -x["calls"])                  # noqa: E731
    return {**totals, "since": month_start(now), "rows": sorted(groups.values(), key=order),
            "who": sorted(asked.values(), key=order)}


_accounts: dict[tuple[str, str], tuple[float, dict | None]] = {}


async def account(url: str, key: str) -> dict | None:
    """A provider's own count for the key, where it has one in OpenRouter's shape (GET <API address>/key): spend
    today and this month (UTC days), and its limit and what is left of it. Read every five minutes at most."""
    cache = (url, key[-6:])
    at, known = _accounts.get(cache, (-ACCOUNT_SECS, None))
    if time.monotonic() - at < ACCOUNT_SECS:
        return known
    found = None
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(url.rstrip("/") + "/key", headers={"Authorization": f"Bearer {key}"})
        d = r.json().get("data") if r.status_code == 200 else None
        if isinstance(d, dict) and isinstance(d.get("usage_monthly"), int | float):
            found = {"today": d.get("usage_daily"), "month": d["usage_monthly"],
                     "limit": d.get("limit"), "remaining": d.get("limit_remaining")}
    except Exception as e:                                                  # noqa: BLE001
        logger.debug(f"usage: no account count at {urlparse(url).hostname}: {e}")
    _accounts[cache] = (time.monotonic(), found)
    return found
