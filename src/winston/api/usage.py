"""This month's brain and hearing use and cost (core/usage.py), for Status and `winston usage`."""
import os

from fastapi import APIRouter, FastAPI
from pydantic import BaseModel

from winston.core import usage


class UsageRow(BaseModel):
    slot: str                       # brain, hearing
    model: str
    host: str
    local: bool                     # a server here or on the home network
    calls: int
    tokens_in: int
    cached: int
    tokens_out: int
    secs: float                     # audio heard
    cost: float | None              # USD, None when nothing said what it cost
    how: str                        # billed, estimated, local, unreported


class UsageBy(BaseModel):
    who: str                        # a channel, diary, lines, check, hearing, or an extension's id
    calls: int
    tokens: int
    cost: float | None


class Account(BaseModel):
    """The provider's own count for a key (OpenRouter's GET /key): UTC days and months."""
    host: str
    key_env: str
    slots: list[str]
    today: float | None
    month: float
    limit: float | None
    remaining: float | None


class Usage(BaseModel):
    since: float                    # the month's start, local time
    today: float                    # USD known today and this month, billed and estimated
    month: float
    estimated: bool                 # some of it priced here from the provider's list (Claude)
    unreported: int                 # hosted calls whose reply said nothing of cost
    budget: float                   # spending.monthly_budget, 0 for none
    rows: list[UsageRow]
    who: list[UsageBy]
    accounts: list[Account]


async def accounts(cfg) -> list[Account]:
    """Each hosted slot's key, once, with its provider's count where it keeps one."""
    keys: dict[tuple[str, str], list[str]] = {}
    for slot, name in (("llm", "brain"), ("tts", "voice"), ("stt", "hearing")):
        c = getattr(cfg, slot)
        if slot == "stt" and c.provider == "parakeet":
            continue
        if c.base_url and c.api_key_env and not usage.is_local(c.base_url) and os.environ.get(c.api_key_env):
            keys.setdefault((c.base_url, c.api_key_env), []).append(name)
    out = []
    for (url, env), slots in keys.items():
        if (a := await usage.account(url, os.environ[env])) is not None:
            out.append(Account(host=usage.urlparse(url).hostname or url, key_env=env, slots=slots, **a))
    return out


def router(app: FastAPI) -> APIRouter:
    r = APIRouter()

    @r.get("/api/usage", response_model=Usage, summary="This month's brain and hearing use, and what it cost")
    async def get_usage():
        cfg = app.state.cfg
        listed = await usage.prices() if any(x.get("host") == "api.anthropic.com" and "cost" not in x
                                             for x in usage.rows(usage.month_start())) else {}
        return Usage(**usage.summary(listed), budget=cfg.spending.monthly_budget, accounts=await accounts(cfg))

    return r
