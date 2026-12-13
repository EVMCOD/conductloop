# Task #179

**The number this task moves:** 0 cents spent by the loop without a cap (today: the limit of the provider was reached twice in one night, and the only thing that stopped the work was the answer of the provider)

**The task:** The loop has a budget: it stops when the cap is reached

**What was asked:** On the night of 12 to 13 December 2026 the limit of the provider was reached **twice**, and both times the loop was the one that reached it: the sessions of the loop are created with no budget at all (`budget_cost_cents = 0`, which means "without a limit"), so the only thing that stopped the work was the answer of the provider. The product already knows how to stop itself - the jobs of the agent have the budget of the app (`app_budget_cents`) and do not start when it is spent - but the work of the loop has no cap. What already exists and must be used, not reinvented: - the budget of the app…
