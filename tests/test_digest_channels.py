"""A channel without a webhook is not a failure of the job (task #174).

The daily digest is built and saved every morning, and then it is sent to
the webhooks that are configured (Slack, Discord). There were **none**:
both had been removed, Discord on 2026-11-10 with the rest of it. The
webhook layer returned a bare ``False`` for a channel that was never there
and for a channel that answered an error, and the digest job read that
``False`` as a failure: the job of the digest was red every morning for a
week, with the panel saying "the job reported a failure" and nothing else.

Two things are now told apart:

* a channel **without a webhook** is not a failure — nobody was listening
  and the digest was saved anyway;
* a channel **with a webhook** that answers an error is a failure, and it
  says which one and why.

    pytest tests/test_digest_channels.py -v
"""
from __future__ import annotations

import httpx
import pytest


@pytest.fixture()
def no_webhook(monkeypatch):
    """No webhook configured at all (the state of this machine)."""
    monkeypatch.delenv("SLACK_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    from ops_dashboard import webhooks

    monkeypatch.setattr(webhooks, "_load_cfg", lambda: {})
    return webhooks


@pytest.fixture()
def one_webhook(monkeypatch):
    """Slack is configured; Discord is not."""
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.example/slack")
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    from ops_dashboard import webhooks

    monkeypatch.setattr(webhooks, "_load_cfg", lambda: {})
    return webhooks


def test_a_channel_without_a_webhook_is_not_a_failure(no_webhook):
    """Nobody was listening: that is not a failure of the job."""
    res = no_webhook.notify_detailed("hello")
    assert res["slack"]["ok"] is True
    assert res["slack"]["sent"] is False
    assert res["slack"]["configured"] is False
    assert res["slack"]["error"] is None
    assert res["discord"]["ok"] is True


def test_the_old_shape_is_still_the_old_shape(no_webhook):
    """``notify`` keeps its contract: a bool per channel."""
    res = no_webhook.notify("hello")
    assert set(res) == {"slack", "discord"}
    assert all(isinstance(v, bool) for v in res.values())


def test_a_webhook_that_answers_an_error_is_a_failure_and_says_why(one_webhook, monkeypatch):
    """The 404 of a webhook that was revoked is a failure, and it is named."""
    def _post(url, json=None, timeout=None):
        return httpx.Response(404, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", _post)
    res = one_webhook.notify_detailed("hello")
    assert res["slack"]["ok"] is False
    assert res["slack"]["sent"] is False
    assert res["slack"]["configured"] is True
    assert "404" in (res["slack"]["error"] or "")
    # Discord is not there: that is not a failure.
    assert res["discord"]["ok"] is True


def test_a_webhook_that_answers_nothing_is_a_failure_and_says_why(one_webhook, monkeypatch):
    """A network error is a failure too, and it says what it was."""
    def _boom(url, json=None, timeout=None):
        raise httpx.ConnectError("no route to host")

    monkeypatch.setattr(httpx, "post", _boom)
    res = one_webhook.notify_detailed("hello")
    assert res["slack"]["ok"] is False
    assert "ConnectError" in (res["slack"]["error"] or "")


def test_the_digest_says_that_nobody_was_listening(monkeypatch):
    """The digest of the job carries the channels: no webhook is not a
    failure, and the job is not red because of it."""
    from ops_dashboard import scheduler
    from ops_dashboard.indexers import digest as digest_mod

    monkeypatch.delenv("SLACK_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    from ops_dashboard import webhooks

    monkeypatch.setattr(webhooks, "_load_cfg", lambda: {})
    monkeypatch.setattr(digest_mod, "build_markdown", lambda target=None: "# digest")
    monkeypatch.setattr(digest_mod, "save_digest", lambda target=None: "/tmp/digest.md")

    res = digest_mod.send_digest("# digest")
    assert res["slack"]["ok"] is True
    assert res["slack"]["sent"] is False
    # And the verdict of the job does not see a failure.
    assert scheduler._problem_in(res) is None
