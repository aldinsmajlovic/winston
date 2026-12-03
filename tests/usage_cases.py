"""Usage and spending (core/usage.py, api/usage.py, docs/usage.md): every brain call's tokens and cost land in the
ledger under who asked, whichever way it was asked (a spoken reply streamed, a warm-up, the diary, an extension's
background ask, a translated line); Claude's calls are priced from the listed prices, cache reads and writes at
their own; a hosted call that says nothing of cost is counted as not reported, a local one as local; hearing
notes its seconds; the month and today are split by local time; the provider's own count is read where it has
one; /api/usage brings it together with the budget. Against tests/fake_openai.py and stand-ins; no network.

    uv run python tests/usage_cases.py
"""
import asyncio
import json
import threading
from datetime import datetime
from http.server import ThreadingHTTPServer
from types import SimpleNamespace as NS

import httpx
import numpy as np
import harness
from harness import REPO, expect, finish, free_port, scratch_data

DATA = scratch_data("winston-usage-")
harness.detail_on_pass = False
(DATA / "persona.md").write_text((REPO / "examples" / "persona.md").read_text())

import fake_openai  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pipecat.processors.aggregators.llm_context import LLMContext  # noqa: E402

from winston.api.usage import router  # noqa: E402
from winston.config.schema import WinstonConfig  # noqa: E402
from winston.core import usage  # noqa: E402
from winston.core.anthropic_chat import _usage as claude_usage  # noqa: E402
from winston.core.brain import build_llm, chat_client  # noqa: E402
from winston.extension_host.services import Services  # noqa: E402
from winston.plugins.stt.openai_transcription import OpenAITranscription  # noqa: E402

PORT = free_port()
threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", PORT), fake_openai.Handler).serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{PORT}/v1"
cfg = WinstonConfig.model_validate({"llm": {"base_url": URL, "model": "fake", "api_key_env": None, "warm_up": True},
                                    "spending": {"monthly_budget": 5}})
# As OpenRouter's list has Claude Haiku: dollars per token, as text.
LISTED = {"claudehaiku55": {"prompt": "0.000001", "completion": "0.000005", "input_cache_read": "0.0000001",
                            "input_cache_write": "0.00000125"}}


def fresh() -> None:
    usage.ledger().unlink(missing_ok=True)


def last() -> dict:
    return usage.rows()[-1]


async def brain_paths():
    fresh()
    llm = build_llm(cfg, "satellite")
    chunks = [c async for c in await llm.get_chat_completions(LLMContext([{"role": "user", "content": "hello"}]))]
    expect("a spoken reply streams as it did", any(c.choices and c.choices[0].delta.content for c in chunks))
    r = last()
    expect("its usage is noted under the channel that asked",
           (r["slot"], r["who"], r["model"], r["tokens_in"], r["cached"], r["tokens_out"], r["cost"])
           == ("brain", "satellite", "fake", 1200, 1000, 9, 0.00042), r)
    expect("and the brain still knows how full its context is (the same chunk)", llm._used == 1209, llm._used)
    expect("no words said or heard are kept, only counts", "hello" not in usage.ledger().read_text()
           and fake_openai.REPLY not in usage.ledger().read_text())

    await llm.run_inference(LLMContext([{"role": "user", "content": "."}]), max_tokens=1)
    expect("a warm-up (not streamed) is noted too: a hosted brain bills it", len(usage.rows()) == 2
           and last()["who"] == "satellite", usage.rows())

    await chat_client(cfg, 5, "diary").chat.completions.create(model="fake", messages=[{"role": "user", "content": "x"}])
    expect("the diary's call is the diary's", last()["who"] == "diary", last())

    await Services(NS(cfg=cfg))._ask_once("tell me a story", None, 50, who="stories")
    expect("an extension's background ask is under its id", last()["who"] == "stories", last())

    await Services(NS(cfg=cfg))._ask_once("x", None, 50)
    expect("an ask with no one named is an extension's", last()["who"] == "extension", last())


def claude_estimate():
    fresh()
    # 240 fresh tokens, 11,000 read from the cache, 500 written to it, 30 out (Claude's own counts, mapped).
    u = claude_usage(NS(input_tokens=240, cache_read_input_tokens=11000, cache_creation_input_tokens=500, output_tokens=30))
    usage.note_usage("voice", "https://api.anthropic.com/v1", "claude-haiku-5-5", u)
    r = last()
    expect("Claude's reply is noted with its cache counts and no cost of its own",
           (r["tokens_in"], r["cached"], r["wrote"], r["tokens_out"], "cost" in r) == (11740, 11000, 500, 30, False), r)
    s = usage.summary(LISTED)
    want = 240e-6 + 11000e-7 + 500 * 1.25e-6 + 30 * 5e-6
    expect("it is priced at the listed prices, cache reads and writes at their own",
           abs(s["month"] - want) < 1e-9 and s["rows"][0]["how"] == "estimated" and s["estimated"], (s["month"], want))
    expect("a dated snapshot matches the listed name", usage._key("claude-haiku-4-5-20251001")
           == usage._key("anthropic/claude-haiku-4.5"), usage._key("claude-haiku-4-5-20251001"))
    s = usage.summary({})
    expect("unlisted, it is not reported rather than free", s["month"] == 0 and s["unreported"] == 1
           and s["rows"][0]["cost"] is None, s)


def where_and_when():
    expect("loopback, private and home names are local", all(usage.is_local(u) for u in (
        "http://127.0.0.1:8080/v1", "http://192.168.1.10:8000/v1", "http://gpu-box:8000/v1", "http://box.local/v1",
        "http://localhost:11434/v1")))
    expect("a provider is not", not any(usage.is_local(u) for u in (
        "https://openrouter.ai/api/v1", "https://api.anthropic.com/v1", "http://8.8.8.8/v1")))

    fresh()
    now = datetime(2026, 12, 15, 12).timestamp()
    rows = [
        {"t": datetime(2026, 12, 15, 9).timestamp(), "who": "voice", "host": "openrouter.ai", "cost": 0.5},
        {"t": datetime(2026, 12, 3, 9).timestamp(), "who": "diary", "host": "openrouter.ai", "cost": 0.25},
        {"t": datetime(2026, 11, 30, 23).timestamp(), "who": "voice", "host": "openrouter.ai", "cost": 9},
        {"t": datetime(2026, 12, 15, 9).timestamp(), "who": "voice", "host": "127.0.0.1", "local": True},
        {"t": datetime(2026, 12, 15, 9).timestamp(), "who": "voice", "host": "api.example.com"},
    ]
    usage.ledger().parent.mkdir(parents=True, exist_ok=True)
    usage.ledger().write_text("".join(json.dumps({"slot": "brain", "model": "m", "tokens_in": 10, **r}) + "\n"
                                      for r in rows) + "not json\n")
    s = usage.summary({}, now=now)
    expect("today and the month by local time; last month's left out", (s["today"], s["month"]) == (0.5, 0.75),
           (s["today"], s["month"]))
    hows = {r["host"]: r["how"] for r in s["rows"]}
    expect("billed, local and not reported told apart",
           hows == {"openrouter.ai": "billed", "127.0.0.1": "local", "api.example.com": "unreported"}, hows)
    expect("only the hosted call that said nothing counts as not reported", s["unreported"] == 1, s["unreported"])
    who = {w["who"]: (w["calls"], w["cost"]) for w in s["who"]}
    expect("by who asked, most spent first", who == {"voice": (3, 0.5), "diary": (1, 0.25)}
           and s["who"][0]["who"] == "voice", s["who"])
    expect("a broken line is passed over", len(usage.rows()) == 5)


def hearing():
    fresh()
    sent = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"text": "Turn on the lights.", "usage": {"type": "duration", "seconds": 2,
                                                                                 "cost": 0.0003}})
    model = {"client": httpx.Client(base_url="https://openrouter.ai/api/v1", transport=httpx.MockTransport(answer)),
             "model": "openai/whisper-1", "url": "https://openrouter.ai/api/v1"}
    text = OpenAITranscription.transcribe(model, np.zeros(32000, dtype=np.int16), 16000)
    r = last()
    expect("hearing still hears", text == "Turn on the lights.", text)
    expect("its seconds and the provider's cost are noted",
           (r["slot"], r["secs"], r["cost"], r["local"]) == ("hearing", 2.0, 0.0003, False), r)


async def account_and_api():
    real = httpx.AsyncClient

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.host != "openrouter.ai":
            return httpx.Response(404)
        expect("the key goes to its own provider only", request.headers["authorization"] == "Bearer sk-or-test")
        return httpx.Response(200, json={"data": {"usage": 3.2, "usage_daily": 0.4, "usage_monthly": 2.1, "limit": 10,
                                                  "limit_remaining": 7.9}})
    usage.httpx.AsyncClient = lambda **kw: real(transport=httpx.MockTransport(answer), **kw)
    try:
        a = await usage.account("https://openrouter.ai/api/v1", "sk-or-test")
        expect("OpenRouter's own count for the key", a == {"today": 0.4, "month": 2.1, "limit": 10, "remaining": 7.9}, a)
        expect("a provider without one has none", await usage.account("https://api.example.com/v1", "k") is None)

        import os
        os.environ["LLM_API_KEY"] = "sk-or-test"
        hosted = cfg.model_copy(update={"llm": cfg.llm.model_copy(update={
            "base_url": "https://openrouter.ai/api/v1", "api_key_env": "LLM_API_KEY"})})
        app = FastAPI()
        app.state.cfg = hosted
        app.include_router(router(app))
        fresh()
        usage.note("brain", "voice", "https://openrouter.ai/api/v1", "deepseek/x", tokens_in=100, tokens_out=5, cost=0.01)
        body = TestClient(app).get("/api/usage").json()
        expect("/api/usage: the month, the budget and the account",
               body["month"] == 0.01 and body["budget"] == 5 and body["accounts"][0]["month"] == 2.1
               and body["accounts"][0]["slots"] == ["brain"] and body["rows"][0]["how"] == "billed", body)
        expect("the key's value is never in the answer", "sk-or-test" not in json.dumps(body))
    finally:
        usage.httpx.AsyncClient = real


async def main():
    await brain_paths()
    claude_estimate()
    where_and_when()
    hearing()
    await account_and_api()


asyncio.run(main())
finish()
