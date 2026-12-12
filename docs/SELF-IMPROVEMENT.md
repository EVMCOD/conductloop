# Self-improvement: how this repository improves itself

This is the directive. It says what "better" means here, what the loop is
allowed to do on its own, what has to be measured, and who decides what.

It is not a wish list: every rule below is either a number the app keeps or a
rule that the sessions read before they start.

## The loop

```
task queued → session claims it → agent works in its own worktree
            → commits on cl/<role>/<id> → dry-merge check
            → needs_review → the owner applies the branch → done
```

Two ends of it, both measurable:

| End | Where it is written | What it says |
|---|---|---|
| What the loop learned | `learning_observations` → `lessons` | the failures of this repository, and the rule that came out of each one |
| What the rules were worth | `learning_outcomes` | for every rule that went into a task: did it help? |

The rules that are approved go into the **first prompt** of every task (the
event `learning.lessons_injected`), at most five of them. That block is the
only channel the director has into a session that is already running: a rule
is a directive that the agent reads before it starts.

The same lessons reach the chat (`<lessons>` in the system prompt), so the
directive is the same in both places.

## What counts as an improvement

A change is an improvement only when it moves a number the product keeps:

1. **The evals move.** `python -m ops_dashboard.evals run` is offline,
   deterministic and needs no keys. The CI fails if a required case fails or
   if any suite drops more than 5 points against `evals/baseline.json`
   (policy D9/D10).
2. **The app answers.** No route answers 500. The zero-500 test of every
   `routes_*.py` is the floor, not the goal.
3. **The task closes.** A task ends in `done` with a verdict, not waiting for
   ever in `needs_review`.

A task that moves no number is not an improvement: it is a cost.

## The current objective

**A session keeps working until its gate is green.**

The objective before this one is closed: the measurement of the rules can say
no now (the verdict of the session and the rescue are two different facts, and
the report says 58.3 % where it used to say 100 %). What the loop learned from
it is the objective of this batch.

A session stops when its CLI exits, and the only thing it measures is whether
the worktree is dirty. A session that wrote three files that do not solve the
task, one that left a conflict with the base and one that broke a required
eval stop exactly like one that did the right thing — and a session that is
not done has no way to say "I am not done". Three of the eleven tasks of the
batch before this one failed in their session and the director had to finish
them by hand.

**The number of this batch:** 0 runs that spend budget without advancing the
branch go on (today: nothing measures what a run moved, and 25 of the 60
verdicts of the batch were rescued by hand).

The three tasks of the batch, in this order, because the order is the point:

| Task | The number it moves |
|---|---|
| A session measures what its run moved before it stops (the gate: did the branch advance, does it integrate, do the evals hold) | 0 runs that spend budget without advancing the branch go on (today: the loop does not know what a run moved) |
| A session that leaves the gate red goes on, and its limits are per cycle | 0 sessions end in a verdict of failure while their gate was red and their work was kept (today: 1 of the 3 sessions the director had to finish by hand) |
| A session that lives for hours holds its slot, beats and reports like a session that lives for minutes | 0 persistent sessions are marked stalled while they are in a cycle (today: the product cannot tell a session that is measuring its gate from a dead one) |

The gate comes first because persistence amplifies whatever is already there:
an agent that explores without writing does not become a better agent because
it is given twenty-four hours. What makes a long session safe is that every
cycle has to answer whether it moved the task.

The limits of a session become the limits of a cycle: 45 minutes, two
resumes and 120 iterations per cycle, and the budget — which is already the
limit the product enforces — for the task.

## The batch before this one

**Coding.** While this is the objective, every task of the queue is about the
coding path of the product: the sessions that write code, their worktrees,
their commits, their diffs and the way they reach a PR.

**The number of that batch:** *the number a coding task declares travels to its
deliverable.*

A task that declares the number of the product it moves keeps that number in
the database and in the card of the chat, and it stops there: the deliverable
of a session is a branch, and the pull request the owner opens in GitHub says
nothing about what the task was for. The number is the thing that tells
whether the work was worth it, and the deliverable is where that question is
asked.

The tasks of that batch, each with the number it moved:

| Task | The number it moves |
|---|---|
| The number of a task travels to the deliverable (the URL of the comparison, the branch, the local apply) | 100% of the branches of a task that declares a number carry it (today: they do — the session writes the trace of the task with its work) |
| An evals suite of the path the owner walks (chat, task, session, branch, pull request) | the path of the owner is measured by the gate (today: it is — the suite `owner-path`, 5 cases, one per link) |

What it moved, measured:

- the number a task declares reaches its deliverable: the comparison URL the
  product hands to the owner carries the title and the body of the pull
  request, the branch carries `.conductloop/task-<id>.md`, and `apply-local`
  leaves that file in the repository of the owner. The seven coding tasks of
  the loop that declare a number get back exactly the number they declare
  (today: 7 of 7 — before this batch, 1 of 7).
- the path of the owner is measured by the gate: the suite `owner-path` has
  one case per link (the chat, the task, the session, the branch, the pull
  request), and the whole run goes from 55/55 to 60/60.
- three defects of the loop itself, found by the loop: a session no longer
  closes while its CLI is alive (and its verdict never contradicts its own
  timeline), the agent of a session can create a file again (`--tools`
  decides the set of tools and `--allowedTools` the permissions, and the
  product was passing only the second one), and the report of the rules can
  say "this one did not help" (the verdict of the session and the rescue of
  the owner are two different facts).

The batch before this one was *the Windows build of the product passes its
own CI*: the job had been red for three weeks with 44 failures nobody read,
because the two required checks were green and the loop kept merging. It
found that the agent could not write a single file on Windows (the atomic
write used `O_DIRECTORY` and `dir_fd`, which only POSIX has), that a session
could not stop its own CLI (`os.killpg`, also POSIX only), and that the
paths of the product came out with the separator of Windows. The job reports
0 failures.

Before that one: *the routes the owner uses do not answer 500* — nineteen
routes answered 500 to a body that was not a JSON object, and the family was
closed once, in the request layer, with a sweep test that enumerates the
routes from the registry. And before that: *the tasks that end in a verdict
instead of blocking on the environment*, which landed the suite of evals that
measures the coding path (the gate now measures coding: 60/60), the preflight
that checks the environment before the first turn, the rule that a task says
which number it moves, and the detection of a CLI that says nothing.

## The rules that go into every task

These are the lessons the director keeps active. They are in the first
prompt of every task and every chat, and they are the only thing the director
can say to a session that is already running.

1. **One task, one objective, one number.** Say which number the task moves
   (an eval score, the share of 500s, a time). If the task names no number,
   do not start: ask for it.
2. **The deliverable is the change, not the test of the change.** A task that
   only adds tests to code that does not change moves no number.
3. **Report what you ran.** Run the offline evals and the tests of the files
   you touched before finishing, and say exactly what you ran. A branch is
   merged only with its checks in green. Never claim a test passed that you
   did not run.

The repository adds its own two, learned from its own failures: the task did
not finish in the time it was given, and the provider's usage limit was
reached. Both say the same thing: smaller steps.

## Where the number of a task lives

The first rule is not a sentence in a prompt: it is a door in the code
(task #158).

| Where | What |
|---|---|
| `session_tasks.metric` | the number the task moves, written in the task itself |
| `ops_dashboard/sessions/objective.py` | the one that reads a text and says whether it names a number |
| the first prompt of the session | the line `The number this task moves: …` |
| the card of the chat | the same number, under the title of the session |
| the comparison URL of the pull request | the title and the body GitHub pre-fills with it |
| the branch of the session | the file `.conductloop/task-<id>.md`, with the number and the summary of the task |
| the repository of the owner | the same file, after `apply-local` merges the branch |

The number has to reach the deliverable: the branch, the pull request and
the merge of the branch are what the owner sees, and they said nothing about
what the task was for (task #162). Two things carry it now.

The comparison URL the product hands to the owner carries the title and the
body of the pull request in its query string, so GitHub pre-fills the form
and the owner only has to click.

The branch carries a file — `.conductloop/task-<id>.md` — with the number
and the summary of the task, so a pull request opened by hand, or by another
tool, shows it too. The merge of the branch (`apply-local`) leaves that file
in the repository of the owner.

A task that names no number writes nothing that pretends to be one: no file
is written, and the answer there is the question the session already asks.

A coding task born in the chat that names no number is **not started**. In
its first turn the session asks the person — "which number of the product
does this task move?" — and the task goes back to the queue, waiting for the
answer. The answer is the next message of the chat (or
`POST /api/sessions/tasks/<id>/metric`): the number is written in the task
and the session that asked starts again with that very task.

The number can also be written in the task before it starts: in its title
("Raise the evals score to 52/52") or in its `metric` field. The session
reads it from there, and writes it back into the task, so the card of the
chat shows it too.

The gate is on the tasks the loop creates on its own — the ones born in the
chat, which is where the queue of cheap work came from. A task the owner
writes by hand in the sessions page is their own call: they wrote it, they
know why.

## The measurement of the rules

A rule that was injected is not a rule that works. The only way to know is to
watch the tasks that carried it: `ops_dashboard/learning/impact.py` writes
down how every task that started with a rule went, and `/api/learning/impact`
is the report of it.

| What the session did | What is written down |
|---|---|
| it brought the task through (`done`, `needs_review`) | `helpful` |
| it failed (`blocked`, `failed`) | `neutral` |
| somebody finished the task by hand after the session failed | the failure stands, and the rescue is a fact of its own (`rescued`) |

The rescue is a separate fact and not the same verdict written twice: a task
that came through because somebody finished it by hand is not a task that
came through on its own, and the rules that were in it did not make it come
through. So the report says both numbers — the tasks that came through on
their own and the ones that had to be rescued — and the rate counts only the
tasks that came through without a rescue.

Before task #167 the report could only say 100%: the verdict of the owner
(the accept of the review) replaced the verdict of the session, and the five
rules that had gone into each of the rescued tasks were counted as five
rules that work. The migration 52 repairs the rows the loop measured wrong:
it reads the timeline of every task, and the tasks whose session failed and
that the owner accepted afterwards are what they were — failures that a hand
carried. On the live database of 12 Dec 2026 that moves the share of the
rules that helped from 100% (55 of 55) to 54.5% (30 of 55).

A rate over three tasks is a trend, not a rule: the report says when the
sample is too small to read anything into it (`enough`, 20 tasks).

## When the CLI of a session says nothing

A code session runs its task with Claude Code, a subprocess whose output the
runner reads. When it has produced nothing for a while and the session has
nothing else to do, the session is idle, not working — and a session that
waits for nothing burns the wall clock of the session and the budget of its
iterations with it. On 11 Dec 2026 three of the five coding tasks of the
batch ended that way: the agent had finished its work, ran the suite of the
repository in the background and polled it, and the session reached its 45
minutes with the work done.

**The number it moves:** 0 minutes of a session spent with the CLI quiet
(today: up to 45 minutes per task, 3 of the 5 tasks of the batch).

So the runner watches how long the CLI has been quiet.

| Where | What |
|---|---|
| `code_agent_quiet_s` in `config.json`, or `CONDUCTLOOP_SESSIONS_QUIET_S` | the quiet time: 20 minutes by default, never shorter than 15 (a full run of the tests needs it), never longer than 6 hours |
| `ops_dashboard/sessions/limits.py` (`resolve_quiet_s`) | the floor and the ceiling of the setting |
| the event `agent.idle` | why the session stopped, with the quiet time it measured |
| the event `agent.cli_session` | the Claude Code session a task can be continued with |

When the quiet time passes, the runner stops the CLI, leaves the task in
flight (it is not blocked and it is not failed) and says why in the timeline.
What the agent wrote stays in its worktree, and the next run of the task
continues with the context it had: the CLI is resumed with `--resume`.

A session the person cancelled is a different thing, and the two answers are
never confused: the task goes back to the queue.


## What the director does

- **Decides the objective of the queue, one objective at a time.** A queue with
  no objective fills itself with whatever is cheapest to do.
- **Merges.** A branch is merged only when its checks are green and its task
  says which number it moves.
- **Seeds the learning system.** The failures that repeat become active rules
  of this repository; the rest stay as observations waiting for a click.
- **Closes the loop.** Every task ends with a verdict, and the verdict is
  measured: the work that came through on its own is written down as
  `helpful`, a failure as `neutral`, and a task that somebody finished by
  hand as a rescue — the rules that were in it did not carry it.
- **Keeps the gate open.** A red CI on `main` stops every merge: it is the
  first thing to fix, not the last.
- **Keeps the running code honest.** A session that runs a copy of the code
  (a worktree, an old bundle) is a session that learns nothing: it writes
  what it knows, not what `main` knows. On 8 Dec the server that ran the
  sessions was serving `worktrees/ops-dashboard-live/136/ops_dashboard`, and
  the app installed in `/Applications` is a build of 1 Dec. The code that
  runs the loop is part of the loop.

## What the director does not do

- Approve its own work. The verdict is the owner's.
- Accept a task with no number.
- Merge a branch whose evals fell.

## The state of the loop

Measured on the live database on 11 Dec 2026, after the first batch of the
objective (coding), and on 12 Dec 2026, after the second one:

| Number | Value |
|---|---|
| tasks run | 159 (159 commits on `main`) |
| tasks with a verdict | 128 `done` |
| tasks still waiting for a review | 0 |
| tasks blocked | 23 (the failures are learned from) |
| tasks cancelled | 2 (no objective; the in-app browser does not exist in this build) |
| tasks free in the queue | 5 |
| failures learned from | 6 observations of 28 failures (12 usage-limit, 5 malformed answer, 5 timeout, 4 interrupted, 1 browser unavailable) |
| active rules | 5 (3 global, 2 of this repository) |
| outcomes measured | 15 — the 5 rules of the 3 tasks that started with them, all of them `helpful` |
| outcomes measured after the batch of 12 Dec | 55 — the 5 rules of the 11 tasks that started with them: 30 `helpful`, 25 rescued by hand (a rate of 54.5 %, and the report says the sample of 11 is too small to read anything into) |
| evals | 60/60, 100.00, equal to the baseline (the `coding` suite is 7 of the 60 and the `owner-path` suite is 5 of them) |
| sessions holding a slot | 0 of 159 |
| files locked by a dead session | 0 |
| checks that could merge | green since 11 Dec (the CI of `main` had been red from 8 to 11 Dec: the mypy ratchet, and eight tests that had been broken on `main`) |

The loop ran for two months and learned nothing: the failures were never
written down, the verdicts were never recorded, the queue drifted into
whatever was cheapest to do (a test per route), and the gate that was
supposed to stop a bad merge had been closed for days. The table above is
the starting point, not the goal.

## Merging a branch that is not in `main`

A branch that is not an ancestor of `main` is not a branch to merge: it is a
branch to read. Before it is applied:

1. **Compare the files, not the branch.** The work of 4 of the 121 tasks was
   already in `main` (the same tests, written by another task), and their
   branches carried only scratch files (`probe_tmp.py`, `routes_browser_fixed.bak`).
2. **Never merge an old snapshot.** Those branches were older than `main`:
   merging them would have removed 554 lines of `server.py` and 61 of
   `agents.css`. Their verdict was "the work is in main", and the branch was
   left alone.
3. **What is left over is a decision, not a cleanup.** A task whose work is
   in `main` is `done`; a task that cannot succeed in this build is
   `cancelled`, with the reason; a task that failed is `blocked`, and its
   failure is learned from.

## Reading the loop's own numbers

| Question | Where |
|---|---|
| Which tasks are still waiting for a verdict? | `session_tasks` by status |
| Which failures keep coming back? | `/api/learning/observations` |
| Which rules are worth keeping? | `/api/learning/impact` |
| Did the product get better? | `python -m ops_dashboard.evals run` |

## A session never closes while its CLI is alive

A code session is working while its CLI is alive. The heartbeat of the session
only beats between the iterations of the runner, so a CLI that is inside a long
turn (a test suite, a long file) looks like a session that is dead. On 12 Dec
2026 (session 164, task #163) the watchdog of the supervisor marked that
session `stalled` while its CLI was alive and working, the resume started a
SECOND CLI of the same session on the same worktree, the second CLI exited
first, judged the work (clean: the first CLI had not written yet) and closed
the session with the verdict "the agent changed nothing" and the task
`blocked` — while the first CLI kept working for minutes and wrote the fix
(80 lines) and its test into a session that was already closed. Nobody
committed that work.

**The number it moves:** 0 coding tasks that end with the verdict "the agent
changed nothing" while the timeline of their session says the agent wrote a
file (today: 1 of the last 2 Claude Code sessions — session 164 of 12 Dec
2026).

So the runner of the Claude Code path says whether its CLI is alive, and the
supervisor and the routes of the sessions ask it.

| Where | What |
|---|---|
| `SessionRunner.cli_alive` (`ops_dashboard/sessions/runner.py`) | whether the CLI of the session is running; the built-in runner has none |
| `AgentCliRunner.cli_alive` (`ops_dashboard/sessions/agent_cli.py`) | the truth: the runner holds the process of the CLI |
| `Supervisor.cli_alive` (`ops_dashboard/sessions/supervisor.py`) | what the supervisor asks before it stalls a session, resumes it or starts it |
| the event `agent.cli_alive` | a second CLI was not started on a worktree that had one |

The rules that follow from it:

- a session whose CLI is alive is **not** marked `stalled`: the heartbeat is
  not the truth about the session, the CLI is;
- a session whose CLI is alive is **not** resumed with a second CLI: the
  session waits for the one it has (`409 cli_alive`);
- a session whose CLI is alive is **not** closed under it (`409 cli_alive`):
  the person stops it first;
- the verdict "the agent changed nothing" is said only when the session wrote
  nothing at all: no file changed in the worktree **and** no write in the
  timeline of the session. A verdict that contradicts the timeline is a
  verdict nobody can trust;
- the work a live CLI leaves behind is kept: the task goes to `needs_review`
  (the work is there, it has to be reviewed and committed), never to
  `blocked`.

## The tools of the agent of a session

The tools an agent has and the permissions it has are two different flags of
Claude Code: `--tools` is the set of tools the CLI offers, `--allowedTools` is
what it may do with them. The product passed only the second one, so the CLI
decided the set itself — and in its minimal mode (`--bare`) the Write tool was
not among the tools it offered. The agent of every session of the Claude Code
path heard "No such tool available: Write" and had to create its files with a
shell redirect instead of the tool it was offered. On 12 Dec 2026 it was 3 of
the last 3 sessions, and one of them (task #163) lost its first attempt at a
change to that error.

**The number it moves:** 0 sessions of the Claude Code path where the agent
cannot create a file with the tool it was offered (today: 3 of the last 3
sessions, 12 Dec 2026).

So the session asks for the tools it needs with `--tools`, and the CLI says
which tools it really has when it starts.

| Where | What |
|---|---|
| `ops_dashboard/sessions/agent_cli.py` (`TOOLS`) | the tools the session asks for: Read, Edit, Write, Glob, Grep, TodoWrite and Bash |
| `ALLOWED_TOOLS` | the permissions of the session, unchanged: the same commands, and nothing that takes the agent out of its worktree |
| the preface of the session | what the agent can use, said before it starts |
| the event `agent.tools` | the tools the CLI really offered |

When the CLI does not offer the Write tool anyway, the session does not let
the agent spend a turn on it: it stops the CLI before the first turn and
starts the task again with a first prompt that says what the agent really
has and how to create a file without the tool.

## What a run moved

A session used to stop when its CLI exited, and the only thing it measured was
whether the worktree was dirty: a session that wrote three files that do not
solve the task, that left a conflict with the base or that broke a required
eval stopped exactly like one that did the right thing. In the batch that
closed on 12 Dec 2026, 25 of the 60 verdicts had to be rescued by hand.

**The number it moves:** 0 runs that spend budget without advancing the
branch go on (today: nothing measures what a run moved, and 25 of the 60
verdicts of the batch were rescued by hand).

So, at the end of every run, the session measures three things and writes them
in its timeline (the event `run.measured`):

1. **did the branch advance?** the commits ahead of the base (`info.ahead`),
   the files the run left in the worktree (`info.changed`) and the files of
   the branch against the base (`info.files_vs_base`);
2. **does the branch integrate?** the dry-merge against the base
   (`worktrees.dry_merge`): clean, or the files that clash;
3. **do the product's own measurements hold?** the offline evals of the
   repository (`python -m ops_dashboard.evals run` and `runner.compare`
   against `evals/baseline.json`): a required case that fails, or a drop of
   more than 5 points.

The evals cost no provider call: they are offline and deterministic, they
replay cassettes through the real code, and the network is blocked while they
run. They only run when the repository has them (`evals/` with its
`baseline.json`): a repository without evals is measured by the other two
things, and the event says so. The desktop build does not ship the harness:
there the evals cannot be measured, and the event says that too.

| Where | What |
|---|---|
| `ops_dashboard/sessions/gate.py` | the three measurements and the evidence of each one |
| `SessionRunner._measure` (`ops_dashboard/sessions/runner.py`) | the event `run.measured` of the timeline |
| `SessionRunner._verdict` | the verdict of the session, built on the measurement |
| `AgentCliRunner._work_left` (`ops_dashboard/sessions/agent_cli.py`) | what the run of the Claude Code path left behind |

The rules that follow from it:

- a run that advanced the branch and left the gate green ends as before: the
  commit, the dry-merge, `needs_review`;
- a run that advanced the branch and left the gate red ends saying what is
  red, with the evidence, in the event and in the summary of the task;
- a run that did not advance the branch ends the task: the session never
  starts another run of it. The task goes to `needs_review` with the work the
  run left, or to `blocked` when it left nothing at all, and the reason says
  which of the three things was measured;
- the gate judges a run that finished: a run that was cut short (the quiet
  time, the time it was given, a cancellation) is not judged, it is continued.

## The cycles of a session

A session whose gate is red used to stop there: the person had to read what
was red and send the session back by hand. The work was already in the branch,
but the session ended in a verdict that said "failed" while its work was
kept.

**The number it moves:** 0 sessions end in a verdict of failure while their
gate was red and their work was kept (today: 1 of the 3 sessions the director
had to finish by hand).

A **cycle** is one run of the CLI plus the gate at its end. When the gate is
red — a conflict with the base, a required eval that fails, a drop of the
evals — the session does not stop: **it goes on**. The CLI is resumed with
its transcript (`--resume`) and the **first prompt of the new cycle carries
what the gate said**: which of the three things is red, with the evidence,
and the instruction to fix it before doing anything else.

The session ends when:

- the gate is green (the commit, the dry-merge, `needs_review`), as today;
- a cycle did not advance the branch (the gate of the task before this one);
- two cycles in a row left the gate red: the reason says so and the work of
  the task is kept (`needs_review`, never a verdict of failure);
- the budget is spent (the session is `paused` with its work kept, never
  `blocked`) or the person cancels it (the task goes back to the queue and
  the work stays in its worktree).

The three limits that stop a session today are **per cycle**: the time of a
run (45 minutes), the resumes of a run (two) and the iterations of a session
(120) are the limits of ONE cycle. A session that goes on to a second cycle
starts it with a full budget of turns, and with its own time.

The cap of the session is the number of cycles: `code_agent_max_cycles` in
the config of the app, `CONDUCTLOOP_SESSIONS_MAX_CYCLES` in the environment,
and **one by default** — the behaviour of today — with a maximum of ten.

| Where | What |
|---|---|
| `ops_dashboard/sessions/cycles.py` | the cycle, the prompt that carries the gate, the events of the timeline |
| `SessionRunner.run_task` (`ops_dashboard/sessions/runner.py`) | the loop of the cycles of the built-in path |
| `AgentCliRunner.run_task` (`ops_dashboard/sessions/agent_cli.py`) | the loop of the cycles of the Claude Code path |
| `limits.resolve_max_cycles` (`ops_dashboard/sessions/limits.py`) | the setting of the number of cycles |

The timeline says, for every cycle, what it moved and what the gate said: the
events `run.cycle_started` and `run.cycle`.

The setting of the number of cycles lives in the same place as the other
settings of the sessions:

| Where | What |
|---|---|
| `code_agent_max_cycles` in `config.json`, or `CONDUCTLOOP_SESSIONS_MAX_CYCLES` | the number of cycles of a session: one by default (the behaviour of today), ten at most |
| `ops_dashboard/sessions/limits.py` (`resolve_max_cycles`) | the floor and the ceiling of the setting |
