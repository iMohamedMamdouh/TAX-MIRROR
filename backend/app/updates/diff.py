"""Field-level diff between the published version and a draft (lists of objects are keyed by their id)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel

from app.updates.figures import _leaves

IGNORED = {"version", "status", "reviewed_by", "reviewed_at"}


class Change(BaseModel):
    path: str
    kind: Literal["added", "removed", "changed"]
    old: Any = None
    new: Any = None


def diff_payloads(old: dict | None, new: dict) -> list[Change]:
    a = dict(_leaves(old)) if old else {}
    b = dict(_leaves(new))
    out: list[Change] = []
    for path in list(a) + [p for p in b if p not in a]:
        if path.split(".")[0].split("[")[0] in IGNORED or path.endswith("].id"):
            continue
        if path not in b:
            out.append(Change(path=path, kind="removed", old=a[path]))
        elif path not in a:
            if b[path] in (None, [], ""):
                continue
            out.append(Change(path=path, kind="added", new=b[path]))
        elif a[path] != b[path]:
            out.append(Change(path=path, kind="changed", old=a[path], new=b[path]))
    return out
