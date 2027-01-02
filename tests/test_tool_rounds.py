"""An agent that keeps asking for tools is told its last round, and a run that
answers nothing is an error, not "done".

A goal task once spent all its rounds of tools searching the vault and came
back with "(max tool iterations reached)", and the run was saved as done: the
owner would have read "done" over an empty result. Now the model is told,
with the results of its next-to-last round, that the next call is the last
one, and a run with no answer and no artifact ends in ``error``.

The business of the fixtures is fictional on purpose (``acme``).
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from ops_dashboard import brain, orchestrator
from ops_dashboard import db as dbmod
from ops_dashboard import tools as brain_tools

# ── the Anthropic loop (the one MiniMax's Coding Plan runs on) ─────────────

class _Block:
    def __init__(self, **kw):
        self.__dict__.update(kw)

    def model_dump(self):
        return dict(self.__dict__)


class _Messages:
    """Asks for a tool every time, until it reads the note of the last round
    (or forever, when ``obeys`` is False)."""

    def __init__(self, obeys: bool = True):
        self.obeys = obeys
        self.calls: list[dict] = []

    def create(self, **kw):
        kw = dict(kw, messages=list(kw["messages"]))     # the loop keeps growing its list
        self.calls.append(kw)
        last = kw["messages"][-1]["content"]
        told = isinstance(last, list) and any(
            isinstance(b, dict) and b.get("text") == brain.LAST_ROUND_NOTE for b in last)
        if told and self.obeys:
            return SimpleNamespace(content=[_Block(type="text", text="the answer from what I read")])
        n = len(self.calls)
        return SimpleNamespace(content=[_Block(type="tool_use", id="t" + str(n),
                                               name="vault_search", input={"query": "q"})])


def _anthropic(monkeypatch, obeys: bool = True):
    fake = _Messages(obeys)
    monkeypatch.setattr(brain.AnthropicProvider, "_client", lambda self: SimpleNamespace(messages=fake))
    monkeypatch.setattr(brain_tools, "call", lambda name, args: {"ok": True, "result": []})
    return brain.MiniMaxProvider(api_key="k", base_url="https://api.minimax.io/anthropic"), fake


def test_the_model_is_told_its_last_round_and_answers_with_what_it_has(monkeypatch):
    p, fake = _anthropic(monkeypatch)
    out = p.ask_with_tools("sys", [{"role": "user", "content": "hi"}], brain_tools.tools_for_anthropic())
    assert out == "the answer from what I read"
    assert len(fake.calls) == brain.TOOL_ROUNDS
    notes = [i for i, kw in enumerate(fake.calls)
             if isinstance(kw["messages"][-1]["content"], list)
             and any(isinstance(b, dict) and b.get("text") == brain.LAST_ROUND_NOTE
                     for b in kw["messages"][-1]["content"])]
    assert notes == [brain.TOOL_ROUNDS - 1]          # told once, before the last call


def test_a_model_that_never_stops_still_ends_after_the_last_round(monkeypatch):
    p, fake = _anthropic(monkeypatch, obeys=False)
    out = p.ask_with_tools("sys", [{"role": "user", "content": "hi"}], brain_tools.tools_for_anthropic())
    assert out == brain.OUT_OF_ROUNDS
    assert len(fake.calls) == brain.TOOL_ROUNDS


@pytest.mark.parametrize(("asked", "sent"), [(2000, brain.CODING_PLAN_MAX_TOKENS), (None, brain.CODING_PLAN_MAX_TOKENS),
                                             (12000, 12000)])
def test_the_coding_plan_always_leaves_room_to_reason(monkeypatch, asked, sent):
    """M3 reasons before it answers: a task that asked 2000 tokens got nothing but reasoning."""
    p, fake = _anthropic(monkeypatch)
    kw = {} if asked is None else {"max_tokens": asked}
    p.ask_with_tools("sys", [{"role": "user", "content": "hi"}], brain_tools.tools_for_anthropic(), **kw)
    assert {c["max_tokens"] for c in fake.calls} == {sent}


# ── the OpenAI loop ────────────────────────────────────────────────────────

class _Completions:
    def __init__(self):
        self.calls: list[list] = []

    def create(self, **kw):
        msgs = list(kw["messages"])
        self.calls.append(msgs)
        if msgs[-1] == {"role": "user", "content": brain.LAST_ROUND_NOTE}:
            msg = SimpleNamespace(content="the answer", tool_calls=None)
        else:
            call = SimpleNamespace(id="c" + str(len(self.calls)),
                                   function=SimpleNamespace(name="vault_search", arguments='{"query": "q"}'))
            msg = SimpleNamespace(content="", tool_calls=[call],
                                  model_dump=lambda: {"role": "assistant", "content": ""})
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def test_the_openai_loop_tells_the_last_round_too(monkeypatch):
    fake = _Completions()
    monkeypatch.setattr(brain.OpenAIProvider, "_client",
                        lambda self: SimpleNamespace(chat=SimpleNamespace(completions=fake)))
    monkeypatch.setattr(brain_tools, "call", lambda name, args: {"ok": True, "result": []})
    p = brain.OpenAIProvider(api_key="k")
    out = p.ask_with_tools("sys", [{"role": "user", "content": "hi"}], brain_tools.tools_for_openai())
    assert out == "the answer"
    assert len(fake.calls) == brain.TOOL_ROUNDS


# ── the run of a task ──────────────────────────────────────────────────────

@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CONDUCTLOOP_DB_PATH", str(tmp_path / "r.db"))
    monkeypatch.setenv("OPS_AGENT_VAULT", str(tmp_path / "agents"))
    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "r.db")
    dbmod.init_db()
    return monkeypatch


def _run(env, answer: str, calls: tuple = ()) -> tuple[dict, dict]:
    class _Provider:
        name = "minimax"

        def supports_tools(self):
            return True

        def ask_with_tools(self, system, messages, tools, on_tool_call=None, **kw):
            for name, args, result in calls:
                on_tool_call(name, args, result)
            return answer

    env.setattr(orchestrator, "_resolve_agent_ex", lambda task: ("minimax", "m", "", False, False))
    env.setattr(brain, "resolve_provider", lambda *a, **kw: _Provider())
    task_id = dbmod.create_task("acme", "find the channels that lost visits", "compare the weeks")
    out = orchestrator.run_task(task_id, sync=True)
    run = dbmod.get_run(int(out["run_id"]))
    return dict(dbmod.get_task(task_id)), dict(run)


@pytest.mark.parametrize("answer", [brain.OUT_OF_ROUNDS, "(empty response)", "  "])
def test_a_run_that_answered_nothing_is_an_error_not_done(env, answer):
    task, run = _run(env, answer)
    assert run["status"] == "error"
    assert run["error"] == orchestrator.NO_ANSWER
    assert task["status"] == "error"


def test_a_run_that_answered_is_done(env):
    task, run = _run(env, "Direct lost 40 sessions; organic held.")
    assert run["status"] == "done" and task["status"] == "done"
    assert run["error"] is None


def test_a_run_that_wrote_its_artifact_is_done_even_without_a_last_word(env):
    wrote = ("write_artifact", {"title": "t", "body": "b"}, {"ok": True, "result": {"path": "/x.md"}})
    task, run = _run(env, brain.OUT_OF_ROUNDS, calls=(wrote,))
    assert run["status"] == "done" and task["status"] == "done"
