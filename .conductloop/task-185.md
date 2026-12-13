# Task #185

**The number this task moves:** the share of the rules of the person that can be turned on and off with one click (today: 0 of them — a rule that got in the way had to be archived by hand, and archiving means "this rule is done") and the share of 500s of the new door (today: 0, and it has to stay 0)

**The task:** The rules of the person are inspected by their verdict, and one click turns them off

**What was asked:** The "Aprendizaje" page says what the measurement thinks of every rule — it helps, it does not help, there is not enough signal — but the person has to read all of them to find the ones that hurt, and the only way to stop a rule was to archive it, which means "this rule is done", with a different click to bring it back. What has to happen: the list of the rules grows four pills (all, the ones that help, the ones that get in the way, the ones that are off) that narrow the rules that are already loaded, and every rule card grows a button that turns it off — and back on — with one click, wired to a clean POST door that answers 400 and 404 on the ids that are not ids or are not there (never a 500), asks the database with parameters only, and writes down what happened to the rule in `learning_rule_events`.
