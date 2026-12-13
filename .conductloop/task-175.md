# Task #175

**The number this task moves:** 0 jobs of the agent that wait for the app to be open (today: the scheduler is a thread of the app's process - a job of the agent at 03:00 runs at 03:00 only if the app was open, and otherwise it runs

**The task:** The work of an agent runs at its hour, whether the app is open or not

**What was asked:** The scheduler of the app is a thread of the app's process: the server starts it (`ops_dashboard/scheduler.py`, the class `Scheduler`) and the server stops it with the window. Every job of the app that lives in it - the backup, the maintenance of the learning, the briefing, the daily note - and every **job of the agent** runs only while the app is open. A job of the agent at three in the morning runs at three in the morning only if the window was open; otherwise it runs late, when the app wakes. This is the last gap against the agents that live with the person: they are daemons. Hermes runs…
