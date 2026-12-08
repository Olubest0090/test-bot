"""
Rate-limit-safe client for the Politics & War TEST API.

Why this exists: the test API sits behind Cloudflare. When the bot sent a burst of
requests (the live attack feed asks for every active war once a minute) Cloudflare
answered HTTP 429 with an HTML "Just a moment..." page. The old client treated that
page as a hard error, so the war was skipped and the live feed went quiet.

What changes:
  * requests start at least MIN_INTERVAL_SECONDS apart (one shared gate);
  * HTTP 429 (and GraphQL "rate limit" errors) back off and retry, honouring
    Retry-After when the server sends it;
  * if the server asks for a long pause, later calls fail fast with a clear message
    instead of piling up behind the pause.

Everything else (error messages, return values) matches PWApiClient._query, so
utils/pw_attacks.py can still recognise schema errors in the message text.
"""

from __future__ import annotations

import asyncio
import logging
import time

from utils.pw_api import PW_API_URL, PWApiClient, PWApiError

log = logging.getLogger("test-bot.pw_api_safe")

MIN_INTERVAL_SECONDS = 1.2   # minimum gap between two requests
MAX_WAIT_SECONDS = 20.0      # never sit behind a pause longer than this; fail fast instead
MAX_ATTEMPTS = 3
DEFAULT_BACKOFF_SECONDS = 5.0
MAX_BACKOFF_SECONDS = 60.0


def backoff_seconds(retry_after: object, attempt: int) -> float:
    """How long to pause after a rate limit: Retry-After if given, else 5s, 10s, 20s..."""
    try:
        secs = float(retry_after)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        secs = DEFAULT_BACKOFF_SECONDS * (2 ** attempt)
    return max(1.0, min(secs, MAX_BACKOFF_SECONDS))


class ThrottledPWApiClient(PWApiClient):
    """PWApiClient whose requests are spaced out and survive HTTP 429."""

    def __init__(self, session):
        super().__init__(session)
        self._gate = asyncio.Lock()
        self._next_ok = 0.0
        # Replaceable in tests so they run instantly.
        self._clock = time.monotonic
        self._sleep = asyncio.sleep

    def _push_back(self, seconds: float) -> None:
        """No request may start before `seconds` from now."""
        self._next_ok = max(self._next_ok, self._clock() + seconds)

    async def _wait_turn(self) -> None:
        async with self._gate:
            wait = self._next_ok - self._clock()
            if wait > MAX_WAIT_SECONDS:
                raise PWApiError(f"TEST API cooldown: rate limited, {wait:.0f}s left before the next request")
            if wait > 0:
                await self._sleep(wait)
            self._next_ok = max(self._next_ok, self._clock()) + MIN_INTERVAL_SECONDS

    async def _query(self, api_key: str, query: str, variables: dict | None = None) -> dict:
        if not api_key:
            raise PWApiError("No API key provided for this request")

        url = f"{PW_API_URL}?api_key={api_key}"
        payload = {"query": query, "variables": variables or {}}
        last_err = "rate limited"

        for attempt in range(MAX_ATTEMPTS):
            await self._wait_turn()
            try:
                async with self._session.post(url, json=payload) as resp:
                    status = resp.status
                    if status == 429:
                        pause = backoff_seconds(resp.headers.get("Retry-After"), attempt)
                        self._push_back(pause)
                        last_err = f"HTTP 429, pausing {pause:.0f}s"
                        log.warning("TEST API rate limited the bot (attempt %d/%d): %s",
                                    attempt + 1, MAX_ATTEMPTS, last_err)
                        continue
                    try:
                        data = await resp.json(content_type=None)
                    except Exception:
                        text = (await resp.text())[:200]
                        raise PWApiError(f"TEST API returned HTTP {status} with a non-JSON body: {text}")
            except PWApiError:
                raise
            except Exception as exc:  # network / timeout
                last_err = f"{type(exc).__name__}: {exc}"
                if attempt < MAX_ATTEMPTS - 1:
                    self._push_back(2 ** attempt)
                    continue
                raise PWApiError(f"Could not reach the TEST API ({last_err})")

            errs = (data or {}).get("errors") or []
            if not errs:
                return (data or {}).get("data") or {}

            msg = str(errs)
            if any(x in msg.lower() for x in ("rate limit", "rate limited", "too many")):
                self._push_back(backoff_seconds(None, attempt))
                last_err = msg
                continue
            raise PWApiError(msg)

        raise PWApiError(f"TEST API is rate limiting the bot; giving up for now ({last_err})")
