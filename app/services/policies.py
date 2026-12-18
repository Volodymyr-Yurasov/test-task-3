"""Policy documents shipped with the app (policies/<name>.md, with a small front matter)."""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.errors import APIError

POLICY_DIR = Path(__file__).resolve().parents[2] / "policies"
POLICIES = {"refunds"}


@dataclass(frozen=True)
class Policy:
    name: str
    version: str
    updated: str
    content: str
    content_type: str = "text/markdown"


@lru_cache
def load_policy(name: str) -> Policy:
    if name not in POLICIES:
        raise APIError(
            404,
            "policy_not_found",
            "There is no policy with that name.",
            hint=f"Available policies: {', '.join(sorted(POLICIES))}.",
            details={"available": sorted(POLICIES)},
        )
    raw = (POLICY_DIR / f"{name}.md").read_text(encoding="utf-8")
    _, header, body = raw.split("---\n", 2)
    meta = dict(line.split(": ", 1) for line in header.strip().splitlines())
    return Policy(name=name, version=meta["version"], updated=meta["updated"], content=body)
