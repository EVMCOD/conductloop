# Chat channels

Talk to your agents from a chat app, and get their answers back. Telegram is
the paired channel (Channels page). Discord still uses the older Boardroom
webhook bridge; free-text there goes to the Holding CEO you chose.

## Telegram

1. In Telegram, talk to **@BotFather**, `/newbot`, and copy the token.
2. In ConductLoop, **Credentials → Channels → Telegram bot token**: paste it.
   It is kept in the keychain (or the encrypted vault when there is no
   keychain). It is never written to the database, `config.json` or a log,
   and no API answer contains it.
3. Open **Channels** (`/channels`, also linked from Setup) and turn it on
   (or `POST /api/channels/telegram/enable`). The token is
   checked with Telegram (`getMe`) first; a rejected token leaves it off.
4. Create a pairing code on that page (or `POST /api/channels/telegram/pairing`).
   Send `/pair <code>` to your bot within 10 minutes, from a private chat
   or from a group the bot is in. The code works once, closes
   after 5 wrong guesses, and only its hash is stored.
5. In the chat, just write: the **Holding CEO** answers by default (the
   member set as Holding CEO, or the Boardroom's Holding CEO reply).
   `/agents` and `/use <id>` pick another agent; `/use ceo` goes back. The
   page (or `POST /api/channels/telegram/default-agent {"agent_id": n}`)
   changes the default for every chat. Long answers are split; very long
   ones are cut.
6. **Run results**: when a task run finishes successfully, its result is
   sent once — to each paired private chat, and privately (DM) to each
   person on a paired group's list. Only runs that finish after the channel
   was turned on; failed runs and approval requests are never sent. URL
   alerts and the daily digest never go to Telegram (Slack/Discord webhooks
   only).

| Route | What it does |
|---|---|
| `GET /channels` | the page |
| `GET /api/channels` | status: on/off, where the token is, bot name, default agent, paired chats (a group with its list), last error; the agents |
| `POST /api/channels/telegram/enable` / `disable` | on / off (off also closes an open code) |
| `POST /api/channels/telegram/pairing` | a new one-time code |
| `POST /api/channels/telegram/default-agent` | the default agent (`null` for none) |
| `DELETE /api/channels/telegram/peers/<id>` | unpair a chat |
| `POST /api/channels/telegram/peers/<id>/members` | `{"user_id": "123"}`: put someone on a group's list |
| `DELETE /api/channels/telegram/peers/<id>/members/<user_id>` | take them off |


### How it behaves

- **Off by default.** While off, no call is made to Telegram.
- **Local only.** Messages are fetched by long polling (`getUpdates`) from
  this machine. No webhook, no open port, nothing to expose.
- **Chats you paired, nobody else.** An unpaired chat gets one fixed
  sentence (at most every 10 minutes) and never reaches an agent, so it
  costs nothing. Telegram channels are ignored.
- **Groups.** A group is paired with the same one-time code from the app.
  In a group the bot answers only commands and messages that mention it
  (`@yourbot …`), and only from the people on that group's list. Someone not
  on the list who addresses the bot gets a short fixed notice (no agent, no
  provider call), once ever for that person in that group (`denied_notice_at`).
- **A group's list.** Whoever sent the pairing code in the group is put on
  it. Add or remove others on the Channels page by Telegram user id. The
  easy way to find one: they mention the bot in the group; they get the
  notice above, and show up on the page under the group with an **Allow**
  button (the 20 newest are kept; only people who wrote *to the bot*, never
  the rest of the group). A list with nobody on it means nobody can talk to
  the agents there. Bots and anonymous admins are always ignored. Re-pairing
  the same group keeps its list; only **Unpair** deletes it.
- **Run results to groups are private.** Each allowed member receives the
  result as a DM. Telegram only lets a bot message a user who has opened a
  chat with it: if a DM fails with 403 (cannot initiate / blocked /
  deactivated), that member is marked *unreachable* on the Channels page
  (ask them to send `/start` to the bot) and is not retried until they write
  to the bot privately. The group chat itself never gets a result.
- **One answer per message.** The update offset is saved before the message
  is handled, so a crash or a restart never answers (and pays for) the same
  message twice.
- **The agent wake is the usual one** (`scheduler._wake_agent`): it has a
  deadline (`OPS_AGENT_WAKE_TIMEOUT`) and is logged in the agent's log.
- **Errors are explained.** A rejected token or a webhook still set on the
  bot (Telegram refuses polling then) shows in `last_error` and the poller
  waits a minute before trying again.
- `OPS_DISABLE_CHANNELS=1` keeps every channel stopped.

The older Boardroom bridge (`telegram_bridge.py`, webhook, `/api/telegram/*`)
was removed on 2026-11-06, with its daily-recap broadcast, the Telegram
option of the Boardroom CEO channels and its `telegram_chats` table
(migration 32). The Telegram notifications set with `TELEGRAM_BOT_TOKEN` /
`TELEGRAM_CHAT_ID` were removed too: alerts and digests go to Slack/Discord
webhooks only. If its webhook is still set on your bot,
the status says so: remove it (`deleteWebhook`) and the channel starts reading.

## Discord (Channels page)

Same design as Telegram above: bot token in Credentials → Channels
(`channel.discord.bot_token`), off by default, pairing codes from the app,
DMs plus server text channels (answers only mentions/commands, per-member
allowlist on `/channels`), run results only to allowed members privately,
unreachable flag, once-ever not-on-list notice with no token spend, default
agent = Holding CEO with `/use` to change.

1. In the [Discord Developer Portal](https://discord.com/developers/applications),
   create an application → Bot → copy the token. Enable Message Content Intent
   (required so the bot can read message bodies).
2. In ConductLoop, **Credentials → Channels → Discord bot token**: paste it.
3. On **Channels**, turn Discord on (the token is checked with Discord
   `GET /users/@me` first).
4. Create a pairing code and send `/pair <code>` to the bot in a DM or a
   server text channel.

**Live inbound (step 2).** While the channel is on, ConductLoop opens a
Discord Gateway WebSocket from this machine (`status.inbound` is `gateway`
when connected, `connecting` while it retries, `off` when the channel is
off). No public webhook and no open port. Enable the *Message Content
Intent* on the bot (Developer Portal → Bot). Tests inject Gateway payloads
or a fake socket; they never call Discord.

### Discord (Boardroom webhook) — separate

The Boardroom Discord bridge (`ops_dashboard/discord_bridge.py`) is **not**
this channel: one outbound webhook URL (`DISCORD_WEBHOOK_URL`), optional
inbound POSTs to `/api/discord/webhook`. Free-text there still goes to the
chosen Holding CEO (same rule as Telegram). Slash commands (`/inbox`,
`/recap`, `/vault`, `/portfolio`) are unchanged. Keep using it for Boardroom
broadcasts; use the Channels page Discord bot for paired chats and run results.

## WhatsApp — the route is not decided yet (2026-12-13)

There is no WhatsApp channel in the product. The three routes below are the
real ones, and the difference between them is not the price: it is **whether
the app has to open a door to the internet**, because every channel of
ConductLoop so far is local only (Telegram polls from this machine, Discord
opens a Gateway WebSocket from this machine: no webhook, no open port).

| Route | Inbound | What it costs the product |
|---|---|---|
| **Meta Cloud API, direct** | **Webhook only** — Meta has no polling endpoint, so it needs a public HTTPS URL that calls the app | the first public door of the app: a route that cannot be local-only, with the signature of Meta (`X-Hub-Signature-256`) as its only door, a tunnel, and the retries of Meta to survive |
| **Meta Cloud API through a BSP** (Twilio, MessageBird, Wati, Respond.io) | the BSP holds the public webhook and **its API can be listed** (Twilio: `GET /v1/Messages`, with the inbound messages in the log) | nothing exposed: the app polls the BSP the way it polls Telegram. A markup of roughly $0.003–$0.010 per message on top of Meta's rates, and the onboarding of the BSP |
| **An unofficial bridge** (whatsapp-web.js, Baileys) | polling, easy | it goes against the terms of service of Meta: the number can be banned, and the account with it |

**The facts, and where they come from** (read on 2026-12-13):

- "The Cloud API delivers inbound messages and status updates to your server
  via webhooks — there is no polling endpoint."
  — [Meta's Cloud API documentation](https://developers.facebook.com/docs/whatsapp/cloud-api/webhooks),
  quoted by [Ubli's guide](https://ubli.io/en/whatsapp-cloud-api) (9 Nov 2026).
- "Meta will not send webhooks to `http://localhost` or any plain HTTP
  endpoint. It must be HTTPS with a valid SSL certificate." — [the guide to
  set up the webhook](https://walinkapi.com/blog/setting-up-a-whatsapp-api-webhook-for-incoming-messages-without-breaking-your-production-server)
  (21 Aug 2026), which points at Ngrok, Cloudflare Tunnels or Localtunnel as
  the way to get one.
- "Twilio's inbound WhatsApp webhooks use the same format as incoming SMS and
  MMS messages", and the Messages resource can be listed and filtered
  (`To`, `From`, `DateSent`) — the inbound messages are in the log of the
  account. — [Twilio's WhatsApp guide](https://static0.twilio.com/docs/whatsapp/api)
  and the [Messages resource](https://static0.twilio.com/docs/messaging/api/message-resource.md).
- "No subscription or platform access fee; you pay per delivered template
  message." A BSP "adds a reported $0.003–$0.010 per-message markup on top of
  Meta's rates". — [Digital Applied](https://www.digitalapplied.com/blog/build-whatsapp-lead-capture-crm-agent-2026)
  (15 Jul 2026).
- A WhatsApp number has to be a number that is not registered in WhatsApp
  already, and the business needs its verification papers.

**What the rest of the product says about it:**

- The **24-hour customer service window** decides the outbound side: a free
  answer is only allowed inside the 24 hours after the last message of the
  person; outside it, a template has to be approved by Meta.
- The channel would have to be **off by default** and to answer **only the
  chats that were paired from the app**, like Telegram and Discord: an
  unpaired chat gets one fixed sentence and never reaches an agent.
- The token (the one of the BSP, or the one of Meta) goes to the keychain or
  the encrypted vault, never to the database and never to a log line, like
  the token of Telegram.

**The decision that is still open:** direct Meta (with a public door) or a BSP
(without one). The unofficial bridge is out: it breaks the terms of service
of Meta, and the number can be banned with it.
