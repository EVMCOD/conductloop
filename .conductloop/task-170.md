# Task #170

**The number this task moves:** 0 persistent sessions are marked stalled while they are in a cycle (today: the product cannot tell a session that is measuring its gate from a session that is dead)

**The task:** A session that lives for hours holds its slot, beats and reports like a session that lives for minutes

**What was asked:** A persistent session (the cycle with its gate) can now run for hours on one task. Three things of the product were written for sessions of minutes, and they have to hold a session of hours: 1. **The slot.** The supervisor allows 3 sessions at a time by default (limits.DEFAULT_MAX_ACTIVE_SESSIONS). A session that holds a slot for a day is a slot that no other task can use. The person has to see it: the session says in its timeline when it starts a cycle and when it ends it, and the card of the session shows the cycle it is in and the time it has been working. 2. **The heartbeat and the…
