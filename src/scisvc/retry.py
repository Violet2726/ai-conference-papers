"""Small, bounded waits shared by safe reads and explicit pre-execution refusals."""

import asyncio
import random
import time
from email.utils import parsedate_to_datetime


async def backoff(attempt: int, retry_after: str | None = None) -> bool:
    if attempt >= 3:
        return False
    delay = 0.6 * 2 ** (attempt - 1) + random.uniform(0, 0.3)
    if retry_after:
        try:
            value = (
                float(retry_after)
                if retry_after.isdecimal()
                else parsedate_to_datetime(retry_after).timestamp() - time.time()
            )
            delay = max(delay, value)
        except (ValueError, OverflowError, TypeError, OSError):
            pass
    # If Retry-After is longer, leave the decision to the reader. Never retry earlier.
    if delay > 12:
        return False
    await asyncio.sleep(delay)
    return True
