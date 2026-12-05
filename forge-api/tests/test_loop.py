import asyncio

from uvicorn.config import Config

from app.core.loop import selector_loop_factory


def test_uvicorn_resolves_custom_loop_to_selector_loop() -> None:
    factory = Config(app="app.main:app", loop="app.core.loop:selector_loop_factory").get_loop_factory()
    loop = factory()
    try:
        assert isinstance(loop, asyncio.SelectorEventLoop)
    finally:
        loop.close()


def test_factory_returns_fresh_loops() -> None:
    a, b = selector_loop_factory(), selector_loop_factory()
    try:
        assert a is not b
    finally:
        a.close()
        b.close()
