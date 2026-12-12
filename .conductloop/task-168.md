# Task #168

**The number this task moves:** 0 runs that spend budget without advancing the branch go on (today: the loop does not know what a run moved, and 25 of the 60 verdicts of the batch were rescued by hand)

**The task:** A session measures what its run moved before it stops

**What was asked:** Today a session stops when its CLI exits, and the only thing it measures is whether the worktree is dirty: `self._written = set(info.changed)` and, when it is empty, the verdict "the agent changed nothing" and the task `blocked` (ops_dashboard/sessions/agent_cli.py). That is a verdict about the worktree, not about the work: a session that wrote three files that do not solve the task, or that left a conflict with the base, or that broke a required eval, stops exactly like one that did the right thing. And a session that has not finished its work in one run has no way to say "I am not done".…
