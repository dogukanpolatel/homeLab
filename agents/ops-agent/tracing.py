"""Traces in Langfuse: one trace per message, with every step under it.

LiteLLM traces the model calls by itself, but it never sees a button press, a rule, a
tool call or an approval. This file adds those. for_litellm() tells LiteLLM which trace
a model call belongs to, so both parts end up in the same tree.

Without the LANGFUSE_* variables nothing is sent and the app works the same.
"""
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Thread

from langfuse import Langfuse, propagate_attributes
from opentelemetry.propagate import inject

ON = "LANGFUSE_PUBLIC_KEY" in os.environ
langfuse = Langfuse(tracing_enabled=ON)  # reads LANGFUSE_PUBLIC_KEY, _SECRET_KEY and _HOST
project = None  # its id is part of every link
current = ContextVar("current", default={})  # name, session and user of the running trace


def find_project():
    """In the background: the chat must not wait when Langfuse is slow or down."""
    global project
    while not project:
        try:
            project = langfuse.api.projects.get().data[0].id
        except Exception as e:
            print(f"  [trace] Langfuse not reachable: {type(e).__name__}")
            time.sleep(60)


if ON:
    Thread(target=find_project, daemon=True).start()


@contextmanager
def trace(name, session, user, input, tags=()):
    """The outer box: one message, or one decision."""
    user = user or "isimsiz"
    current.set({"trace_name": name, "session_id": session, "trace_user_id": user})
    with propagate_attributes(trace_name=name, session_id=session, user_id=user, tags=list(tags)):
        with langfuse.start_as_current_observation(name=name, input=input) as span:
            yield span


def step(name, **what):
    """A box inside it. as_type is "agent", "tool" or "span"."""
    return langfuse.start_as_current_observation(name=name, **what)


def note(name, **what):
    """A single moment without a duration, for example a rule that was applied."""
    if ON:
        langfuse.create_event(name=name, **what)


def for_litellm(name):
    """Extra arguments of a model call. The "traceparent" header carries the trace id and
    the current box; LiteLLM puts its own box under that one."""
    headers = {}
    if ON:
        inject(headers)
    return {"extra_headers": headers, "extra_body": {"metadata": {**current.get(), "generation_name": name}}}


def link():
    """Address of the current trace in Langfuse, or None."""
    if ON and project:
        return f"{os.environ['LANGFUSE_HOST']}/project/{project}/traces/{langfuse.get_current_trace_id()}"
