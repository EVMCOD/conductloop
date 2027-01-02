# Task #314

**The number this task moves:** The number this task moves: the assistant exam (suite assistant-morning) grows from 4 to 7 required cases and stays 7/7: the morning briefing lists the tasks of the owner that are due today and…

**The task:** 9.3 The briefing says which tasks are due today and overdue

**What was asked:** The number this task moves: the assistant exam (suite assistant-morning) grows from 4 to 7 required cases and stays 7/7: the morning briefing lists the tasks of the owner that are due today and overdue, and not the ones already done. You work in the ConductLoop repo (Python). The morning briefing (ops_dashboard/briefing.py::compose) only counts the checkboxes extracted from the notes ("Open TODOs"). It never reads the tasks of the owner (table user_todos: status open|done|archived, priority, due_date = a unix timestamp of the start of a LOCAL day), so it never says what is due today or…
