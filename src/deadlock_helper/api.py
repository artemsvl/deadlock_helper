"""Small async client for api.deadlock-api.com with rate limiting and retries."""

from __future__ import annotations

import asyncio
import random
import time
from typing import Any

import httpx

from .config import API_BASE, USER_AGENT, api_key


class APIError(Exception):
    pass


class NotFound(APIError):
    pass


class Forbidden(APIError):
    """E.g. a player who opted out of tracking ("The requested user is protected.")."""


class RateLimited(APIError):
    def __init__(self, retry_after: float, path: str):
        super().__init__(f"{path}: rate limited, retry after {retry_after:.0f}s")
        self.retry_after = retry_after


class RateLimiter:
    """Token bucket: `rate` requests per second, bursts of up to `burst`."""

    def __init__(self, rate: float, burst: int | None = None):
        self.rate = rate
        self.capacity = float(burst or max(1, int(rate)))
        self.tokens = self.capacity
        self.updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
                self.updated = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                await asyncio.sleep((1 - self.tokens) / self.rate)


def _retry_after(response: httpx.Response, default: float) -> float:
    try:
        return float(response.headers.get("retry-after", default))
    except ValueError:
        return default


class Client:
    """Use as `async with Client(rate=8) as c: await c.get_json(...)`."""

    def __init__(self, *, rate: float = 8.0, max_retry_wait: float = 90.0, timeout: float = 60.0, attempts: int = 5):
        headers = {"User-Agent": USER_AGENT}
        if key := api_key():
            headers["X-API-KEY"] = key
        self._http = httpx.AsyncClient(base_url=API_BASE, headers=headers, timeout=timeout, follow_redirects=True)
        self.limiter = RateLimiter(rate)
        self.max_retry_wait = max_retry_wait
        self.attempts = attempts

    async def __aenter__(self) -> Client:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._http.aclose()

    async def get(self, path: str, params: Any = None) -> httpx.Response:
        delay = 2.0
        for attempt in range(1, self.attempts + 1):
            await self.limiter.acquire()
            try:
                r = await self._http.get(path, params=params)
            except httpx.TransportError as e:
                if attempt == self.attempts:
                    raise APIError(f"{path}: {e!r}") from e
                await asyncio.sleep(delay + random.random())
                delay *= 2
                continue
            if r.status_code == 200:
                return r
            if r.status_code == 404:
                raise NotFound(path)
            if r.status_code == 403:
                raise Forbidden(f"{path}: {r.text[:200]}")
            if r.status_code == 429:
                wait = _retry_after(r, delay)
                if wait > self.max_retry_wait or attempt == self.attempts:
                    raise RateLimited(wait, path)
                await asyncio.sleep(wait + random.random())
                continue
            if r.status_code >= 500 and attempt < self.attempts:
                await asyncio.sleep(delay + random.random())
                delay *= 2
                continue
            raise APIError(f"{path}: HTTP {r.status_code}: {r.text[:200]}")
        raise APIError(f"{path}: gave up after {self.attempts} attempts")

    async def get_json(self, path: str, params: Any = None) -> Any:
        return (await self.get(path, params)).json()


# Synchronous helpers bind to IPv4: on some networks httpx's sync client tries the API's IPv6
# address first and hangs ~60 s before falling back (the async client races both families).
_SYNC_TRANSPORT = httpx.HTTPTransport(local_address="0.0.0.0", retries=1)


def _sync_get(url: str, timeout: float) -> httpx.Response:
    with httpx.Client(transport=_SYNC_TRANSPORT, headers={"User-Agent": USER_AGENT}, timeout=timeout, follow_redirects=True) as c:
        r = c.get(url)
    r.raise_for_status()
    return r


def get_json_sync(path_or_url: str, timeout: float = 60.0) -> Any:
    """Blocking one-off GET for static assets and small lookups."""
    url = path_or_url if path_or_url.startswith("http") else API_BASE + path_or_url
    return _sync_get(url, timeout).json()


def get_bytes_sync(url: str, timeout: float = 60.0) -> bytes:
    return _sync_get(url, timeout).content
