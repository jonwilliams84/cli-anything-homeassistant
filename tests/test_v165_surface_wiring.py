"""Tests for the v1.65.0 surface: the last unwrapped subscriptions and the
cloud account writes.

`system watch-bootstrap` (WS `subscribe_bootstrap_integrations`), `frontend
watch-extra-js` (WS `frontend/subscribe_extra_js`), `cloud logout`
(`POST /api/cloud/logout`) and `cloud google sync`
(`POST /api/cloud/google_actions/sync`).

Click CliRunner + the conftest fake clients: the real Click decorators and
option parsing run, the wire client is faked. The two new subscriptions use
the same lifetime contract as every other streamed command — `stop_event`
XOR `max_events`, validated client-side BEFORE anything reaches the wire.
"""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from cli_anything.homeassistant import homeassistant_cli as cli_mod
from cli_anything.homeassistant.core import cloud as cloud_core
from cli_anything.homeassistant.core import frontend_meta as frontend_meta_core
from cli_anything.homeassistant.core import system as system_core


@pytest.fixture
def runner(monkeypatch, fake_client):
    monkeypatch.setattr(cli_mod, "make_client", lambda ctx: fake_client)
    return CliRunner()


@pytest.fixture
def sub_runner(monkeypatch, subscribing_client):
    monkeypatch.setattr(cli_mod, "make_client", lambda ctx: subscribing_client)
    return CliRunner()


def _invoke(runner, *args, json_out=True, input=None):
    full = ["--json", *list(args)] if json_out else list(args)
    return runner.invoke(
        cli_mod.cli,
        full,
        obj={
            "url": "http://x",
            "token": "t",
            "verify_ssl": False,
            "timeout": 5,
            "as_json": json_out,
            "config_path": None,
        },
        input=input,
    )


# ─────────────────────────────── core: the two subscription wrappers


class TestSubscribeExtraJsCore:
    def test_subscribes_with_empty_payload(self, subscribing_client):
        frontend_meta_core.subscribe_extra_js(
            subscribing_client, on_event=print, max_events=5
        )
        assert subscribing_client.subscribe_calls == [("frontend/subscribe_extra_js", {})]

    def test_streams_events_to_the_callback(self, subscribing_client):
        seen = []
        subscribing_client.queue_events(
            {"change_type": "added", "item": {"type": "module", "url": "/a.js"}},
            {"change_type": "removed", "item": {"type": "es5", "url": "/b.js"}},
        )
        frontend_meta_core.subscribe_extra_js(
            subscribing_client, on_event=seen.append, max_events=5
        )
        assert len(seen) == 2

    def test_neither_stop_event_nor_max_events_is_refused(self, subscribing_client):
        with pytest.raises(ValueError, match="stop_event"):
            frontend_meta_core.subscribe_extra_js(subscribing_client, on_event=print)
        assert subscribing_client.subscribe_calls == []

    def test_zero_max_events_is_refused_before_the_wire(self, subscribing_client):
        with pytest.raises(ValueError, match="max_events"):
            frontend_meta_core.subscribe_extra_js(
                subscribing_client, on_event=print, max_events=0
            )
        assert subscribing_client.subscribe_calls == []

    def test_non_callable_on_event_is_refused(self, subscribing_client):
        with pytest.raises(ValueError, match="callable"):
            frontend_meta_core.subscribe_extra_js(
                subscribing_client, on_event="nope", max_events=5
            )
        assert subscribing_client.subscribe_calls == []


class TestSubscribeBootstrapIntegrationsCore:
    def test_subscribes_with_empty_payload(self, subscribing_client):
        system_core.subscribe_bootstrap_integrations(
            subscribing_client, on_event=print, max_events=5
        )
        assert subscribing_client.subscribe_calls == [
            ("subscribe_bootstrap_integrations", {})
        ]

    def test_streams_events_to_the_callback(self, subscribing_client):
        seen = []
        subscribing_client.queue_events({"mqtt": 4.2}, {})
        system_core.subscribe_bootstrap_integrations(
            subscribing_client, on_event=seen.append, max_events=5
        )
        assert seen == [{"mqtt": 4.2}, {}]

    def test_neither_stop_event_nor_max_events_is_refused(self, subscribing_client):
        with pytest.raises(ValueError, match="stop_event"):
            system_core.subscribe_bootstrap_integrations(
                subscribing_client, on_event=print
            )
        assert subscribing_client.subscribe_calls == []

    def test_zero_max_events_is_refused_before_the_wire(self, subscribing_client):
        with pytest.raises(ValueError, match="max_events"):
            system_core.subscribe_bootstrap_integrations(
                subscribing_client, on_event=print, max_events=0
            )
        assert subscribing_client.subscribe_calls == []


# ─────────────────────────────── core: the cloud account writes


class TestCloudLogoutCore:
    def test_dry_run_makes_no_request(self, fake_client):
        result = cloud_core.logout(fake_client, apply=False)
        assert result["applied"] is False
        assert "would_sign_out" in result
        assert fake_client.calls == []

    def test_apply_posts_the_logout(self, fake_client):
        result = cloud_core.logout(fake_client, apply=True)
        assert result["applied"] is True
        assert result["signed_out"] is True
        assert fake_client.calls[-1] == {"verb": "POST", "path": "cloud/logout", "payload": {}}

    def test_apply_while_not_signed_in_is_a_named_error(self, fake_client):
        fake_client.set_rest_error("POST", "cloud/logout", 401)
        with pytest.raises(ValueError, match="not logged in"):
            cloud_core.logout(fake_client, apply=True)


class TestGoogleActionsSyncCore:
    def test_posts_the_sync_endpoint(self, fake_client):
        result = cloud_core.google_actions_sync(fake_client)
        assert result["applied"] is True
        assert result["synced"] == "google_assistant"
        assert fake_client.calls[-1] == {
            "verb": "POST",
            "path": "cloud/google_actions/sync",
            "payload": {},
        }

    def test_logged_out_is_a_named_error(self, fake_client):
        fake_client.set_rest_error("POST", "cloud/google_actions/sync", 401)
        with pytest.raises(ValueError, match="not logged in"):
            cloud_core.google_actions_sync(fake_client)

    def test_cloud_connection_down_is_a_named_error(self, fake_client):
        fake_client.set_rest_error("POST", "cloud/google_actions/sync", 503)
        with pytest.raises(ValueError, match="cloud connection is down"):
            cloud_core.google_actions_sync(fake_client)


# ─────────────────────────────── CLI wiring


class TestExtraJsCli:
    def test_streams_events_then_a_summary(self, sub_runner, subscribing_client):
        subscribing_client.queue_events(
            {"change_type": "added", "item": {"type": "module", "url": "/a.js"}}
        )
        r = _invoke(sub_runner, "frontend", "watch-extra-js", "--max-events", "5")
        assert r.exit_code == 0, r.output
        assert subscribing_client.subscribe_calls[-1] == ("frontend/subscribe_extra_js", {})
        lines = [ln for ln in r.output.strip().splitlines() if ln.strip()]
        assert json.loads(lines[0]) == {
            "change_type": "added",
            "item": {"type": "module", "url": "/a.js"},
        }
        assert '"stopped": true' in r.output
        assert '"max_events": 5' in r.output

    def test_default_binds_the_stream(self, sub_runner, subscribing_client):
        r = _invoke(sub_runner, "frontend", "watch-extra-js")
        assert r.exit_code == 0, r.output
        assert '"max_events": 10' in r.output


class TestWatchBootstrapCli:
    def test_streams_events_then_a_summary(self, sub_runner, subscribing_client):
        subscribing_client.queue_events({"mqtt": 4.2}, {})
        r = _invoke(sub_runner, "system", "watch-bootstrap", "--max-events", "20")
        assert r.exit_code == 0, r.output
        assert subscribing_client.subscribe_calls[-1] == (
            "subscribe_bootstrap_integrations",
            {},
        )
        lines = [ln for ln in r.output.strip().splitlines() if ln.strip()]
        assert json.loads(lines[0]) == {"mqtt": 4.2}
        assert '"stopped": true' in r.output
        assert '"max_events": 20' in r.output

    def test_default_binds_the_stream(self, sub_runner, subscribing_client):
        r = _invoke(sub_runner, "system", "watch-bootstrap")
        assert r.exit_code == 0, r.output
        assert '"max_events": 10' in r.output


class TestCloudLogoutCli:
    def test_dry_run_makes_no_request(self, runner, fake_client):
        r = _invoke(runner, "cloud", "logout")
        assert r.exit_code == 0, r.output
        assert json.loads(r.output)["applied"] is False
        assert fake_client.calls == []

    def test_apply_confirms_and_posts(self, runner, fake_client):
        r = _invoke(runner, "cloud", "logout", "--apply", input="y\n")
        assert r.exit_code == 0, r.output
        assert fake_client.calls[-1]["path"] == "cloud/logout"

    def test_apply_refused_without_confirmation(self, runner, fake_client):
        r = _invoke(runner, "cloud", "logout", "--apply", input="n\n")
        assert r.exit_code != 0
        assert "Aborted" in r.output
        assert fake_client.calls == []

    def test_apply_while_not_signed_in_is_explained_inline(self, runner, fake_client):
        fake_client.set_rest_error("POST", "cloud/logout", 401)
        r = _invoke(runner, "cloud", "logout", "--apply", input="y\n")
        assert r.exit_code == 1
        out = r.output + r.stderr
        assert "not logged in" in out
        assert "Traceback" not in out


class TestCloudGoogleSyncCli:
    def test_sync_posts_and_reports(self, runner, fake_client):
        r = _invoke(runner, "cloud", "google", "sync")
        assert r.exit_code == 0, r.output
        assert json.loads(r.output)["applied"] is True
        assert fake_client.calls[-1]["path"] == "cloud/google_actions/sync"

    def test_logged_out_is_explained_inline(self, runner, fake_client):
        fake_client.set_rest_error("POST", "cloud/google_actions/sync", 401)
        r = _invoke(runner, "cloud", "google", "sync")
        assert r.exit_code == 1
        out = r.output + r.stderr
        assert "not logged in" in out
        assert "Traceback" not in out
