# Competitive review — 1 January 2027

**What this is.** A point-in-time reading of the field ConductLoop competes in,
written on **1 January 2027**, with the sources named and the date of each
read. It is not a strategy document and it does not create a backlog: it says
where the product stands, what the field is doing, and what this repository
should and should not do next.

**How the numbers were obtained.** Every figure below is the figure of the
source named next to it, read on 1 January 2027. Most of them come from
third-party research repositories (landscape studies published in 2026) and
from the vendors' own pages. They were **not** re-measured against the
vendors' live APIs. Where a claim is one of ours (the state of this
repository), the source is the live database and the date is given.

---

## 1. The category, and who is in it

ConductLoop is a **local-first, BYOK, personal ops system**: one window that
holds your notes, a team of agents that work on your repositories, connectors
that read your tools, and a loop that measures itself. The field around it
splits into four camps that do not compete with each other:

| Camp | Representatives (as of the reads below) | What they are |
|---|---|---|
| Personal / local AI OS | **OpenClaw**, Vellum, Khoj, Leon, Suna, Amethyst, PersonalClaw, Lucidos | One agent over your own files, shell, apps and tasks, usually self-hosted |
| Agent frameworks (developer layer) | LangGraph, CrewAI, AutoGen, LangChain, Mastra, Pydantic AI | Infrastructure to *build* agents; not products for a person |
| Second brain / knowledge | Notion, Obsidian, Logseq, Fabric, Tana, Reflect, Capacities, Heptabase | Where the notes live; AI-native ones automate capture and retrieval |
| Agent memory & observability | Zep/Graphiti, Letta, Mem0, MemOS, Supermemory, Honcho · Langfuse, Braintrust, LangSmith, AgentOps | The memory layer and the trace layer of agents |

The one that matters most is the first: **OpenClaw** (born Nov 2025 as
"Clawdbot") is the crowded top of the personal-AI-OS field, at roughly 180k
GitHub stars by late January 2026, and it is local/self-hosted — the same
ground ConductLoop stands on.

**The graveyard next to it is the lesson.** The "knows you device" market
emptied itself out between 2025 and 2026: Humane AI Pin (assets bought by HP
for $116M, Feb 2025), New Computer's Dot (shut down Oct 2025), Rewind /
Limitless (bought by Meta, pendant killed Dec 2025), Inflection's Pi (pivoted
to B2B). **Every one of those casualties was cloud-dependent.** The
survivors are the open-source, self-hostable ones (OpenClaw, Khoj, Leon, Omi).
That is the strategic read for a product whose whole pitch is that nothing
leaves the machine.

## 2. What the field is actually shipping in 2026

From the memory-layer landscape refreshed on 30 November 2026:

* **Coding-agent hook capture** — claude-mem, MemPalace, agentmemory, plus
  plugins from Mem0, Supermemory, Hindsight, OpenViking, Cognee: capture the
  session through the harness and inject the context at the start. *This is
  the most-starred part of the field.*
* **Temporal knowledge graphs** — Zep/Graphiti (~31.7k stars as of 13 Oct
  2026), Cognee: facts as bi-temporal edges, superseded rather than deleted.
* **Memory OS / self-editing** — Letta (now Letta Code), MemOS, MIRIX: the
  agent edits its own tiered memory; sleep-time consolidation off the hot path.
* **Fact extractors** — Mem0, LangMem: atomic facts, now fusing semantic +
  BM25 + entity retrieval.
* **Hosted memory APIs** — Supermemory, LiquidLM: managed, cloud-first.
* **User modelling** — Honcho: derive what each participant knows over time.

In the second-brain market, the fight is at the top of the funnel: **Fabric**
is the fastest-growing second brain of 2026, and the AI-native camp (Fabric,
Mem, Reflect) is displacing the manual one (Notion, Obsidian, Logseq) — with
**Obsidian keeping the loyal local-first niche** that ConductLoop also
competes in.

What nobody in these camps has: **the loop that ends.** Not one of the
personal-AI-OS products closes the cycle with the person's own verdict and
measures whether the last week was better than the one before.

## 3. Where ConductLoop stands

**What it has that the field does not:**

1. **The closed loop with a verdict.** Task → session claims it → agent works
   in its own worktree → commits on `cl/<role>/<id>` → dry-merge gate →
   `needs_review` → the person applies the branch → done. Every task ends
   with a verdict, and the verdict is measured: the rules that went into a
   task are measured in the tasks that carried them, and a rule that does not
   help is retired.
2. **The loop measured over time** (the nights, the trend, the week over
   week) and **a budget** (the cap of the day, and a session that waits
   instead of failing when the cap is reached).
3. **Local-first with BYOK** and nothing proxied: the model is yours, the
   notes are yours, the index is a local SQLite file.
4. **MCP in both directions** (the app as an MCP server for other agents, MCP
   servers as tools for its agents), 80 native connectors with the tokens in
   the OS keychain, and every write waiting for a confirmation.
5. **A boardroom** of role agents (CEO/CTO/CMO/CFO/Head of Product) with
   curated skill packs, TaskFlows, and coding sessions on real worktrees with
   a dry-merge gate.

**What the field has that ConductLoop does not** (and the honest reading of
each):

| Gap in ConductLoop | Who does it | Read |
|---|---|---|
| Memory as a first-class temporal layer (bi-temporal facts, consolidation, per-peer user models) | Zep/Graphiti, Letta, Mem0, Honcho | **Real gap, but not this batch.** The memory of the loop is already there (`brain_memory`, `lessons`, `learning_outcomes`); what is missing is the *temporal graph*. A big build, and it belongs to the `/brain`, not to the loop. |
| Traces of the agents (spans, latencies, costs per step, replay) | Langfuse, Braintrust, LangSmith, AgentOps | **Partly covered** (batch #306): the product keeps the timeline of every session and now reads it — the spans with their time, the totals and the card of the page; it does not keep spans per step of a provider. |
| A preview of what an autonomous action *would* do before it is allowed | Dust (config preview) | **Partly covered** by the safety policy, the approval queue and the diff viewer; a dry-run of an agent's *plan* is missing. |
| A curated, signed marketplace of skills | OpenClaw's ClawHub (moderated) | **Deliberately not built.** A marketplace is an operation, a moderation duty and a trust surface; ConductLoop ships a workshop with the skills of the person and packs of the house. |
| Native mobile / voice / device surfaces | Vellum, Reminders apps, voice layers | **Deliberately not built.** The mobile companion view (`/mobile`) and the channels exist as thin surfaces; a native app is a company, not a batch. |
| Passive multi-surface capture (browser, clipboard, files) | Pieces, Omi, limitless | **Partly covered** (the in-app browser, the channels, the capture API). |

## 4. The gap this batch closes

The competitive read has a sharp conclusion: **the field is shipping features
and ConductLoop is shipping a loop — but the loop's review phase was lying.**

Measured on the live database of **31 December 2026**:

* 114 tasks were in `needs_review` ("waiting for a person");
* **109 of them were already integrated in `main`**;
* the branch of 110 of them was gone, and **none of the 114 carried the
  commits of its branch**;
* only **3** branches were really ahead of the base and really waiting for a
  decision.

So the loop's one differentiator — the queue where a person decides what to
review — was 95 % noise. The night report counted 114 waiting tasks, the
trend read them as work, and the three real decisions were buried. No
competitor can have this bug, because no competitor has the loop; and if a
competitor had it, it would be the end of the product.

That is why this batch (task #305) is the reconciliation and not a new
connector, a new memory layer or a marketplace: **the differentiator was
broken where it is hardest to see, and the fix is what makes the loop
trustworthy** — the work goes on the task, the queue is reconciled with the
repository, and the night counts the bookkeeping apart from the work.

## 5. What this repository should not do next

* **No marketplace.** A marketplace is a moderation, a trust surface and a
  support ticket that never closes.
* **No second brain to compete with Obsidian or Fabric.** They have the
  distribution and the habit; ConductLoop's notes are the input, not the
  product.
* **No device, no voice-first surface.** The graveyard is full.
* **No framework.** LangGraph and CrewAI are for teams that build software;
  this is for one person with a repository.

## 6. The shortlist for the next batch (for the one who reviews this)

1. ~~**The trace of a session as a trace**~~ — **done in the batch #306**
   (task #306): the spans with their time, the totals and the card of the
   page. The time of a span is derived (the time until the next thing
   happened) and the card says so.
2. ~~**A dry-run of the plan of an agent**~~ — **done in the batch #307**
   (task #307): the preview of a task before it is queued (the files it
   names and the lines that mention it, the claims in flight, the policy,
   the cap of the day and the gates). It answers what the task *names* and
   what the product would *allow*, not what the agent will do.
3. ~~**The memory of the loop as a temporal thing**~~ — **done in the batch
   #308** (task #308): the life of every rule week by week and the failures
   of the period grouped by kind.

4. ~~**The price of a task**~~ — **done in the batch #309** (task #309):
   the cents, the minutes, the turns and the tools of every task, and the
   cents per minute. It came out of the trace of task #306: once the time of
   the work was known, the price of the unit of work was one step away.

5. **The history of the evals** — **done in the batch #310** (task #310):
   every run leaves a digest and the product reads its own quality over
   time. It is the same question the loop asks about itself, asked about
   the product instead of about the loop.

## Sources

Read on 1 January 2027.

* [jarvis-hub — competitor & product-gap research (2026-06-02)](https://github.com/andrei649/jarvis-hub/blob/main/docs/research/2026-06-02-personal-ai-competitors.md) — OpenClaw's rise, the graveyard of the "knows you device" market, the P0–P3 white-space list (dry-run preview, incremental memory, passive capture, signed marketplace).
* [ai-memory — agent-memory landscape (refreshed 2026-11-30)](https://github.com/akitaonrails/ai-memory/blob/main/docs/research-2026-landscape.md) — the camps of the memory field, Zep/Graphiti's stars, Letta/Mem0/Supermemory/Honcho.
* [bolt — landscape of the personal AI assistants (2026-05-26)](https://github.com/trevormil/bolt/blob/main/research/landscape.md) — consumer giants vs. OSS self-hosted, the white-space map (OpenClaw, Hermes, vellum, Khoj, Leon, Suna).
* [What Is an AI OS? 12 AI Operating Systems in 2026 (2026-11-30)](https://www.toolcenter.ai/en/articles/best-ai-os-2026) — the five meanings of "AI OS" and the twelve tools in them.
* [Fabric — the second brain market in 2026: who is winning (2026-09)](https://fabric.so/blog/second-brain-market-who-is-winning) — the AI-native second brain vs. the manual one.
* [Vellum — 10 best local AI assistants in 2026](https://www.vellum.ai/blog/best-local-ai-assistants) — Vellum, Goose, Khoj, Jan, Slashy.
* [self.md — what is a personal OS?](https://self.md/concepts/what-is-a-personal-os/) — the market map by layer.
* [faun.dev — personal AI operating systems compared](https://faun.dev/toolbox/compare-personal-ai-operating-systems/) — the criteria used to rank (portability, data control, memory loop, documentation).
* [GitHub topic: personal-os](https://github.com/topics/personal-os) — the long tail of local-first personal systems (and how small it is).
* The state of the loop: the live database of this machine, measured on 31 December 2026 (`session_tasks`, `agent_sessions`, `session_events`) and the history of `main` of this repository.
