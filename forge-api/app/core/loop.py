"""Event-loop factory for uvicorn.

psycopg's async mode cannot run on Windows' default ProactorEventLoop, so the API server is started
with ``--loop app.core.loop:selector_loop_factory``. uvicorn uses a custom ``--loop`` import string
directly as the loop factory: a zero-argument callable returning a new event loop.
"""

from __future__ import annotations

import asyncio


def selector_loop_factory() -> asyncio.AbstractEventLoop:
    return asyncio.SelectorEventLoop()
