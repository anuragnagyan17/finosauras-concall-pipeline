"""
HTTP utilities, headers, retries, and rate limiting helpers for exchange polling.
Implements exponential backoff, browser header spoofing, and resilient error recovery.
"""

import asyncio
import logging
import random
from collections.abc import Callable, Coroutine
from typing import Any

import httpx

from config import settings

logger = logging.getLogger("watcher.http")

USER_AGENTS = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:132.0) Gecko/20100101 Firefox/132.0",
]


def get_browser_headers(referer: str | None = None, origin: str | None = None) -> dict[str, str]:
    """Generates standard browser headers mimicking a modern desktop client."""
    headers = {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Connection": "keep-alive",
        "Sec-Ch-Ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
        "Sec-Ch-Ua-Mobile": "?0",
        "Sec-Ch-Ua-Platform": '"macOS"',
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
    }
    if referer:
        headers["Referer"] = referer
    if origin:
        headers["Origin"] = origin
    return headers


async def async_rate_limit(seconds: float | None = None) -> None:
    """Asynchronous polite sleep between outbound calls to prevent rate-limiting."""
    delay = seconds if seconds is not None else settings.REQUEST_DELAY_SECONDS
    # Add slight random jitter (10-25%)
    jittered = delay * (1.0 + random.uniform(0.1, 0.25))
    await asyncio.sleep(jittered)


async def execute_with_retry(
    coro_func: Callable[[], Coroutine[Any, Any, httpx.Response]],
    max_retries: int | None = None,
    backoff_factor: float | None = None,
    operation_name: str = "HTTP Request",
) -> httpx.Response | None:
    """
    Executes an async HTTP request with exponential backoff and graceful error handling.
    Catches timeouts, connection errors, and HTTP status codes >= 500, returning None if failed.
    """
    retries = max_retries if max_retries is not None else settings.MAX_RETRIES
    backoff = backoff_factor if backoff_factor is not None else settings.BACKOFF_FACTOR

    for attempt in range(1, retries + 1):
        try:
            response = await coro_func()
            if response.status_code in (200, 206):
                return response
            elif response.status_code in (403, 404, 429):
                logger.warning(
                    f"[{operation_name}] HTTP {response.status_code} received on attempt {attempt}/{retries}. "
                    f"Response text snippet: {response.text[:120]!r}"
                )
                if response.status_code == 429:
                    wait_time = (backoff ** attempt) + random.uniform(1.0, 3.0)
                    logger.info(f"Rate limited (429). Backing off for {wait_time:.1f}s...")
                    await asyncio.sleep(wait_time)
                    continue
                # For 403 or 404, retry once or return
                if attempt == retries:
                    return response
            else:
                logger.warning(f"[{operation_name}] Unexpected status {response.status_code} on attempt {attempt}")
        except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
            logger.warning(f"[{operation_name}] Network error on attempt {attempt}/{retries}: {exc}")
        except Exception as exc:
            logger.error(f"[{operation_name}] Unexpected error on attempt {attempt}/{retries}: {exc}", exc_info=True)
            return None

        if attempt < retries:
            wait_time = (backoff ** attempt) + random.uniform(0.5, 1.5)
            logger.info(f"[{operation_name}] Retrying in {wait_time:.1f}s...")
            await asyncio.sleep(wait_time)

    logger.error(f"[{operation_name}] Failed after {retries} attempts.")
    return None
