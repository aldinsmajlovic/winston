"""Satellite cases: one conversation build at a time, a wake's build surviving a run cut short, and when the
prewarm builds a box's next conversation. Conversation, stale() and the prompt key are stand-ins: no box,
no LLM, no Home Assistant.

    uv run python tests/satellite_cases.py
"""
import asyncio
from types import SimpleNamespace

import numpy as np
from harness import check, finish_checks

from winston.channels import satellite as sat
from winston.config.schema import WinstonConfig

KEY = ["prompt 1"]          # what a conversation built now gets (Conversation.key)
BRAIN = [1.0]               # since when the brain's server is up (winstond's status)
STALE: set = set()          # conversations stale() calls stale


class FakeConversation:
    built, delay = 0, 0.02

    def __init__(self, *args):
        FakeConversation.built += 1
        self.used, self.closed, self.warmed, self._key = False, False, 0, KEY[0]
        self.brain = SimpleNamespace(warm=self._warm)

    async def start(self):
        await asyncio.sleep(0.02)
        return self

    async def _warm(self):
        await asyncio.sleep(FakeConversation.delay)
        self.warmed += 1

    def key(self):
        return self._key

    async def close(self):
        self.closed = True


async def fake_stale(c, idle):
    return c in STALE


sat.Conversation, sat.stale, sat.PREWARM_SECS = FakeConversation, fake_stale, 0.01


def box() -> sat.Satellite:
    s = sat.Satellite.__new__(sat.Satellite)
    s.cfg, s.room, s.feed, s._last_turn = WinstonConfig.model_validate({"llm": {"model": "x"}}), "test", None, None
    s.conversation = s._building = s._warmed = s.task = s._media = s._playing = None
    s._uses = 0
    s._lock = asyncio.Lock()

    async def next_key():
        return KEY[0]

    async def brain_up():
        return BRAIN[0]
    s._next_key, s._brain_up = next_key, brain_up
    return s


async def main():
    # An announcement and a wake at once: one build, both get it.
    s = box()
    a, b = await asyncio.gather(s._conversation(), s._conversation())
    check("one build for two callers", FakeConversation.built, 1)
    check("both get the same conversation", a is b is s.conversation, True)
    check("handed out means used", a.used, True)
    check("an announcement's build is not warmed", (a.warmed, s._warmed), (0, None))

    # A wake's build goes on when its run is cut short, and the next request uses it.
    s, FakeConversation.built = box(), 0
    building = s._build(warm=True)
    run = asyncio.create_task(s._conversation(building))
    await asyncio.sleep(0.005)
    run.cancel()
    await asyncio.gather(run, return_exceptions=True)
    c = await building
    check("cut short: the build finished", (s.conversation is c, c.warmed, s._warmed), (True, 1, "prompt 1"))
    check("cut short: not counted as used", c.used, False)
    check("next request reuses it", (await s._conversation()) is c and FakeConversation.built == 1, True)

    # A stale one is closed and replaced at the wake.
    STALE.add(c)
    new = await s._conversation(s._build(warm=True))
    check("stale: closed and rebuilt warm", (c.closed, new is not c, new.warmed), (True, True, 1))

    # The prewarm: never over a conversation in use, only on a changed prompt, and it replaces an idle one.
    loop = asyncio.create_task(s._prewarm())
    KEY[0] = "prompt 2"                                 # a remembered fact, say
    await asyncio.sleep(0.1)
    check("in use and not stale: left alone", (s.conversation is new, FakeConversation.built), (True, 2))
    STALE.add(new)                                      # idled past session_idle_mins
    await asyncio.sleep(0.15)
    pre = s.conversation
    check("stale and changed: replaced warm", (pre is not new, new.closed, pre.warmed, s._warmed),
          (True, True, 1, "prompt 2"))
    await asyncio.sleep(0.1)
    check("unchanged: no more builds, though idle", (s.conversation is pre, FakeConversation.built), (True, 3))
    async with s._lock:                                 # a request under way
        KEY[0] = "prompt 3"
        await asyncio.sleep(0.1)
        check("busy: no prewarm", FakeConversation.built, 3)
    await asyncio.sleep(0.15)
    check("unused and changed: replaced", (s.conversation is not pre, pre.closed, s._warmed), (True, True, "prompt 3"))

    # A wake while a prewarm warms keeps the conversation it has, at once; the prewarm then drops its own.
    cur, FakeConversation.delay, KEY[0] = s.conversation, 0.3, "prompt 4"
    await asyncio.sleep(0.1)
    got = await asyncio.wait_for(s._conversation(s._build(warm=True)), 0.1)
    check("wake during a prewarm: no wait, same conversation", got is cur, True)
    await asyncio.sleep(0.4)
    check("prewarm dropped its build after the use", (s.conversation is cur, cur.closed), (True, False))
    # The brain restarted: the conversation in use is warmed again, kept, and only once.
    cur.used, warmed = True, cur.warmed
    BRAIN[0] = None                                     # stopped
    await asyncio.sleep(0.1)
    BRAIN[0] = 2.0                                      # up again
    await asyncio.sleep(0.4)
    check("brain restarted: in use, warmed again once", (s.conversation is cur, cur.warmed - warmed), (True, 1))
    loop.cancel()
    await asyncio.gather(loop, return_exceptions=True)
    FakeConversation.delay = 0.02

    # A wake's build that fails (Home Assistant restarting) is tried once more when the request needs it.
    s, start = box(), FakeConversation.start
    failing = [True]

    async def flaky(self):
        if failing.pop() if failing else False:
            raise RuntimeError("HA MCP down")
        return await start(self)
    FakeConversation.start = flaky
    c = await s._conversation(s._build(warm=True))
    FakeConversation.start = start
    check("failed build: tried once more", (c.used, s.conversation is c), (True, True))


async def pause_ends(text: str, finished: bool = True, follow_up: bool = False, chatting: bool = False) -> float:
    """Seconds of quiet after 1 s of speech that end a request, with Smart Turn's verdict and the words stubbed."""
    s = box()
    s._chatting, s._vad = chatting, SimpleNamespace(voice_confidence=lambda b: float(any(b)))
    s._sounds_finished = lambda pcm: finished

    async def transcribe(pcm):
        return SimpleNamespace(text=text)
    s._transcribe = transcribe
    run = sat.Run(follow_up=follow_up)
    speech, frame = int(sat.MIC_RATE), np.zeros(sat.VAD_FRAME, np.int16)
    run.mic.put_nowait(np.full(speech, 1000, np.int16))

    async def feed():
        for _ in range(200):                # 6.4 s of quiet, slow enough for the verdict to land in the pause
            run.mic.put_nowait(frame)
            await asyncio.sleep(0.01)
    feeding = asyncio.create_task(feed())
    buf, _ = await s._listen(run)
    feeding.cancel()
    return round((len(buf) - speech) / sat.MIC_RATE, 1)


async def pauses():
    c = WinstonConfig.model_validate({"llm": {"model": "x"}}).channels.satellite
    end, unfinished, chat = (round(x, 1) for x in (c.end_silence_secs, c.unfinished_silence_secs, c.chat_silence_secs))
    check("finished and a full stop: the short pause", await pause_ends("Turn off the lights."), end)
    check("finished but no full stop: the long pause", await pause_ends("Tell me about"), unfinished)
    check("an ellipsis is no full stop", await pause_ends("I was wondering like..."), unfinished)
    check("unfinished, whatever the words", await pause_ends("Fine.", finished=False), unfinished)
    check("answering a reply that talked: the chat pause",
          await pause_ends("I was thinking about that.", follow_up=True, chatting=True), chat)
    check("answering a reply that acted: the short pause", await pause_ends("Even warmer.", follow_up=True), end)

    # The wake word's own tail (one voiced frame) does not start the request: the pause before he speaks is not
    # its end (8 of 95 wakes during music ended with nothing heard).
    s = box()
    s._chatting, s._vad = False, SimpleNamespace(voice_confidence=lambda b: float(any(b)))
    s._sounds_finished = lambda pcm: True

    async def words(pcm):
        return SimpleNamespace(text="Turn off the lights.")
    s._transcribe = words
    run = sat.Run()
    frame = np.zeros(sat.VAD_FRAME, np.int16)

    async def blip_then_speak():
        run.mic.put_nowait(np.full(sat.VAD_FRAME, 1000, np.int16))         # the blip
        for _ in range(47):                                                 # 1.5 s before he speaks
            run.mic.put_nowait(frame)
            await asyncio.sleep(0.005)
        run.mic.put_nowait(np.full(int(sat.MIC_RATE), 1000, np.int16))     # the request, 1 s
        for _ in range(200):
            run.mic.put_nowait(frame)
            await asyncio.sleep(0.01)
    feeding = asyncio.create_task(blip_then_speak())
    got = await s._listen(run)
    feeding.cancel()
    check("a blip after the wake word waits for the request", got is not None and len(got[0]) > sat.MIC_RATE, True)


async def chatter_cut(playing: bool, hold: bool = False) -> float:
    """Seconds of nonstop speech (party chatter) a request takes in before it ends, the limits scaled down."""
    s = box()
    s._chatting, s._vad = False, SimpleNamespace(voice_confidence=lambda b: 1.0)
    s.cfg.channels.satellite.music_request_secs = 0.5
    s._playing = sat.MediaPlayerState.PLAYING if playing else sat.MediaPlayerState.IDLE
    run, chunk = sat.Run(hold=hold), np.full(160, 1000, np.int16)        # 10 ms at 16 kHz

    async def feed():
        while True:
            run.mic.put_nowait(chunk)
            await asyncio.sleep(0.01)
    feeding, limit = asyncio.create_task(feed()), sat.MAX_REQUEST_SECS
    sat.MAX_REQUEST_SECS = 1.2
    try:
        got = await asyncio.wait_for(s._listen(run), 2.0)
    finally:
        sat.MAX_REQUEST_SECS = limit
        feeding.cancel()
    return round(len(got[0]) / sat.MIC_RATE, 1)


async def chatter():
    check("chatter over music: cut at music_request_secs", await chatter_cut(True), 0.5)
    check("chatter, nothing playing: the usual limit", await chatter_cut(False), 1.2)
    check("hold to talk over music: the usual limit", await chatter_cut(True, hold=True), 1.2)


asyncio.run(main())
asyncio.run(pauses())
asyncio.run(chatter())
finish_checks("satellite: one build at a time, a cut-short wake's build kept, prewarm only on a changed prompt "
              "and never in a wake's way, warmed again after a brain restart, a failed build tried again, a pause ends a request only when it sounds "
              "finished and ends a sentence, longer in a chat, sooner over music ok")
