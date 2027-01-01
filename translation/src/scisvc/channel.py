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
# One terminology request per part. Limit generation by the size of the
# answer (64 tokens per bilingual pair plus JSON framing), not the excerpts.
GLOSSARY_BUILD_LIMIT = 60
GLOSSARY_OUTPUT_LIMIT = 256 + 64 * GLOSSARY_BUILD_LIMIT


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
    """One input stream, with at most one outstanding reply per callback thread."""

    def __init__(self, emit):
        self.emit = emit
        self.sequence = 0
        self.replies = threading.Condition()
        self.pending: dict[int, dict | None] = {}
        self.reading = False
        self.closed = False

    def complete(self, messages, *, request_kind: str, json_mode: bool = False):
        with self.replies:
            if self.closed:
                raise ServiceError("MODEL_CHANNEL_INVALID", "The model channel closed.", 502)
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
            self.pending[number] = None
        while True:
            with self.replies:
                self.replies.wait_for(
                    lambda: self.closed or self.pending[number] is not None or not self.reading
                )
                if self.closed:
                    raise ServiceError("MODEL_CHANNEL_INVALID", "The model channel closed.", 502)
                if (response := self.pending[number]) is not None:
                    del self.pending[number]
                    if response.get("error"):
                        raise ServiceError(
                            response["error"], "The broker refused the request.", 502
                        )
                    return response["content"], Counters(response["input"], response["output"])
                self.reading = True
            # Release the condition while blocking on the pipe. Even if this
            # callback reads a neighbour's reply, that neighbour can return
            # immediately and send its next request.
            try:
                reply = json.loads(sys.stdin.readline(2 * 1024 * 1024))
                target = reply["number"]
                with self.replies:
                    if (
                        type(target) is not int
                        or self.pending[target] is not None
                        or not (
                            reply.get("error") or {"content", "input", "output"} <= reply.keys()
                        )
                    ):
                        raise ValueError
                    self.pending[target] = reply
            except (ValueError, KeyError, TypeError, OSError):
                with self.replies:
                    self.closed = True
            finally:
                with self.replies:
                    self.reading = False
                    self.replies.notify_all()
