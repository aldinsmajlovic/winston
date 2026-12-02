"""winstond's script runs (core/runs.py): what runs now and what ran, and starting, stopping and freeing them for
the channels, whose brains run in their own processes."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel

from winston.core.runs import Runs, RunView


class Started(BaseModel):
    text: str


class Stopped(BaseModel):
    ok: bool
    text: str


class Freed(BaseModel):
    stopped: list[str]


HA_BODY = Body(None, description="The caller's Home Assistant address: refused (409) when it is not this one's")


def router(runs: Runs) -> APIRouter:
    r = APIRouter(tags=["scripts"])

    def same(ha: str | None):
        """Only for a caller that uses this winstond's Home Assistant: a test with a made-up one, on the default
        port, reached his real Winston on 2026-12-02 and would have run its scripts on the real house."""
        mine = runs.cfg.providers.ha
        if ha is not None and (mine is None or ha.rstrip("/") != mine.url.rstrip("/")):
            raise HTTPException(409, "This Winston keeps another Home Assistant's scripts.")

    @r.get("/api/scripts/runs", response_model=list[RunView],
           summary="Home Assistant scripts running now and the last ones that ran, newest first")
    async def listing():
        return runs.views()

    @r.post("/api/scripts/start", response_model=Started,
            summary="Run an exposed script as a run: what touches is saved first; answers as its tool does")
    async def start(script: str = Body(...), args: dict[str, Any] = Body(default_factory=dict),
                    by: str = Body("api"), ha: str | None = HA_BODY):
        same(ha)
        return Started(text=await runs.start(script, args, by))

    @r.post("/api/scripts/stop", response_model=Stopped,
            summary="Stop a running script by its name (the newest without one) and put the house back")
    async def stop(which: str | None = Body(None, embed=True), by: str = Body("api", embed=True),
                   ha: str | None = HA_BODY):
        same(ha)
        return Stopped(**await runs.stop(which, by))

    @r.post("/api/scripts/free", response_model=Freed,
            summary="Stop the runs holding any of these entities, before an action on them")
    async def free(entities: list[str] = Body(...), by: str = Body("api"), ha: str | None = HA_BODY):
        same(ha)
        return Freed(stopped=await runs.free(entities, by))

    return r
