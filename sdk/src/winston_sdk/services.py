"""The way back to winstond: every core service an extension uses (Home Assistant, memory,
presence, the model, timers, nudges, entities) is one operation on winstond's extension API,
`POST /api/ext/v1/<op>` with the extension's own token. winstond checks each against the manifest."""
from __future__ import annotations

from typing import Any

import json
from collections.abc import AsyncIterator

import httpx

from winston_sdk.errors import HomeAssistantError, NotPermitted


class RestServices:
    def __init__(self, api: str, token: str, timeout: float = 60):
        self._client = httpx.AsyncClient(base_url=api.rstrip("/"), timeout=timeout,
                                         headers={"Authorization": f"Bearer {token}"})

    async def call(self, op: str, **params: Any) -> Any:
        try:
            r = await self._client.post(f"/api/ext/v1/{op}", json=params)
        except httpx.HTTPError as e:
            raise ConnectionError(f"winstond did not answer {op}: {e}") from e
        if r.status_code == 200:
            return r.json().get("result")
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        if r.status_code == 403:
            raise NotPermitted(detail)
        if r.status_code == 502 and (op.startswith("ha.") or op == "devices"):
            raise HomeAssistantError(detail)
        raise RuntimeError(f"{op}: {detail}")

    async def stream(self, op: str) -> AsyncIterator[dict[str, Any]]:
        """A stream of winstond's (`GET /api/ext/v1/<op>`, server-sent events), until winstond ends it, which
        raises ConnectionError so a background task that reads it is started again."""
        try:
            async with self._client.stream("GET", f"/api/ext/v1/{op}", timeout=httpx.Timeout(10, read=None)) as r:
                if r.status_code == 403:
                    raise NotPermitted((await r.aread()).decode(errors="replace"))
                r.raise_for_status()
                async for line in r.aiter_lines():
                    if line.startswith("data: "):
                        yield json.loads(line[6:])
        except httpx.HTTPError as e:
            raise ConnectionError(f"winstond's {op} stream: {e}") from e
        raise ConnectionError(f"winstond ended the {op} stream")


class NoServices:
    """For describing an extension: nothing is reachable, nothing should be called."""

    async def call(self, op: str, **params: Any) -> Any:
        raise RuntimeError(f"{op} is not available while the extension is being described")

    async def stream(self, op: str) -> AsyncIterator[dict[str, Any]]:
        raise RuntimeError(f"{op} is not available while the extension is being described")
        yield {}
