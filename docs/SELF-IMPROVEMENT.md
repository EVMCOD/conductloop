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

**Coding.** While this is the objective, every task of the queue is about the
coding path of the product: the sessions that write code, their worktrees,
their commits, their diffs and the way they reach a PR.

**The number of this batch:** *the routes the owner uses do not answer 500.*

The evidence (the service log of 8 Dec 2026, 19 errors logged as a 500):

| What really happened | How many | Is it alive today? |
|---|---|---|
| A body that was not a JSON object reached the route | 8 | no: the three routes that broke answer 400 now, but the family is still open (each one was fixed by hand, in each route) |
| The client hung up before the answer was written | 6 | no: the routes are fine, but the log counts them as 500 and the real ones hide among them |
| A query parameter that is not a number, and a metric that is not a column | 3 | no: they answer 400 now |
| The process ran out of file descriptors | 1 | unknown: the media route opens descriptors and one request was enough to run out of them |

The three tasks of the batch, each with the number it moves:

| Task | The number it moves |
|---|---|
| A body that is not a JSON object never reaches a route | 0 routes that answer 500 to a body that is not an object (today: the three of December were fixed one by one, and the next route reopens the family) |
| A broken pipe is not a 500 | 0 `[500]` lines in the log that are not a failure of the server (today: 6 of the 19) |
| The media route leaks file descriptors | 0 descriptors leaked per request (today: one request was enough to run out of them) |

The batch before this one was the same coding path with another number: *the
tasks that end in a verdict instead of blocking on the environment*. It
landed the suite of evals that measures the coding path (the gate now
measures coding: 55/55), the preflight that checks the environment before
the first turn, and the rule that a task says which number it moves.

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

## What the director does

- **Decides the objective of the queue, one objective at a time.** A queue with
  no objective fills itself with whatever is cheapest to do.
- **Merges.** A branch is merged only when its checks are green and its task
  says which number it moves.
- **Seeds the learning system.** The failures that repeat become active rules
  of this repository; the rest stay as observations waiting for a click.
- **Closes the loop.** Every task ends with a verdict, and the verdict is
  measured: the owner's acceptance is written down as `helpful`, a rejection
  as `neutral`.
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
objective (coding):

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
| evals | 55/55, 100.00, equal to the baseline (the `coding` suite is 7 of the 55) |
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
