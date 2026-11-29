"""The identity a task belongs to.

`Origin.key()` is the canonical identity string: two origins are the same principal
exactly when their keys match. Everything that decides ownership compares keys, so
this type is the single place that defines what an identity is.
"""
from __future__ import annotations

import dataclasses
import json


@dataclasses.dataclass(frozen=True)
class Origin:
    profile: str
    session_id: str
    session_key: str
    platform: str = 'cli'
    chat_id: str = ''
    thread_id: str = ''

    def key(self):
        return json.dumps(dataclasses.asdict(self), sort_keys=True)
