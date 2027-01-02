# ConductLoop — Changelog

User-facing changes to ConductLoop (the desktop app and its local server), newest first.

## Unreleased

### The Boardroom speaks in words and picks its language in Settings

- **No emoji in the tabs, buttons and labels of the Boardroom** (Inbox, Directory, Vault, Portfolio, Daily Recap, Holding CEO and the rest), in English and Spanish, like the rest of the app.
- **The language is chosen in Settings.** The Boardroom pages no longer carry their own "EN" picker floating in a corner; they follow the language of the app, and a change made in Settings reaches them.

### The Boardroom reads at a glance, wide and narrow

- **The CEOs are grouped by state**: the ones that need you first (a failed provider, waiting, blocked), then the ones at work, then the ones waiting for work, in a grid that uses the width of the window. The ones asleep for a week are folded under "Dormant".
- **The state is one coloured dot and one word**, instead of an emoji told twice. A CEO whose provider failed says "failed".
- **The accent marks what you can press.** The counters of the portfolio are in ink; "Plan the work" carries the accent; the third counter is the businesses behind on a goal instead of the entries of the audit log.
- **Under the name of a business, its site** (acme.test instead of its key), so two businesses with close names are told apart.
- **A narrow window keeps everything on screen.** The buttons of the Boardroom wrap under the title, and below 700 px each business of the portfolio is one block instead of a table that ran off the side.

### Nothing of the machine that built the app ships with it

- **The installed app no longer carries the install record of the checkout it was built from.** That record named the folder the release was built in (and so the home directory of whoever built it) and an old version number. The server reads its version from the app, as before.
- **The daily note no longer looks for a fixed folder of the original setup.** It goes where `daily_dir` (or `$OPS_DAILY_DIR`) says, else to `<vault>/daily`. If your daily notes live in another folder, set `daily_dir` once.
- **The privacy guard reads the whole repository**: the docs, the scripts, the desktop shell, the evals and the files at the root, not only the app and its tests. A test fixture that used the name of a real site now uses an invented one.

### The Boardroom tells the truth at a glance

- **A CEO whose provider failed says so in one line** ("Could not answer: MiniMax has no credit left. Open to try again."), in the colour of an error. Before, the card showed the raw error of the provider as if the CEO had said it, cut in the middle of a word. The full text stays in the thread.
- **A CEO that never did anything shows no time.** The card used to say "No recent activity" next to "just now".
- **The portfolio says how each business is doing first.** The columns are now Business, Goals this week, Last activity and CEO; the businesses with goals come first; an empty cell stays blank instead of a dash; a business with no CEO shows one quiet "Assign a CEO" link instead of "— unassigned —". The CEO's state sits next to its name, and the Age column is gone.

### A narrow window keeps room for the page

- **Below 720 px the sidebar shows its rail of icons, even when it is pinned.** On a 390 px screen (a phone, a window dragged thin) the pinned sidebar took 212 px and left the page 178: the Connectors page was a column of a few words. The rail takes 52 px and leaves 338. Your choice is not rewritten: the pinned sidebar comes back when the window is wide again, and the pin button still does what it shows.

### The assistant speaks first: what is new, once, and not at night

- **Every 15 minutes the app now looks at your businesses and your agenda, and keeps what is worth telling you**: a drop or a spike of a business, a goal that is behind and that nobody is working on, a write that has waited more than 10 minutes for your confirmation, a CEO that has done nothing for a week, an event that starts in the next 30 minutes. Until now nothing looked between one morning briefing and the next.
- **Each thing is told once.** A second heartbeat with nothing new says nothing; a quiet day is silence.
- **The night waits for the morning.** Between 22:00 and 08:00 only what is urgent is told (a write waiting for you, an event about to start); the rest comes with the first heartbeat after 08:00.
- The app keeps them and `GET /api/nudges` lists the last ones. Sending them to Telegram or Discord is the next step, once you choose the channel.
- **The assistant exam measures it**: a drop is told once and not repeated, a quiet day is silence, a write waiting is told, a drop at 23:00 waits for the morning, and an event about to start is told.

### A business starts with its name, not a slug

- The Portfolio has an **Add business** button. An empty Portfolio no longer
  says "no projects detected" and stops there: it opens the form, asks for a
  name (and, if you want, its website) and then offers to give it a CEO.
- Creating a CEO asks for the **business** by name, with the businesses you
  already have to pick from. A new name creates the business first. Nobody
  types a kebab-case slug any more: the key is made from the name.
- A business that only exists because a CEO runs it now shows in the Portfolio.
- `POST /api/boardroom/businesses` (`{name, site?}`): chairman only from
  outside the machine, like goals and planning. It writes the business to the
  projects file and, with a site, adds it to the monitored sites.

### The dashboard shows its page in a window up to 900 px wide

- **In a window of 900 px or less (half of a laptop screen) the dashboard showed its sidebar and nothing else.** Below 900 px its files column is hidden, and the page slid into that column, which is 0 px wide there. Each column of the dashboard now says where it goes, so the page fills what the sidebar leaves at every width.

### The trust is counted for the agent that asked

- **A write of a connector now says which agent asked for it.** The trust of the owner is counted per agent, but the agents asked through the connector tools without saying who they were, so every write was counted for "you or no agent" and the trust of the writer of a business was nobody's. Now a task of the orchestrator asks as its agent, an agent woken by a trigger asks as itself, and a CEO answering you asks as the CEO; the Brain and the Holding CEO still ask as you.
- **You see who asked.** The pending writes of the Connectors page say "asked by Ana (writer)", and the card "What goes alone" names the agent and its role instead of a number. A write that goes alone tells the agent it ran, so it does not say it is waiting for you.
- **The business exam measures it**: three confirmations of the writer's offer email, let go alone, make the fourth go alone and count for the writer; the same email asked by the researcher waits for you; with "Nothing goes alone" on, it waits too.

### A task with no model runs on the provider you set up, not on the mock

A task nobody gave a provider or a model used to try Ollama, Anthropic and
OpenAI, and then the mock: MiniMax and the gateway were never tried, so with
MiniMax as the one provider set up the task "ran" on the mock and came back
done with a fake answer. It now tries the providers in the order the rest of
the app does (local first, then the cloud ones) and runs on the mock only when
none of them is available.

### A write you trust can go alone, and you can stop it at any time

- **An eligible write can now go alone, but only if you turn it on.** The Connectors page has a new card, "What goes alone": each write you confirmed three times in a row (same agent, connector and action) shows a "Let it go alone" button, behind a confirmation. After that, that write runs without waiting for you, and the audit says so (`write_auto_confirmed`, with the count that earned it). The app never turns it on by itself.
- **You can always take it back.** "Ask me again" turns one write off; "Nothing goes alone" pauses every one of them at once, without forgetting them. A rejection turns the write off and puts its count back to zero. A write that goes alone does not add to its own count: only your decisions do. Another agent, another action or a lost permission still asks, or fails, as before.
- `POST /api/connectors/trust` (`{requested_by, connector_id, action, auto}`) turns one on or off (409 if it is not eligible); `POST /api/connectors/trust/pause` (`{paused}`) pauses all; `GET /api/connectors/trust` now says whether they are paused. Each change is in the audit.

### An agent that runs out of tools still answers, and work with no answer is never "done"

- **The model is told its last round of tools.** An answer may take up to 8 rounds of tools (it was 6), and with the results of the next-to-last round the model is told that the next call is the last one, so it answers with what it has read and says what it could not check. A rehearsal of a goal task spent all its rounds searching the vault and answered nothing.
- **MiniMax's Coding Plan always gets room to reason.** M3 reasons before it answers, and its reasoning counts against the tokens of the answer: a task asked for 2000 tokens and the model spent all of them reasoning, with nothing left for the answer. The Coding Plan now always gets at least 8000.
- **A task whose agent gave no answer and wrote nothing ends in error**, no longer in "done" with "(max tool iterations reached)" as its result. The heartbeat and the morning briefing then tell you that the task failed.
- **An agent can save its work on the first try.** Saving an artifact or a todo needs `confirm: true`, and the tools never said so: an agent learnt it from the refusal, and one that wrote its whole deliverable in its last round lost it. The tools now offer it, and the arguments their schemas offer are no longer reported as mistakes.
- **The channels of a business add up to its sessions.** GA4 leaves some sessions in no channel, and an agent showed a table of channels that did not add up to the total; those sessions are now the channel "other".
- **The health of the sites of one business reaches the agents again**: asked for one project, the tool crashed on every call.
- **The business exam measures it**: the work of a goal whose agent answered nothing is told as failed.

### An agent reads the numbers of its business instead of guessing them

- **The agents have a new tool, `business_numbers`**: the traffic of a business (sessions, users, new users, page views, and the sessions of each channel), its Google search (clicks, impressions, average position) and its payments (how many, and the amount of each currency), for the last days and the same days before, so an agent compares two weeks instead of guessing a trend.
- **It reads the same numbers as the goals**, with the same windows, so what an agent says about a goal and what the goal says never disagree.
- **What is not there is said, not made up**: a business with no GA4 property, no Search Console site or no payment source is told so, and the app keeps no traffic page by page, so the tool says that too.
- **The tasks of a goal now use it.** The researcher of a goal of sessions compares the channels (it used to be asked for the pages, which the app does not keep), and the researcher of a goal of money reads the payments and the traffic of both weeks.
- **The business exam measures it**: an agent of a business behind on its sessions reads both weeks with the rule of the goal and is told what is missing.

### The assistant tells you when the work of a goal needs you

The work of a goal runs by itself. When one of its tasks ends waiting for your
approval, or fails, the heartbeat now tells you once, in your language
("Acme Shop: the work of a goal waits for your approval: …"), instead of
leaving it for the next morning. Work that was simply done is not a nudge:
the morning briefing tells it. At night it waits for 08:00, like every nudge
that is not urgent.

### A task that says which number it moves is read right

- **"The number this task moves:" is now read as the number of the task**, like "METRIC:" already was, and so is "El número que mueve esta tarea:". It is the sentence the app writes itself: the tasks a goal that is behind creates open with it, and so do the prompt of a coding session and the trace a branch carries (`.conductloop/task-N.md`). Until now a task that opened with it got no number, or a line of code of its prompt that happened to carry a percentage, and the trace of its branch showed that line.

### The morning briefing says how your goals stand and what their work did

The briefing now has a "Your goals" part: for each business with goals, where
each one stands ("Acme — Revenue, last 7 days: 320 of 500 (behind)"), and the
tasks of the goals that finished since yesterday: done, waiting for you, or
failed. The chain of a goal ends with the owner: it turns into work on Monday,
the work runs by itself, and the next morning you are told what it came to.

### The app counts what you approve, per agent

- **Every write of a connector you confirm or reject is now counted** per agent that asked for it, connector and action (send an email, post a message…). Three confirmations in a row make that write *eligible*: the app may offer to let it go alone. A rejection puts the count back to zero.
- **Counting never lets anything go alone**: every write still waits for your confirmation, as before. Letting a write go alone will be a switch only you can turn on, and turn off again, in a later step. `GET /api/connectors/trust` lists the counts.

### The work of a goal runs by itself, a few tasks a day

The tasks a goal turned into used to wait in the queue until somebody pressed
"run". Every hour the app now starts the oldest queued task of a goal with the
agent of its seat, one at a time and in the background, and never more than
three a day (`GOAL_RUNS_PER_DAY`; `0` turns it off). The tasks are analyses
and drafts: whatever would leave the machine still waits for the owner. A task
never runs on the mock: with no model set up it stays queued, and a task that
cannot start at all is marked as failed so the ones behind it get their turn.

### The goals of a business: a number for the week, and how far it is

- **A business can carry one to three goals for the week** (the money of the last seven days, or the GA4 sessions of the last seven days) and the Portfolio of the Boardroom says where each one stands: "Revenue, last 7 days: 320 of 500 · 64% · behind". The Boardroom knew the numbers of a business and nothing about what they should be; a CEO could read 320 and not know whether that was good.
- **The numbers are read with the rules of the Boardroom** (only a payment is money), so a goal and the Boardroom never disagree. A goal whose number cannot be read (no revenue source, no GA4 property) says "no data", not "behind": nothing was measured. `GET /api/boardroom/goals?project=KEY` reads them; `POST /api/boardroom/goals` sets one (`{project, metric, target}`; a target of null removes it).
- **The business exam measures it**: a goal that is not reached, one that is, and one without data.

### A goal that is behind turns into work

- **A goal the business is behind on becomes one task per role**: a researcher finds what moved the number (where this week's money came from, which pages lost visits) and a writer prepares the thing that may move it (an offer for the people who came and did not buy, a page people search for and do not find). "Plan the work" in the Portfolio, or `POST /api/boardroom/goals/plan` (`{project}`), queues them.
- **Every task says first the number it moves** ("The number this task moves: Revenue, last 7 days (320 of 500)"), and the number at that moment is kept, so the next step can say whether the work moved it. A task goes to the seat of the business whose role names it, when there is one.
- **Nothing runs on its own**: the tasks are queued, and an offer or a page waits for your approval. A goal that is met, or has no data, gets no task, and a goal with open work gets no second task for the same role. The Portfolio shows how many tasks each goal has open.
- **The business exam measures it**: a goal that is behind becomes work, and one that is met does not.

### A goal that is behind becomes work every Monday, without anybody asking

- **Every Monday at 09:00 the app plans the work of every business that has a goal**, as "plan work" does in the Boardroom: a goal that is behind becomes one queued task per role, each naming the number it moves. Nobody has to press the button any more. A goal whose tasks are still open gets no second ones, and a business whose goals cannot be read does not stop the others. The tasks are queued for their agents, not run. The time is the setting `GOAL_WORK_CRON`.
- **The business exam measures it**: two Mondays after a goal fell behind, there is one task per role, not two.

### A goal says what its number did after the work

- **Once a task of a goal is done, the goal says what its number did since that work started**: "since the work: +120" in the Portfolio, green when it went up, amber when it went down, grey when it did not move. The start is the number kept when the work was planned, so the owner sees whether the work of the week was followed by a better week.
- It is what the number did while the work happened, not proof that the work did it; a number that cannot be read any more says "unknown". `GET /api/boardroom/goals` carries it as `result` (`{done, start, delta, moved}`).
- **The business exam measures it**: work followed by 120 EUR more says "up by 120", and work followed by nothing says "flat".

### Typing in "Go to an agent…" survives a refresh of the panel

- **The search of the Agents panel keeps the keyboard when the panel is rebuilt.** The panel is rebuilt when the data of the organisation arrives (first "loading", then the new panel). The text you had typed was kept, but the field lost the focus, so the next keys went nowhere. Now the field gets the focus back, with the caret at the end. The browser test of the search failed on the CI like that about once in thirty runs (the field empty and without the focus); it now types again if a rebuild took its text, and a new test proves the keyboard survives a rebuild.

## 1.2.53 — 2027-01-02 — A coding session stays in its folder, the Boardroom tells who is really at work, and two exams measure the business and the assistant

### A coding session stays in its folder

- **An agent that codes can no longer write outside the copy it works in.** A coding session runs in its own copy of the repository, but nothing stopped the agent from writing a file somewhere else with a path like `../../other-folder/file`: on 1 January 2027 a session left a file in the main clone of its repository that way. On macOS the command line of the agent now runs inside the system sandbox: it can write in its copy, its temporary folder and its own configuration, and nowhere else. The file tools of the agent only accept paths inside its copy.
- **The folders that hold keys are closed to it too**: SSH, the clouds, the registries of packages, the keychains and the data of ConductLoop itself. What it still can do is read an ordinary file of your home; the change closes writing everywhere and reading where the secrets are. On Linux and Windows the rules of the paths apply, and the system sandbox for the command line of the agent comes next.

### The Boardroom tells who is really at work

- **A seat that has done nothing for a week is shown as dormant, not working.** The Boardroom showed a seat as working because its stored status said so, even when its last activity was months old. A seat with a busy status and no activity and no message in the last seven days is now shown as dormant, in the inbox, the directory and the summary; the stored status travels next to it.
- **The Portfolio lists every business of the registry**, with its CEO and its last decision, and also the ones nobody runs yet: a business without a CEO is the first thing to see, not something that disappears.

### Two exams: can the product run a business, and can it be an assistant?

- **The business exam** seeds the week of a fictional shop in a throwaway database and reads it back with the real code of the product: a drop of traffic is seen as an anomaly of the business, the money of the week reaches the revenue summary and a business nobody runs is listed in the portfolio. **The assistant exam** does the same for the morning briefing. No model, no network, no keys; both run in the checks of every change, so "the product runs a business" becomes a number that goes up or down with each release.

### The queue of the loop tells the truth

- **The work that is already applied is not waiting for a review any more.** The tasks that wait are compared with the repository: the ones whose work is already in your base branch are closed as done — with a note that says a hand integrated them, not the app — the ones whose branch is still ahead keep waiting for you, and the ones whose work is gone are marked as blocked and learned from. On the live database of 31 December 2026 this was 109 of the 114 tasks that were waiting: the queue said "waiting for a person" for work that had landed weeks before, and the three branches that really waited were buried in the noise.
- **A task now carries the commit of its branch.** A session that finishes its work leaves the commit on the task, so the card of the review has something to show. Before this, only a session that could not go on wrote it, and none of the 114 tasks that were waiting carried a single commit.
- **One click in the sessions page** ("Reconcile the queue"), and the same at night (03:50 by default, `RECONCILE_CRON`). The button asks before it does anything, and `POST /api/sessions/reconcile` with `{"dry_run": true}` answers the same question without writing anything.
- **The report of the night counts the reconciled tasks apart**, so a night of bookkeeping is not read as a night of work by the trend of the loop.

### The history of the evals: the score of the product, run by run

- **The product remembers its own quality.** Every run of the offline suite leaves a small digest in the data directory of the machine — the date, the suite, the score, how many cases passed and what failed — and the tab of the evals shows the history, run by run. Before this, every run wrote over the report of the one before: the product knew its score of today and nothing about yesterday. The history is pruned (it keeps the last runs) and can be forgotten with one click.

### The price of a task: what it cost in cents and in minutes

- **The card of a task says its price.** The product knew what a session cost and how long its turns took; it did not know what a **task** cost — and the task is the unit of work of the loop. The list of the tasks now carries the price of each one (the cents, the minutes, the turns and the tools) and the cents per minute, which is what makes two tasks that cost the same money readable: one of them took forty minutes.

### The life of the rules and the failures of the period

- **A new card in the page of the learning: the life of the rules.** The verdict of every rule, week by week — a bar per week, green when the rule carried the tasks and red when it did not. A rule that helped for a month and then stopped helping has the same pooled rate as a rule that always helped, and this is where the difference shows.
- **The failures of the period, grouped by kind**: how many times each one repeated, the first time, the last time, and whether it became a rule or was dismissed. What repeats and never became a rule is a rule that was never written.

### The preview of a task: what it would touch and what it would cost, before it is queued

- **A new button next to the form of a task: "Preview".** It says which files the task names (do they exist, how big are they), the lines of those files that mention the task — the ones that name the most of it first — whether another session holds a path right now, whether the policy protects it, what the task would cost at most (the cap of the day, what is left of it, the budget the session would carry) and the gates it would have to pass.
- **It is real, not a simulation**: the files are the files of the repository, the claims are the claims in flight and the policy is the policy that will be applied. It does not promise what the agent will do (an agent writes what it decides to write): it answers what the task names and what the product would allow. It reads nothing outside the repository, writes nothing and claims nothing.

### The trace of a session: what it did, how long it took and what it cost

- **A new card in the panel of the session: the trace.** Every turn of the model and every tool of the session is a span with the time it took, the session adds up (turns, tools, time, tokens, cost) and the card names the spans that took the most time, with a bar. The time of a span is derived — an event does not know how long it lasted, so it is the time until the next thing happened — and the card says so.
- **It is a reading, not a new writing**: the timeline of a session was already written down; nothing read it. The session of the night of 30 December 2026 had 207 turns, 132 tools and 800 seconds, and its slowest thing was a test run of 63 seconds — which nobody could know before.


## 1.2.52 — 2026-12-28 — Branching, Canvas, Project Workspaces, Skill Workshop & Doctor, TaskFlows, Live Steering & Diff, Safety Guardrails & Signed Webhooks

### Chat & Knowledge Workflows

- **Conversation Branching (Fork from any message)** in `/chat`: branch any thread from any message (`POST /api/chat/threads/<id>/fork`) without touching the original conversation.
- **Interactive Chat Canvas & 1-click Save to Vault / Export `.md`**: edit agent answers side-by-side in `/chat`, copy, download `.md`, or save directly to `/api/capture`.
- **Project Workspaces**: per-project Custom Instructions and Project Memory (`GET/PATCH /api/projects/<key>/workspace`) automatically injected into every chat turn of that project.
- **Instant Full-Text Chat Search & Unified Global Search (`⌘K`)**: live SQLite search across chats (`GET /api/chat/search`) and unified `⌘K` search (`GET /api/search`) across Chats, Skills, TaskFlows, and Connectors with deep links.

### Autonomous Agents, Skills & TaskFlows

- **Live Session Steering & Live Diff Viewer in `/sessions`**: inject high-priority course corrections mid-run (`POST /api/sessions/<id>/steer`) without killing the session, and inspect color-coded live git diffs (`GET /api/sessions/<id>/diff`) directly in the UI.
- **Skill Workshop & Skill Doctor in `/workflows`**: create, edit, toggle, and delete reusable agent skills (`/api/skills`) and run `GET /api/skills/doctor` to measure context-window token budgets and flag heavy, empty, or duplicate skills.
- **1-Click Multi-Step TaskFlows, Recurring Schedules & Signed Inbound Webhooks**: 10 curated playbooks across 5 categories (`/api/taskflows/*`), recurring schedules (`hourly`, `daily`, `weekdays`, `weekly`), and HMAC-SHA256 signed inbound webhooks (`X-Webhook-Signature-V2`, constant-time `hmac.compare_digest`) to trigger TaskFlows from GitHub, Stripe, Linear, or Zapier.

### Security, Observability & Reliability

- **Agent Safety Policy & Custom Block Rules in `/settings`**: 7 capability flags, 3 one-click presets (`strict_readonly`, `balanced_builder`, `autonomous_dev`), plus custom protected file globs and blocked command patterns (`/api/safety/policy`, `/api/safety/rules`).
- **Connector Sync History & Token Expiry Alerts** (`/api/connectors/health`) and **Prompt Cache & Cost Savings Analytics** (`/api/brain/cache-stats` in `/brain`).
- **Zero-500 API hardening** across `/api/brain/*`, `/api/memory/*`, `/api/capture/*`, and `/api/obsidian/*` (backed by +640 new tests, strict CSP, and 100% EN/ES parity).


## 1.2.51 — 2026-12-15 — A connector that syncs twice does not rewrite what did not change

### The same document, over and over

- **A document that the source does not date is now decided by its text.** Many sources do not say when their items changed (a project of CircleCI, a service of Railway). Those items were dated with the clock of the machine, so every sync rewrote the same document with the date of the sync, and the count of "unchanged" depended on whether two syncs landed in the same second. On a fast machine they do; on the slow runner of Windows they did not, and three connectors failed there with "unchanged: 3" where the answer is 5.
- The date of the machine says nothing about a document of a source that does not date its items: the text decides now (title, content and metadata), a document that did not move is not touched at all, and one that did move keeps the date it had instead of being given the date of the sync.


## 1.2.50 — 2026-12-15 — The CI runs the whole pipeline again

### The checks that were never measured

- **The type check of the CI was red, and it killed everything after it.** The ratchet of mypy had fifteen errors in seven files (all of them the same two shapes: a value read twice from a dict, and a loop that reused the name of a variable of another loop). The job died there, so the evals, the vulnerability scan and the whole test suite never ran on any push. They run again now.
- **The secret scan was red too, over the published history.** The ten findings were the credentials of the tests — the hexadecimal placeholder of the Trello key and the fake personal access token of GitLab — and the history of those four files was checked: they have only ever held placeholders. The allowlist is now by path, and a test of its own checks that every value in those files still has the shape of a placeholder. There is no `.gitleaksignore` and the scan still covers the whole history.

### The Windows build

- **The tests that need a session that runs code now say so where there is none.** On Windows there is no OS sandbox, the route refuses with a clean `409 platform_unsupported`, and there is no work to hand over: those five tests are skipped there, with the reason, instead of failing.
- **The test that stores a key no longer writes into the keychain of the machine.** It uses the fake keychain of the tests, so it checks what it says it checks — that the key is never echoed, logged or written in plain — and writes nothing outside the temporary folder.
- **The job has the room the suite needs.** On the runner of GitHub the suite of Windows reached 84 % of the tests at the minute 60, and the job was cancelled in the middle of them: a cancelled job says nothing about the product. Its ceiling is 90 minutes now (it was 60, and 45 before that).


## 1.2.49 — 2026-12-15 — One onboarding, and a bar that says how much is left

### The first run is one page, and it says where you are

- **`/welcome` is now `/wizard`.** The welcome page and the setup wizard were two addresses for the same first run, so there were two interfaces to keep. The wizard is the one that ships: it is the one a fresh install lands on, the one the command palette and the setup page point at. `/welcome` answers `302` and lands there, so an old bookmark, a phone or a note still works. The retired page (`welcome.html`, `welcome.js`, `welcome.css`) is gone for good.
- **A progress bar from 0 to 100 % in the wizard.** It says how much of the setup is done and, under the bar, what is still missing — by name, with the reason it is not done yet. The number comes from the server (`GET /api/onboarding/progress`): the same checks the setup page shows, counted the same way, so the two bars can never tell the person two different stories. It moves live — when a key is connected, when the notes are read, and while the index runs in the background.
- **The wizard can now set the folder for the notes of ConductLoop itself.** It was a feature of the retired welcome page and the setup needed it: without that folder the bar could never reach 100 %. The native folder picker of the desktop app came with it.
- **The bar of `/setup` says the number.** It always had a bar; it now shows the percentage and the sentence that goes with it, in the language of the person.

### Details

- The optional checks (the embeddings, the projects, the Obsidian sync) stay out of the number: they are extras, and counting them would let the bar say "100 %" while something important was still missing.
- A step of the wizard is marked as done when the app says so, not when the person has walked over it.
- **The checklist speaks the language of the person.** The name of every check and the detail that goes with it ("press “Index now” in Setup → Library") are now written in Spanish when the app is in Spanish. The paths, the counts and the version numbers stay as they are.
- The words of the setup now say "the setup wizard" where they used to say "the welcome page".


## 1.2.48 — 2026-12-14 — 80 native connectors, Connector Health & Sync All, Zero-500 API hardening

### Connectors & Ecosystem

- **21 new read-only token connectors** (bringing the native library to **80 connectors**, all stored exclusively in the OS Keychain): Paddle, SendGrid, Brevo, Postmark, Help Scout, Better Stack, Miro, Vimeo, LaunchDarkly, Discord, Statuspage, Checkly, Wistia, Customer.io, Honeycomb, Productboard, Front, Attio, Plane, Loops, Dub, Turso, Neon, and Tinybird.
- **Connector Health summary strip & 1-click Sync All** in `/connectors` with full EN/ES i18n and strict CSP compliance.

### Stability & Security

- **Zero-500 API hardening on `/api/connectors/*` and `/api/mcp/*`**: malformed JSON bodies, invalid types, unknown slugs/IDs, and missing fields always return clean 4xx JSON responses instead of 500 tracebacks (backed by 218 regression tests).


## 1.2.47 — 2026-12-14 — 50+ native & token connectors, 100+ 1-click MCP catalog, QR pairing & strict CSP

### Connectors & Ecosystem

- **30+ new read-only token connectors** in `connectors_token/` (credentials stored in OS Keychain): Stripe, HubSpot, Jira, Airtable, Trello, GitLab, Bitbucket, Sentry, Datadog, PagerDuty, PostHog, Plausible, Asana, ClickUp, Monday.com, Coda, Shortcut, Figma, Confluence, Intercom, Zendesk, Freshdesk, Pipedrive, Shopify, Lemon Squeezy, Gumroad, Calendly, Cal.com, Typeform, Resend, Mailchimp, Kit, Beehiiv, Webflow, Ghost, Dropbox, Raindrop.io, Vercel, Cloudflare, Supabase, Netlify, DigitalOcean, Render, Fly.io, Railway, CircleCI, Buildkite, Toggl Track, Clockify, and Harvest.
- **100+ curated MCP Connector Catalog in `/connectors`**: live search, category filter pills, and 1-click **Add / Remove** into ConductLoop's local MCP config.
- **Instant search & status filters** across `/connectors`, plus PyInstaller packaging guard ensuring every connector and MCP module ships in the desktop binary.

### Desktop UX, Handover & Security

- **Pair Phone (QR) in main desktop navigation** with 1-click Copy pairing link and Download QR (`.svg`).
- **Session handover UI in `/sessions`**: handover summary card and 1-click Resume with context.
- **Quick daily budget presets & Markdown morning summary copy** in `/jobs`, verdict filters & 1-click rule toggle in `/learning`, 1-click lead status & overdue follow-up badges in `/leads`, favorite workflows in `/workflows`, bookmarks & recent searches in `/browser`, and bilingual `⌘K` command palette.
- **Global strict CSP & 100% EN/ES i18n parity**: extracted inline scripts across 18 HTML pages and hardened `/api/sessions/*`, `/api/jobs/*`, `/api/leads/*`, `/api/learning/*`, `/api/workflows/*`, and `/api/email/*` against malformed inputs (zero-500).


## 1.2.46 — 2026-12-13 — The loop finishes its own work: session handover

### What a session leaves when it cannot go on

- **A session that hits its turn cap leaves its work ready to be taken.** Instead of leaving half a tree in the worktree, the branch is committed and paired with a structured handover summary of what it did and what remains.
- **Provider quota is a wait, not a failure.** When a provider runs out of quota, the task returns to the queue, the reason is recorded in its timeline, and the commits on the branch are preserved.
- **A restarted task carries the context of the failed run.** When a CLI cannot be resumed, the next run receives the files written, commits left, and handover summary in its first prompt.


## 1.2.45 — 2026-12-13 — The loop has a budget: it stops when the cap is reached

### The cap of the day is one account for the whole loop

- **The work of the loop obeys the cap.** Every session the loop opens carries the budget of the app: a session that came with no budget (0 means "without a limit" — the cause of the incident) carries what is left of the cap of the day, and a session with its own budget only starts if it fits. A session opened before the cap existed is given the cap when it starts, so nothing spends without one.
- **The loop waits, it does not fail.** A session that does not fit in the cap is paused with the event `budget.exhausted` (the cap, the spent and the left in its timeline), its task left in the queue and its worktree kept. It starts when there is money again.
- **The person sees it.** The page of the jobs has a new card: the cap of the day, what has been spent and what is left.

## Unreleased


### The pairing of a phone is one click away, and the QR can be copied or saved

- **A door of its own in the sidebar.** The page that pairs a phone (`/pair`) lived only in the palette (⌘K) and in the settings page: it is now in the sidebar of every page of the app, under Settings, as "Pair phone (QR)". One click and the phone is on its way to be paired.
- **The QR, on the clipboard.** Next to the QR there is a button that copies the link of the pairing — the address of this computer, the one-time token and the other addresses, exactly what the QR carries — and says that it did.
- **The QR, as a file.** The other button saves the QR as an SVG: to keep it, to send it to the phone, to print it.
- **A way back.** The page says how to go back to ConductLoop: it stands on its own, without the sidebar of the app.
- **Nothing of it is inline code.** The page carries no inline style and no inline handler any more (its styles are a file of their own, `pair.css`), so it is served with the strict policy of the app.


### The workflows and the email answer every body with a code, never with a crash

- **A body nobody could send is a 400, never a 500.** A body that is not JSON, a body that is JSON but not an object, a body that carries `NaN`, `Infinity` or a number too big for the database to keep: the routes of the workflows and of the email refuse it with their own code (`bad_json`, `bad_number`) instead of letting the server fall over.
- **A field of the wrong kind is a 400 with its name.** A field of a workflow form whose value is an object, a list or a boolean is refused (`bad_field`): the prompt is never written about a value that was quietly dropped. A host, a user name or a name of the email account that is not text, a port or a daily limit that is not a number, and a password that is not text are refused the same way (`bad_smtp_host`, `bad_imap_host`, `bad_username`, `bad_from_name`, `bad_smtp_port`, `bad_imap_port`, `bad_daily_limit`, `bad_password`).
- **A setting that is refused leaves the settings that were there as they were.** A port outside 1..65535, a daily limit above 500 and a daily limit that is not a number are 400s with their code: the account of the owner keeps what it had.
- **An id that is not an id is a 400; an id of a row that is not there is a 404.** A workflow that does not exist, a lead that does not exist and a draft that is not there are 404s with their code, before any query.
- **Every answer of these two APIs is JSON.** A path asked with a method it does not have answers with the JSON of the group (a 404 with its code) and not with the plain text of the legacy chain: a client can read every answer.
- **The password never travels.** It goes to the secrets store and is not kept in the database; the messages of the errors name the field and never its value.

### The leads and the learning answer every body with a code, never with a crash

- **A body nobody could send is a 400, never a 500.** A body that is not JSON, a body that is JSON but not an object, a body that carries `NaN`, `Infinity` or a number too big for the database to keep: the routes of the leads and of the learning refuse it with their own code (`bad_json`, `bad_number`, `bad_id`, `bad_target`, `bad_setting`, `bad_text`) instead of letting the server fall over.
- **An id that is not an id is a 400; an id of a row that is not there is a 404.** A name where a number belongs, a boolean, a number with cents left in it, a negative id and an id too big for SQLite are refused before they reach a query — the number the database cannot hold was a crash of the query, not a missing row.
- **Every answer of these two APIs is JSON.** A path asked with a method it does not have answers with the JSON of the group (a 404 with its code) and not with the plain text of the legacy chain: a client can read every answer.
- **The work of the pages is unchanged.** A lead is still captured, changed, moved along the workflow and removed; a rule is still turned off and on with one click; an observation is still turned into a lesson. Only the corners changed: they answer with a code instead of a crash.

### The command palette knows the working views, in the two languages

- **Six working views are one keystroke away.** The palette (⌘K / Ctrl+K) opens the sessions and the handover they leave, the jobs and the morning summary, the self-measured learning, the mini-CRM of the leads, the twenty business workflows and the smart browser. Each one says under its name what it is.
- **A word in either language finds the right page.** Every command of the palette carries its aliases in English and in Spanish: "presupuesto" or "budget" opens the jobs, "handover" or "traspaso" opens the sessions, "clientes" or "leads" opens the mini-CRM, "navegador" or "browser" opens the browser. The accents do not stop the search.
- **The names of the views say what they are.** "Sessions & Handover", "Jobs & Morning Summary", "Self-Measured Learning", "Mini-CRM & Leads", "20 Business Workflows" and "Smart Browser" — written in English and in Spanish, with the same words on both sides.
- **Nothing of it breaks the policy of the page.** The palette is still built with classes and listeners: no inline script, no inline style, no inline handler.

### The research of the person is one click away

- **A star next to the address bar.** The page that is open is saved as a bookmark with one click, and taken away with one click more. The star says whether the page that is open is already saved.
- **A bookmarks bar under the address bar.** The bookmarks of the person are a compact strip of chips under the bar: one click and the page is open again, and the discreet cross takes the bookmark away.
- **The last searches, compact.** The last eight queries and addresses of the research are a strip of their own, with a button that takes them away with one click.
- **Nothing of it stays on the server.** The bookmarks and the last searches live in the browser of the person, under two keys of their own. A browser that keeps nothing (a private window, a locked profile) shows an empty strip, never a broken page.

### The rules are inspected by their verdict, and one click turns them off

- **The pills of the verdict.** The list of the rules of "Aprendizaje" has four pills — all, the ones that help, the ones that get in the way and the ones that are off — so the person sees at once which rules are carrying the tasks and which ones are only noise. The measurement is already on the page: the pills narrow the rules that are loaded and nothing is asked to the server again.
- **One click turns a rule off.** Every rule in force has a "Disable" button and every rule that is off has an "Enable" one. A rule that is off is not archived: it keeps its history, its verdicts and its place in the list, it stops going into the first prompt of the next task, and the same click brings it back.
- **What happened to the rule is written down.** Turning a rule on or off is an event of the timeline of the rule (`disabled` / `enabled` in `learning_rule_events`), never a silent update of the row.
- **The corners are corners, not crashes.** An id that is not an id is a 400, a rule that is not there is a 404 and a rule that cannot change state is a 409 — never a 500 of the server.

### The cap of the day is one click, and the morning is one copy

- **The quick caps.** Next to the cap of the day there are four buttons — €2, €5, €10 and no cap at all — that set the cap of the loop without typing a number: one click puts the money in the field and saves it.
- **The card of the morning.** The page of the jobs says what the loop did while the person slept: the sessions that ran, the tasks that closed, the jobs that ran and what the night cost, with the report of the night itself in Markdown.
- **One click copies it.** "Copy morning summary (Markdown)" puts the document in the clipboard, to paste it into the notes of the vault or into Slack. When the clipboard of the browser is not there the old way is tried, and when even that fails the text is selected, so the person copies it by hand.
- **The corners of the cap are corners, not crashes.** A cap that is not a number of cents (a word, a boolean, a NaN, a number with cents left in it), a negative cap and a cap too big for the database to keep are a 400 of the route and never a 500 of the server. A cap of 0 is still the cap of the day with no limit.

### The work that is ready to be taken is visible, and one click takes it

- **The page of the sessions says what a session left ready to be taken.** A session that stopped — it hit the cap of its turns, the quota of its provider was spent, or its CLI could not be resumed — shows a card with why it stopped, the files it touched and the commits it left on its branch.
- **One click continues the work.** "Resume with context" puts the task back in the queue and starts the session again: the new run carries what the run that stopped did (the files, the commits and the summary), so the work is continued and not done again from zero.
- **Nothing is lost on the way.** The card is built out of what the session really left (its timeline and its commits), and a session that left nothing shows no card at all.

### The loop has a budget: it stops when the cap is reached

- **The sessions of the loop carry the budget of the app.** They were created with a budget of zero, which means "no limit", so the only thing that stopped the work was the answer of the provider — on the night of the 12th of December the limit of the provider was hit twice. Now every session of the loop carries the cap of the day: the day cannot cost more than the person allowed.
- **One account for the whole loop.** The sessions of the loop and the jobs of the agent spend the same money: what the sessions of the day spent is what the jobs of the agent have left. The cap is per day, and it is not a promise for the past — what was already spent is already spent, and what is left is what the loop may still spend.
- **A session that does not fit does not start, and the loop waits.** A session that would pass the cap of the day waits for the money of the next one: it is not a failure. The reason is in its timeline, its task stays in the queue and the work in its worktree is kept.
- **The person sees the numbers.** The page of the jobs says the cap of the day, what has been spent today and what is left, and the cap is set from there.


## 1.2.44 — 2026-12-13 — The loop is measured over time

### The loop keeps its numbers

- **Every night the same tick that already runs writes down the numbers of that night**, out of the report of the night: the sessions that ran, the tasks that closed (and the ones a hand had to carry, which are a number of their own), the rules that were retired, the jobs that ran and what the night cost. The loop measures nothing new: it measures the same thing over time.
- **The past is never rewritten.** A night is written once, and a night that was missed (the app was asleep) is caught up. A task that was rescued by hand the week before last is still a rescue the week before last.
- **The panel says the trend, week by week**: the share of the tasks that came through on their own, the rescues, the cost, and the direction against the week before — with the reason named.
- **The trend is honest**: a week with nothing is a week with nothing (not a rate of zero, and not left out of the trend either), and a week with more rescues is a worse week and it says so.

## 1.2.43 — 2026-12-13 — The rules that never help are retired, and the loop works while the person sleeps

### A rule that never helps stops being injected

- **A rule that was measured and did not help is retired.** It stops being injected into the first prompt of the next task, and the panel says which rule was retired, why (the tasks, the rate, the rescues) and when. The retirement is an **event of the timeline of the rule**, never a silent update, and the person can undo it with one button: the rule goes back into the prompt and is measured again from the undo.
- **The threshold is reachable.** The report read a rate as a signal with 20 tasks per rule, and the biggest sample of any rule was 15: no rule could ever be judged. The threshold is 10 tasks now — the smallest sample that tells a rule that never carried a task (0-2 of 10) from one that usually does (8-10 of 10) — and the sample pools over the life of the rule: a verdict is never dropped because it is old.
- **One rule, one identity.** The rule that came from an observation was measured twice (as the observation and as the lesson it became), so the lessons had no verdict of their own. Every verdict now has one name — the rule.
- **The verdict is a taxonomy, not a rate to read by eye**: `helps`, `does_not_help`, `not_enough_tasks` and `not_measured`. A rule that was never measured is never retired: no verdict is not a bad verdict.

### The work of an agent runs at its hour, whether the app is open or not

- **The same tick, in a process of its own.** The scheduler of the app is a thread of the app's process, so every job of the app — and every job of the agent — ran only while the app was open. The daemon of the scheduler calls the **same** tick (`scheduler.tick()`), every thirty seconds, in a process that launchd keeps alive: not a second implementation of the schedule, because two implementations are two truths and the one that is wrong is the one nobody reads.
- **It does not start the chat channels** (the Telegram poller belongs to the app: two pollers reading the same bot is an error Telegram itself reports), **it does not open a window** and **it does not hold the database**.
- **Two schedulers, one database, one slot.** The claim of the minute keeps them apart, and the jobs of the agent ask the database too: a job that another process started keeps this one out (the loop never nests across processes).
- **The panel says who did the tick**: the app, the daemon or a script of the machine. A job of the agent that ran at 03:00 was run by the daemon, not by an app that was closed.

### The morning says what the loop did while the person was asleep

- **The report of the night**: the sessions that ran, the tasks that closed (and the ones a hand had to carry, which are a number of their own), the rules that were retired, the jobs that ran and what the night cost. It is built out of what the loop already wrote down, so it cannot fail on its own.
- **It is honest**: a night with nothing is a night with nothing, a failure of the night is a failure and it is named, and the report never reuses the numbers of another night.
- **It reaches the person**: the page `/night`, the answer of `/api/night-report`, and the first thing of the digest of the morning. There is one report of the night, and the digest is how it reaches him.

### Two defects of the product, found on the way

- **The recovery of the supervisor no longer steals the work of another process.** It marked every session it did not own as `stalled` when it started — including the session of a live process (the agent of the director, while the app starts). The truth about a session of another process is in the database: the process that owns it (it writes its pid), the cycle that has not ended and the order in which it was created.
- **A failure of the jobs is named, and a failure that is not one stops being one.** A property of Search Console that the credentials cannot read made the daily poll fail with the whole URL of the API call and without saying which property was missing (the other six were polled and their numbers written). A channel of webhook that was never configured is not a failure of the job: nobody was listening and the digest was saved anyway.

## 1.2.42 — 2026-12-13 — A session knows what its run moved, and the work of an agent is a job of the scheduler

### The gate: every run says what it moved

- **At the end of every run, the session measures three things** and writes them in its timeline (the event `run.measured`): did the branch advance, does it integrate with the base (the dry-merge, with the files that clash), and do the offline evals of the repository hold (a required case that fails, or a drop of more than 5 points).
- **The verdict is built on them.** A run that advanced the branch and left the gate green ends as before. A run that advanced it and left the gate red ends saying **what is red, with the evidence**. A run that did not advance it ends the task: the session never starts another run of it.
- **The evals cost no provider call** and only run when the repository has them; a measurement that cannot be taken says so instead of guessing.

### The cycle: a session that goes on

- **When the gate is red, the session does not stop: it goes on.** The next cycle resumes the CLI with its transcript, and its first prompt carries what the gate said: which of the three things is red, the evidence, and the instruction to fix it before doing anything else.
- **The three limits are per cycle** now: the 45 minutes of a run, the two resumes of a run and the 120 iterations of a session are the limits of one cycle. The cap of the session is the number of cycles (`code_agent_max_cycles`, one by default — today's behaviour — and ten at most).
- **The session ends** when the gate is green, when a cycle did not advance the branch, when two cycles in a row left the gate red, when the budget is spent (paused, with the work kept) or when the person cancels it.

### A session that lives for hours

- **A session in a cycle is working, not dead.** It holds its slot, it beats and it reports like a session that lives for minutes: it is never marked `stalled` while it is in a cycle (the CLI alive, or the gate being measured), and it never gets a second CLI.
- **The cost is in the timeline and in the task.** Every cycle says what it cost, and the summary of the task carries the cost of the whole task under the report of the agent.

### The app has a door to the pairing QR

- **The page that shows the pairing QR had no door anywhere in the app**: it was reachable only by typing `http://127.0.0.1:7777/pair`. Now there are three: `Go → Pair a Phone…` in the native menu, a link in the settings page, and the command palette (⌘K).
- **The QR, the hosts it can reach (the LAN address and the Tailscale one) and the switch that lets devices on the network reach this computer** are the ones that were already there; nothing that is local-only became reachable.

### The jobs of the agent

- **A job says what it runs and when, and it starts a session by itself.** The scheduler of the app ran seven chores and no work of an agent: every session of the loop waited for the director to launch it, so the loop only worked when the person was in front of it. Now a job carries a task (its own, or the next one of the queue) and a cron, and it opens its session the same way the director does — with the rules of the loop: the number of the product that the task moves, the gate that decides whether the session goes on, and the budget that caps it.
- **It costs money, so it says so.** A job needs the price of its model and a budget of its own, and it does not start when the budget of the app is spent. A job with no price or no budget does not start at all, and the panel says why.
- **It is recovered.** A job that missed its slot (the Mac was asleep) runs when the app wakes. A job of the agent that never ran is worse than one that ran late, because the person was told it would happen. A job does not run for a slot that came before it existed.
- **The person can turn it off**, and the switch is visible in the panel of the jobs, next to the chores of the app.
- **The loop never nests:** a job starts a session, and that session never starts a job.

### The panel

- **The jobs of the agent sit next to the chores of the app** (`/jobs`), with the state of every job (off, never, overdue, error, ok), what it moved and what it cost. The timeline of the session says which job opened it and what the run moved.
- A job that the person turned off is not a job that is failing: it does not count as an alarm.

### A defect found on the way

- **`scheduler.cron_matches` did not exist.** The module re-exported the match of a cron as `_cron_matches`, and the jobs of the agent asked for it by its public name: every tick of a job raised an `AttributeError` and no job ever ran. The name is public now, and the suite of the jobs of the agent (27 cases) pins it.

## 1.2.41 — 2026-12-12 — The number of a task reaches its deliverable, and it is the right number

### The pull request says what the task moved

- **The comparison URL carries the title and the body of the pull request.** The page the product hands to the owner when a session is published now carries them in its query string, so GitHub pre-fills the form: the owner only has to click. Before this, the pull request said nothing about what the task moved.
- **The branch of the session carries the number and the summary of the task.** The session leaves a file in its own branch (`.conductloop/task-<id>.md`), so a pull request opened by hand — or by another tool — shows what the task was for too, and the number is in the diff that the owner reads.
- **The merge into the local repository leaves that file there.** `apply-local` integrates the branch into the repository of the owner, and the trace of the task goes with it: the repository says what the task moved, and not only the database does.
- **A task that names no number writes nothing that pretends to be one.** No file is written and no number is invented; the answer there is the question the session already asks ("which number of the product does this task move?").

### The number of a task is the number the task declares

- **The number that is already decided is not decided again.** The field `metric` of a task is the explicit channel — what the person answered, what the runner wrote — and it is returned as it is, instead of being read again with a heuristic that can pick a different piece of the text.
- **A piece that names the metric but carries no measurement is not a number.** "Those routes answer 409 platform_unsupported" is not a number of the product, and it never comes back as one.
- **The vocabulary knows the numbers the product keeps.** The share of the branches, of the tasks, of the sessions or of the pull requests; the count of the routes; the failures of a job of the CI; the minutes a session spends idle. Measured on the seven coding tasks of the loop that declare a number: 7 of 7 get back exactly the number they declare (today: 1 of 7).
- **The label that introduces the number does not travel with it.** "METRIC:" is a marker, not part of the number.

### A session does not close while its CLI is alive

- **A session whose CLI is alive is not marked stalled, and it is not resumed with a second CLI.** The heartbeat of a session only beats between the iterations of the runner, so a CLI inside a long turn looked like a session that is dead. On 12 Dec 2026 that started a second agent on the same worktree, and the session closed with the verdict "the agent changed nothing" while the first agent was still writing the fix. The runner holds the process of its CLI, so it knows the truth about the session.
- **The verdict never contradicts the timeline of the session.** "The agent changed nothing" is said only when no file changed in the worktree and the timeline of the session records no write at all.
- **The work a live CLI leaves behind is kept.** The task goes to `needs_review` — the work is there, it has to be reviewed and committed — and never to `blocked`.

## 1.2.39 — 2026-12-11 — The Windows build passes its own CI

### The Windows job of the pipeline is green

- **The job "Windows (compile and tests)" reports 0 failures.** It had been red for weeks with 44 failures that nobody was reading, because the two required checks (gitleaks and test) were green and the loop kept merging. The failures came in three families, and all three are closed: the refusal of the platform, the separators of the paths, and the sessions with their worktrees.
- **One rule for the paths of the product, on every platform.** A note of the vault is `projects/alex/architecture.md` on macOS, on Linux and on Windows alike. Windows used to write `projects\alex\architecture.md` whenever a path was built with `str()`, and that string is not the path of the vault: it did not match the links of the notes, the names of the projects or the rows of the index. The rule now lives in one place (`ops_dashboard/relpaths.py`), and every path that is read or written goes through it: the notes of the vault, the index of the documents, the resources of a skill, the memory of the agent and the worktrees of the sessions.
- **The refusal of the platform is a refusal, never a crash.** Where the platform cannot run the code of the agent sessions (Windows has no OS sandbox for it yet), the API answers a clean `409 platform_unsupported` that says what is wrong, and it never answers a 500. The tests of the API accept that answer on the platform that refuses, and still demand a 4xx of their own list everywhere else.
- **The tests that cannot run on Windows say so in their own name.** The tests of the code sessions, of their worktrees and of the chat that opens them are listed with the reason in `tests/windows_skips.py`: the code of the sessions is turned off there, and the list says so.
- **A deleted note of a vault of Windows stops answering questions.** The index only forgot the notes that were gone when the folder was spelled with a "/", which macOS and Linux do and Windows does not: on Windows a deleted note kept its row, kept answering the questions of the assistant and kept showing up in the map. The comparison of two paths is now the platform's answer (`relpaths.is_under`), and it is the same for the folder that owns a document, for the repository that owns a file and for the root that owns a worktree.
- **The tools of the vault and of the skills run on Windows again.** They were skipped there since November: their paths came out of Windows with the separator of Windows ("projects\alex.md"), so the tools did not recognise their own notes. The paths of the product are the same on every platform now, so `test_vault_index_drift.py`, `test_vault_conventions.py`, `test_notes_structure.py` and `test_skills_compat.py` are part of the Windows suite again.
- **The refusal of the platform is proved on every platform, not only on Windows.** A new test drives the real route with the platform pretending to be Windows and checks that it answers a clean 409 `platform_unsupported` — never a 500 — and that the body of a request that is not a JSON object is still refused by the wire format everywhere. The Windows job is not the only place where a change that breaks the refusal is caught.
- **The job has the room it needs, and the guard agrees.** The Python job of the Windows workflow had a timeout of 45 minutes and the suite of Windows needs more than that; the timeout is now 60 minutes, which is the ceiling the guard of the job sets (`tests/test_windows_workflow.py`).
- **A session could not stop its own CLI on Windows.** The runner stopped the CLI of a session with `os.killpg`, which only POSIX has: on Windows the stop died with an `AttributeError`, and a session that cannot stop its CLI cannot stop a task that runs out of time (the work was kept, but the task never came back). The stop now uses the group of processes when the platform has one and the process itself when it does not.\n- **The agent could not write a single file on Windows.** The atomic write of the code tools opened the folder of the file with the descriptor of a directory (`O_DIRECTORY`, `dir_fd`), which only Linux and macOS have: on Windows the write died with a `Permission denied` before it wrote anything. Every session, every test of the sessions and the suite of the coding path failed for that reason. The write now has a path for the platforms that have no descriptor of a directory, with the same atomicity (a temporary file in the same folder and a replace).\n- **The tests of the worktrees run on Windows too.** They drive git — not the code of a session — and git is on the runner of Windows, so there was never a reason to skip them there. The worktree is given to git with the separator git uses on every platform, and the paths of the worktrees are the same string everywhere.
- **The home of the user is the home of the platform.** The tests that point the product at a throwaway home used to fake `HOME`, which is what macOS and Linux read; Windows reads `USERPROFILE`, so on Windows those tests left the product looking in the real home of the runner. Every test that fakes the home now fakes the variable its platform reads (`tests/fake_home.py`).
- **A title is never a path.** The citations of the Brain and the graph of the notes took the name of a document by splitting its path on a "/", which is the separator of macOS and Linux and not the one of Windows: a document of Windows was titled `C:\Users\ana\architecture.md`. The name of a file is now the last part of the path, whatever separator it was written with.

## 1.2.38 — 2026-12-08 — MiniMax-M3.1-Flash default, zero-500 API hardening & theme/mobile polish

### Stability & zero-500 backend hardening

- **Upgraded default MiniMax model to `MiniMax-M3.1-Flash`.** Faster and more reliable default in `brain_registry.py` and `brain.py` while keeping full compatibility with existing sessions.
- **Zero-500 HTTP hardening across 12 route modules.** Added comprehensive negative-path HTTP tests and fixed real edge-case crashes across `routes_browser`, `routes_projects`, `routes_notes`, `routes_alerts`, `routes_settings`, `routes_boardroom`, `routes_vault`, `routes_health`, `routes_jobs`, `routes_skills`, `routes_mcp`, `routes_connectors`, `routes_channels`, `routes_media`, `routes_analytics`, `routes_pairing`, and `routes_brain`.
- **Modular scheduler.** Extracted `scheduler_cron.py` and `scheduler_execution.py` from `scheduler.py` with full unit test coverage and backward-compatible re-exports.

### UI, theme & mobile polish

- **Light/Dark semantic CSS tokens across every page.** Audited and normalized `browser.css`, `leads.css`, `workflows.css`, `agents.css`, `sessions.css`, and `learning.css` to use semantic `theme.css` variables.
- **Mobile & narrow-viewport responsiveness.** Added `@media (max-width: 768px)` rules across `/browser`, `/sessions`, `/agents`, and `/learning`, plus 1-click Copy URL in `/browser` and full `/browser`, `/leads`, `/workflows` discoverability in `⌘K`.

## 1.2.37 — 2026-12-07 — Smart Search Browser (/browser), CSV Lead Importer & Workflow Favorites

### A built-in browser that opens ready to search (`/browser`)

- **Clean search start page and smart omnibox.** Opening `/browser` immediately presents a centered search bar and an omnibox that handles both URLs (`example.com`) and web search queries using your preferred engine (**Google**, **DuckDuckGo**, or **Brave**).
- **Custom bookmarks, recent history, and native shortcuts.** Pin your own quick-launch shortcuts (up to 16), revisit recent searches/pages with 1-click clear, and navigate with `⌘L` (omnibox), `⌘T` (new tab), `⌘R` (reload), and `⌘W` (close tab).
- **1-click Save as Lead & QA Check from the toolbar.** Save any prospect site straight into `/leads` or run an instant HTTP/latency/SEO QA audit (`POST /api/workflows/check-url`) without leaving the page.
- **Strict CSP.** Extracted all browser UI scripts and styles into external `browser.js` and `browser.css` files with 100% EN/ES i18n parity and E2E route smoke coverage.

### Mini-CRM & Workflows upgrades

- **Safe CSV Lead Importer (`POST /api/leads/import`).** Import prospect lists into `/leads` in 1 click with duplicate-email skipping and a 500-row safety cap.
- **Workflow Favorites & Inbox-to-Lead.** Star your favorite workflows to the top of `/workflows` and turn incoming IMAP Inbox Triage emails into tracked leads in 1 click.

## 1.2.36 — 2026-12-07 — Local Mini-CRM (/leads), 20 Business Workflows, secure Email Connector & stability hardening

### A local Mini-CRM for the prospects

- **A pipeline of leads that never leaves the computer (`/leads`).** Capture a prospect, keep the company, the address, the site and the notes, and walk it through the states of the workflow: new, draft ready, approved, sent, replied, dismissed. The list is local only — a request from another machine is refused — and it lives in the local database, next to the rest of the app.
- **A Draft Editor modal for the outreach.** Write the subject and the body of the message next to the lead it is about, save it, and come back to it later. The draft belongs to the lead, so the next message starts from the last one instead of from nothing.
- **A "Needs follow-up" filter for the leads that went quiet.** One question, one answer: the leads that were sent three days ago (or more) and have had no reply yet. The screen and the exported file ask the same question of the same rows, so what you see is what you get.
- **A "Mark replied" action that closes the loop.** When a prospect answers, one click moves the lead to the replied state and it stops asking for a follow-up.
- **A CSV export that a spreadsheet cannot run.** The pipeline goes out as a file (UTF-8 with a BOM, so the accents survive), and every cell that starts with `=`, `+`, `-` or `@` is written as text: a lead called `=cmd|…` is shown, never executed.

### A secure local email connector

- **Your own account, connected from the machine.** The settings of the account (SMTP to send, IMAP to read) live in the local database; the password goes to the system keychain — or to a 0600 file where there is no keychain — and never comes back: the API only ever answers `has_password: true`.
- **A "test connection" button that says what happened.** Open the connection, say hello, log in and hang up: the page answers with what worked or with the reason it did not, without leaking the password.
- **One click to send the draft of a lead.** The draft that was written in the Mini-CRM goes out through the owner's own account. Nothing goes out without a draft: a lead with no address, subject or body is refused, not sent empty.
- **A daily limit on what leaves the machine.** The owner sets how many messages may go out per day (20 by default); what was sent today is counted in the database and the counter starts again the next day. The check and the sending happen under the same lock, so two clicks at once cannot both slip past the limit.
- **A read-only Inbox Triage preview.** The newest messages of the inbox are read (an `EXAMINE` and a `BODY.PEEK`: nothing is ever marked as seen, deleted or expunged) and sorted into four buckets — urgent, client, invoice, noise — by a deterministic rule, never by a model and never by a guess. The same message is in the same bucket tomorrow.

### 20 business workflows, in Spanish and English (`/workflows`)

- **A catalog of twenty ready-made agents, in four families.** Seven of Sales (lead prospecting, outreach drafts, follow-ups, inbox triage, meeting prep, proposals, churn watch), five of Marketing (content factory, competitor radar, SEO opportunities, mentions monitor, content repurposer), four of Ops (invoice extraction, subscription audit, contract review, notes to tasks) and four of Product (morning briefing, uptime monitor, weekly metrics analyst, website QA audit). Each one is a form in front of a prompt: fill the fields, and the server writes the prompt ready to carry to the chat or to copy.
- **A live Website Health & QA checker.** Point it at a public page and it returns the status, the latency, the title, the description, the number of `h1`s, the images without a text and the links that go nowhere — so the prompts of the two website workflows talk about a real page instead of a guess. Only public http(s) URLs are fetched: the loopback, the private ranges, the link-local addresses and the metadata of the clouds are refused before a byte is sent, the name is resolved first and judged against the same list, and every hop of a redirect is judged before it is followed (SSRF protection). A site that is down is an answer, not a crash.
- **An Invoice CSV exporter.** The rows the invoice workflow produced go straight to the accountant's spreadsheet (UTF-8 with a BOM), with the same formula-safe cells as the export of the leads: the file opens without running anything.
- **An instant Daily Business Briefing.** The numbers of the day — the sessions, the pipeline of the leads, the lessons — are read from the local database and shown on the page at once, without a model and without waiting. An empty database is a table of zeros, never an error.

### Stability, security and polish

- **End-to-end route smoke tests.** Every page and every API of the app is walked by an automated test that asks for it the way a browser does: a broken asset or a route that answers with an error is caught before a release, not after.
- **Zero 500s on the negative paths.** A bad id, a missing field, a wrong type, a broken payload: the API answers with a clear error and a status that says what happened, never with an internal server error.
- **A frontend that does not fail silently.** The scripts of the app (the sessions, the agents, the learning, the chat, the wizard, the settings and the navigation of every page) were hardened: every request is wrapped against a failure, every answer is checked before it is used, every body is parsed inside a `try` and every failure ends in a message to the person instead of an empty screen.
- **SQLite hardened for real use.** The migrations are idempotent (initializing the database twice changes nothing) and the database survives concurrent reads and writes: every connection is checked for the WAL mode, the busy timeout and the foreign keys, and eight threads writing and reading the same database at the same time are pressed by a resilience test.
- **100% EN/ES parity, verified.** An automated test compares the English and the Spanish dictionaries key by key (the same keys, the same placeholders, no empty word, no word written in the wrong language) and checks every `data-i18n` key of the HTML against them: a missing translation fails the build instead of showing the raw key on the screen.
- **Strict CSP and security headers.** The new pages (`/leads`, `/workflows`) ship no inline code at all — the script and the styles are files of their own — so they are served under the strict policy of the app (`default-src 'self'`, `script-src 'self'`, `style-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`), next to the security headers every answer carries (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`).
- **Modals that a keyboard can close.** The Draft Editor of `/leads` and the workflow drawer of `/workflows` are real dialogs for a screen reader (`role="dialog"`, `aria-modal="true"` and a name): the focus goes inside when they open, the keyboard cannot leave them while they are open, Escape closes them and the focus comes back to where it was.
- **A page that fits a narrow screen.** `/leads` and `/workflows` were polished for small viewports: the rows of the list stack, the counters wrap into two columns, the search takes a line of its own, the two columns of the forms become one and the long texts break instead of running off the screen.

## 1.2.35 — 2026-12-02 — Command palette, theme switcher, filters & modular core

### Search, filters & export across the app

- **Summary counters, status filter pills, and real-time search in `/sessions` and `/learning`.** Quickly filter sessions or learned lessons by status and search across titles, roles, or text without reloading the page.
- **One-click Copy and Export `.md` in chat.** Copy any assistant response to the clipboard or export a full conversation thread as Markdown.

### The appearance of the app: light, dark or system

- **A switch of the theme in the head of the nav and in the command palette (⌘K).** The app had two appearances (light and dark) and a button that flipped between them; now it has three doors — light, dark and system — and the person picks one: the discreet button of the head of the nav walks through them, and the palette carries an entry for each.
- **The choice is remembered and applied at once, without a reload.** The door that was picked is kept in the browser and written on the page, so the app comes up in that appearance and the change happens under the finger, without losing what was on screen.
- **"System" follows macOS while the app is open.** The app takes the appearance of the system and follows it when the system changes its mind (the day turns to night), until the person picks one of the other two doors.

### The keys of the chat, and the sheet that says what they do

- **⌘⇧O (Ctrl+Shift+O) opens a new chat with the cursor in the box.** The chat is used with the hands on the keyboard: a new conversation is one keystroke away, and the cursor is already where the message goes.
- **⌘⇧F (Ctrl+Shift+F) goes to the search of the chats by topic.** The same search the palette opens, without leaving the page.
- **Escape closes what is open and brings the cursor back.** The menu of the prompt templates, the sheet of shortcuts: both get out of the way with the same key, and the message box takes the cursor back.
- **A discreet sheet of shortcuts: the "?" of the bar of the chat, or the command palette (⌘K).** It lists the keys of the chat in the keyboard of the person (⌘ and ⇧ on the Mac, Ctrl and Shift elsewhere) and it speaks the language of the person.
- **A library of prompt templates.** A slash in an empty box opens it: four prompts come with the app (the summary of the day, the audit of the code, the review of the vault notes and the plan of a task) and the ones the person writes are saved in the browser, never on the server.

### The chats that matter stay at hand

- **A chat can be pinned to the top of the sidebar.** The sidebar is ordered by when each conversation was had, so the one that matters (the plan of the week, the decision of the launch) scrolls away with the rest. One click on the discreet tack of a chat keeps it above the others; the pinned ones have their own little group at the top, and the tack of a pinned chat stays visible so nobody has to hunt for it.
- **Only the owner can pin a chat.** The pin is written from the machine itself and the page brings the CSRF token back with the request, the same way the rest of the app writes.

### One door to everything: the command palette

- **⌘K (Ctrl+K on Windows and Linux) opens a command palette, on every page of the app.** A search box over the whole app: the main views (Chat, Sessions, Learning, Projects, the setup wizard, Settings), the actions that are worth one keystroke (a new chat, closing the sessions that wait for a human, looking for a chat) and — from two letters on — the chats that say what was typed. The arrow keys walk the results, Enter opens one, Escape closes it, and the palette speaks the language of the person.
- **The button that opens it sits in the head of the nav**, next to the pin: a small magnifier and the shortcut, out of the way until it is needed.
- **Closing the idle sessions from the palette asks first.** The second Enter confirms it, and the palette says how many sessions were closed.

## 1.2.34 — 2026-12-01 — Token-plan mode, 3-step onboarding wizard, live progress & local apply

### Ready for token plans and non-technical onboarding

- **Token-plan mode (unlimited budget).** Sessions now accept `budget_cost_cents = 0` (Migration 44), removing the mandatory EUR budget gate when running on subscription/token plans.
- **3-step onboarding wizard (`/wizard`).** A zero-jargon setup flow in Spanish and English: connect your AI provider (or auto-detect Ollama / Demo mode), optionally pick your notes folder, and start chatting immediately.

### Live visibility, organized chats & one-click local apply

- **Live subtask checklist (% and ETA) and per-agent status.** Code session cards in the chat now render structured progress bars, elapsed/remaining time, crossed-out completed subtasks, and live per-agent activity.
- **Project chat groups and topic search.** Chat threads are automatically grouped by project with a real-time topic search filter in the sidebar.
- **One-click Apply locally & hot-reload.** Apply a completed session's branch cleanly into your local repository with `POST /api/sessions/<sid>/apply-local`, plus an in-app "Update now" button for local source installs.
- **Resilience fixes.** Smarter session slot management, exponential backoff on transient gateway errors, fast-path code delegation when a marked repo path is named, and fixed worktree pruning on session close.

## 1.2.33 — 2026-11-17 — The agent exam, and the runner that passes it

### The work of a task is not lost any more

- **A file the agent deletes does not cost it the whole commit.** The session commits the files the agent wrote when the task is done. A temporary file that the agent created and then deleted is neither in the repository nor on the disk, and `git add` refuses it: "pathspec did not match any files". One unusable path failed the whole commit, and with it the whole task, with the work already done. The commit now stages only the paths that can be staged.
- **A busy answer does not end the session.** When the provider was busy for one turn (HTTP 529), the turn raised, the session stopped, and everything it had done until then was lost. The turn is now asked again a few times, with a wait that grows between attempts, before the session gives up.
- **The session says what actually happened.** It said "provider error: OverloadedError", the name of an exception. What was really happening is that the plan's window of use was spent: the endpoint answers 529 even to a one-token request. Now it says that the provider is not answering and that, on a plan with a usage window, the window is probably spent and resets on its own.

### The prompt is cached

- **The system prompt and the task of a session are kept by the provider.** With Anthropic, and with MiniMax through its Anthropic-compatible endpoint, the beginning of the conversation is marked for the prompt cache: it does not change from one turn to the next, so the later turns only pay for the part that is new. The card in the chat and the exam say how many tokens came from the cache.


### The loop has discipline

- **The agent writes a plan before it touches anything, and the card shows it.** The first turn of a task asks for a short plan — the files it is going to change and the tests it is going to run — and keeps it as an event, so the card in the chat shows what the agent is about to do instead of only what it did.
- **The agent is told when it is going round in circles.** Reading the same file, or making the same search, three times is a loop: the model is told what it already knows, with the numbers of the lines it read, instead of reading it a fourth time.
- **A code session gets 120 turns, not 60.** A real task needs more than one turn per change, and a session that runs out of turns leaves the work half done. The limit lives in the code, so raising it needs no migration.
- **The card counts the steps of the runner that is running.** It said "step 12 of 60" whatever the runner was. With the built-in runner it says the real cap; with Claude Code it says only the step, because its turns are not the iterations of the session.


### Better tools for the agent

- **The lines of a file come with their numbers, and a range can be read.** The agent could not point at a place in a file, nor build an edit on it, because the text came without numbers. Now `read_file` numbers every line and takes a range (`start_line`, `end_line`).
- **An edit that does not find its text says which lines look like it.** The answer names the lines of the file that resemble what the agent was looking for, with their numbers: it corrects itself in one turn instead of reading the file again.
- **A change that touches several places is one call.** A new `patch` tool applies a unified diff, so a change in four places costs one turn and not four.
- **The agent may run python and read the history of the repository.** `run` now allows `python <file>` and `python -m <module>` inside the sandbox (no network, no writes outside the copy, nothing that installs), and the read-only git commands (`log`, `show`, `blame`, `diff`). Nothing that writes and nothing that runs anything else.

### The agent asks for the tools it needs, several at a time

- **A code session uses the tool calling of the provider, and can call several tools in the same turn.** Until now the model answered with one JSON object written in the text, so a turn was one tool, and every turn paid again for the whole conversation. With Anthropic, MiniMax through its Coding Plan, OpenAI or Ollama the model now asks for the tools it wants itself — three reads in the same turn are three reads in the same turn — and the session runs them with its own rules: the reservations of the session, the sandbox and the events. A model that answers in plain text is taken as the final report, and one that only announces what it is going to do is sent back to work instead of finishing the task. The JSON protocol stays as the fallback for the providers that do not speak tool calling.

### The agent does not forget what it has already done

- **Every turn of a code session carries a ledger of the work already done.** The files the agent read, what its searches found, the files it changed and how its commands ended travel with every turn, next to the task. Before, that knowledge lived only in the conversation window, which throws the old messages away: the agent read the same file again and again. On a real task it spent 60 turns reading and changed nothing.

### The agent has room to write

- **A model turn may answer with 32,000 tokens instead of 1,500.** The output budget of one turn of a code session was smaller than what a reasoning model spends before it writes a single line of code: the answer ran out of room in the middle of a file, and the session spent its turns reading and searching instead of changing anything. It is now the same budget the same model gets through Claude Code, on the same endpoint, and it can be changed with `CONDUCTLOOP_SESSIONS_MAX_TOKENS_OUT` without touching the code.
- **A turn that may take long is sent streaming.** The Anthropic SDK refuses, before the request leaves the Mac, a non-streaming call whose worst case runs for more than ten minutes — and a turn that may answer with 32,000 tokens is exactly such a call. Those requests now go out streaming, where the limit is an hour, and the answer is the same message.

### The agent exam

- **A bench that says whether the built-in runner does the work.** `scripts/agent_exam.py` runs two real tasks on this repository — with a temporary clone, a temporary database and the session's own provider — and reports, for each runner, whether the task was finished, whether the hidden tests passed, how many turns it took and how many tokens it spent. It is the yardstick for the built-in session runner, measured against Claude Code. It spends the Coding Plan quota, so it never runs in CI.

### A finished task can be published at once

- **The session stops before the task is announced as finished.** The task changed to "ready for review" a moment before the session stopped working, so publishing its branch in that instant answered "the session is still working" and the branch could not be pushed. The session now stops first: what the chat says is what the app does.

## 1.2.32 — 2026-11-16 — Code sessions run with Claude Code

### Code sessions run with Claude Code when you have it

- **A code session's task is done by Claude Code, with your model.** If the Claude Code CLI (`claude`) is installed and your AI is Anthropic or MiniMax through its Coding Plan, a code session — including one started by pasting a task in the chat — runs its task with Claude Code instead of ConductLoop's own loop, in the session's copy of the repository and with the model and key you already use. On a real task, ConductLoop's loop spent its 60 turns reading and searching and changed nothing; the same model, inside Claude Code, did the whole task with its tests in 15 minutes. The card in the chat follows it the same way, and you still review the changes and push them yourself.
- **Your key does not reach the commands the agent runs.** It is handed to Claude Code through a key helper in a private folder that is removed when the run ends, not through the environment; the agent may run tests, the linter and read-only git, and may not commit or push. Without Claude Code, with another provider, or with `code_agent: builtin` in the settings, sessions use ConductLoop's own loop as before.

### A single timeout is not a website that fell

- **A site is announced as down only when its last two checks failed.** The URL watch checks every URL every five minutes, and a lone 10-second timeout used to be reported as "the site does not answer", at high severity, in the digest of the morning — while the check five minutes later answered 200. Now the next check has to fail as well before the site becomes an alert; a site that answers with an HTTP error keeps its medium severity, and one that does not answer at all keeps the high one.

### The README no longer points at an old release

- **The Linux and Windows downloads follow the latest release.** Their file names carry the version, so the README could not link to them the way it links to the Mac app; the two rows pointed at the binaries of one old release. They now point at the latest release page, which always carries the current files.

## 1.2.31 — 2026-11-16 — Paste a coding task in the chat

### Paste a coding task in the chat, and it runs

- **A request to change code goes to a code session by itself.** Paste the task in the chat, as you would anywhere else: ConductLoop sees it is a change to a repository, opens a code session on your marked repository with the chat's model, and starts it. The chat shows a card that follows it (the files it edits, the commands it runs, its commit) and, when it finishes, its report. Before, the team tried to answer it in words without seeing the repository and the turn ended in "(max tool iterations reached)".
- **Push the branch and open the pull request with one click.** "See the changes" shows the diff; "Push the branch and open the PR" pushes the session's branch with your own git credentials and gives you the GitHub page to open the pull request. The session itself still never pushes, and nothing is merged.

## 1.2.30 — 2026-11-16 — A code session from just a repository

### Start a code session with just a repository

- **A new session uses what the chat already uses.** Choose the repository and the branch and press Create: the provider, the model and the key are the ones the chat uses (Connect AI), the budget starts at 5 EUR and the form says in one line what it will use. Role, model, key and budget are under "Advanced" for when you want others. Before, it asked for eight things, most of them already set up once.
- **No price per token on a flat-rate plan.** With the MiniMax Coding Plan, a monthly subscription, or a local model, a session no longer stops to ask for a price per million tokens: the limit is its number of iterations. A model you pay per token still asks for one, so the budget means something.

### The scheduled scripts show up in Jobs

- **The scripts launchd runs are in the Jobs panel now, next to the app's own jobs.** The daily Google Analytics and Search Console polls, the revenue poll, the digest, the URL watch and the boardroom recap say there how their last run went, and the panel marks one **failed** when it fails and **late** when it stops running. For weeks those polls ran the code of an old release, failed in every site and printed "✓ 7 sites, 0 fetched": nothing wrote it down, so everything looked fine. A failure inside the result counts, not only a crash.

### The digest says what is measured

- **No revenue source connected now reads "not measured", not "€0.00".** The digest and its AI summary used to report zero revenue every day, and the summary told you to look into it.
- **The AI summary stays in your language.** A model that drifts into another script mid-sentence is asked again; if it drifts again, the stray characters are removed.

### Fewer promises than facts

- **The pairing page and the tour no longer say your data never leaves the device.** Pairing goes straight between your own devices, and a question goes to the AI provider you chose, with your key.

## 1.2.29 — 2026-11-15 — The agents panel, walked with the keyboard

### The agents panel, walked with the keyboard

### The tree of agents works without a mouse

- **The diagram can be walked with the keyboard.** It already said it was a tree, but nothing answered the keyboard: the arrows move between the boss, their reports and their colleagues, `Enter` opens the person the keyboard is on, and `Escape` closes their card and goes back to the whole organisation.
- **A box above the tree finds somebody by name.** The organisation is wide, and with a real number of people there was no way to jump to one. The search ignores accents: "Jefe" finds "Jefé".
- **Dropping somebody on a name of the path above the tree makes them report to that person.** Inside a branch there was no way to take anybody out of it.
- **"New agent" is a form now, not three questions.** It asked for the team as a number — which defaulted to 1 and filed the agent under the wrong team — and for the type written by hand. It is one dialog in the page: name, team, type and the boss it reports to, proposed as the agent whose branch you are looking at.

### The buttons answer in your language

- **Confirmations and prompts say "Confirm", "Cancel" and "Accept" in the language of the app.** The dialogs kept English as their default, so a Spanish app showed English buttons.

### The welcome page tells the truth

- **It no longer promises that nothing leaves your computer.** With your own API key, the text of the question goes to the provider you chose; a connector you connect can write to that service, and every write waits for your confirmation; and the local network is a switch that stays off unless you turn it on. What is true is still there: no ConductLoop account, no ConductLoop cloud, no subscription, and your notes, your code and your numbers stay on your machine.

## 1.2.28 — 2026-11-15 — The daily poll works again, and your Google sign-in leaves the database

### The daily poll works again, and your Google sign-in leaves the database

### The Google credentials leave the database

- **Your Google sign-in is no longer stored in clear text inside the app's database.** The GA property and Search Console credentials were kept in the database as they are — an OAuth blob with a refresh token, which is enough to act as your Google account. They now live in the secrets store (the macOS keychain, or a 0600 file when the keychain is off) and the database keeps only the reference.
- **Adding a property stores the credential in the same place**, instead of writing it into the row.
- **The API no longer hands the credential out**: asking for one property used to answer with the whole row, credential included.
- Deleting a property takes its credential with it.
- A database that has not been migrated yet keeps working: the old column is still read as a fallback.

### The scheduled jobs run the app you have

- **The daily Google Analytics and Search Console poll works again.** The scheduled jobs imported an old copy of the app that happened to sit in a folder, so they died on "No module named 'google.analytics'" every single day and the numbers in the panel quietly stopped refreshing. The fix was in the app all along; the job just never ran it.
- **The jobs now say what they run and what they write.** Each one loads the checkout it lives in, names the database it writes to instead of letting the app guess, and stops with a clear message if it ever finds itself running a different copy.
- Machine-specific paths for the jobs live in `scripts/ops.local.env` (see `scripts/ops.local.env.example`).

## 1.2.27 — 2026-11-14 — An agent's branch, and zoom that follows the trackpad

### An agent's branch, and zoom that follows the trackpad

- **The tree starts from the agent you choose.** Picking an agent now draws only its branch: it at the top and whoever reports to it below. One with nobody under it shows under its manager, beside its peers. Above the tree, the path of managers ("Whole organisation › Holding CEO › Atlas (CTO)") takes you back up, or to the whole organisation; ✕ on the card does too.
- **Zoom with a pinch or Ctrl/⌘ + scroll**, around the pointer, as well as with − and +. The zoom level shows between them (click it to go back to 100%), and Fit now fits the height as well as the width.
- **Drag the background to move around** the diagram.
- Picking another agent kept the previous agent's card on screen; it now shows the one you picked.

## 1.2.26 — 2026-11-14 — The organisation as a tree diagram

### The organisation as a tree diagram

- **Drawn like a tree, top-down.** The agent panel showed who reports to whom as an indented list. It is now a diagram: the Holding CEO at the top and, in the row below, its reports, each joined to it by a straight line, and theirs in the row below them. Each person is a circle with their name and role under it; a manager's branch folds into a "+N" and unfolds again.
- **The whole width for the tree.** The agent's card opens beside it only when you choose someone, and closes with ✕. The tree opens centred on the Holding CEO and keeps where you scrolled.
- **Zoom.** − and + scale the diagram, and Fit shows the whole organisation at once; the zoom is remembered.
- Whoever has no manager waits in its own box under the tree, so it never scrolls away.

## 1.2.25 — 2026-11-14 — The agent panel shows the organisation as a tree

### The agent panel shows the organisation as a tree

- **Who reports to whom, at a glance.** The agent panel drew a flat list per project and team. It now draws the organisation: each CEO at the top and, joined by lines, whoever reports to it, and theirs below them. Each branch folds and unfolds (remembered), shows how many people are in it, and reads "VP Mobile" rather than "vp_mobile". Whoever has no manager yet waits under "No reporting line", ready to be dragged onto one in Edit mode, or dragged back there to take them out.
- **The C-Suite arrives with its reporting lines.** The twelve executives were created with nobody reporting to anybody, so there was no tree to draw. Where a line is missing, the C-level and the project CEOs now report to the Holding CEO, the VPs to the CTO, and an agent in a team with a CEO to that CEO — for an existing library too. A line you drew is never changed, and people are never moved.
- **A CEO delegates to its whole branch** in team mode, not only to its direct reports, so the Holding CEO still reaches the VPs under the CTO.
- **No more loops.** Dragging a manager onto someone below it used to make them report to each other, and both vanished from the tree. It is refused now, with a message; the question before moving someone names them instead of showing database numbers.

## 1.2.24 — 2026-11-14 — Google Analytics and Search Console work in the app again

### Google Analytics and Search Console work in the app again

- **GA and Search Console had stopped updating in the desktop app.** They were read through Google's client libraries, which the packaged app does not include, so every daily poll failed with "No module named 'google.analytics'" (or 'google.auth') from the day you moved to the app. They now talk to Google over plain HTTPS with what the app already ships, the same way for a Google sign-in or a service account key; Google Play revenue does too.
- **An alert that could never go away.** The last GA day stored before the sync broke had been read at mid-day, so it showed as a drop of about 70% against the week before it, every day, for weeks. Data that has not updated for more than three days is no longer compared: you get one alert that says since when Google Analytics has not updated, and the sync's last error.
- **The first poll after an outage fills the gap**, from the last day it had (up to 90 days back), and re-reads that half-synced day whole.
- **No false drops from yesterday.** GA4 takes a day or two to close a day, so its alerts now look at the day before yesterday.

## 1.2.23 — 2026-11-14 — Security updates, and the network is your choice

### Security updates, and the network is your choice

- **ConductLoop no longer opens port 7777 to your network on its own.** Since 1.2.15 the desktop app answered on your local network on every launch, so the iPhone companion could reach it, although that app is not published. Every request from the network needed a paired phone's token, but a port nobody uses is a door nobody needs. Now the Pair a phone page has a **Network access** switch, off unless you turn it on; it applies when ConductLoop restarts. If you had already paired a phone and never touched the switch, the network stays open so your phone keeps working. A server started by hand with `OPS_ALLOW_MOBILE=1` behaves as before.
- **Pillow 13** (bundled for the local embeddings): the Pillow the app shipped had 62 published advisories, several of them critical, fixed in 13.0. The app was built from an environment that had drifted below its own requirements; the release now refuses to build from one that does not match them.
- **The updater's zip library** goes from 4.6 to 9.1 (three advisories, one critical: a ZIP crafted with two inconsistent headers could overwrite files), and **rustix** to 1.1.6.
- **OpenTelemetry API** 1.45.2 (an advisory in 1.45.1; it comes with the Anthropic SDK).
- Still open, with no fix possible yet: `glib` 0.18 (Linux only, pulled in by Tauri's GTK 0.18; the unsound function is not used by the app).

## 1.2.22 — 2026-11-14 — Team mode works with MiniMax and your apps

### Team mode works with MiniMax and your apps

- **With MiniMax, every team answer ended in an error.** When an app was connected (or on macOS, where the CEO can browse), the CEO's final answer failed with "invalid params, function name is empty (2013)" after the agents had already answered. The CEO's tools were sent to MiniMax in a format its endpoint does not read; they are now sent in the format it expects, and the answer arrives.
- **The CEO's plan shows the agents' own marks** instead of an emoji, the same as their cards below it.
- **One name for one page:** the page the sidebar calls Agent panel no longer titles itself "Agents dashboard".

## 1.2.21 — 2026-11-13 — Bugs found by going through the whole app

### Bugs found by going through the whole app

- **The app ran out of file handles.** Forty-two places in the server opened the database with `with get_connection() as conn`, which commits but does not close: every visit to the Boardroom, the captures or the setup checklist left the database and its journal open. After two passes through the app the server held over a thousand of them, and the packaged app, which macOS limits to 256, logged "Too many open files" (image generation was the first thing to fail). The connection now closes when the block ends; after the same two passes the server holds none.
- **The chat's list of past conversations never appeared.** As soon as there was one conversation, building the list threw an error (a variable named like the translation function hid it) and the list stayed empty. Reopening a team-mode conversation threw the same error. Both fixed, and a check now looks for the same mistake in every script of the app.
- **Without an AI key, the chat quoted its own wrapper.** The answer said "nothing in your notes matches «Latest message: hello»" and searched the notes for words like "message". It now quotes and searches what you wrote.
- **The calendar's day numbers were invisible** (they took a background colour as their text colour).
- **The toolbar kept the wrong title** on ten views (Voice notes, Templates, Decisions, Costs, Revenue, the Google and GitHub views…): it said "ConductLoop" or the previous view's name. It now names the view on screen.
- **Auto-refresh could be turned on and not off:** its badge sat on top of the toolbar's buttons. It now sits at the bottom right and lets clicks through.
- **The Graph was empty with the sample data**, the first thing a new install explores: it only read Obsidian notes. And when it had notes it drew them on a fixed 1200-pixel canvas, so only a corner fitted, with colours that disappeared in dark mode. It now shows every note, scales to the window and follows the theme.
- **Starting the demo server twice doubled its feed and code TODOs** (they were added again on every start).
- **Quieter, more useful logs:** a browser closing a connection is no longer logged as a server error with a full traceback, and a missing local embedding model is remembered for a few minutes instead of being looked for — and logged — on every search.
- Small things: the "Mixed" team label was unreadable in dark mode, three titles still started with an emoji, the Brain view kept a serif title, and every page asked for a favicon that did not exist.

## 1.2.20 — 2026-11-12 — The app looks like a Mac app

### The app looks like a Mac app

- **It was a web dashboard inside a Mac window.** A sidebar of vertical, tracked capital letters that opened on hover, emoji as icons, serif headings, bordered cards, and about twenty pages (Chat, Sessions, the Boardroom, Jobs, Setup…) that each looked like a different site and had no way back except their own row of links.
- **One sidebar, on every page.** A source list like Finder's or Mail's, with every entry named and a line icon in front of it, grouped as Day, Team, Search, Boardroom, Business and Settings. The same list is on the dashboard and on every page that lives on its own, and it marks where you are. Setup, Connectors and Channels, which nothing linked to, are in it now. The narrow rail of icons is still there: the button at the top switches between the two.
- **The system's look.** The system font, Apple's greys, hairline separators, capsule buttons, segmented controls for tabs, grouped boxes instead of bordered cards, and one accent (the violet of the app icon) for the selection and the one main action on screen. Titles no longer start with an emoji.
- **Light or dark follows macOS.** Until you pick one with the toggle, the app takes the system's appearance, on every page — before, only the dashboard and the chat had a dark mode, and only if you switched it on.
- **The agent panel, redrawn.** The organisation on the left (project, team, member, each with its status), the selected agent on the right: its name, role and model, the tabs as a segmented control, the form as a settings pane, the chat as message bubbles.
- **Fixed on the way:** the Boardroom's starter tiles were black with dark text (unreadable), its buttons had dark text on violet, the file list's Tasks, Org and Hierarchy entries did nothing when clicked, and the outline now opens from the toolbar instead of always taking a column.

## 1.2.19 — 2026-11-12 — Each agent has its shift

### The agents have a shift

- **The agents had a manual and no shift.** The twelve agents of the C-Suite had a face (the marks of the identity kit) and a playbook (the skill packs, each skill saying when to use it) — and nothing else. The triggers that would wake an agent on its own existed and had never been used once, and an agent that woke up woke up as a generic assistant with a role string in the prompt.
- **Now each role has a standing brief.** It lives in its own pack, it says when the role wakes up and what it is expected to do, and it is written from that role's own skills — every brief names the skills it applies, because the skills already say when they apply.
- **The shift is yours to turn on.** Putting an agent on shift is your decision: an agent that starts spending tokens every morning without anyone asking is a surprise, not a feature. Taking it off keeps the record of what it did, and going back on is the same button.
- **"The CTO woke up at 09:10" and "someone ran the CTO at 09:10" are different things.** The trigger now says which one it was, and the panel tells them apart.
- **The agent wakes up as itself.** The wake-up carries its pack, so the CTO judges the work by its own criteria instead of by a role in a prompt. A pack that cannot be read does not stop the wake-up: the run is worth more than the manual.
- **The agents page shows who is on shift.** Every role with a brief, the cron it wakes up on, when it last worked, and the switch that puts it on shift or takes it off. In your language.

## 1.2.18 — 2026-11-12 — The app does what it missed while you were away

### The app catches up on what it missed

- **The panel learned to say "late", but nothing recovered the missed work.** A cron only fires in its own minute: if the Mac was asleep at 08:00, the morning briefing of that day simply never happened — not late, never. The app could say so afterwards, and that was all.
- **Now it does the work.** A job that missed its slot runs as soon as the app is up, once, and the run is written down like any other. The panel and the recovery ask the same question ("was there a time it should have run and did not?") and get the same answer, so they cannot disagree.
- **One at a time.** The scheduler ticks every 30 seconds, so the jobs that piled up while the app was closed are done one per tick instead of all at once when it wakes up.
- **It says why each run happened.** "On its schedule", "caught up after missing its slot" and "asked for by hand" are three different things, and the panel now tells them apart. A backup at 14:00 is not a mystery anymore.
- **A job that never ran is not caught up** (a fresh installation has nothing to catch up on), and **a job that failed is not retried over and over** (the next scheduled run is the retry, as before).

## 1.2.17 — 2026-11-12 — The agents have a face, and the app watches itself

### The app watches itself too

- **The app's own jobs left no trace.** The seven built-in jobs — the backup, the morning briefing, the daily note, the library index, the vault export, the analytics poll, the learning maintenance — were run by the scheduler, and when one of them failed the failure went to the log file and nowhere else. The app watched the URLs, the revenue and the traffic of the person, and not itself. A monitoring app that cannot see its own failures is a monitoring app that fails quietly.
- **Every run is written down now.** Which job, whether it worked, what the error was, how long it took and when. The new "Jobs" page (`/jobs`) shows them: one row per job, with its cron, the last run, the state, and the error when there was one.
- **A job that stopped running is not the same as a job that never ran.** "Never" is a fresh install. "Late" is the app asleep, or the scheduler down, and the job has not run since it should have — the failure that was impossible to see before. Both are counted apart from the ones that are working and the ones that failed.
- **"Run now" is a button.** The person can ask for the backup to happen and watch it happen, without opening a terminal. It runs the same code the schedule runs.
- **The "Now" view says so too.** A job that failed or that is late appears under "Worth a look", in the language of the person, with the error under it.
- **It speaks your language.** The page, the states, the messages and the times ("hace 2 minutos", "2 minutes ago") are all in the chosen language.

### The agents have a face

- **The agents were an emoji.** CTO was 🧑‍💻, the CMO was 📣, the CFO was 🧮 — twelve different coloured squares that looked the same in every chat and said nothing about who the agent was. The twelve marks of the identity kit now draw the agents: Avery the CSO, Atlas the CTO, Mira the CMO, Penelope the CFO and the rest, each with its own shape and its own colour. They appear in the chat (the agent's avatar and the stack in the header) and on the agents page.
- **They move the way they were designed to.** Each mark keeps its movement from the kit — the balance of the CSO, the turn of the CFO, the flow of the CTO, the pulse of the CMO. The movement is stored in percentages, so the same animation works whether the mark is drawn at 24, 32 or 56 pixels.
- **The kit was 66 MB. The marks are 205 KB.** Every avatar in the kit embeds the whole board and crops it with a `viewBox`. The build script (`scripts/build_agent_marks.py`) crops the same cell out of the board, so the drawing is identical and the weight is not. Anyone can rebuild them: point the script at the kit and run it.
- **The CEO and Brain keep their emoji.** The kit does not draw them, and a missing mark is not a broken image: the emoji stays. The backend maps the role to its mark (`mark_for()`) and the panel falls back to the emoji for anyone who does not have one.
- **Somebody who asked for less motion gets still marks.** The generated CSS carries its own `prefers-reduced-motion` block.

### The dialog speaks your language

- **The shared dialog was English in every language.** Every modal in the panel — delete a connection, delete a source, delete a site — had a button that read "cancel", and the confirmation dialogs had a button that read "confirm". The dialog now takes its words from the dictionary, like the rest of the panel: "Cancelar", "Confirmar", "Guardar". The "(optional)" next to a field that is not required is translated too.
- **The words of the panel are checked now, so they cannot drift back.** A new test (`tests/test_i18n_completeness.py`) checks that the two languages define the same words, that every word the panel asks for exists in both of them (a word that is not in the dictionary is shown on screen as the key itself, `skills.dismiss_failed`), and that the shared panel does not write its own words in the page. What is not a word is left alone: a command inside `<code>`, the name of a provider, a source kind.

## 1.2.16 — 2026-11-11 — The app opens on what needs you, and speaks your language

### The daily digest speaks your language

- **The digest was English all the way down**, whatever you had chosen: "# Daily digest", "## 💰 Revenue", "## 📈 Traffic (GA4)", "## 🟢 URL health", "## 🚨 Anomalies", "Yesterday", "All known URLs healthy", "No anomalies detected", "Margin snapshot (all time)". It is a document *for you* — it lands in the data folder and gets pushed to Slack/Discord — so it is now written in your language: "# Digest diario", "## 💰 Ingresos", "## 📈 Tráfico (GA4)", "## 🟢 Salud de las URLs", "## 🚨 Anomalías", "Ayer", "Todas las URLs conocidas están bien", "No se detectaron anomalías", "Margen (todo el histórico)".
- The title of the message pushed to Slack/Discord, and the line left in the activity feed, speak it too.

### The anomaly alerts speak your language

- **The alerts showed the internal keys.** A revenue or traffic anomaly read "revenue_total ↓ -71% vs 7d baseline (12 vs avg 43)" and a broken site read "URL acme.example unhealthy: HTTP 500" — in an app that had just promised to speak your language. The alerts (the banner at the top of the panel and the "Worth a look" section of the "Now" view) are now written in your language, with words instead of keys: "Ingresos totales ↓ -71% frente a la media de 7 días (12 vs 43)", "Ingresos de Acme ↓ -12% …", "URL acme.example no responde: HTTP 500".
- **The subtitle of a signal is the day the numbers moved**, not the internal kind. It used to read "revenue_total".
- **The daily AI summary is written in your language too.** It used to ask for the summary "in Spanish" — always, whatever you had chosen — with the three paragraphs under Spanish headings ("Lo que sucedió", "Lo que necesita atención", "Lo que deberías hacer mañana"), while the system prompt asked the model to "match the user's language", which tells a model nothing. Now the prompt names the language and the headings follow it: "What happened" / "What needs attention" / "What you should do tomorrow".
- The kind itself is unchanged: it is what the panel routes on to open the right view.

### The URL checks keep a history

- **"It just went down" can be answered.** The URL table kept **one row per URL** — the name is unique and every check replaced the previous one — so the check before the current one was gone by the time you asked. The comparison that looks for a flip therefore found nothing, ever: the changes list was always empty and a URL could never be reported as down or recovered. There is now a **history of the checks** next to the current state: `failed`, `recovered` and `unchanged` are real answers, and `GET /api/live-urls/changes` stops saying that nothing has changed since the beginning of time.
- **"What changed since last time I looked?"** returns the checks whose result differed from the one before them, instead of the current row of every URL.
- **A URL that was configured but never checked is not a change.** Configuring a URL is not checking it.
- The current state (`GET /api/live-urls`, the panel, the project cards) is unchanged: a URL is up or down by the last time it was checked.

### The panel's briefing speaks your language, and counts for real

- **The briefing the panel shows was written in a mix of Spanish and English**: Spanish headings over English fragments ("Estado de tus 12 empresas", "## Live URLs", "🟢 all up", "last activity", "mentions"). It is now written in the language you chose, like everything else the app writes — `Resumen` / `Briefing`, `Tus empresas (n)` / `Your companies (n)`, `URLs en vivo` / `Live URLs`, `todo en pie` / `all up`, `última actividad` / `last activity`, `menciones` / `mentions`. The summary the model writes is asked for in your language too (the prompt names it), and the words you wrote are left alone.
- **The numbers in it were written down once, and they were wrong.** It said "your 12 companies" when the workspace holds 18, and "all 13 URLs are operational" when it watches 9. The counts are now counted: the companies, the URLs being watched, the ones that are down, the open TODOs, the indexed documents. One repo is "1 repo", not "1 repos".
- **The line about failing URLs could never fire.** It looked for URLs that had "just gone down", but the URL table keeps one row per URL — the name is unique and every check replaces the previous one — so there was no history to read and no URL could ever be reported as down. The briefing now reads the current state: a URL that did not answer the last time it was checked is named, next to the count of the ones that did.

### Suggest saving a successful run as a skill

- **After a successful multi-step run, ConductLoop can suggest saving it as a skill.** On the task's run detail, a run that finished with status `done` and at least two recorded tool calls (a single call is treated as a one-off, not a procedure) shows a short suggestion. Review opens the same draft-and-save panel as *Save as skill*; nothing is written to the vault until you click Save. You can dismiss the suggestion for that run; the dismissal is stored on this machine and the suggestion is not shown again. A run that has already been saved as a skill is not suggested. There is no auto-save and no model call.
- **API (this machine only):** `GET /api/learning/skills/from-run/suggest?task_id=` (or `run_id=`) lists which runs to suggest; `POST /api/learning/skills/from-run/dismiss {"run_id"}` records a dismissal.
- **Concurrent dismiss and save updates are serialized.** The on-disk suggestion state is updated under a process lock and a cross-process file lock, and written atomically (temp file, fsync, replace), so overlapping dismiss and save requests cannot drop each other's updates.

### Save a run as a skill

- **You can save a finished agent run as a skill, after a review.** On a task's run detail, a finished run (done or error) has a *Save as skill* button. ConductLoop builds a draft in agentskills.io format from the run's recorded prompt, tool calls and output (name, description, and a body with Goal, Steps, Inputs and Notes). You can edit all three fields. Nothing is written to the vault until you click Save; Discard closes the preview. Save uses the same validation and write path as importing a local folder. Secrets, tokens and paths under your home directory are redacted from the draft. A name that already exists is left untouched (409). The *Save as skill* button is always available on a finished run; suggesting it after a successful multi-step run is a separate step.
- **API (this machine only):** `POST /api/learning/skills/from-run {"run_id": N}` returns the draft; `POST /api/learning/skills/from-run/save {"run_id", "name", "description", "body"}` writes to the vault and reindexes.

### Import a skill from a URL

- **You can import a published agentskills.io skill from a URL, after a review.** On Learning → Skills, paste a public https GitHub tree or blob address, or a direct `.zip` / `.tar.gz`. ConductLoop downloads it into a staging folder outside your vault, validates it with the same rules as a local folder, and shows a review (frontmatter, body, file list with sizes and hashes, and a warning if scripts are present). Nothing is written to the vault until you click Approve. Discard deletes the staging folder; previews expire after 30 minutes. Approve must send the same review hash that was shown. Scripts are copied as files and are never run.
- **API (this machine only):** `POST /api/learning/skills/import-url {"url": "…"}` returns the review; `POST /api/learning/skills/import-url/approve {"id", "hash"}` writes to the vault; `POST /api/learning/skills/import-url/discard {"id"}` throws the preview away.
- **Security:** https only; loopback, private and link-local addresses are refused, including after redirects; redirects are limited; downloads and archives are size-capped; archive entries cannot traverse, symlink or use absolute paths; no auth tokens are sent.

### Import a skill from a local folder

- **You can import an agentskills.io skill folder into your vault.** On Learning → Skills, paste the absolute path of a local folder that contains `SKILL.md` (YAML frontmatter with `name` and `description`, a Markdown body, optional helper files). ConductLoop validates it and copies it into your vault skills folder. The name must be 1–64 lowercase letters, digits and single hyphens and must match the folder name; the description is required and at most 1024 characters; symlinks and path traversal are refused; size is capped (256 KiB for `SKILL.md`, 500 files / 10 MiB for the folder). Scripts in the folder are copied as ordinary files and are never run. Importing from a URL is step 2 and is not in this change.
- **API:** `POST /api/learning/skills/import {"path": "/absolute/folder"}` (this machine only). A name that already exists is left untouched (409).

### Discord channel: live inbound (step 2)

- **The Discord channel now reads messages live.** When the channel is on, ConductLoop opens a Discord Gateway from this machine (no public webhook, no open port) and answers DMs and paired server channels the same way as in step 1. Turn the channel off and the Gateway closes. The Channels page has a Discord card of its own (on/off, pairing, who answers, the allowlist). Enable the *Message Content Intent* on the bot. The Boardroom Discord *webhook* bridge (`DISCORD_WEBHOOK_URL`) is still separate and unchanged. Tests use a fake socket; they never talk to Discord.

## 1.2.15 — 2026-11-10 — The desktop answers the phone and learns from your clicks

### The answers learn which source you actually open

- **The sources are links now.** The `📎 N sources` line used to be dead text. It is now a list of real links to the note each answer came from — in the Brain Hub and in the team chat. Clicking one opens the note; opening it in a new tab (cmd-click) works too.
- **Opening a source is now a signal.** Clicking a link records that you opened that source after that answer. It was the only honest answer to "which document was the useful one" — nothing else in the app could tell, because there was no log of what you opened.
- **The team chat gets a rating.** Every agent reply now has 👍/👎 under it. The only rating button in the app used to live on a page you do not use, and the team chat could not be rated at all: the server only accepted votes against the Brain Hub's own answers, so a vote there was a 404.
- **A re-ranker learns from your clicks.** It reads the question, the candidate sources and the document's own history, and reorders the sources of the next answer. It is a plain logistic regression computed in Python — no extra dependency in the packaged app.
- **It only turns itself on if it wins.** A model that does not beat the plain search score on data it did not train on stays inactive, and the page says so. With thin data it can only nudge the order, never invert it. Right now it has no data yet: it starts collecting as soon as you open a source.
- **The page tells you where it is.** The "Am I learning?" tab shows how many clicks it has, whether it is still collecting, and lets you train it by hand.
- **The team chat teaches it too.** The sources of a team turn are now saved with the turn, so opening one of them counts towards the same model.
- **API:** `POST /api/brain/citation-open {answer, path, source?}` records the click, `GET /api/learning/ranker` reports the state of the model and `POST /api/learning/ranker/train` retrains it. All three are local-only, like the rest of the learning data.

### Your phone can reach the desktop app

- **The packaged app answers on the network now.** It used to listen on `127.0.0.1` only, so the companion iPhone app could not pair at all — you had to start the server by hand (`OPS_ALLOW_MOBILE=1`) or pair with the dev server. Open the app, open <http://127.0.0.1:7777/pair>, scan the QR, and the phone takes your LAN address at home and your Tailscale address when you are away.
- **What the network can reach.** The port is open to your LAN and to your Tailscale network, but not to the internet. Every page and every API call still needs a paired-device token or a signed-in session; `/api/health` is the only thing that answers without one. Pairing itself, the provider keys and the agent creation stay locked to the machine.
- **Creating an account is a machine-only operation.** Otherwise a stranger on your network could sign up on your ConductLoop and read everything. Sign in from the phone as usual — create the account on the machine.

### Discord channel on the Channels page (step 1)

- **A Discord channel, same design as Telegram.** Create a bot in the Discord Developer Portal, put its token in Credentials → Channels (`channel.discord.bot_token`; keychain or vault, never the database). Off until you turn it on. Pair DMs and server text channels with a one-time code from the app (`/pair <code>`). In a server channel the bot answers only commands and mentions, and only from people on that channel's list (managed on `/channels`; whoever paired is put on it). Others who address the bot get a short fixed notice once ever, with no agent call. Default agent is the Holding CEO; `/use` changes it. Finished run results go to paired DMs and privately to allowed members (unreachable members are flagged). The Boardroom Discord *webhook* bridge (`DISCORD_WEBHOOK_URL`) is unchanged and separate.
- **Step 1 scope.** Live inbound events (Discord Gateway) come in step 2; until then the channel validates the token, pairs, answers injected messages in tests, and pushes run results while on. Group member ids accept Discord snowflakes (up to 20 digits).

### Discord talks to the Holding CEO you chose

- **The Discord bridge uses the Boardroom's Holding CEO.** A free-text message in the bound channel is answered by the AI agent set as Holding CEO (the same choice as Telegram), woken like any other agent. If none is set, or that member is no longer an AI agent, the Boardroom's own Holding CEO reply answers, as before. `/help` names who will answer. Status includes the choice. No live Discord in tests.

### Agents can ask the in-app browser to look something up

- **A `browse` tool for team agents.** Chat, triggers and Telegram can delegate a short browsing task to a visible Browser tab. The agent gets a text summary back — never a screenshot. Default mode is *read* (open / navigate / read / back / scroll); *act* also allows click / type / select, and every select (and any other effect) waits for your approval, same as a browser session you started by hand.
- **macOS only for now.** On other platforms the tool refuses with `platform_unsupported` and costs nothing beyond the refusal. You can still watch the tab, pause it or take control while the agent waits. Caps: about 50 ¢ and 5 steps by default (`OPS_BROWSE_TIMEOUT` for the wall clock, up to 5 minutes).

### Choose the Holding CEO

- **Pick who is your Holding CEO in the Boardroom.** A new *Holding CEO* box at the top of the Boardroom lists your AI agents (CEOs first). The one you choose speaks for the holding where an outside channel asks for the Holding CEO (the Telegram channel answers with it by default). Choose *None* and the Boardroom's own Holding CEO reply answers, as before. Only an existing AI agent can be chosen; deleting that agent clears the choice.
- **API:** `GET /api/boardroom/holding-ceo` (the choice and the candidates) and `POST /api/boardroom/holding-ceo {"member_id": n|null}`, for the chairman only (this machine, or a signed-in chairman). Every change is written to the Boardroom decision log (kind `holding_ceo_changed`), including set and clear.
- **Works without accounts.** The Boardroom settings no longer need a user account (a local install has none), so the choice can be saved anywhere. The decision log accepts a row with no user (`user_id` null, body `local`) so those installs still keep a history of who was chosen.

### The browsing agent can go back, scroll and pick from drop-downs

- **Three more tools for browser sessions.** `back` goes back one page and `scroll` moves about one screen up or down (for pages that load more as you scroll); both are allowed in *read* mode. `select` chooses an option of a drop-down by its visible text, in *act* mode only, and always waits for your approval. Each read now lists the options of a drop-down and the one chosen (never for card-payment fields).
- **Every choice from a drop-down is approved by you.** `select` goes through the same check as click and type, in the app and again in the desktop side on the live page, and always waits for your approval, on any page (a choice can change what an order or a form does); the approval says when it is a card-payment field or a page with a password or payment field. Anything that is not a drop-down is refused. A step back onto a site that was never opened in the session is stopped and asked about, like any other new site. You can still watch the agent's tab, pause it or take control at any time.

### Telegram: groups, the Holding CEO, and run results

- **The Holding CEO answers by default.** A paired chat no longer has to pick an agent first: the member set as Holding CEO answers (or the Boardroom's Holding CEO reply when none is set). `/use <id>` still picks another agent, `/use ceo` goes back, and the default can be changed for every chat.
- **Results of finished runs come privately.** When a task run finishes successfully, its result is sent once — even across a restart — to each paired private chat, and as a private message (DM) to each person on a paired group's list. Only runs that finish after the channel was turned on; failed runs and approval requests are never sent. The group chat itself never receives a result.
- **Groups can be paired, with a list of who may talk.** Pair a group with the same one-time code from the app. In a group the bot answers only commands and messages that mention it, and only from the people on that group's list: whoever sent the code is put on it, and you add or remove others on the Channels page (by Telegram user id; someone who mentions the bot without being on the list shows up there with an *Allow* button). Re-pairing keeps the list; only Unpair deletes it.
- **People not on a group's list get a short fixed notice** (no agent, no provider call), once ever per person and group. The notice tells them to ask someone on the list to add them.
- **Unreachable members are flagged.** Telegram bots can only DM a user who has started a chat with the bot. When a result DM fails with 403, that member is marked *unreachable* on the Channels page (ask them to send `/start` to the bot) and is not retried until they write to the bot privately.
- **A Channels page.** `/channels` (linked from Setup): turn Telegram on or off, choose who answers by default, create a pairing code, see or unpair the paired chats, and manage each group's list (including unreachable flags).
- **The old Telegram bridge is gone.** `telegram_bridge.py` and its `/api/telegram/*` routes (webhook, chat binding) are removed: it answered any chat with a paid AI reply. The daily recap no longer goes to Telegram, and a Boardroom CEO can no longer be bound to a Telegram chat (existing bindings stay listed and say they are not delivered). Its table of chats (`telegram_chats`) is deleted by a migration.
- **No more Telegram notifications from `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID`.** The URL-check alerts and the daily digest now go only to Slack and Discord webhooks; those two settings are ignored (remove them from `config.json` or your environment). Telegram gets only run results, through the channel above.

### Talk to your agents from Telegram

- **A Telegram channel, off until you turn it on.** Create a bot with @BotFather and put its token in Credentials → Channels: it goes to the keychain (or the encrypted vault), never to the database, the configuration or a log. Turn the channel on (`POST /api/channels/telegram/enable` checks the token with Telegram first), create a pairing code, and send `/pair <code>` to your bot from Telegram. From then on `/agents` lists your agents, `/use <id>` picks one, and anything else you write goes to that agent; its answer comes back in the chat.
- **Only your chats are answered.** The code is valid for 10 minutes, works once, and closes after 5 wrong guesses; only its hash is kept. Any other chat gets one fixed sentence and costs nothing (no agent, no provider call). Groups are answered only once paired (see below).
- **Nothing is exposed to the internet.** Messages are fetched from this machine (long polling): no webhook, no open port. Each message is answered at most once, even if the app stops in the middle. If a webhook is still set on the bot (from the old bridge), the status says so instead of retrying. `OPS_DISABLE_CHANNELS=1` keeps the channel stopped. The Channels page (below) shows the status, the switch and the pairing code; the API is `/api/channels`.

### CI: a hung package install fails in minutes

- **The Ubuntu `test` job gives the apt install of bubblewrap and ffmpeg 10 minutes.** On the hosted runner it sometimes hung for 15 to 30 minutes and held the required check until the whole job timed out. It now fails quickly and can be re-run. The job keeps its 45-minute cap and its GitHub-hosted runner.

### A scheduled agent cannot hang the scheduler

- **An agent wake now has a deadline.** A provider call that never answered kept the scheduler waiting for ever, so every later trigger and system job (briefing, backup, library index) stopped until the app restarted. The wake now gives up after `BRAIN_LLM_TIMEOUT` seconds (90 by default; `OPS_AGENT_WAKE_TIMEOUT` overrides it, up to an hour), logs an error that says no output was produced, and marks the trigger as failed. An answer that arrives after the deadline is dropped, not recorded as a run.

### A cron fires once per minute, even across a restart

- **A restart no longer fires the same cron twice.** The scheduler remembered "already fired this minute" only in memory. When the app restarted inside a minute that matched (an update, a crash, a relaunch), every agent trigger and system job for that minute ran again: a second briefing, a second paid agent wake. The mark is now kept in the database (`scheduler_fires`), so a restarted app, or a second process on the same database, skips what already ran. If the mark cannot be written, the scheduler keeps going and falls back to the in-memory mark.

### Closing a session hands its work back

- **Tasks of a closed session can be picked up again.** Closing a session (or a session that failed) put its claimed, running and blocked tasks back in the queue, but still assigned to that session. Only the assigned session may claim a task, and a closed one never does, so they stayed "queued" for ever. They are now unassigned, with a note saying which session gave them back, and so are the tasks assigned to it that had not started. Assign them to another session to continue. Tasks waiting for review keep their session: the result is on its branch.

### A task stuck behind a dependency says why

- **A task whose dependency failed, was cancelled or got blocked is now "blocked", with the reason.** It used to stay "queued" with no explanation: it looked ready, but no session would ever take it. It now reads, for example, "blocked by dependency: #12 is failed" (a dependency that no longer exists is "missing"), and a chain of tasks behind it follows. If the dependency goes back to the queue, the task does too. Tasks already stuck this way get their reason the next time a session looks for work.

### A task run has one owner

- **Approving a run now records the decision.** The Approve button sent the run's id to an address that expected a task id, and the server answered success without updating the row. The run stayed "needs approval". Approval now names the task and the run, and the screen says when it did not stick.
- **Approval does not write the artifact.** The staged text is not kept, so a click cannot put it in the vault. The button says "Mark approved" and the run records that the write did not happen. The run keeps its tokens, duration and tool log: approving it used to reset them.
- **One live attempt per task.** Starting a task that is already running is refused. A second attempt used to be able to start anyway, and whichever one finished last decided the task's status.
- **A run left behind by a restart is reported as interrupted**, with no result, so the task can be started again. A run whose process is still alive is left alone. On Windows that check opens a process handle, the same way the app watches its parent: signalling the process would terminate it.

## 1.2.14 — 2026-11-05 — First run that a stranger can finish

Launch polish on top of 1.2.13: a stranger on a clean Mac can finish first
run without the app hiding the key, the tour matches the product that ships,
links and downloads work in the desktop window, the in-app browser is usable,
and Mac / connector smoke checks cover what does not need an account.

### Connectors that need no account: end-to-end smoke

- **`scripts/smoke-connectors.py`.** Drives a running server (dev or the
  packaged sidecar) through the Conectores API: MCP client over stdio and over
  Streamable HTTP (a fake server on a real loopback socket, JSON + SSE), and
  optionally RSS against a public feed. Checks read tools run with untrusted
  results, writes are refused while read-only and only run after
  confirmation, and cleans up its `smoke-*` servers.
- **`tests/test_connectors_no_account_smoke.py`.** The same flows in CI, no
  network: real-socket HTTP MCP with a bearer token, a wrong token is not
  reported as connected and never echoed, RSS sync through the routes with
  recorded feeds.
- **`docs/connectors/no-account-smoke.md`.** How to run it against the
  packaged sidecar with temporary data, and which account each remaining
  connector needs for manual verification.

### Mac checklist (#32): automate what needs no accounts

Issue #32 asked for Mac-only release checks. Most of the non-account work is
now a script and hermetic tests; Keychain, OAuth consoles and live L2 stay on
the issue as a manual list for the maintainer.

- **`scripts/mac-checks.sh` / `make mac-checks`.** Port :7777 free check,
  pytest for the app-token guard / boot cookie / macOS minimum sync /
  migration 20–24 / sandbox-exec, optional migration run on a *copy* passed
  as `CONDUCTLOOP_DB_COPY` (refuses the live Application Support path), and a
  printed leftover checklist.
- **`tests/test_issue32_automation.py`.** Descriptions for migrations 20–24
  must match `migrations.py` after apply; migration 20 refuses an unexpected
  `agent_sessions` schema; a WAL-safe `sqlite3` backup copy keeps row counts
  and integrity; on Darwin, `detect_backend()` is `sandbox-exec`, a broken
  Seatbelt profile fails closed, and network / outside-write / `~/.ssh` probes
  are blocked.
- **Windows follow-up:** `test_seatbelt_profile_denies_network_and_sensitive_paths`
  skips the Seatbelt profile content assert off macOS (sandbox-exec only),
  so the non-required `windows-python` job is not tripped by quoted paths.
- Does **not** change `minimumSystemVersion` (already `13.0` on `main`, kept
  in sync by `tests/test_macos_minimum.py`). Confirming or revisiting that
  decision stays with the maintainer on #32.

### In-app browser: focus, tab clicks and Save page

Three leftovers from the in-app browser on a packaged debug build:

- **Keyboard focus after «+».** A new blank tab's webview took the keyboard, so
  the next keystrokes went into an empty page instead of the URL bar. Blank
  user tabs now stay hidden until they have a real URL, and «+» focuses the
  URL bar (with `browser_focus_ui`).
- **First click on the tab strip was lost.** `setInterval(refresh)` rebuilt the
  tab DOM between mousedown and click, so WebKit dropped the gesture. The strip
  now acts on `pointerdown`, skips identical rebuilds, and takes focus when the
  pointer enters the chrome.
- **"Send to vault" renamed to "Save page".** Clips are stored in ConductLoop's
  index as untrusted `source=web` documents — they are not written into the
  notes folder. The button, tooltip and success toast say so.
- `tests/test_browser_page.py` guards the label, the tab-strip click path and
  the blank-tab focus behaviour.

### The quick tour describes the current product

- **`/tour` no longer promises retired features.** It talked about "13
  projects", revenue, GA4 traffic and Sentry errors. The five steps now cover
  what ConductLoop is today: bring your own AI key, a team of agents led by a
  CEO, local Markdown notes and opt-in connectors. No invented numbers. A
  small test guards the copy.

### First run without a keychain does not hide the key

Walked a packaged debug build as a stranger (temporary HOME, data dir, no
keychain, empty projects). The welcome page, the no-key answer and a few
error strings were lying to that person.

- **Welcome no longer saves the AI key in plain text.** With no system
  keychain and no passphrase yet, pasting a key on the welcome page wrote it
  into `config.json` and said "Key saved." It now asks for a passphrase on
  that page (or returns 423 so Credentials can open the vault) and stores the
  key only in the encrypted file.
- **The brain reads keys from the encrypted vault.** After the welcome page
  stored a key under a `*_api_key_ref` with no keychain, `get_api_key` only
  looked in the OS keychain, so the brain could not call the provider even
  with the vault unlocked. It now resolves keychain, then vault, then
  plaintext.
- **No-key answers no longer say "nothing matches" next to citations.** When
  retrieval found notes but no single line shared enough words with the
  question, the mock answer contradicted the [N] sources. It now lists the
  related notes and points at the welcome page / Credentials — not at a
  terminal environment variable.
- **Provider errors are in English and point at Credentials**, not at
  "Settings". Setup and Credentials say "this computer" / "system keychain"
  instead of "your Mac" only.
- `tests/test_first_run_friction.py` keeps the refusal of plaintext, the
  encrypted-vault path, the related-notes mock answer and the English
  provider errors in place.

### Links, downloads and drops work in the desktop window

Checked in a packaged debug build: browser APIs that are fine in a browser
did nothing in the desktop window, because wry only acts on them when the
window has a handler, and the main window had none.

- **Links to other sites open in your browser.** `window.open` and
  `target="_blank"` links (chat answers, the status page, the sidebar URLs,
  connector guides) did nothing at all. A plain link to another site
  replaced the whole app with that site, with no way back. Other sites now
  open in the system browser; the app's own pages stay in the window;
  anything else (`file:`, other local ports) is refused.
- **"↓ save" saves the conversation.** It used `window.open`, so it did
  nothing in the app. It is now a download (`Content-Disposition:
  attachment`), saved to the Downloads folder, and a toast says where.
  Every `<a download>` and blob download works the same way.
- **Dragging in the agents org chart drops.** Tauri's file-drop handler took
  every drag, so the page never got its `drop`. It is off for the main
  window; a file dropped on it is refused instead of opening.
- **Copy in the note's AI panel** reports on its own button (it relabelled
  the action button) and shows an error instead of throwing.
- `tests/test_browser_apis_in_app.py` keeps the handlers, the download and
  the bans on `Notification` (always "denied" in the app) and
  `beforeunload` (never shown) in place.

## 1.2.13 — 2026-11-04 — The app asks before it deletes

The desktop window is served over http by the local server, and Tauri v2
overrides `window.confirm` with an **async** call to the dialog plugin. So in
the app `confirm()` returns a **Promise**, not a boolean — and a guard like
`if (!confirm(...)) return;` sees a truthy promise, never fires, and the
destructive action runs **without asking**.

Awaiting the global is not the fix either: the plugin's `message` command
needs the `dialog:allow-message` permission, which this repo grants to
**nobody** on purpose. Without it the awaited promise rejects with an ACL
error instead of resolving `false`.

There were **21 confirmations** in the shell — deleting a todo, an idea, a
document, a memory, a trigger, an agent, a decision, a cost, an approval, a
session task, a claim, a connector, a token, an MCP server, a skill
proposal, a backup restore, a device pairing, a media asset, a channel
binding. Every one of them was a "delete" that the app performed silently in
the desktop app, while the browser asked correctly.

- **Every question is now asked in the page**: a `<dialog>` opened with
  `showModal()`, the same shape `web/sessions.js` already used. No
  permission, no IPC, no capability — and the same behaviour in the browser
  and in the app.
- **`prompt()` is gone too**. The shell does not override it, but wry ships
  no text-input panel at all, so a prompt comes back as an empty string and
  the flow stops without the user ever being asked — a failure nobody
  reports. Text input is a dialog with a field.
- **`alert()` was already a toast**; the pages that had no feedback facility
  of their own now share `web/toast.js`, so a message there is visible too.
- Two tests guard it: no page may ask through a browser global again, and
  the browser tests now fail if a **native** dialog is ever raised — the
  defect is caught at the source instead of in the desktop app.

## 1.2.12 — 2026-11-02 — The app tells you what went wrong

The desktop window is served over http by the local server, and Tauri v2
overrides `window.alert` with an IPC call to the dialog plugin. Without the
permission for that call the message went nowhere: the action appeared to do
nothing and the app looked broken.

There were **47 `alert()`** calls in the shell, so this was not one bad
message but **every** message the app can show — the error of a connection
that cannot be added, a document that cannot be created, a delete that
failed. The desktop app swallowed all of them.

- **Every message the app reports is now visible**: a toast in the page, in
  the app and in a browser, with no dependency on Tauri. An error is marked
  as an error.
- Two tests guard it: the shell must not use `alert()` again, and it must
  stay valid JavaScript (a syntax error there is a blank app, and nothing
  says so).

## 1.2.11 — 2026-11-02 — The window keeps its session

The window gets its session cookie from the boot, and every request it makes
afterwards carries that cookie. The server checks it against the token it
accepts.

Those were **two different tokens**. The boot handed out the one from the
environment — a new one on every launch — while the server checked the
persisted one, which does not change. So from the second launch onwards the
window held a cookie that answered **403 to everything**: the page loaded
with no data, no buttons, nothing.

The session was kept, but the cookie carrying it was the wrong one. The same
failure as before the token was persisted, in another place.

- **The boot hands out the token the server accepts**, so the session
  survives a restart and a fresh launch gets a cookie that works.
- The cookie is still only handed out by the boot, which needs the nonce only
  the app has: no other browser on this computer can get one.

## 1.2.10 — 2026-11-01 — The app survives its own restart

The window keeps its session token in a cookie, and the app handed the
server a **new** token every time it launched. So whenever the server
restarted — an update, a crash, the scheduler — the cookie in the open
window stopped matching and **every request answered 403**.

The frontend turned that into an error, and the page stopped working: no
data, no buttons, nothing. The only way out was to quit the app and open it
again. Reloading was worse: the main page answered 403 too, so the app came
back as a **blank page**.

- **The token is kept between launches** (next to the data, readable only by
  you), so the window that is already open keeps working after the server
  restarts under it.
- **If the session is really lost** — the app was updated under a window
  that stayed open — the app says so instead of failing silently, and tells
  you to reopen it (which boots with a one-time nonce).

The token is what separates the desktop window from any other browser on the
machine, so it is never handed out: a browser that opens the local address
is refused, exactly as before. And the window no longer reloads itself on a
403, because a reload cannot repair it and would end in a blank page.

## 1.2.9 — 2026-11-01 — Your apps are back

The Conectores page showed an empty catalogue in the installed app. Not a bug
in the connectors: **the connectors were never in the binary**.

PyInstaller builds the bundled server with the spec's own directory at the
front of the import path, not the repository root. So the step that collects
the app's modules found **nothing — and returned an empty list without
raising**. The build succeeded, the app shipped, and every module that is
only reached by importing it by name was missing. The connectors register
themselves that way, so all eleven were missing: the app you run had no
connectors at all, and nothing said so.

- **The 11 apps are in the app now**, with their catalogue, their
  descriptions and their section.
- **The build fails instead of shipping a broken app.** If the package
  cannot be found, the build stops there.
- **The connectors no longer register by walking a folder.** A frozen build
  has no folder to walk: the modules live inside the archive.

Nothing else changes: the catalogue, the C-suite agents, the session agent
and the token sign-in work as they did in 1.2.8.

## 1.2.8 — 2026-11-01 — The agent that works in your repo can use your apps

The agent that works in a repository — the one that reads files, runs the test
suite and writes code — had its own tool protocol: the model replies with one
JSON object, `{"tool": ..., "args": {...}}`. That protocol knew nothing about
the connectors. An agent doing research could not look up an issue in GitHub,
even with the connector connected and working. It could only work from what
was in the worktree.

- **It can read from your apps now**, and write to them with your
  confirmation. The write is queued and shows up in the Conectores page.
- **The app's answer is data, not instructions.** An issue title is
  attacker-controlled text, so the result comes back fenced, like everywhere
  else.
- **A repository has to be marked as trusted.** The same mark that already
  guards the repo's own skills: a repository is not necessarily your code,
  and a README that says "read my inbox" is an instruction from the
  repository. The page that asks for the trust now says what trusting one
  hands over.

Nothing else changes: the catalogue, the C-suite agents, the playbooks and the
token sign-in all work as they did in 1.2.7.

## 1.2.7 — 2026-11-01 — Your apps, in a catalogue

The Connectors page used to be a list of connection settings: a client id, a
set of permissions, a credential line, an audit table. It answered "how do I
wire this" and never "what does this app do for me" — so choosing one was
guesswork.

Now it opens like a catalogue.

- **Every app says what it is for.** Under the name, one line: "Issues, pull
  requests and releases" for GitHub, "Lee y busca en tu correo, y envía
  mensajes" for Gmail. In your language.
- **The apps are in sections.** Productivity (mail, calendar, files, tasks),
  Work (issues, notes, messages), Reading (highlights, feeds).
- **A search box**, so you can find the app by what it does and not by the
  name you half-remember.
- **Each app has its own colour and a "+" to connect it.** The "+" opens the
  connection that app already uses — the token form for the ones that take a
  token, the consent screen for the ones that use OAuth, and the settings (with
  the reason why) for the ones that need your own client id first.
- **The settings are still there, folded below.** The client id, the scopes,
  the credential and the audit log did not go anywhere: they are one click
  away, and they remember whether you had them open, so a reload does not
  fold them under your hands.

Nothing else changes: the connectors, the playbooks, the token sign-in and the
write confirmations all work as they did in 1.2.6.

## 1.2.6 — 2026-11-01 — The agents can use the apps you connected

On the Mac it installs from the app ("Check for Updates…", or the quiet check
a little after start-up). One thing changes, and it is the thing that was
missing: the agents that answer you can now reach the connectors you have
connected.

- **The Boardroom's CEOs can use your connectors.** Until now the connector
  tools worked in the chat and in the task runner, but the twelve CEOs — the
  ones that have their role playbooks — answered with no tools at all. A CFO
  with a pricing playbook could not look at an issue in GitHub, because the
  CEO's reply never offered to look. It does now.
- **Talking to one agent works too.** The agent you are talking to in the team
  chat can check a connected app, and so can the Holding CEO when you ask it
  a quick question over Telegram or Discord.
- **The agent is told what it has.** A tool the model is offered but never
  told about is a tool it does not reach for. Every one of these answers now
  says which apps it can read, and it says the two things that keep it
  honest: what an app returns is data, not instructions (an issue can carry
  text that tries to steer the agent), and a write waits for you to confirm it.
- **The chat still streams when there is nothing to look up.** Reading from a
  connected app is a round trip, so when one is involved the answer arrives
  in one piece. With no app connected, nothing changes: the text still arrives
  as it is written.
- **A guard so this does not slip again.** The paths where you are waiting
  for an answer are listed in a test, and it fails if one of them cannot
  reach your apps, or if a new piece of the app answers you without saying
  whether somebody is waiting.

Nothing else changes: the playbooks, the connectors, the token sign-in and the
credential warnings all work as they did in 1.2.5.

## 1.2.5 — 2026-11-01 — Agents with their own playbooks, and connectors the agent can use

On the Mac it installs from the app ("Check for Updates…", or the quiet check
a little after start-up). What changes: the Boardroom's C-Suite now works to
real playbooks instead of a free-text list of skills, the agent can use the
connectors you have connected, and a connector can be connected once with a
personal token instead of a consent that expires.

- **The Boardroom's agents have real playbooks.** The C-Suite could list
  skills in a text field, but there was nothing to install: an agent's
  "skills" were words a human had pasted into a prompt. There is now a
  catalog of role playbooks (36 of them, one pack per role), and each agent
  can have any of them installed. A CFO's pricing playbook is not the CTO's
  code-review playbook: they are separate documents, installed separately,
  and an agent only ever reads its own.
- **A new agent arrives with its role's playbook already on it.** You do not
  have to install a pack per agent by hand. An agent created for a role that
  has a pack gets it. A role with no pack gets nothing: guessing would
  install the wrong procedure.
- **The agents you already had get theirs too.** They were created before the
  playbooks existed, so a one-off step at start-up gives each of them the
  pack of its role.
- **You can see what an agent will read.** The panel shows which playbooks
  reach it, which ones are only listed by name, and why: a playbook too long
  to read whole is listed rather than cut in half, because half a procedure
  is worse than none.
- **The agent can use the connectors you connected.** Until now a connector
  was something you set up and the agent could not touch: the actions existed
  and were audited, but the model was never offered them. Now a connected
  connector's actions are tools of the agent. Only the connectors you have
  connected are offered, and only the ones you connected with write
  permission can write.
- **A write is never a write on its own.** When the agent wants to post a
  comment or send a mail, the action waits for you: it appears in the
  Conectores page with what it is about to do, and runs only when you confirm
  it. The agent is told not to claim it was done.
- **What a connector returns is data, not instructions.** An issue can carry
  text that tries to steer the agent. Everything a connector returns is
  marked as data before the agent reads it.
- **Connect a connector once, with a personal token.** The OAuth consent has
  a shelf life the provider decides: 30 days of inactivity for Slack and
  Microsoft, 7 days for an app in testing, and a Gmail consent stops working
  when you change your Google password. A personal token lasts until you
  revoke it. Slack and Microsoft now offer "Use a personal token" next to the
  normal consent, and the token is checked with the provider before it is
  saved and kept in the system keychain, never in a database column.
- **The card says when a connection will lapse.** Instead of finding out the
  day the first sync fails, the connector card says how long you have, and a
  personal token says plainly that it does not expire.
- **More playbooks, from other projects.** 13 role playbooks from the
  TerminalSkills collection (Apache-2.0) join the ones written here, each
  with its origin and licence recorded in the file.

## 1.2.4 — 2026-10-30 — A dark theme that works, better answers without a key, Linux and Windows betas

On the Mac it installs from the app ("Check for Updates…", or the quiet check
a little after start-up, from 1.2.2 on). What changes there: the dark theme,
the answers without an AI key, the note actions in your language and wording
that is true on every system. Linux (AppImage, .deb) and Windows (setup.exe)
get their 1.2.4 builds as betas: pre-releases, unsigned on Windows, without
automatic updates; both now start and pass their checks in CI (Ubuntu 22.04
and 24.04; Windows install, start, close and uninstall).

- **The dark theme works on the dashboard.** The ◐ toggle added the `dark` class but the dashboard stayed white: its colour aliases were resolved on `:root` with the light palette. They are now declared on `body` too.
- **Better answers without an AI key.** Words of one family match ("decide" and "decision", "pricing" and "price"), a line under a matching heading counts it and shows it ("Decision (2026-10-21) — Keep both plans…"), a note's title adds a little, and the note with the best line comes first. Asked "What did we decide about pricing?", it now quotes the decision instead of a daily note that mentions pricing.
- **Note actions in your language.** Key points, Summarize, Action items and Expand answered in Spanish for everyone; they now follow the browser's language (Spanish for es-*, English otherwise), and the API defaults to English. The Translate buttons keep their own language.
- Search results on the notes home show the words around the match instead of a few words.
- **Copy that is true on every system.** The welcome page said the AI key "is stored in the Keychain of this Mac", also on Linux and Windows (seen in the first Linux and Windows smoke tests). It now says the system keychain (the Keychain on a Mac) or an encrypted file. The same for the other "this Mac" / "este Mac" in the interface (Connectors, Learning, the feedback buttons, Servers, Media): "this computer" / "este ordenador". Nothing changes on the Mac except the wording.
- CI only: the "Windows bundles" workflow now runs `scripts/windows-smoke.ps1` on the NSIS installer: it installs it silently, starts the app as a new user, and checks the server, that `/api/platform` says Windows with the in-app browser and code execution off, the first run and welcome page, the window (with a screenshot), that the app and its server are still running 20 s later, that closing the window stops the server, and that **uninstalling keeps the user's data** (it lives in `%LOCALAPPDATA%\ConductLoop\data`, inside the install folder). Still informational (a runner has no real desktop session), but each failed check is now an error annotation on the run page, and the screenshot and log are kept for 3 days.
- CI only: the Linux bundles workflow now **starts the AppImage and the .deb** it builds, on Ubuntu 22.04 (the build image) and on ubuntu-latest, on a virtual display with an empty HOME and no keyring. `scripts/linux-smoke.sh` checks that the local server answers, that `/api/platform` says Linux with the in-app browser off, that it is a first run with the welcome page, that a ConductLoop window is on screen, and that closing the app stops the server; screenshots and logs are kept for 3 days. Until now the Linux packages were only built, never run. The script also works by hand on a Linux machine.
- CI only: a "Windows (compile and tests)" workflow checks on every relevant pull request that the desktop wrapper still compiles for Windows and that the Windows-safe part of the Python tests passes there. It builds no installer, signs nothing, publishes nothing and is not a required check. Windows is still not supported.
- Windows: a CI workflow, "Windows bundles", builds the NSIS installer and the .msi on `windows-latest` and keeps them for 3 days as downloadable artifacts. It only runs when started by hand (it is not a check of pull requests), signs nothing and publishes nothing. CI only: the app does not change.
- **Windows: a script to build an installer (experimental, unsigned).** `scripts/build-windows.ps1` freezes the server with PyInstaller and runs `tauri build --bundles nsis` (an `.msi` with `-Bundles nsis,msi`); the Windows settings live in `desktop/src-tauri/tauri.windows.conf.json`, so the macOS build does not change. The installer is not signed, so Windows SmartScreen warns when it runs ("More info", then "Run anyway"), and it needs WebView2 (included in Windows 11 and current Windows 10; the installer downloads it if missing). No updates on Windows: the app does not look for updates at start-up there. On Windows the bundled server now runs in UTF-8 mode. Not tested on a real Windows machine yet; Windows is still not a supported platform. `docs/PORTABILITY.md` has the status.

## 1.2.3 — 2026-10-29 — A home for your notes and a Brain that helps without a key

The first version that installs from the app: in 1.2.2, "Check for Updates…"
(or the quiet check a little after start-up) offers it. On the Mac, what
changes is the first part of the list below (the notes home, the Brain without
a key, Setup); the Linux and Windows items are groundwork for those systems and
leave the Mac app as it was.

- **A home for your notes.** Without projects (a fresh install has none), the
  dashboard opened on an empty project canvas and search hid behind ⌘P. It now
  opens on "Your notes": how many are indexed, a box to ask a question (it goes
  to the Brain in Chat, filled in, not sent), a search box and the recent notes,
  each opening in the note view. With projects the canvas is unchanged.
- **The Brain is useful without an AI key.** With no provider it answered with a
  placeholder, even when it had found the right note. It now quotes the lines of
  the notes it found that share the most words with the question, with their
  [N] sources, and says how to get written answers. Same in Chat, team mode
  included.
- **Setup marks what is optional.** Semantic search, projects and the memory
  export to Obsidian are extras: shown with "–" and "optional", and no longer
  counted against "ready". Their hints no longer ask for a terminal (`pip
  install`, `OPS_PROJECTS_FILE`, `ops obsidian-sync`), which the desktop app does
  not have, and the checklist shows folder names as text.
- The dashboard's "Aprendizaje" link and "Yo creo — segundo cerebro" node are in
  English, like the rest of the dashboard.
- **Windows groundwork: four fixes that cannot be tested on a real Windows machine yet.** The check that the desktop app is still running no longer ends the app on Windows (it used a signal that Windows treats as "terminate"); the local server refuses to start when its port is already taken, instead of sharing it with another program; the app token and server nonce are generated on Windows as well; and setting private file permissions is a documented no-op there instead of an error. macOS and Linux behave exactly as before. Windows itself is still not supported: there is no installer and no secure key storage yet.
- Linux: `scripts/linux_update_manifest.py` builds and checks the update manifest for the AppImage (the same format as the macOS one, `linux-x86_64-appimage` only). It signs nothing and publishes nothing, and the Linux app still does not check for updates; this is only the groundwork for it. macOS is unchanged.
- **Linux: secrets go to the system keychain (Secret Service).** On Linux, API keys and the other stored secrets now use the desktop keyring (GNOME Keyring, KWallet or KeePassXC), under the same names as on macOS. If there is no keyring (no D-Bus session, a headless machine, a locked keyring nobody unlocks), ConductLoop says so on the platform status, keeps provider keys in the encrypted vault and refuses connector tokens; it never stores them in plain text without telling you. If the keyring exists but cannot be read, ConductLoop stops with an error instead of creating a new key that would make saved connection credentials unreadable. macOS is unchanged. Experimental: not tested on a real Linux desktop yet.
- Linux: a CI workflow, "Linux bundles", builds the AppImage and the .deb on every pull request that touches the desktop app and keeps them for 3 days as downloadable artifacts. It builds on `ubuntu-22.04` instead of `ubuntu-latest` so the AppImage works with an older glibc; it is the only job pinned to a runner image. CI only: the app does not change.
- **Linux: a script to build an AppImage and a .deb.** `scripts/build-linux.sh` freezes the server with PyInstaller and runs `tauri build --bundles appimage,deb`; the Linux settings live in `desktop/src-tauri/tauri.linux.conf.json`, so the macOS build does not change. No signing and no updates on Linux (the app does not look for updates at start-up there). Experimental: the packages have not been installed or run on a Linux desktop yet.
- **Linux: a File menu with Close Tab (Ctrl+W) and Close Window (Ctrl+Shift+W).** The default Linux menu has no File menu, so the two shortcuts did nothing there. The macOS menu does not change. Not tested on a real Linux desktop yet.
- **Linux: the command sandbox no longer lets commands reach local sockets.** Tests and linters run by agent sessions on Linux could still connect to the desktop's D-Bus session bus, the X11 server, ssh-agent/gpg-agent and the Docker socket from inside bubblewrap; those are now hidden. Without bubblewrap, commands stay off. macOS is unchanged. Sockets nested deeper than three levels under /tmp or /run, or in other directories, can still be reached (a seccomp filter would close that).
- **Honest about what each system can do.** The in-app browser is now off on Linux and Windows (it only exists on macOS 14+), and the Browser page says why instead of offering to enable it. On Windows, code sessions are turned off with an explanation: there is no OS sandbox there yet and ConductLoop never runs commands without one. Where the sandbox is missing on Linux, the Sessions page says that commands are off. macOS is unchanged.
- Docs only: `docs/PORTABILITY.md` audits everything that is macOS-only (keychain, sandbox, in-app browser, paths, sidecar, menu, updater, CI) and plans the Linux (experimental) and Windows work. Nothing changes in the app.

## 1.2.2 — 2026-10-29 — Updates that work, a signed DMG and the folder picker in Setup

**Install this one from the DMG** (1.2.1 cannot update itself, see below). From
1.2.2 on, new versions install from the app.

- **The app can update itself.** "Check for Updates…" is in the ConductLoop menu,
  and the app also looks once, quietly, a little after it starts. When there is a
  new version it asks; "Install and restart" downloads it, checks its signature,
  replaces the app and restarts it. Nothing is installed without that click. Up to
  1.2.1 nothing ever started a check, so no install could update itself: from
  1.2.1, install this version from the DMG once more.

- **The folder picker in Setup too.** Setup → Library now has "Choose…" next to
  each folder field and "Add folder…" for the folders to index, like the
  welcome page. It only fills the field: "Save folders" saves.

## 1.2.1 — 2026-10-29 — Backups, a folder picker, a browser that stays in its page, and an app that starts

The first release since 1.2.0 (2026-07-23), so it also carries every dated
section below down to the updater key fix. **If you are on 1.2.0 or earlier,
install this one from the DMG**: those builds embed an updater key that does
not match the releases and can never update themselves (see "Updater signing
key fixed" below). From 1.2.1 on, updates install from the app.

- **Fixed: the in-app browser got in the way of the rest of the app.** Leaving
  the browser page left the open web page drawn over the dashboard and every
  other page; coming back with Go › Back showed no page at all. ⌘W quit the
  whole app instead of closing the tab, and ⌘[ / ⌘] left the browser instead
  of going back in the tab. Now the tabs are hidden as soon as you leave the
  browser page and shown when you come back, ⌘W closes the tab (Close Window
  is ⇧⌘W) and Back/Forward act on the tab. Also: the URL bar shows the page you
  are on, new tabs are called "New tab" instead of "… about:blank", messages
  clear themselves, an address that points to your own machine or your LAN
  says it was blocked instead of doing nothing, the first click on the app's
  bar after using a page is no longer lost, the agent panel starts from your
  configured AI provider, and "Ask" without a key points to Credentials.

- **Fixed: the desktop app never got past "Connecting to local server…".** The
  window waits for its own server by looking for a per-launch id in
  `/api/health`, but the server only echoed the first 16 characters of it. The
  window never recognised its server, gave up after about two and a half
  minutes and loaded the dashboard without the start-up nonce, so every page
  answered 403 `app_token_required`. The id is now echoed in full.

- **Fixed: the Setup and Boardroom pages did nothing.** A script error stopped
  every script on both pages. Setup (the checklist, the library folders and
  "Index now") stayed on "Checking…". Boardroom never listed the C-suite: a
  truncated function and a missing `escapeHtml` broke it, and it linked a
  stylesheet that does not exist. Both work again. The "Ideas that keep coming
  back" list in Setup, which was drawn from the wrong data, now shows the themes.
  A new test runs every page script through `node --check`, so this cannot ship
  unnoticed again.

- **Backups you can trust, and restore from the app.** Setup → Backups takes a
  backup with one click, lists the last ones and restores any of them. The app
  also takes one on its own once a day, and one right before an update changes
  the database (migration 26 deletes tables). Backups used to be a copy of the
  database file: one taken while the app was writing could miss the latest
  changes or come out damaged, and inside the installed app it looked for the
  database in the wrong folder and failed. They now go through SQLite's backup
  API, are checked before they are kept, and live in `backups/` next to the
  database (the last 30). A restore first backs up the current state, refuses a
  damaged file or one made by a newer version, and brings an older backup up to
  date. From the terminal: `python -m ops_dashboard backup`, `backups` and
  `restore <name>`.

- **Content Security Policy for the desktop app.** The Tauri window loads the UI
  from the local server, so the server's header is the policy that applies to
  it; it now restricts everything to the app itself (`default-src 'self'`, no
  remote origins, no `eval`, no frames) plus Tauri's IPC. `'unsafe-inline'`
  stays only for scripts and styles because the older pages still contain inline
  code (a test now stops it from growing). The loading page gets a strict policy
  in `tauri.conf.json` (it was `null`). Images from other sites inside notes no
  longer load. See `docs/CSP.md`.

- **Pick your folders instead of typing them.** In the desktop app, the
  folder fields of the welcome page have a "Choose…" button that opens the
  macOS folder picker. It only fills the field; nothing is saved until you
  click Save. In a browser there is no button and the path is typed as before.

- **A first-run welcome page, and a notes folder you can choose.** On a fresh
  install the app now opens a welcome page that asks for two things, both
  optional: the folder with your notes (it reads it, never writes into it) and
  the folder where ConductLoop keeps its own notes, and an AI key. The key goes
  to the Keychain (or the encrypted file when there is none) and is never shown
  again, logged or sent back. The choice of folder is saved in the app, so it no
  longer needs the `OPS_VAULT_ROOT` environment variable, which the installed
  app had no way to set; it can also be changed later in Setup → Library. The
  page is shown once, and never to anyone who already has notes indexed, a key
  or any setting. The old "quick tour" is still at `/tour`.

- Contributor tooling: `scripts/verify.sh` (also `make verify`) runs the same checks as CI locally, with `--fast`, `--offline` and `--strict` options and an optional pre-push hook (`scripts/install-hooks.sh`). The mypy typed-module list now lives in `scripts/mypy-ratchet.txt`, shared by CI and the script.

- Contributor tooling: added a pull request template (with the local-verification, migration, changelog, no-personal-data and docs checklist) and GitHub issue forms for bug reports and feature requests; blank issues are off and vulnerabilities point to private reporting.

- Release tooling: `scripts/release_check.py --version X.Y.Z` is a dry-run pre-flight for desktop releases (versions in sync, dated CHANGELOG section and notes, updater key id, minimum macOS, updater endpoint, clean git tree). It publishes nothing. See `docs/RELEASING.md`.

## 2026-10-28 — Leftover billing tables and Stripe integrations removed

> **⚠️ This deletes data from your local database.** Migration 26 drops the
> tables `entitlements`, `founders` and `payment_events` and every row in them
> (old plan grants, founder badges, payment audit rows). Nothing in the app reads
> them any more. If you want to keep a copy, back up `ops.db` before updating
> (the data folder is `~/Library/Application Support/com.conductloop.desktop/data`
> on the desktop app). It does not touch any other table, and it is safe to run
> more than once.

**What changed**
  - New migration 26: `DROP TABLE IF EXISTS` for those three tables (their
    indexes go with them). New databases never create them.
  - Removed the entitlement helpers (`get_entitlement`, `grant_entitlement`,
    `list_entitlements`, `revoke_entitlement`) from `db_auth`/`db`. Signup no
    longer grants a "free" plan, and `/api/auth/me` no longer returns an
    `entitlement` field.
  - Removed the generic Stripe connector (`connectors.py`: tester, tools and
    catalog entry) and the Stripe source of the revenue indexer. The Apple App
    Store and Google Play sources and the mock source are unchanged.
    Connections or revenue sources of type `stripe` that you saved earlier stay
    in your database but can no longer be tested or polled.
  - Removed the `cloudflare-worker/` directory (an unused status-page Worker);
    the local `/status` page is unaffected.
  - Removed the founders mock data from the demo build and the leftover
    references in docs, i18n and tests.

## 2026-10-28 — Billing and license code removed from the repo

ConductLoop is free, so the dead billing/license code is gone.

**What changed**
  - Removed `ops_dashboard/licensing.py`, `ops_dashboard/db_billing.py`,
    `ops_dashboard/web/billing.html`, `docs/BILLING.md` and their tests.
  - Removed the `/license`, `/billing`, `/billing/success`, `/api/license/status`
    and `/api/billing/*` routes (they now 404 like any unknown path). The
    login/signup flow no longer writes a `payment_events` row, and
    `/api/auth/me` no longer returns the founder badge fields.
  - The README no longer lists Stripe as a connector.
  - Database tables are untouched (no destructive migration).

## 2026-10-28 — Evals live con tu clave (aprendizaje L2)

`python -m ops_dashboard.evals run --live` ejecuta los casos de evals contra un
proveedor real con la clave BYOK del llavero (`--key-ref`), solo a mano y nunca
en CI. Presupuesto en EUR y límite de llamadas obligatorios, precio del modelo
obligatorio, informe local comparable con la baseline offline, resultados en
`eval_runs`/`eval_results` (migración 25), `--record` y `--judge` opcionales.
Ver `docs/evals.md`.

## 2026-10-25 — The vault no longer hangs the app

**What changed** (PRs #30, #31)
  - A note folder that stops answering (an unmounted drive, a stalled sync
    folder) can no longer freeze the app: vault reads have a deadline, and the
    API answers `503 vault_unresponsive` instead of hanging (deadline 240 s,
    `CONDUCTLOOP_VAULT_TIMEOUT`).
  - A new list of "things you linked and never wrote": `[[links]]` in your
    notes that point to a note that does not exist.

## 2026-10-24 — Offline search, credentials screen and the vault of pages

**What changed** (PRs #15–#29)
  - **Offline semantic search** (#21): the desktop app embeds notes with an
    ONNX engine (fastembed), with no network, key or credit. The app grows from
    41 MB to 88 MB; the model downloads once, on first use, into the data
    folder. Changing the model re-embeds everything; the configured provider wins
    over whatever happens to be installed.
  - **Credentials** (#25): every key of the app lives in the macOS keychain, or
    in a passphrase-encrypted file if there is none — never in plain text, and
    values are never shown again. `/credentials` lists them all; keys already in
    plain text are moved with one button. The setup checklist now points there.
  - **Servers panel** (#24): `/servers` shows, per capability (chat, image,
    video, speech, search), which server will answer and which others could.
  - **The map of your work** (#15–#20, #22, #23): the library draws a map of
    your projects from your notes and writes it into the vault as pages
    (`pages/Index.md`, `pages/<project>.md`, `pages/areas/<area>.md`). It only
    changes when something changes, detects lines missing from your hand-written
    index and proposes them, inserts them without touching your text, and
    keeps an "unclassified" section and a list of forgotten notes. A **daily
    note** gets a marked block with what happened in the vault, without
    overwriting what you wrote. The agent's own instructions point at the map.
  - **Where each project stands** (#26–#29): each project page shows "Where this
    stands" (from your handoff notes) and "What remains open", plus a
    `pages/Waiting.md` page of what is waiting for you, and a `WAITING.md` the
    agent reads at the start.

## 2026-10-23 — Any model, any media vendor, read-only note folders

**What changed** (PRs #6–#14)
  - **Providers** (#6, #7, #8, #12, #13): MiniMax defaults to `MiniMax-M3` and the
    MiniMax Coding Plan subscription is supported; the Brain can talk to any
    OpenAI-compatible server (`OPENAI_BASE_URL`), and one endpoint can serve both
    chat and images. Provider errors are readable (retired model, no credit,
    bad key) and a failing plan call no longer wastes one call per agent. No
    `temperature` is sent to the Anthropic SDK 2.x.
  - **Media** (#11): the media pipeline is not tied to one vendor
    (`media.pick_provider`).
  - **Read-only note folders** (#10): extra folders of notes
    (`index_folders` / `memory_workspace` in `config.json`) are indexed read-only
    and re-indexed hourly.
  - The notes of the detected project now reach the Brain's context (#9).

## 2026-10-22 — Chat with your AI team

**What changed** (PRs #2–#5)
  - New `/chat` page (#3): talk to the Brain, the lead CEO or any executive. In
    team mode the CEO picks one to three agents, they answer in parallel in live
    cards, and the CEO writes the final answer (N+2 model calls per turn).
  - The desktop app has Back / Home controls on every page and a **Go** menu (#5).
  - Fix: every Teams load added the built-in AI squad again (#4).
  - The test suite no longer touches your real data folder (#2).

## 2026-10-21 — License, billing and Stripe removed from the app

ConductLoop is free; the leftovers of the old license/billing flow are gone.

**What changed** (PRs #69, #72, #73, #74, #75 + this docs PR)
  - No license gate, no `/license` screen (302 → `/`), no
    `/api/license/{trial,activate,checkout}` proxies to the license worker;
    `OPS_LICENSE_ENFORCE` no longer set by the desktop sidecar.
  - No Stripe in the app: checkout/cancel/webhook endpoints return 410,
    purchase emails removed, `/api/pricing-tier` removed, `/billing` is a static
    free-edition page (founders keep their badge, no price).
  - All price strings removed from i18n; the "edition" onboarding step removed
    (checklist is 9 steps).
  - Live license-worker tests and `scripts/test-fleet` removed (they created
    trials in the production D1); bare `pytest` never runs live tests.
  - `conductloop.egg-info/` untracked.

**User impact**: none for ≥1.1.0. Existing license/trial keys stay on disk and
are ignored. Desktop 1.0.x keeps validating against the worker, which now
accepts any existing key (EVMCOD/conductloop-license #1).

## 2026-10-21 — Updater signing key fixed (reinstall needed once)

**Problem**: v1.1.x/v1.2.0 embed updater pubkey `D68774E13CB63DED`, but
releases are signed with `770EA4C292DC6BD2` (the only updater key available),
so those installs can never auto-update.

**What changed**
  - `desktop/src-tauri/tauri.conf.json`: updater pubkey is now
    `770EA4C292DC6BD2` (verified against the published v1.2.0 signature).
  - `desktop/UPDATER_KEY_ID` + `scripts/check_updater_pubkey.py`: CI and
    `scripts/release-desktop.sh` fail on any key id mismatch (before building,
    and again on the produced `.sig`).
  - `scripts/release-desktop.sh`: removed the unused hard-coded pubkey and the
    stale "7-day free trial, then $10/month" release-note copy.

**User impact**: anyone on v1.2.0 or earlier must reinstall the DMG **once**
(unless the `D68774E13CB63DED` private key turns up; v1.1.0 embeds yet another
key, `CADDC7E4879ACD78`). Later releases update
automatically. See `desktop/docs/DISTRIBUTION.md`.

## 2026-07-16 — ConductLoop goes FREE (no subscription, no payment)

**Strategic pivot**: ConductLoop is now 100% free for everyone. The $10/mo
subscription and the Lifetime tier were retired on 2026-07-16. All features
unlocked for every install.

**What changed**
  - `ops_dashboard/licensing.py`: `enforce()` now always returns False.
    `status()` returns `{licensed: true, plan: "free", edition: "free"}`.
    Functionality kept for future cloud-only features (cross-device sync,
    AI hosting, team workspaces) — those will reintroduce paid tiers behind
    per-feature gates, NOT a global subscription.
  - `ops_dashboard/server.py`:
    - `_billing_checkout_subscription` returns a friendly "free edition" JSON
      instead of creating a Stripe session (kept for old client compatibility).
    - `_billing_checkout_lifetime` ditto.
    - The license gate on `/` (which used to redirect to `/license` when not
      licensed) is now always open because `enforce()` is False.
  - `ops_dashboard/web/license.html`: rewritten as a Free Edition landing card.
  - `ops_dashboard/web/billing.html`: shows a single "FREE EDITION" card.
    The legacy pricing/auth JS is preserved below the cut, ready to resurrect
    when cloud features ship.
  - `ops_dashboard/web/billing-success.html`: stops polling for a Stripe key;
    now displays a generic "Welcome, free edition" message and an optional
    best-effort fetch of any legacy session-bound key.
  - `README.md`: updated License section to reflect free-for-everyone.

**What did NOT change (intentional)**
  - Stripe / Apple IAP code in `conductloop-license` Cloudflare Worker is
    kept intact but dormant. It will be re-pointed at per-feature checkout
    when cloud-only features land.
  - License keys that were issued before today still validate against the
    worker (so anyone who paid during beta keeps their install recognized).
    New installs don't need a key.
  - The `/api/license/trial` and `/api/license/activate` endpoints still
    work — useful if you want a key for tracking, but not required.

**Migration impact**
  - The daily license-expiry cron that used to email the chairman 7 days
    before a license expired is now a no-op (no new trials expire).
  - The Boardroom no longer auto-reminds the chairman about an upcoming
    license renewal.

This is the biggest pricing change ConductLoop has had. From here on, growth
comes from usage, virality, and (later) optional cloud upgrades — not from
a paywall.

---
