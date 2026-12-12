# Task #171

**The number this task moves:** 0 agent jobs that need the person to be there (today: the scheduler runs 7 chores of the app and not a single job of the agent)

**The task:** The work of an agent is a job of the scheduler, like the app's own chores

**What was asked:** The scheduler of the app runs seven jobs around the clock: the backup, the maintenance of the learning, the briefing, the export to Obsidian, the poll of the analytics, the index of the library and the daily note. All of them are chores of the app. **Not one of them launches the work of an agent**: every session of the loop waits for the director to launch it, so the loop only works when the person is in front of it.

This is the other half: a job that says what it runs (a task of the queue, or a task it carries itself) and when (a cron), and that opens a session the way the director does — with the rules of the loop (the number of the product that the task moves, the gate that decides whether the session goes on, and the budget that caps it).

Three things make a job of the agent different from a chore of the app, and they are the whole point of the module:

- **it costs money.** A job needs the price of its model and a budget, and it does not start when the budget of the app is spent. A job with no price or no budget does not start at all, and the panel says why.
- **it is recovered.** A job that missed its slot (the Mac was asleep) runs when the app wakes, like the chores do. A job of the agent that never ran is worse than one that ran late, because the person was told it would happen.
- **the person can turn it off**, and the switch is visible in the panel of the jobs, next to the chores of the app.

The loop never nests: a job starts a session, and that session never starts a job.

**What it moved:** the module `ops_dashboard/agent_jobs.py` (the jobs, their runs, the budget of the app, the schedule and the recovery), the migration 53 (the tables `agent_jobs`, `agent_job_runs` and `agent_job_settings`), the panel of the jobs next to the chores, the switch, the routes (`/api/agent-jobs`) and the suite of 27 cases.

**The defects it found:** `scheduler.cron_matches` did not exist — the module re-exported the match of a cron as `_cron_matches` and the jobs of the agent asked for it by its public name, so every tick of a job raised an `AttributeError` and no job ever ran. The name is public now. And the agent wrote 847 lines with no test: the suite of the jobs of the agent (27 cases) was written afterwards, and it pins the tick that runs a job.
