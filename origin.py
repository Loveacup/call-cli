"""The identity a task belongs to.

`Origin.key()` identifies an exact session, including its audit ID. Standalone
sessions can also share a declared principal; authorization still checks liveness.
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

    def _same_cli_principal(self, other):
        return (self.profile == other.profile == 'standalone'
                and bool(self.session_key)
                and self.session_key != self.session_id and other.session_key != other.session_id
                and (self.session_key, self.platform, self.chat_id, self.thread_id)
                == (other.session_key, other.platform, other.chat_id, other.thread_id))
