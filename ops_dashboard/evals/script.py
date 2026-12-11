"""Script cassettes: the turns of a model, written by hand.

A script cassette (``"kind": "script"``) is not a recording: it is the list of
answers the model gives, one per turn, in order. The suites that drive a
multi-turn agent (the browser, the coding path) use it so the run is
deterministic, offline and without keys.

The requests are NOT compared with the cassette (the prompts of an agent carry
the state of the run, so they change with every case): what the checks judge
is what the agent DID with the turns it was given — the actions it executed on
the page, the files it wrote, the commit it made.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import cassette as _cassette


@dataclass
class ScriptProvider:
    """Replays ``turns`` in order, one per ``ask``. No request matching: the
    agent's prompts contain per-run state; the checks judge the effects."""

    path: Path
    name: str = "script"
    model: str = "script"
    calls: list[dict] = field(default_factory=list)
    error: _cassette.CassetteError | None = None
    last_usage: dict | None = None
    stale_system: bool = False
    _turns: list[str] | None = None

    def ask(self, system: str, messages: list[dict], **kwargs: Any) -> str:
        self.calls.append({"system": system, "messages": [dict(m) for m in messages]})
        try:
            if self._turns is None:
                data = _cassette.load(self.path)
                turns = data.get("turns")
                if data.get("kind") != "script" or not isinstance(turns, list) or not turns:
                    raise _cassette.CassetteError(f"not a script cassette: {self.path.name}")
                self._turns = [json.dumps(t) if isinstance(t, dict) else str(t) for t in turns]
            if len(self.calls) > len(self._turns):
                raise _cassette.UnexpectedCall(
                    f"model called {len(self.calls)} times; script has {len(self._turns)} turns")
            self.last_usage = {"input_tokens": 0, "output_tokens": 1}
            return self._turns[len(self.calls) - 1]
        except _cassette.CassetteError as e:
            self.error = e
            raise
