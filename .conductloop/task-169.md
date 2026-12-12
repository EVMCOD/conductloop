# Task #169

**The number this task moves:** 0 sessions end in a verdict of failure while their gate was red and their work was kept (today: 1 of the 3 sessions the director had to finish by hand ended that way, and the loop has no way to go on)

**The task:** A session that leaves the gate red goes on, and its limits are per cycle

**What was asked:** The gate of a run exists now (the task that measured what a run moves): a run that did not advance the branch ends the session, and a run that advanced but left the gate red says what is red. This task turns that last case into what a persistent session needs: **the session goes on**. What "goes on" means here, in the product's own terms: - a cycle is one run of the CLI plus the gate at its end; - when the gate is red (a conflict with the base, a required eval failing, a drop of the evals), the session starts another cycle: the CLI is resumed with its transcript (`--resume`, the mechanism…
