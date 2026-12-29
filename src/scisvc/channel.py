"""The isolated renderer receives no model address or provider credential."""

from __future__ import annotations

import json
import os
import sys
import threading
from dataclasses import dataclass
from typing import Protocol

from scisvc.errors import ServiceError

PART_PAGES = 20


def protocol_output():
    """Reserve the pipe for framed responses before reading an untrusted PDF.

    Native PDF and font libraries can write diagnostics straight to fd 1,
    independently of Python logging. They must never become protocol frames.
    """
    sys.stdout.flush()
    channel = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
    with open(os.devnull, "wb") as sink:
        os.dup2(sink.fileno(), 1)
    return channel


@dataclass(frozen=True)
class Counters:
    prompt_tokens: int | None
    completion_tokens: int | None

    @property
    def total_tokens(self):
        if self.prompt_tokens is None or self.completion_tokens is None:
            return None
        return self.prompt_tokens + self.completion_tokens


class Completions(Protocol):
    def complete(
        self, messages: list[dict[str, str]], *, request_kind: str, json_mode: bool = False
    ): ...


class WorkerChannel:
    def __init__(self, emit):
        self.emit = emit
        self.lock = threading.Lock()
        self.sequence = 0
        self.replies = threading.Condition()
        self.next_reply = 1

    def complete(self, messages, *, request_kind: str, json_mode: bool = False):
        with self.lock:
            self.sequence += 1
            number = self.sequence
            self.emit(
                dict(
                    type="completion",
                    number=number,
                    messages=messages,
                    request_kind=request_kind,
                    json_mode=json_mode,
                )
            )
        # Separate the send lock from the ordered response stream. A second
        # independent batch can be in flight while the first waits for I/O.
        with self.replies:
            self.replies.wait_for(lambda: self.next_reply == number)
            try:
                raw = sys.stdin.readline(2 * 1024 * 1024)
                response = json.loads(raw)
                if response["number"] != number:
                    raise ValueError
                if response.get("error"):
                    raise ServiceError(response["error"], "The broker refused the request.", 502)
                return response["content"], Counters(response["input"], response["output"])
            except (ValueError, KeyError, TypeError, OSError):
                raise ServiceError(
                    "MODEL_CHANNEL_INVALID", "The model channel closed.", 502
                ) from None
            finally:
                self.next_reply += 1
                self.replies.notify_all()
