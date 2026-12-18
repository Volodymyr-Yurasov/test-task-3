"""Route enumeration shared by the auth and permission tests."""

from fastapi import FastAPI
from fastapi.routing import APIRoute


def effective_routes(app: FastAPI):
    """Routes with their full path and dependant; FastAPI includes routers lazily."""
    for r in app.routes:
        if hasattr(r, "effective_route_contexts"):
            yield from r.effective_route_contexts()
        elif isinstance(r, APIRoute):
            yield r


def v1_operations(app: FastAPI) -> set[tuple[str, str]]:
    """(METHOD, path) of every /api/v1 operation, including routes hidden from OpenAPI."""
    return {
        (method, r.path)
        for r in effective_routes(app)
        if r.path.startswith("/api/v1")
        for method in r.methods - {"HEAD", "OPTIONS"}
    }
