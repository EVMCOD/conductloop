"""Outbound webhooks for dashboard events.

Supports Slack-compatible and Discord-compatible incoming webhooks
(JSON POST with text field).

Configure via env vars (or config.json):
  SLACK_WEBHOOK_URL
  DISCORD_WEBHOOK_URL

Telegram is not a notification target any more (removed 2026-11-06): the
Telegram channel (Channels page) is the only way ConductLoop talks to
Telegram, and it sends only run results to paired chats.

Use:
  from ops_dashboard import webhooks
  webhooks.notify("Acme: URL acme.example failed (500)", severity="warn")
"""
from __future__ import annotations

import json
import os
from typing import Literal

import httpx

from . import app_paths as _app_paths

CONFIG_PATH = _app_paths.config_path()


def _load_cfg() -> dict:
    if CONFIG_PATH.exists():
        try:
            return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _get(name: str) -> str | None:
    return os.environ.get(name) or _load_cfg().get(name)


def _post_json(url: str, payload: dict, timeout: float = 5.0) -> tuple[bool, str]:
    """Send the payload. Returns (ok, the reason when it did not go).

    The reason matters: a webhook that answers 404 and a webhook that is
    not there at all are two different problems, and the panel has to be
    able to tell them apart.
    """
    try:
        r = httpx.post(url, json=payload, timeout=timeout)
    except Exception as e:
        return False, f"{type(e).__name__}: {str(e)[:120]}"
    if 200 <= r.status_code < 300:
        return True, ""
    return False, f"HTTP {r.status_code}"


def _send_slack(text: str) -> tuple[bool, str]:
    url = _get("SLACK_WEBHOOK_URL")
    if not url:
        return False, "there is no webhook of Slack configured"
    return _post_json(url, {"text": text})


def _send_discord(text: str) -> tuple[bool, str]:
    url = _get("DISCORD_WEBHOOK_URL")
    if not url:
        return False, "there is no webhook of Discord configured"
    return _post_json(url, {"content": text})


Severity = Literal["info", "warn", "alert"]


def notify_detailed(text: str, *, severity: Severity = "info") -> dict[str, dict]:
    """Send a notification and say what happened in every channel.

    Per channel: ``ok`` (the channel is in good shape — the message went,
    or there was no webhook to send it to), ``sent`` (the message went),
    ``configured`` (there is a webhook), ``error`` (why it did not go, when
    it did not and there was one).

    A channel **without a webhook is not a failure**: nobody was listening
    and the job did its work. A channel with a webhook that answers an error
    is a failure, and it says which one and why.
    """
    icon = {"info": "ℹ️", "warn": "⚠️", "alert": "🚨"}.get(severity, "·")
    msg = f"{icon} ops-dashboard · {text}"
    out: dict[str, dict] = {}
    for channel, (sent, reason) in (("slack", _send_slack(msg)),
                                    ("discord", _send_discord(msg))):
        configured = bool(_get("SLACK_WEBHOOK_URL" if channel == "slack"
                               else "DISCORD_WEBHOOK_URL"))
        if sent:
            out[channel] = {"ok": True, "sent": True, "configured": True, "error": None}
        elif not configured:
            out[channel] = {"ok": True, "sent": False, "configured": False,
                            "error": None, "note": "there is no webhook of "
                                                 f"{channel} configured"}
        else:
            out[channel] = {"ok": False, "sent": False, "configured": True,
                            "error": reason or "the webhook did not answer"}
    return out


def notify(text: str, *, severity: Severity = "info") -> dict:
    """Send a notification to all configured channels. Returns per-channel results."""
    return {channel: r["ok"]
            for channel, r in notify_detailed(text, severity=severity).items()}


def status() -> dict:
    return {
        "slack": bool(_get("SLACK_WEBHOOK_URL")),
        "discord": bool(_get("DISCORD_WEBHOOK_URL")),
    }


# --- Specific event helpers ---

def url_failed(name: str, status_code: int | None) -> dict:
    return notify(f"URL {name} is now failing ({status_code or 'no response'})", severity="warn")


def url_recovered(name: str) -> dict:
    return notify(f"URL {name} recovered", severity="info")


def new_activity(project: str, summary: str) -> dict:
    return notify(f"{project}: {summary}", severity="info")
