"""Regression test: database work is committed before the response leaves.

A dev-split evaluation run asked for a document 7 ms after uploading it and got a 404 from the
other API worker: the session was committed after the response had been sent (FastAPI's default
for dependencies with ``yield``). Every dependency on ``get_db`` must use ``scope="function"``.
"""

from __future__ import annotations

from typing import Any

from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

from app.api.v1.routes import router
from app.core.deps import get_db


def _walk(dependant: Dependant) -> list[Any]:
    found = []
    for sub in dependant.dependencies:
        # FastAPI may wrap the function; compare by identity of the underlying function.
        if getattr(sub.call, "__wrapped__", sub.call) is get_db or (
            getattr(sub.call, "__qualname__", "") == get_db.__qualname__
            and getattr(sub.call, "__module__", "") == get_db.__module__
        ):
            found.append(sub)
        found += _walk(sub)
    return found


def test_every_session_dependency_commits_before_the_response() -> None:
    routes = [r for r in router.routes if isinstance(r, APIRoute)]
    uses = [d for route in routes for d in _walk(route.dependant)]
    assert len(routes) > 10
    assert uses, "no route uses the database?"
    assert {d.scope for d in uses} == {"function"}
