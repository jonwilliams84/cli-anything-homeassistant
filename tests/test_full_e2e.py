"""End-to-end tests against a real Home Assistant instance.

These tests boot a real Home Assistant in a tmp config directory, mint a
long-lived token via HA's auth manager, and exercise every CLI surface
through both the imported core modules and the installed
`cli-anything-homeassistant` command.

They are NOT skipped on connection errors — they only skip when the
`homeassistant` Python package itself isn't installed (a hard-dependency
gate, per the harness rules).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pyotp
import pytest

from cli_anything.homeassistant.core import (
    automation as automation_core,
    auth_login as auth_login_core,
    auth_tokens as auth_tokens_core,
    device_class_units as device_class_units_core,
    frontend_meta as frontend_meta_core,
    state_stream as state_stream_core,
    template_ws as template_ws_core,
    events as events_core,
    history as history_core,
    project,
    registry as registry_core,
    script as script_core,
    script_engine as script_engine_core,
    services as services_core,
    states as states_core,
    system as system_core,
    user_admin as user_admin_core,
    core_config as core_config_core,
    supervisor as supervisor_core,
    template as template_core,
    zwave_js as zwave_js_core,
    matter as matter_core,
    insteon as insteon_core,
    lcn as lcn_core,
    dynalite as dynalite_core,
)
from cli_anything.homeassistant.utils.homeassistant_backend import (
    HomeAssistantClient,
    HomeAssistantError,
)


def _resolve_cli(name: str) -> list[str]:
    """Resolve the installed CLI command, falling back to `python -m`.

    Set `CLI_ANYTHING_FORCE_INSTALLED=1` to require the installed entry point.
    """
    force = os.environ.get("CLI_ANYTHING_FORCE_INSTALLED", "").strip() == "1"
    path = shutil.which(name)
    if path:
        print(f"[_resolve_cli] Using installed command: {path}")
        return [path]
    if force:
        raise RuntimeError(f"{name} not found in PATH. Install with: pip install -e .")
    module = name.replace("cli-anything-", "cli_anything.") + "." + name.split("-")[-1] + "_cli"
    print(f"[_resolve_cli] Falling back to: {sys.executable} -m {module}")
    return [sys.executable, "-m", module]


CLI_BASE = _resolve_cli("cli-anything-homeassistant")


# ────────────────────────────────────────────────────────── live core tests


@pytest.fixture
def live_client(hass_instance) -> HomeAssistantClient:
    return HomeAssistantClient(
        url=hass_instance["url"],
        token=hass_instance["token"],
        timeout=30,
    )


class TestLiveSystem:
    def test_status(self, live_client):
        s = system_core.status(live_client)
        assert isinstance(s, dict)
        assert "message" in s
        print(f"\n  status: {s}")

    def test_config(self, live_client):
        cfg = system_core.config(live_client)
        assert "version" in cfg
        assert "location_name" in cfg
        print(f"\n  HA version: {cfg.get('version')}")

    def test_core_state(self, live_client):
        cs = system_core.core_state(live_client)
        assert "state" in cs
        # HA reports one of these states depending on bootstrap progress.
        # The case is normalized to uppercase in newer HA versions.
        assert cs["state"].upper() in (
            "RUNNING",
            "NOT_RUNNING",
            "STARTING",
            "STOPPED",
            "STOPPING",
            "FINAL_WRITE",
        )
        print(f"\n  core_state: {cs}")

    def test_components(self, live_client):
        comps = system_core.components(live_client)
        assert isinstance(comps, list)
        assert "api" in comps
        print(f"\n  components count: {len(comps)}")

    def test_error_log(self, live_client):
        log = system_core.error_log(live_client, lines=5)
        assert isinstance(log, str)


class TestLiveStates:
    def test_set_and_get(self, live_client):
        states_core.set_state(
            live_client,
            "sensor.cli_anything_test_temp",
            "21.5",
            attributes={"unit_of_measurement": "°C", "friendly_name": "CLI Test Temp"},
        )
        s = states_core.get_state(live_client, "sensor.cli_anything_test_temp")
        assert s["state"] == "21.5"
        assert s["attributes"]["unit_of_measurement"] == "°C"

    def test_list_with_domain(self, live_client):
        # Ensure at least one sensor exists from previous test, otherwise create one.
        states_core.set_state(live_client, "sensor.cli_x", "1")
        items = states_core.list_states(live_client, domain="sensor")
        assert any(s.get("entity_id") == "sensor.cli_x" for s in items)

    def test_count_by_domain(self, live_client):
        counts = states_core.count_by_domain(live_client)
        # `sensor` should exist after the earlier set_state above.
        assert "sensor" in counts
        print(f"\n  domain counts: {counts}")


class TestLiveServices:
    def test_list_includes_persistent_notification(self, live_client):
        domains = services_core.list_domains(live_client)
        assert "persistent_notification" in domains
        assert "homeassistant" in domains

    def test_call_persistent_notification(self, live_client):
        # In modern HA, persistent_notification.create stores into hass.data
        # rather than creating an entity. We just verify the call completes.
        result = services_core.call_service(
            live_client,
            "persistent_notification",
            "create",
            service_data={
                "title": "CLI test",
                "message": "Hello from cli-anything",
                "notification_id": "cli_anything_e2e",
            },
        )
        # The REST endpoint returns the list of state changes (often empty for
        # services that don't mutate states).
        assert result is not None

    def test_call_homeassistant_check_config(self, live_client):
        # `homeassistant.check_config` exists on every install and is safe.
        result = services_core.call_service(
            live_client,
            "homeassistant",
            "check_config",
        )
        assert result is not None


class TestLiveEvents:
    def test_list_listeners(self, live_client):
        listeners = events_core.list_listeners(live_client)
        assert isinstance(listeners, list)
        # Always at least state_changed has listeners
        assert any(l.get("event") == "state_changed" for l in listeners)

    def test_fire_event(self, live_client):
        result = events_core.fire_event(live_client, "cli_anything_test", {"hello": "world"})
        assert isinstance(result, dict)


class TestLiveEventStream:
    """GET /api/stream — the event bus over REST (SSE), not websocket."""

    def test_restricted_stream_receives_fired_events(self, live_client):
        marker = "cli-stream-restrict"

        result: dict = {}

        def run():
            result["stream"] = events_core.stream_events(
                live_client, types=["cli_e2e_stream"], duration_seconds=8.0
            )

        thread = threading.Thread(target=run)
        thread.start()
        time.sleep(1.0)
        live_client.post("events/cli_e2e_stream", {"marker": marker})
        thread.join(timeout=30)
        assert "stream" in result, "stream did not finish in 30 s"
        stream = result["stream"]
        assert stream["count"] >= 1
        assert stream["stopped_reason"] in ("max_events", "duration", "ended")
        assert stream["restrict"] == ["cli_e2e_stream"]
        # Only the restricted type comes through — no state_changed noise.
        assert {e["event_type"] for e in stream["events"]} == {"cli_e2e_stream"}
        hit = next(e for e in stream["events"] if e["data"].get("marker") == marker)
        # REST-fired events carry the caller's context as origin.
        assert hit["origin"] in ("LOCAL", "REMOTE")
        assert hit["time_fired"]

    def test_silent_stream_ends_gracefully(self, live_client):
        """A quiet bus is NOT an error — the read timeout ends the stream."""
        result = events_core.stream_events(
            live_client, types=["cli_never_fires_this"], duration_seconds=2.0
        )
        assert result["count"] == 0
        assert result["stopped_reason"] in ("ended", "duration")

    def test_unrestricted_stream_over_duration(self, live_client):
        """Without restrict every bus event comes through, ours included."""
        result: dict = {}

        def run():
            result["stream"] = events_core.stream_events(
                live_client, duration_seconds=6.0, max_events=50
            )

        thread = threading.Thread(target=run)
        thread.start()
        time.sleep(1.0)
        live_client.post("events/cli_e2e_any_stream", {"marker": "cli-stream-any"})
        thread.join(timeout=30)
        assert "stream" in result, "stream did not finish in 30 s"
        types = {e["event_type"] for e in result["stream"]["events"]}
        assert "cli_e2e_any_stream" in types

    def test_cli_event_stream_prints_a_line_per_event(self, hass_instance):
        """CLI level: `event stream` exits 0 and echoes the fired event."""
        env = os.environ.copy()
        env.update(
            HASS_URL=hass_instance["url"],
            HASS_TOKEN=hass_instance["token"],
        )
        marker = "cli-stream-cli-level"
        done: dict = {}

        def run():
            done["proc"] = subprocess.run(
                [
                    *CLI_BASE,
                    "--json",
                    "event",
                    "stream",
                    "--type",
                    "cli_e2e_cli_stream",
                    "--duration",
                    "6",
                    "--max-events",
                    "3",
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )

        thread = threading.Thread(target=run)
        thread.start()
        time.sleep(1.0)
        live_client = HomeAssistantClient(
            url=hass_instance["url"], token=hass_instance["token"], timeout=30
        )
        live_client.post("events/cli_e2e_cli_stream", {"marker": marker})
        thread.join(timeout=60)
        assert "proc" in done, "CLI event stream did not exit within 60 s"
        proc = done["proc"]
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert marker in proc.stdout
        assert '"stopped_reason"' in proc.stdout
        lines = [l for l in proc.stdout.splitlines() if l.strip().startswith("{")]
        assert any(json.loads(l)["event_type"] == "cli_e2e_cli_stream" for l in lines)


class TestLiveTemplate:
    def test_render_now(self, live_client):
        out = template_core.render(live_client, "{{ now().year }}")
        assert out.isdigit()
        assert int(out) >= 2024

    def test_render_state(self, live_client):
        states_core.set_state(live_client, "sensor.cli_template_test", "42")
        out = template_core.render(live_client, '{{ states("sensor.cli_template_test") }}')
        assert out == "42"


class TestLiveRegistry:
    def test_area_list(self, live_client):
        areas = registry_core.list_areas(live_client)
        assert isinstance(areas, list)

    def test_device_list(self, live_client):
        devices = registry_core.list_devices(live_client)
        assert isinstance(devices, list)

    def test_entity_list(self, live_client):
        entities = registry_core.list_entities(live_client)
        assert isinstance(entities, list)


class TestLiveAutomation:
    def test_reload_succeeds(self, live_client):
        # Reload is safe even with empty automations.yaml
        automation_core.reload(live_client)


class TestLiveScript:
    def test_reload_succeeds(self, live_client):
        script_core.reload(live_client)


class TestLiveLogbook:
    def test_logbook_returns_list(self, live_client):
        entries = history_core.logbook(live_client, hours=1)
        assert isinstance(entries, list)


# ────────────────────────────────────────────────────────── subprocess CLI tests


class TestCLISubprocess:
    """Exercise the installed `cli-anything-homeassistant` command end-to-end."""

    def _env(self, hass_instance):
        env = os.environ.copy()
        env["HASS_URL"] = hass_instance["url"]
        env["HASS_TOKEN"] = hass_instance["token"]
        env["HASS_VERIFY_SSL"] = "0"
        return env

    def _run(self, args, hass_instance, check=True):
        return subprocess.run(
            CLI_BASE + args,
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            check=check,
            timeout=60,
        )

    def test_help_runs(self, hass_instance):
        result = self._run(["--help"], hass_instance)
        assert result.returncode == 0
        assert "system" in result.stdout
        assert "state" in result.stdout

    def test_config_show_json(self, hass_instance):
        result = self._run(["--json", "config", "show"], hass_instance)
        assert result.returncode == 0
        data = json.loads(result.stdout)
        assert data["url"] == hass_instance["url"]
        assert data["token"].startswith("***")  # redacted

    def test_config_test_json(self, hass_instance):
        result = self._run(["--json", "config", "test"], hass_instance)
        assert result.returncode == 0
        data = json.loads(result.stdout)
        assert data["connected"] is True

    def test_system_info_json(self, hass_instance):
        result = self._run(["--json", "system", "info"], hass_instance)
        assert result.returncode == 0
        data = json.loads(result.stdout)
        assert "message" in data

    def test_system_config_json(self, hass_instance):
        result = self._run(["--json", "system", "config"], hass_instance)
        data = json.loads(result.stdout)
        assert "version" in data
        print(f"\n  Live HA version: {data['version']}")

    def test_state_set_get_via_cli(self, hass_instance):
        self._run(
            ["state", "set", "sensor.cli_subproc_test", "99", "--attr", 'unit_of_measurement="V"'],
            hass_instance,
        )
        result = self._run(
            ["--json", "state", "get", "sensor.cli_subproc_test"],
            hass_instance,
        )
        data = json.loads(result.stdout)
        assert data["state"] == "99"
        assert data["attributes"]["unit_of_measurement"] == "V"

    def test_service_call_dry_run(self, hass_instance):
        result = self._run(
            [
                "--json",
                "service",
                "call",
                "light",
                "turn_on",
                "-T",
                "entity_id=light.does_not_exist",
                "--dry-run",
            ],
            hass_instance,
        )
        data = json.loads(result.stdout)
        assert data["dry_run"] is True
        assert data["domain"] == "light"
        assert data["service"] == "turn_on"

    def test_service_call_via_subprocess(self, hass_instance):
        # Use homeassistant.check_config — universally available and safe.
        result = self._run(
            ["--json", "service", "call", "homeassistant", "check_config"],
            hass_instance,
        )
        assert result.returncode == 0
        # Result is either an empty list (no state changes) or a JSON object.
        json.loads(result.stdout)

    def test_template_render_via_cli(self, hass_instance):
        result = self._run(
            ["template", "{{ 2 + 2 }}"],
            hass_instance,
        )
        assert result.returncode == 0
        assert "4" in result.stdout.strip()

    def test_area_list_json_via_cli(self, hass_instance):
        result = self._run(["--json", "area", "list"], hass_instance)
        data = json.loads(result.stdout)
        assert isinstance(data, list)

    def test_state_counts_via_cli(self, hass_instance):
        result = self._run(["--json", "state", "counts"], hass_instance)
        data = json.loads(result.stdout)
        assert isinstance(data, dict)
        assert "sensor" in data  # we created sensors above

    def test_state_list_ids_only(self, hass_instance):
        result = self._run(
            ["--json", "state", "list", "--domain", "sensor", "--ids-only"],
            hass_instance,
        )
        data = json.loads(result.stdout)
        assert isinstance(data, list)
        assert all(isinstance(x, str) and x.startswith("sensor.") for x in data if x)

    # ─────────────────────── refine pass: new groups (live)

    def test_scene_create_and_activate(self, hass_instance):
        """End-to-end: seed a sensor state, create a scene from it, activate it,
        then confirm the scene.* entity now appears in `scene list`."""
        # Seed an entity HA can include in a scene snapshot.
        self._run(
            ["state", "set", "input_boolean.refine_seed", "off"],
            hass_instance,
        )
        # Create a scene from the live state.
        r = self._run(
            [
                "--json",
                "scene",
                "create",
                "cli_refine_seed",
                "--snapshot",
                "input_boolean.refine_seed",
            ],
            hass_instance,
        )
        assert r.returncode == 0, r.stderr
        # The scene service returns [] when no state changes resulted, which is fine.
        json.loads(r.stdout)

        # Activate it — HA should accept the call even if no entities mutate.
        r = self._run(
            ["--json", "scene", "activate", "scene.cli_refine_seed"],
            hass_instance,
        )
        assert r.returncode == 0, r.stderr

        # And it should now show up in the list.
        r = self._run(["--json", "scene", "list"], hass_instance)
        assert r.returncode == 0, r.stderr
        scenes_list = json.loads(r.stdout)
        ids = {s.get("entity_id") for s in scenes_list}
        assert "scene.cli_refine_seed" in ids

    def test_scene_apply_adhoc(self, hass_instance):
        """`scene apply` with an ad-hoc entity map must round-trip via HA."""
        self._run(
            ["state", "set", "input_boolean.refine_apply", "off"],
            hass_instance,
        )
        r = self._run(
            ["--json", "scene", "apply", "--entity", "input_boolean.refine_apply=on"],
            hass_instance,
        )
        assert r.returncode == 0, r.stderr
        # Apply returns a (possibly empty) list of state changes.
        json.loads(r.stdout)

    def test_search_related_entity(self, hass_instance):
        """search/related must return a dict (may be empty) for a real entity."""
        # Use the state we created earlier in the same session.
        self._run(["state", "set", "sensor.refine_search_probe", "1"], hass_instance)
        r = self._run(
            ["--json", "search", "entity", "sensor.refine_search_probe"],
            hass_instance,
        )
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        # search/related returns either {} or a domain → ids mapping.
        assert isinstance(data, dict)

    def test_entity_expose_list(self, hass_instance):
        """expose_entity/list is a WS read that always returns a dict (may be empty)."""
        r = self._run(["--json", "entity", "expose", "list"], hass_instance)
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert isinstance(data, dict)

    def test_weather_list_filters_to_domain(self, hass_instance):
        """`weather list` returns a list (no weather entities expected → empty)."""
        r = self._run(["--json", "weather", "list"], hass_instance)
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert isinstance(data, list)
        assert all(s.get("entity_id", "").startswith("weather.") for s in data)

    def test_help_lists_new_groups(self, hass_instance):
        """The refine pass added these top-level groups — they must appear in --help."""
        r = self._run(["--help"], hass_instance)
        assert r.returncode == 0
        for grp in ("scene", "weather", "shopping-list", "todo", "lock", "alarm", "search"):
            assert grp in r.stdout, f"missing {grp!r} in --help output"

    # ─────────────────────── refine pass v2: voice & multi-modal (live)

    def test_help_lists_v2_groups(self, hass_instance):
        """Second refine pass added these groups — verify --help on a live boot."""
        r = self._run(["--help"], hass_instance)
        assert r.returncode == 0
        for grp in ("camera", "device-automation", "assist-satellite", "mobile-app", "media"):
            assert grp in r.stdout, f"missing {grp!r} in --help output"

    def test_media_browse_root_live(self, hass_instance):
        """`media browse` must return a dict from a live HA (root has children)."""
        r = self._run(["--json", "media", "browse"], hass_instance)
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        # root browse always returns a dict-shaped node
        assert isinstance(data, dict)

    def _skip_if_unknown_command(self, result, cmd_name):
        """Skip when the running HA build doesn't ship this WS command.

        Some WS endpoints (`conversation/agent/list`,
        `assist_pipeline/language/list`, `assist_pipeline/device/list`)
        only exist in newer HA versions. The CLI wiring is verified by
        the CliRunner tests; here we only assert success when the API
        endpoint actually exists.
        """
        if result.returncode != 0 and "unknown_command" in (result.stderr or ""):
            pytest.skip(
                f"{cmd_name} not registered in this HA build "
                "(expected on HA versions older than the WS command landed)"
            )

    def test_assist_languages_live(self, hass_instance):
        """assist_pipeline/language/list — skip on builds that don't ship it."""
        r = self._run(["--json", "assist", "languages"], hass_instance, check=False)
        self._skip_if_unknown_command(r, "assist_pipeline/language/list")
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert isinstance(data, (dict, list))

    def test_assist_satellites_live(self, hass_instance):
        """assist_pipeline/device/list — skip on builds that don't ship it."""
        r = self._run(["--json", "assist", "satellites"], hass_instance, check=False)
        self._skip_if_unknown_command(r, "assist_pipeline/device/list")
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert isinstance(data, list)

    def test_assist_agents_live(self, hass_instance):
        """conversation/agent/list — skip on builds that don't ship it."""
        r = self._run(["--json", "assist", "agents"], hass_instance, check=False)
        self._skip_if_unknown_command(r, "conversation/agent/list")
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert isinstance(data, (dict, list))

    # ───────────────────────────────── assist pipeline run (live where possible)

    def test_assist_run_live(self, hass_instance):
        """assist_pipeline/run against the real instance.

        This SKIPS here rather than passing, and that is the honest outcome:
        `assist_pipeline` requires `pyspeex-noise`, whose wheel does not build
        in this environment, so the e2e instance never loads the integration
        and the command comes back `unknown_command`. The transport is proven
        for real in `tests/test_ws_run_events.py` against a server that speaks
        HA's own framing; this test is what turns green on an instance that
        does have a pipeline.
        """
        r = self._run(
            ["--json", "assist", "run", "hello", "--end-stage", "intent", "--timeout", "30"],
            hass_instance,
            check=False,
        )
        self._skip_if_unknown_command(r, "assist_pipeline/run")
        if r.returncode != 0 and "pipeline-not-found" in (r.stderr or ""):
            pytest.skip("no Assist pipeline is configured on this instance")
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert data["start_stage"] == "intent"
        assert data["end_stage"] == "intent"
        assert "completed" in data

    def test_assist_run_refuses_a_reversed_stage_pair_without_a_server(self, hass_instance):
        """The stage-order check is local, so it answers on ANY build."""
        r = self._run(
            ["--json", "assist", "run", "hi", "--start-stage", "tts", "--end-stage", "intent"],
            hass_instance,
            check=False,
        )
        assert r.returncode != 0
        assert "comes before" in (r.stderr or "") + (r.stdout or "")

    def test_assist_run_refuses_stt_without_audio(self, hass_instance):
        r = self._run(
            ["--json", "assist", "run", "--start-stage", "stt"], hass_instance, check=False
        )
        assert r.returncode != 0
        assert "reads its input from audio" in (r.stderr or "") + (r.stdout or "")

    def test_assist_run_is_in_help(self, hass_instance):
        r = self._run(["assist", "--help"], hass_instance)
        assert r.returncode == 0
        assert "run" in r.stdout

    # ─────────────────────── refine pass v3: sysadmin & auth (live)

    def test_help_lists_v3_groups(self, hass_instance):
        """Third refine pass added these groups/subgroups — verify --help."""
        r = self._run(["--help"], hass_instance)
        assert r.returncode == 0
        for grp in ("category",):
            assert grp in r.stdout, f"missing {grp!r} in --help output"
        # system subgroups
        r = self._run(["system", "--help"], hass_instance)
        for sub in (
            "manifest",
            "analytics",
            "app-credentials",
            "issue",
            "usb-scan",
            "zha-permit-join",
            "hardware-info",
            "board-info",
            "cpu-info",
            "log",
        ):
            assert sub in r.stdout, f"missing system {sub!r}"
        # auth subgroups
        r = self._run(["auth", "--help"], hass_instance)
        for sub in ("me", "sign-path", "user"):
            assert sub in r.stdout, f"missing auth {sub!r}"
        # logger subgroups
        r = self._run(["logger", "--help"], hass_instance)
        for sub in ("info-ws", "level-get", "level-set"):
            assert sub in r.stdout, f"missing logger {sub!r}"

    def test_auth_me_live(self, hass_instance):
        """`auth me` returns the active user's record via WS auth/current_user."""
        r = self._run(["--json", "auth", "me"], hass_instance)
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert "id" in data and "name" in data

    def test_auth_sign_path_live(self, hass_instance):
        """`auth sign-path` returns a signed URL for a /api/... path."""
        r = self._run(["--json", "auth", "sign-path", "/api/", "--expires", "10"], hass_instance)
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        # HA returns either {"path": "..."} or the signed URL string.
        assert isinstance(data, dict) and ("path" in data or "url" in data)

    def test_auth_tokens_list_live(self, hass_instance):
        """`auth tokens list` returns the refresh tokens for the active user."""
        r = self._run(["--json", "auth", "tokens", "list"], hass_instance)
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert isinstance(data, list)
        # The token created in the test fixture must be in the list.
        assert any("id" in t for t in data)

    def test_logger_info_ws_live(self, hass_instance):
        """`logger info-ws` returns per-component levels."""
        r = self._run(["--json", "logger", "info-ws"], hass_instance, check=False)
        self._skip_if_unknown_command(r, "logger/log_info")
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        # Either a list of {domain, level} or a dict — accept either shape.
        assert isinstance(data, (list, dict))

    def test_system_manifest_list_live(self, hass_instance):
        """`system manifest list` returns metadata for every loaded integration."""
        r = self._run(["--json", "system", "manifest", "list"], hass_instance, check=False)
        self._skip_if_unknown_command(r, "manifest/list")
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        # manifest/list returns either dict-of-domain or list of manifests.
        assert isinstance(data, (dict, list))

    def test_system_log_errors_live(self, hass_instance):
        """`system log errors` returns the WARNING+ entries HA has logged."""
        # Inject a synthetic warning so the list is non-empty regardless of
        # whatever else has happened during the boot.
        self._run(
            ["system", "log", "write", "cli-refine-v3 probe", "--level", "warning"], hass_instance
        )
        r = self._run(["--json", "system", "log", "errors"], hass_instance, check=False)
        self._skip_if_unknown_command(r, "system_log_list")
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert isinstance(data, list)

    def test_system_analytics_get_live(self, hass_instance):
        """`system analytics get` returns preferences + onboarded flag."""
        r = self._run(["--json", "system", "analytics", "get"], hass_instance, check=False)
        self._skip_if_unknown_command(r, "analytics")
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert isinstance(data, dict)
        assert "preferences" in data or "onboarded" in data

    def test_category_list_live(self, hass_instance):
        """`category list automation` always returns a list (may be empty)."""
        r = self._run(["--json", "category", "list", "automation"], hass_instance, check=False)
        self._skip_if_unknown_command(r, "config/category_registry/list")
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert isinstance(data, list)

    # ─────────────────────── refine pass v4: entity-control shortcuts (live)

    def test_help_lists_v4_groups(self, hass_instance):
        """Refine pass v4 added 17 entity-control shortcut groups — verify --help."""
        r = self._run(["--help"], hass_instance)
        assert r.returncode == 0, r.stderr
        for grp in (
            "light",
            "media-player",
            "climate",
            "cover",
            "fan",
            "vacuum",
            "humidifier",
            "water-heater",
            "valve",
            "lawn-mower",
            "siren",
            "remote",
            "number",
            "select",
            "button",
            "text",
            "notify",
        ):
            assert grp in r.stdout, f"missing {grp!r} in root --help output"

        # Each group's own --help lists the expected key subcommands.
        expected = {
            "light": ("on", "off", "toggle"),
            "media-player": (
                "play",
                "pause",
                "stop",
                "next",
                "previous",
                "volume-set",
                "mute",
                "select-source",
                "play-media",
                "shuffle",
                "repeat",
                "turn-on",
                "turn-off",
                "join",
                "unjoin",
            ),
            "climate": (
                "set-temperature",
                "set-hvac-mode",
                "set-fan-mode",
                "set-preset",
                "set-humidity",
                "set-swing",
                "turn-on",
                "turn-off",
            ),
            "cover": (
                "open",
                "close",
                "stop",
                "toggle",
                "set-position",
                "set-tilt",
                "open-tilt",
                "close-tilt",
                "stop-tilt",
            ),
            "fan": (
                "turn-on",
                "turn-off",
                "toggle",
                "set-percentage",
                "set-preset",
                "set-direction",
                "oscillate",
                "increase",
                "decrease",
            ),
            "vacuum": (
                "start",
                "stop",
                "pause",
                "return-to-base",
                "locate",
                "clean-spot",
                "set-fan-speed",
                "send-command",
            ),
            "humidifier": ("turn-on", "turn-off", "toggle", "set-humidity", "set-mode"),
            "water-heater": (
                "turn-on",
                "turn-off",
                "set-temperature",
                "set-operation-mode",
                "set-away-mode",
            ),
            "valve": ("open", "close", "stop", "toggle", "set-position"),
            "lawn-mower": ("start", "pause", "dock"),
            "siren": ("on", "off", "toggle"),
            "remote": (
                "turn-on",
                "turn-off",
                "toggle",
                "send-command",
                "learn-command",
                "delete-command",
            ),
            "number": ("set",),
            "select": ("set", "next", "previous", "first", "last"),
            "button": ("press",),
            "text": ("set",),
            "notify": ("send",),
        }
        for grp, subs in expected.items():
            r = self._run([grp, "--help"], hass_instance)
            assert r.returncode == 0, f"{grp} --help failed: {r.stderr}"
            for sub in subs:
                assert sub in r.stdout, f"{grp}: missing subcommand {sub!r}"

    def test_v4_complex_command_help(self, hass_instance):
        """`light on --help` etc. must register all the typed flags."""
        # light on — the headline command, most flags
        r = self._run(["light", "on", "--help"], hass_instance)
        assert r.returncode == 0, r.stderr
        for flag in (
            "--brightness",
            "--brightness-pct",
            "--kelvin",
            "--rgb",
            "--effect",
            "--flash",
            "--transition",
        ):
            assert flag in r.stdout, f"light on missing {flag!r}"

        # climate set-temperature — multiple ranges
        r = self._run(["climate", "set-temperature", "--help"], hass_instance)
        assert r.returncode == 0, r.stderr
        for flag in ("--temperature", "--high", "--low", "--hvac-mode"):
            assert flag in r.stdout, f"climate set-temperature missing {flag!r}"

        # media-player play-media — three positional args + options
        r = self._run(["media-player", "play-media", "--help"], hass_instance)
        assert r.returncode == 0, r.stderr
        for tok in (
            "ENTITY_ID",
            "MEDIA_CONTENT_ID",
            "MEDIA_CONTENT_TYPE",
            "--enqueue",
            "--announce",
            "--extra",
        ):
            assert tok in r.stdout, f"media-player play-media missing {tok!r}"

        # remote send-command — repeatable command + repeat/delay options
        r = self._run(["remote", "send-command", "--help"], hass_instance)
        assert r.returncode == 0, r.stderr
        for flag in ("--command", "--device", "--num-repeats", "--delay-secs", "--hold-secs"):
            assert flag in r.stdout, f"remote send-command missing {flag!r}"

        # notify send — title/service/target/data
        r = self._run(["notify", "send", "--help"], hass_instance)
        assert r.returncode == 0, r.stderr
        for flag in ("--title", "--service", "--target", "--data"):
            assert flag in r.stdout, f"notify send missing {flag!r}"

    def test_v4_notify_send_persistent_live(self, hass_instance):
        """`notify send --service persistent_notification` is the one entity-
        control shortcut that always works on a stock HA (persistent_notification
        ships as a built-in notify service). Verify the bell-icon list picks it up.
        """
        marker = "cli-anything entity-control v4 probe"
        r = self._run(
            [
                "notify",
                "send",
                marker,
                "--title",
                "v4-probe",
                "--service",
                "persistent_notification",
            ],
            hass_instance,
            check=False,
        )
        # `notify.persistent_notification` only auto-registers when the notify
        # component is loaded. The minimal test fixture does not load notify:,
        # so the POST returns 400 ("service not in registry"). Skip cleanly —
        # CLI wiring is already proved by --help and the CliRunner suite.
        err_lc = (r.stderr or "").lower()
        if r.returncode != 0 and (
            "not found" in err_lc or "400" in err_lc or "service not found" in err_lc
        ):
            pytest.skip(
                "notify.persistent_notification not registered on this HA fixture",
            )
        assert r.returncode == 0, r.stderr

        # Confirm it landed in the persistent-notifications list.
        nlist = self._run(["--json", "notifications", "list"], hass_instance)
        assert nlist.returncode == 0, nlist.stderr
        data = json.loads(nlist.stdout)
        assert any(marker in (n.get("message", "") or "") for n in data), (
            f"persistent notification with marker {marker!r} not found in {data!r}"
        )

    def test_v4_number_set_dry_run_via_service(self, hass_instance):
        """The number/text/select/button/notify shortcuts don't have --dry-run;
        instead exercise the underlying `service call number set_value --dry-run`
        path through the global `service` group to verify the service registry
        is the same one the shortcut would target.
        """
        r = self._run(
            [
                "--json",
                "service",
                "call",
                "number",
                "set_value",
                "-T",
                "entity_id=number.does_not_exist",
                "-D",
                "value=42",
                "--dry-run",
            ],
            hass_instance,
        )
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert data["dry_run"] is True
        assert data["domain"] == "number"
        assert data["service"] == "set_value"

    # ─────────────────────────────── v7: script-engine (`action`) group

    def test_v7_action_run_live(self, hass_instance):
        """`action run` executes an ad-hoc sequence through HA's script engine."""
        r = self._run(
            [
                "--json",
                "action",
                "run",
                "--sequence",
                json.dumps(
                    [
                        {
                            "action": "persistent_notification.create",
                            "data": {
                                "title": "v7 probe",
                                "message": "cli-anything action run",
                                "notification_id": "cli_anything_action_run",
                            },
                        },
                    ]
                ),
            ],
            hass_instance,
        )
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        # HA returns the script run context (+ a null response for this seq).
        assert "context" in data
        assert data["context"].get("id")

        nlist = self._run(["--json", "notifications", "list"], hass_instance)
        assert nlist.returncode == 0, nlist.stderr
        notes = json.loads(nlist.stdout)
        assert any(n.get("notification_id") == "cli_anything_action_run" for n in notes), (
            f"notification not created by action run: {notes!r}"
        )

    def test_v7_action_run_service_shorthand_live(self, hass_instance):
        r = self._run(
            [
                "--json",
                "action",
                "run",
                "--service",
                "persistent_notification.create",
                "-d",
                "message=shorthand probe",
                "-d",
                "notification_id=cli_anything_action_shorthand",
            ],
            hass_instance,
        )
        assert r.returncode == 0, r.stderr
        assert "context" in json.loads(r.stdout)

    def test_v7_action_run_dry_run_live(self, hass_instance):
        r = self._run(
            [
                "--json",
                "action",
                "run",
                "--service",
                "light.turn_on",
                "-t",
                "entity_id=light.nope",
                "--dry-run",
            ],
            hass_instance,
        )
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert data["dry_run"] is True
        assert data["payload"]["sequence"][0]["action"] == "light.turn_on"

    def test_v7_action_validate_live(self, hass_instance):
        """Real `validate_config`: a good action block and a bogus one."""
        good = self._run(
            [
                "--json",
                "action",
                "validate",
                "--actions",
                json.dumps([{"action": "homeassistant.check_config"}]),
            ],
            hass_instance,
        )
        assert good.returncode == 0, good.stderr
        assert json.loads(good.stdout)["actions"]["valid"] is True

        bad = self._run(
            [
                "--json",
                "action",
                "validate",
                "--triggers",
                json.dumps([{"trigger": "not_a_real_trigger"}]),
            ],
            hass_instance,
        )
        assert bad.returncode == 0, bad.stderr
        result = json.loads(bad.stdout)["triggers"]
        assert result["valid"] is False
        assert result["error"]

    def test_v7_action_validate_automation_live(self, hass_instance, tmp_path):
        good_cfg = tmp_path / "good.json"
        good_cfg.write_text(
            json.dumps(
                {
                    "alias": "v7 probe",
                    "trigger": [{"trigger": "state", "entity_id": "sun.sun"}],
                    "action": [{"action": "homeassistant.check_config"}],
                }
            )
        )
        r = self._run(["--json", "action", "validate-automation", str(good_cfg)], hass_instance)
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert data["valid"] is True
        assert sorted(data["checked"]) == ["actions", "triggers"]

        bad_cfg = tmp_path / "bad.json"
        bad_cfg.write_text(
            json.dumps(
                {
                    "alias": "v7 broken",
                    "triggers": [{"trigger": "state", "entity_id": "sun.sun"}],
                    "actions": [{"action": "definitely.not_a_service", "data": []}],
                }
            )
        )
        bad = self._run(
            ["--json", "action", "validate-automation", str(bad_cfg)],
            hass_instance,
            check=False,
        )
        assert bad.returncode != 0, bad.stdout
        assert "invalid automation config" in (bad.stderr + bad.stdout).lower()

    def test_v7_action_test_condition_live(self, hass_instance):
        """Real `test_condition` — a template that is true, then one that is false."""
        true_cond = self._run(
            [
                "--json",
                "action",
                "test-condition",
                "--condition",
                json.dumps({"condition": "template", "value_template": "{{ 1 == 1 }}"}),
                "--exit-code",
            ],
            hass_instance,
        )
        assert true_cond.returncode == 0, true_cond.stderr
        assert json.loads(true_cond.stdout) == {"result": True}

        false_cond = self._run(
            [
                "--json",
                "action",
                "test-condition",
                "--condition",
                json.dumps({"condition": "template", "value_template": "{{ 1 == 2 }}"}),
                "--exit-code",
            ],
            hass_instance,
            check=False,
        )
        assert false_cond.returncode == 1
        assert json.loads(false_cond.stdout) == {"result": False}

    def test_v7_entity_source_live(self, hass_instance):
        r = self._run(["--json", "entity", "source"], hass_instance)
        assert r.returncode == 0, r.stderr
        sources = json.loads(r.stdout)
        assert isinstance(sources, dict)
        assert sources, "entity/source returned nothing on a live instance"
        assert all("domain" in v for v in sources.values())

        grouped = self._run(["--json", "entity", "source", "--by-integration"], hass_instance)
        assert grouped.returncode == 0, grouped.stderr
        by_int = json.loads(grouped.stdout)
        assert isinstance(by_int, dict)
        # Every entity in the flat map is accounted for exactly once.
        assert sum(len(v) for v in by_int.values()) == len(sources)

        # Single-entity lookup round-trips against the flat map.
        entity_id = sorted(sources)[0]
        one = self._run(["--json", "entity", "source", entity_id], hass_instance)
        assert one.returncode == 0, one.stderr
        detail = json.loads(one.stdout)
        assert detail["loaded"] is True
        assert detail["domain"] == sources[entity_id]["domain"]

    def test_v7_workflow_validate_then_save_automation(self, hass_instance, tmp_path):
        """Composability: validate → save → trigger → run its actions ad-hoc."""
        cfg = {
            "alias": "cli-anything v7 workflow",
            "triggers": [{"trigger": "event", "event_type": "cli_anything_v7"}],
            "conditions": [],
            "actions": [
                {
                    "action": "persistent_notification.create",
                    "data": {
                        "message": "v7 workflow fired",
                        "notification_id": "cli_anything_v7_workflow",
                    },
                }
            ],
        }
        cfg_file = tmp_path / "wf.json"
        cfg_file.write_text(json.dumps(cfg))

        pre = self._run(["--json", "action", "validate-automation", str(cfg_file)], hass_instance)
        assert pre.returncode == 0, pre.stderr
        assert json.loads(pre.stdout)["valid"] is True

        # The validated action block runs standalone through the script engine.
        ran = self._run(
            ["--json", "action", "run", "--sequence", json.dumps(cfg["actions"])],
            hass_instance,
        )
        assert ran.returncode == 0, ran.stderr

        notes = json.loads(self._run(["--json", "notifications", "list"], hass_instance).stdout)
        assert any(n.get("notification_id") == "cli_anything_v7_workflow" for n in notes)


class TestLiveScriptEngineCore:
    """Core-module level checks against the real script-engine WS commands."""

    def test_execute_script_returns_context(self, live_client):
        result = script_engine_core.execute_script(
            live_client,
            [
                {
                    "action": "persistent_notification.create",
                    "data": {"message": "core probe", "notification_id": "cli_anything_core_exec"},
                }
            ],
        )
        assert isinstance(result, dict)
        assert result.get("context", {}).get("id")

    def test_execute_script_with_variables(self, live_client):
        result = script_engine_core.execute_script(
            live_client,
            [
                {
                    "action": "persistent_notification.create",
                    "data": {"message": "{{ msg }}", "notification_id": "cli_anything_core_vars"},
                }
            ],
            variables={"msg": "rendered from a script variable"},
        )
        assert result.get("context", {}).get("id")

    def test_run_service_action(self, live_client):
        result = script_engine_core.run_service_action(
            live_client,
            "persistent_notification.create",
            data={"message": "helper probe", "notification_id": "cli_anything_core_helper"},
        )
        assert result.get("context", {}).get("id")

    def test_validate_config_good_and_bad(self, live_client):
        good = script_engine_core.validate_config(
            live_client, actions=[{"action": "homeassistant.check_config"}]
        )
        assert good["actions"]["valid"] is True
        bad = script_engine_core.validate_config(
            live_client, conditions=[{"condition": "not_a_condition"}]
        )
        assert bad["conditions"]["valid"] is False
        assert bad["conditions"]["error"]

    def test_validate_automation_config_legacy_keys(self, live_client):
        out = script_engine_core.validate_automation_config(
            live_client,
            {
                "trigger": [{"trigger": "event", "event_type": "x"}],
                "action": [{"action": "homeassistant.check_config"}],
            },
        )
        assert out["valid"] is True
        assert out["checked"] == ["actions", "triggers"]

    def test_validate_script_config(self, live_client):
        out = script_engine_core.validate_script_config(
            live_client,
            {"alias": "probe", "sequence": [{"action": "homeassistant.check_config"}]},
        )
        assert out["valid"] is True

    def test_condition_holds_template(self, live_client):
        assert (
            script_engine_core.condition_holds(
                live_client, {"condition": "template", "value_template": "{{ 2 > 1 }}"}
            )
            is True
        )
        assert (
            script_engine_core.condition_holds(
                live_client, {"condition": "template", "value_template": "{{ 2 < 1 }}"}
            )
            is False
        )

    def test_condition_with_variables(self, live_client):
        assert (
            script_engine_core.condition_holds(
                live_client,
                {"condition": "template", "value_template": "{{ limit > 5 }}"},
                variables={"limit": 10},
            )
            is True
        )

    def test_test_conditions_batch_is_error_tolerant(self, live_client):
        rows = script_engine_core.test_conditions(
            live_client,
            [
                {"condition": "template", "value_template": "{{ true }}"},
                {"condition": "totally_bogus"},
            ],
        )
        assert rows[0]["result"] is True and rows[0]["error"] is None
        assert rows[1]["result"] is None and rows[1]["error"]

    def test_entity_source_matches_live_states(self, live_client):
        sources = script_engine_core.entity_source(live_client)
        assert isinstance(sources, dict) and sources
        grouped = script_engine_core.sources_by_integration(live_client)
        assert sum(len(v) for v in grouped.values()) == len(sources)
        # persistent_notification is loaded by the test config.
        one = sorted(sources)[0]
        assert script_engine_core.entity_source_for(live_client, one) == sources[one]
        assert script_engine_core.entity_source_for(live_client, "light.ghost_xyz") is None


class TestLiveFrontendTemplateWs:
    """Live checks for the frontend/template-ws refine pass.

    These WS commands (`render_template`, `get_panels`, `frontend/*`,
    `integration/descriptions`, `sensor/*`, `subscribe_entities`) ship with
    every HA build the harness supports, so they are asserted, not probed.
    """

    def test_render_template_keeps_native_type(self, live_client):
        out = template_ws_core.render(live_client, "{{ 1 + 2 }}")
        assert out["result"] == 3, out
        assert isinstance(out["result"], int)

    def test_render_template_listeners_name_the_entity(self, live_client):
        out = template_ws_core.render(live_client, "{{ states('persistent_notification.x') }}")
        assert out["listeners"]["entities"] == ["persistent_notification.x"]

    def test_listeners_all_flag_for_full_scan(self, live_client):
        block = template_ws_core.listeners(live_client, "{{ states | count }}")
        assert block["all"] is True

    def test_depends_on_matches_listeners(self, live_client):
        tpl = "{{ states('sun.sun') }}"
        assert template_ws_core.depends_on(live_client, tpl, "sun.sun") is True
        assert template_ws_core.depends_on(live_client, tpl, "light.nope") is False

    def test_validate_reports_a_broken_template(self, live_client):
        out = template_ws_core.validate(live_client, "{{ 1 | no_such_filter }}")
        assert out["valid"] is False
        assert out["error"]

    def test_validate_accepts_a_good_template(self, live_client):
        assert template_ws_core.validate(live_client, "{{ now().year }}")["valid"] is True

    def test_panels_include_the_default_dashboard(self, live_client):
        rows = frontend_meta_core.list_panels(live_client)
        assert rows and all("url_path" in r for r in rows)
        assert "lovelace" in {r["url_path"] for r in rows}

    def test_get_panel_round_trip(self, live_client):
        one = frontend_meta_core.list_panels(live_client)[0]
        assert frontend_meta_core.get_panel(live_client, one["url_path"]) == one

    def test_get_panel_unknown_raises(self, live_client):
        with pytest.raises(ValueError):
            frontend_meta_core.get_panel(live_client, "no_such_panel_xyz")

    def test_frontend_version(self, live_client):
        assert frontend_meta_core.frontend_version(live_client).get("version")

    def test_translations_for_a_component(self, live_client):
        res = frontend_meta_core.translations(
            live_client, category="entity_component", integration="person"
        )
        assert isinstance(res, dict)

    def test_icons_category(self, live_client):
        assert isinstance(frontend_meta_core.icons(live_client, category="entity"), dict)

    def test_integration_catalog_has_core_entries(self, live_client):
        rows = frontend_meta_core.list_integrations(live_client)
        assert len(rows) > 100
        domains = {r["domain"] for r in rows}
        assert "hue" in domains
        assert frontend_meta_core.find_integration(live_client, "hue")["source"] == "core"

    def test_integration_catalog_config_flow_filter(self, live_client):
        rows = frontend_meta_core.list_integrations(live_client, config_flow_only=True)
        assert rows and all(r["config_flow"] for r in rows)

    def _skip_without_sensor_domain(self, exc):
        """`sensor/*` WS commands are registered by the sensor integration.

        A bare test config never loads it, so `unknown_command` here means
        "this HA has no sensors", not a harness bug.
        """
        if "unknown_command" in str(exc):
            pytest.skip("sensor integration not loaded in this HA config")
        raise exc

    def test_numeric_device_classes_include_temperature(self, live_client):
        try:
            classes = device_class_units_core.numeric_device_classes(live_client)
        except Exception as exc:  # noqa: BLE001
            self._skip_without_sensor_domain(exc)
        assert "temperature" in classes
        assert device_class_units_core.is_numeric_device_class(live_client, "temperature")

    def test_temperature_units_are_convertible(self, live_client):
        try:
            units = device_class_units_core.sensor_convertible_units(live_client, "temperature")
        except Exception as exc:  # noqa: BLE001
            self._skip_without_sensor_domain(exc)
        assert "°C" in units and "°F" in units
        assert device_class_units_core.can_convert_to(live_client, "temperature", "°F")
        assert not device_class_units_core.can_convert_to(live_client, "temperature", "kWh")

    def test_unknown_device_class_has_no_units(self, live_client):
        try:
            units = device_class_units_core.sensor_convertible_units(live_client, "bogus")
        except Exception as exc:  # noqa: BLE001
            self._skip_without_sensor_domain(exc)
        assert units == []

    def test_entities_snapshot_matches_rest_states(self, live_client):
        snap = state_stream_core.entities_snapshot(live_client, timeout_seconds=20)
        rest = {s["entity_id"] for s in states_core.list_states(live_client)}
        assert snap and set(snap) == rest

    def test_entities_snapshot_entity_filter(self, live_client):
        one = sorted({s["entity_id"] for s in states_core.list_states(live_client)})[0]
        snap = state_stream_core.entities_snapshot(
            live_client, entity_ids=[one], timeout_seconds=20
        )
        assert set(snap) == {one}


class TestCLIFrontendTemplateWsSubprocess(TestCLISubprocess):
    """The same surfaces through the installed CLI."""

    def test_help_lists_new_groups(self, hass_instance):
        r = self._run(["--help"], hass_instance)
        assert r.returncode == 0
        for grp in ("template-ws", "panel"):
            assert grp in r.stdout, f"missing {grp!r} in --help output"

    def test_template_ws_render_value_only(self, hass_instance):
        r = self._run(
            ["--json", "template-ws", "render", "{{ 6 * 7 }}", "--value-only"], hass_instance
        )
        assert json.loads(r.stdout) == 42

    def test_template_ws_listeners_entities_only(self, hass_instance):
        r = self._run(
            ["--json", "template-ws", "listeners", "{{ states('sun.sun') }}", "--entities-only"],
            hass_instance,
        )
        assert json.loads(r.stdout) == ["sun.sun"]

    def test_template_ws_uses_exit_code(self, hass_instance):
        ok = self._run(
            ["--json", "template-ws", "uses", "sun.sun", "{{ states('sun.sun') }}", "--exit-code"],
            hass_instance,
        )
        assert ok.returncode == 0
        bad = self._run(
            [
                "--json",
                "template-ws",
                "uses",
                "light.nope",
                "{{ states('sun.sun') }}",
                "--exit-code",
            ],
            hass_instance,
            check=False,
        )
        assert bad.returncode == 1

    def test_template_ws_validate_exit_code(self, hass_instance):
        r = self._run(
            ["--json", "template-ws", "validate", "{{ 1 | no_such_filter }}"],
            hass_instance,
            check=False,
        )
        assert r.returncode != 0

    def test_panel_list_and_get(self, hass_instance):
        rows = json.loads(self._run(["--json", "panel", "list"], hass_instance).stdout)
        assert rows
        one = rows[0]["url_path"]
        got = json.loads(self._run(["--json", "panel", "get", one], hass_instance).stdout)
        assert got["url_path"] == one

    def test_panel_dashboards_subset_of_list(self, hass_instance):
        all_paths = {
            r["url_path"]
            for r in json.loads(self._run(["--json", "panel", "list"], hass_instance).stdout)
        }
        dash = json.loads(self._run(["--json", "panel", "dashboards"], hass_instance).stdout)
        assert {d["url_path"] for d in dash} <= all_paths

    def test_frontend_version(self, hass_instance):
        r = self._run(["--json", "frontend", "version"], hass_instance)
        assert json.loads(r.stdout).get("version")

    def test_system_integrations_domains_only(self, hass_instance):
        domains = json.loads(
            self._run(["--json", "system", "integrations", "--domains-only"], hass_instance).stdout
        )
        # `hue` only appears once brand entries are unpacked (it lives under
        # the `philips` brand in HA's generated catalog).
        assert "hue" in domains
        assert "sun" in domains

    def test_entity_convertible_units_exit_code(self, hass_instance):
        good = self._run(
            [
                "--json",
                "entity",
                "convertible-units",
                "--device-class",
                "temperature",
                "--unit",
                "°F",
                "--exit-code",
            ],
            hass_instance,
            check=False,
        )
        self._skip_if_unknown_command(good, "sensor/device_class_convertible_units")
        assert good.returncode == 0
        bad = self._run(
            [
                "--json",
                "entity",
                "convertible-units",
                "--device-class",
                "temperature",
                "--unit",
                "kWh",
                "--exit-code",
            ],
            hass_instance,
            check=False,
        )
        assert bad.returncode == 1

    def test_state_stream_snapshot_ids_only(self, hass_instance):
        ids = json.loads(
            self._run(["--json", "state-stream", "snapshot", "--ids-only"], hass_instance).stdout
        )
        assert ids == sorted(ids) and ids


# ─────────────────────────────────────── fourth refine pass: live coverage


class TestRefineV4Live:
    """The three clusters added in the fourth refine pass, against a real HA.

    These boot the same throwaway instance every other live test uses. Each was
    ALSO exercised against a production 2026.8.1 instance while being written —
    which is where the measured findings in the module docstrings come from —
    but a finding that only exists in a transcript is not a test, so it is
    reproduced here.

    `_skip_if_unknown_command` covers HA builds older than a command: the
    target surface is 2022+, `labs` and the composite-split registry are 2026,
    and a skip is the honest answer on an older build.

    `validate_config`, `test_condition`, `execute_script`, `entity/source` and
    device-class units are NOT here — they landed on main as the `action`
    group, `entity source` and `entity convertible-units` while this was being
    written, and their own tests own them.
    """

    def _env(self, hass_instance):
        env = dict(os.environ)
        env["HASS_URL"] = hass_instance["url"]
        env["HASS_TOKEN"] = hass_instance["token"]
        return env

    def _run(self, args, hass_instance, check=True):
        return subprocess.run(
            CLI_BASE + args,
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            check=check,
            timeout=60,
        )

    def _skip_if_unknown_command(self, result, cmd_name):
        if result.returncode != 0 and "unknown_command" in (result.stderr or ""):
            pytest.skip(f"{cmd_name} not registered in this HA build")

    # ──────────────────────────────────────────────── A: target resolution

    def test_extract_from_target_reports_a_missing_label(self, hass_instance):
        """The half that matters: a label HA cannot resolve does NOTHING."""
        r = self._run(
            ["--json", "target", "extract", "--label-id", "definitely_not_a_label"],
            hass_instance,
            check=False,
        )
        self._skip_if_unknown_command(r, "extract_from_target")
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert data["missing_labels"] == ["definitely_not_a_label"]
        assert data["resolves_to_nothing"] is True

    def test_services_for_target(self, hass_instance):
        r = self._run(
            ["--json", "target", "services", "--entity-id", "sun.sun"],
            hass_instance,
            check=False,
        )
        self._skip_if_unknown_command(r, "get_services_for_target")
        assert r.returncode == 0, r.stderr
        assert isinstance(json.loads(r.stdout)["services"], list)

    def test_slugify_is_has_own(self, hass_instance):
        r = self._run(
            ["--json", "target", "slugify", "Living Room — Lamp #2"], hass_instance, check=False
        )
        self._skip_if_unknown_command(r, "slugify")
        assert r.returncode == 0, r.stderr
        assert json.loads(r.stdout)["slug"] == "living_room_lamp_2"

    # ────────────────────────────────────────────────── B: bytes in / out

    def test_file_upload_returns_a_file_id(self, hass_instance, tmp_path):
        """Proves the multipart path — the session sets Content-Type: json,
        and leaving that in place makes every upload a 400."""
        f = tmp_path / "probe.txt"
        f.write_text("cli-anything probe")
        r = self._run(["--json", "file", "upload", str(f)], hass_instance, check=False)
        if r.returncode != 0 and "404" in (r.stderr or ""):
            pytest.skip("file_upload not loaded in this HA build")
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert data["file_id"]
        print(f"\n  file_id: {data['file_id']}")

    def test_backup_download_requires_an_agent_id(self, hass_instance):
        """HA answers a missing agent_id with an EMPTY 400 — refuse first."""
        r = self._run(
            ["--json", "backup", "download", "nope", "/tmp/x.tar"], hass_instance, check=False
        )
        assert r.returncode != 0
        assert "--agent-id" in (r.stdout + r.stderr)

    def test_media_upload_refuses_a_non_media_content_type(self, hass_instance, tmp_path):
        """HA checks image/ video/ audio/ and logs the reason server-side only."""
        f = tmp_path / "notes.txt"
        f.write_text("x")
        r = self._run(
            ["--json", "media", "upload", str(f), "--target", "media-source://media_source/."],
            hass_instance,
            check=False,
        )
        assert r.returncode != 0
        assert "image/*" in (r.stdout + r.stderr)

    def test_tts_engine_languages_come_from_the_ws_command(self, hass_instance):
        """The entity attributes report [] while HA has the real list."""
        r = self._run(["--json", "tts", "list"], hass_instance, check=False)
        self._skip_if_unknown_command(r, "tts/engine/list")
        assert r.returncode == 0, r.stderr
        rows = json.loads(r.stdout)
        if not rows:
            pytest.skip("no tts.* entities on this instance")
        assert all("languages_from" in row for row in rows)

    def test_intent_handle_runs_an_intent_without_the_sentence_parser(self, hass_instance):
        r = self._run(
            ["--json", "intent", "handle", "HassGetState", "--slot", "name=sun"],
            hass_instance,
            check=False,
        )
        if r.returncode != 0 and "404" in (r.stderr or ""):
            pytest.skip("intent component not loaded in this HA build")
        assert r.returncode == 0, r.stderr
        assert "response_type" in json.loads(r.stdout)

    # ───────────────────────────────────────────────── D: preferences

    def test_labs_list(self, hass_instance):
        r = self._run(["--json", "labs", "list"], hass_instance, check=False)
        self._skip_if_unknown_command(r, "labs/list")
        assert r.returncode == 0, r.stderr
        assert isinstance(json.loads(r.stdout), list)

    def test_recorder_entity_options_explains_an_empty_history(self, hass_instance):
        r = self._run(["--json", "prefs", "recorded", "sun.sun"], hass_instance, check=False)
        self._skip_if_unknown_command(r, "recorder/entity_options/get")
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert "is_recorded" in data
        assert data["explains_empty_history"] is (data["is_recorded"] is False)

    def test_prefs_entity_naming_reads_without_prompting(self, hass_instance):
        """A read that prompts is how a command gets a reputation for being
        dangerous; there is no --yes on this path and it must still succeed."""
        r = self._run(["--json", "prefs", "entity-naming"], hass_instance, check=False)
        self._skip_if_unknown_command(r, "config/entity_registry/settings/get")
        assert r.returncode == 0, r.stderr
        assert "is_default" in json.loads(r.stdout)

    def test_device_links_splits(self, hass_instance):
        r = self._run(["--json", "device-links", "splits"], hass_instance, check=False)
        self._skip_if_unknown_command(r, "config/device_registry/list_composite_splits")
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert "member_of" in data
        # Every split id must be reachable from the reverse index — looking a
        # device up by its own id in `splits` can NEVER match, which is the bug
        # the first version of this had.
        for composite_id, info in (data["splits"] or {}).items():
            for split_id in info.get("split_ids") or []:
                assert data["member_of"].get(split_id) == composite_id


class TestRefineV5Live:
    """The v1.50.0 clusters against a real HA: core config, voice, discovery.

    The throwaway instance these boot on is DELIBERATELY minimal — its
    `configuration.yaml` loads `api`, `auth`, `history`, `logbook`,
    `conversation`, `media_source`, `automation`, `script` and nothing else. It
    therefore does NOT load the `config` integration, and `config` is what
    registers `config/core/update`, `config/core/detect`,
    `config_entries/*` and `POST /api/config/core/check_config`. Nor does it
    load `tts`, `stt`, `wake_word` or `lovelace`.

    That is not a gap in these tests, it is the condition every one of these
    commands meets on a stripped-down instance, so each is written to prove one
    of two things: that it works, or that it degrades to a named skip instead
    of a traceback. The commands that need no integration at all — the
    `/api/config` read, the whole of dry-run validation, the client-side
    guards, and `conversation/prepare` — are asserted properly.
    """

    def _env(self, hass_instance):
        env = dict(os.environ)
        env["HASS_URL"] = hass_instance["url"]
        env["HASS_TOKEN"] = hass_instance["token"]
        return env

    def _run(self, args, hass_instance, check=True):
        return subprocess.run(
            CLI_BASE + args,
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            check=check,
            timeout=60,
        )

    def _skip_if_absent(self, result, what):
        """Skip when the integration behind a command is not loaded here.

        A missing WS command answers `unknown_command`; a missing REST view is
        a 404. Both mean "this integration is not set up", which is a real
        state on a real instance and must not look like a crash.
        """
        blob = (result.stderr or "") + (result.stdout or "")
        if result.returncode != 0 and ("unknown_command" in blob or "-> 404" in blob):
            pytest.skip(f"{what} is not available on this HA (integration not loaded)")

    # ────────────────────────────────────────────── A: the instance's own config

    def test_core_config_returns_the_settable_keys_only(self, hass_instance):
        """These are the twelve keys `set-config` can write, and no others."""
        r = self._run(["--json", "system", "core-config"], hass_instance)
        data = json.loads(r.stdout)
        assert set(data) == set(core_config_core.UPDATABLE)
        assert "components" not in data

    def test_core_config_agrees_with_the_yaml_the_instance_booted_with(self, hass_instance):
        """conftest writes latitude 52.3676 / Etc/UTC into configuration.yaml."""
        data = json.loads(self._run(["--json", "system", "core-config"], hass_instance).stdout)
        assert round(float(data["latitude"]), 3) == 52.368
        assert data["time_zone"] == "Etc/UTC"

    def test_set_config_dry_run_writes_nothing_and_reports_the_change(self, hass_instance):
        """The dry run needs no `config` integration — it only reads and diffs."""
        r = self._run(
            ["--json", "system", "set-config", "--time-zone", "Europe/London"], hass_instance
        )
        data = json.loads(r.stdout)
        assert data["applied"] is False
        assert data["changes"] == [{"key": "time_zone", "from": "Etc/UTC", "to": "Europe/London"}]
        # And the instance really did not move.
        after = json.loads(self._run(["--json", "system", "core-config"], hass_instance).stdout)
        assert after["time_zone"] == "Etc/UTC"

    def test_set_config_dry_run_detects_a_no_op(self, hass_instance):
        r = self._run(["--json", "system", "set-config", "--time-zone", "Etc/UTC"], hass_instance)
        data = json.loads(r.stdout)
        assert data["no_op"] is True and data["changes"] == []

    def test_set_config_refuses_an_impossible_coordinate_before_any_call(self, hass_instance):
        r = self._run(
            ["--json", "system", "set-config", "--latitude", "200", "--apply"],
            hass_instance,
            check=False,
        )
        assert r.returncode == 1
        assert "must be between" in r.stderr

    def test_set_config_apply_round_trip(self, hass_instance):
        """A real write, then put it back. Needs the `config` integration.

        Elevation is chosen deliberately: it is an integer with no dependent
        entity in this instance, so a failure to restore cannot silently break
        another test the way a time-zone change would.
        """
        before = json.loads(self._run(["--json", "system", "core-config"], hass_instance).stdout)
        r = self._run(
            ["--json", "system", "set-config", "--elevation", "123", "--apply"],
            hass_instance,
            check=False,
        )
        self._skip_if_absent(r, "config/core/update")
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert data["applied"] is True
        assert data["effective"] == [
            {"key": "elevation", "requested": 123, "actual": 123, "took": True}
        ]
        restore = self._run(
            [
                "--json",
                "system",
                "set-config",
                "--elevation",
                str(before["elevation"] or 0),
                "--apply",
            ],
            hass_instance,
            check=False,
        )
        assert restore.returncode == 0, restore.stderr

    def test_detect_location_degrades_to_a_named_answer(self, hass_instance):
        """Geo-IP from a CI runner may fail; `{}` is a result, not an error."""
        r = self._run(["--json", "system", "detect-location"], hass_instance, check=False)
        self._skip_if_absent(r, "config/core/detect")
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert data["detected"] in (True, False)

    def test_check_config_direct(self, hass_instance):
        r = self._run(["--json", "system", "check-config", "--direct"], hass_instance, check=False)
        self._skip_if_absent(r, "POST /api/config/core/check_config")
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert data["valid"] is True  # the instance booted, so its YAML is fine
        assert data["source"].endswith("/api/config/core/check_config")

    # ─────────────────────────────────────────────────────────── B: voice stack

    def test_assist_prepare_against_the_real_conversation_agent(self, hass_instance):
        """`conversation` IS loaded here, so this is a real warm-up, not a skip."""
        r = self._run(
            ["--json", "assist", "prepare", "--language", "en"], hass_instance, check=False
        )
        self._skip_if_absent(r, "conversation/prepare")
        assert r.returncode == 0, r.stderr
        assert json.loads(r.stdout)["prepared"] is True

    def test_wake_words_refuses_a_satellite_entity_without_touching_the_wire(self, hass_instance):
        """The mistake this guard exists for — wake words are CONFIGURED on the
        satellite and OFFERED by the detection engine, and HA's own answer is a
        voluptuous error about a schema."""
        r = self._run(
            ["--json", "assist", "wake-words", "assist_satellite.kitchen"],
            hass_instance,
            check=False,
        )
        assert r.returncode == 1
        assert "assist-satellite config" in r.stderr

    def test_tts_voices_needs_a_language_and_says_so(self, hass_instance):
        r = self._run(["--json", "tts", "voices", "tts.piper"], hass_instance, check=False)
        assert r.returncode != 0
        assert "--language" in (r.stderr + r.stdout)

    def test_stt_engines_is_empty_or_absent_but_never_a_traceback(self, hass_instance):
        r = self._run(["--json", "assist", "stt-engines"], hass_instance, check=False)
        self._skip_if_absent(r, "stt/engine/list")
        assert r.returncode == 0, r.stderr
        assert isinstance(json.loads(r.stdout), list)

    # ──────────────────────────────────────────── C: flows HA starts by itself

    def test_config_flow_progress_is_grouped_by_what_it_means(self, hass_instance):
        r = self._run(["--json", "config-flow", "progress"], hass_instance, check=False)
        self._skip_if_absent(r, "config_entries/flow/progress")
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert data["broken"] == len(data["reauth"])
        assert data["total"] == len(data["reauth"]) + len(data["reconfigure"]) + len(
            data["discovered"]
        )

    def test_config_flow_handlers_lists_setup_capable_domains(self, hass_instance):
        r = self._run(["--json", "config-flow", "handlers"], hass_instance, check=False)
        self._skip_if_absent(r, "config/config_entries/flow_handlers")
        assert r.returncode == 0, r.stderr
        handlers = json.loads(r.stdout)
        assert isinstance(handlers, list) and handlers
        # The catalogue is what `config-flow init` draws from.
        assert "mqtt" in handlers

    def test_config_flow_handlers_helper_filter_is_a_subset(self, hass_instance):
        every = self._run(["--json", "config-flow", "handlers"], hass_instance, check=False)
        self._skip_if_absent(every, "config/config_entries/flow_handlers")
        helpers = self._run(
            ["--json", "config-flow", "handlers", "--type", "helper"], hass_instance, check=False
        )
        assert helpers.returncode == 0, helpers.stderr
        assert set(json.loads(helpers.stdout)) <= set(json.loads(every.stdout))

    def test_ignore_refuses_a_flow_id_that_is_not_in_progress(self, hass_instance):
        r = self._run(
            ["--json", "config-flow", "ignore", "not-a-flow", "--title", "x", "--yes"],
            hass_instance,
            check=False,
        )
        self._skip_if_absent(r, "config_entries/ignore_flow")
        assert r.returncode == 1
        assert r.stderr.strip()

    def test_config_entry_get_direct_on_a_missing_entry_is_an_error_not_empty(self, hass_instance):
        r = self._run(
            ["--json", "config-entry", "get", "nope", "--direct"], hass_instance, check=False
        )
        self._skip_if_absent(r, "config_entries/get_single")
        assert r.returncode == 1
        assert r.stderr.strip()


class TestRefineV6Live:
    """v1.50.0's own clusters against a real HA: ping, cloud, credential admin.

    THE CLOUD COMMANDS CANNOT BE PROVEN HERE, AND SAY SO
        `cloud` needs the `cloud` integration, which depends on
        `assist_pipeline`, which needs a `pyspeex-noise` wheel that does not
        build in this environment — so the throwaway instance cannot load it
        even if `cloud:` is added to its `configuration.yaml`. Every cloud
        command below therefore asserts the SKIP path: it must degrade to a
        named `unknown_command` rather than a traceback, which is also exactly
        what an instance without a Nabu Casa account does. The payloads
        themselves are pinned in `tests/test_cloud.py` against `FakeClient`.

    The rest is proven properly: `system ping` needs no integration at all
    (`ping` is a core websocket command), and the credential admin commands
    need only `auth`, which every instance loads.
    """

    def _env(self, hass_instance):
        env = dict(os.environ)
        env["HASS_URL"] = hass_instance["url"]
        env["HASS_TOKEN"] = hass_instance["token"]
        return env

    def _run(self, args, hass_instance, check=True):
        return subprocess.run(
            CLI_BASE + args,
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            check=check,
            timeout=60,
        )

    def _skip_if_absent(self, result, what):
        blob = (result.stderr or "") + (result.stdout or "")
        if result.returncode != 0 and ("unknown_command" in blob or "-> 404" in blob):
            pytest.skip(f"{what} is not available on this HA (integration not loaded)")

    # ────────────────────────────────────────────────────────── websocket ping

    def test_ping_round_trips_the_websocket(self, hass_instance):
        r = self._run(["--json", "system", "ping"], hass_instance)
        data = json.loads(r.stdout)
        assert data["ok"] is True
        assert data["count"] == 1
        assert data["latency_ms"] > 0
        # A local round trip is milliseconds; anything near the 30s client
        # timeout would mean `pong` was being matched by falling back to a
        # timeout rather than by being received.
        assert data["latency_ms"] < 5000

    def test_ping_does_not_hang_waiting_for_a_result_message(self, hass_instance):
        """`ping` answers `pong`, never `result`.

        Routed through `ws_call` this command would match nothing and fail
        only after the FULL client timeout. Pinning the wall-clock is the only
        way to catch a regression back to `ws_call("ping")`, because that path
        eventually raises rather than returning a wrong answer.
        """
        started = time.monotonic()
        self._run(["--json", "system", "ping"], hass_instance)
        assert time.monotonic() - started < 20

    def test_ping_count_reports_the_spread(self, hass_instance):
        r = self._run(["--json", "system", "ping", "--count", "3"], hass_instance)
        data = json.loads(r.stdout)
        assert len(data["samples_ms"]) == 3
        assert data["min_ms"] <= data["avg_ms"] <= data["max_ms"]
        assert data["latency_ms"] is None

    def test_ping_count_zero_is_refused_client_side(self, hass_instance):
        r = self._run(["--json", "system", "ping", "--count", "0"], hass_instance, check=False)
        assert r.returncode == 1
        assert "at least 1" in r.stderr

    def test_ping_and_rest_status_agree_on_a_healthy_instance(self, hass_instance):
        """Both transports up is the state that makes every command usable."""
        rest = self._run(["--json", "system", "info"], hass_instance)
        ws = self._run(["--json", "system", "ping"], hass_instance)
        assert "message" in json.loads(rest.stdout)
        assert json.loads(ws.stdout)["ok"] is True

    def test_ping_against_a_dead_port_is_a_named_error(self, hass_instance):
        env = self._env(hass_instance)
        env["HASS_URL"] = "http://127.0.0.1:1"
        r = subprocess.run(
            CLI_BASE + ["--json", "system", "ping"],
            capture_output=True,
            text=True,
            env=env,
            check=False,
            timeout=60,
        )
        assert r.returncode == 1
        assert r.stderr.strip()
        assert "Traceback" not in r.stderr

    # ─────────────────────────────────────────────── detect-location degrading

    def test_detect_location_never_raises_on_a_failed_lookup(self, hass_instance):
        """The lookup may return `{}` OR blow up server-side; both are
        'not detected', and neither is a crash."""
        r = self._run(["--json", "system", "detect-location"], hass_instance, check=False)
        self._skip_if_absent(r, "config/core/detect")
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert data["detected"] in (True, False)
        assert data["lookup_failed"] in (True, False)
        if data["lookup_failed"]:
            assert data["detected"] is False
            assert data["error"]

    # ───────────────────────────────────────────── owner-only credential admin

    def _make_user(self, hass_instance, name, username):
        created = self._run(["--json", "auth", "user", "create", name], hass_instance)
        user_id = json.loads(created.stdout)["user"]["id"]
        self._run(
            [
                "--json",
                "auth",
                "user",
                "credential-create",
                user_id,
                username,
                "--password",
                "initial-password-1",
            ],
            hass_instance,
        )
        return user_id

    def test_reset_password_on_a_real_user(self, hass_instance):
        user_id = self._make_user(hass_instance, "CLI Reset Target", "cli_reset_target")
        r = self._run(
            [
                "--json",
                "auth",
                "user",
                "reset-password",
                user_id,
                "--password",
                "a-different-password-2",
            ],
            hass_instance,
            check=False,
        )
        self._skip_if_absent(r, "config/auth_provider/homeassistant/admin_change_password")
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert data["applied"] is True
        assert data["user_id"] == user_id

    def test_reset_password_needs_no_current_password(self, hass_instance):
        """The whole point: this works for a user who has forgotten theirs."""
        user_id = self._make_user(hass_instance, "CLI Forgot", "cli_forgot")
        r = self._run(
            ["--json", "auth", "user", "reset-password", user_id, "--password", "brand-new-3"],
            hass_instance,
            check=False,
        )
        self._skip_if_absent(r, "config/auth_provider/homeassistant/admin_change_password")
        assert r.returncode == 0, r.stderr

    def test_rename_login_on_a_real_user(self, hass_instance):
        user_id = self._make_user(hass_instance, "CLI Rename Target", "cli_rename_before")
        r = self._run(
            ["--json", "auth", "user", "rename-login", user_id, "cli_rename_after", "--yes"],
            hass_instance,
            check=False,
        )
        self._skip_if_absent(r, "config/auth_provider/homeassistant/admin_change_username")
        assert r.returncode == 0, r.stderr
        assert json.loads(r.stdout)["username"] == "cli_rename_after"

    def test_reset_password_on_a_user_without_credentials_is_named(self, hass_instance):
        """A user created with no login has nothing to change — say which."""
        created = self._run(
            ["--json", "auth", "user", "create", "CLI No Credential"], hass_instance
        )
        user_id = json.loads(created.stdout)["user"]["id"]
        r = self._run(
            ["--json", "auth", "user", "reset-password", user_id, "--password", "x"],
            hass_instance,
            check=False,
        )
        self._skip_if_absent(r, "config/auth_provider/homeassistant/admin_change_password")
        assert r.returncode == 1
        assert "credential" in r.stderr.lower()
        assert "Traceback" not in r.stderr

    def test_reset_password_on_a_missing_user_names_the_lookup(self, hass_instance):
        r = self._run(
            ["--json", "auth", "user", "reset-password", "not-a-real-user-id", "--password", "x"],
            hass_instance,
            check=False,
        )
        self._skip_if_absent(r, "config/auth_provider/homeassistant/admin_change_password")
        assert r.returncode == 1
        assert "user list" in r.stderr
        assert "Traceback" not in r.stderr

    def test_empty_password_is_refused_before_the_wire(self, hass_instance):
        r = self._run(
            ["--json", "auth", "user", "reset-password", "someone", "--password", ""],
            hass_instance,
            check=False,
        )
        assert r.returncode == 1
        assert "non-empty" in r.stderr

    # ───────────────────────────────────────────────────────────────── cloud

    @pytest.mark.parametrize(
        "args",
        [
            ["cloud", "status"],
            ["cloud", "subscription"],
            ["cloud", "tts-voices"],
            ["cloud", "alexa", "entities"],
            ["cloud", "google", "entities"],
        ],
    )
    def test_cloud_reads_degrade_to_a_named_skip(self, hass_instance, args):
        r = self._run(["--json"] + args, hass_instance, check=False)
        self._skip_if_absent(r, " ".join(args))
        # If the integration IS loaded, the answer must still be well-formed.
        assert r.returncode == 0, r.stderr
        assert isinstance(json.loads(r.stdout), dict)

    def test_cloud_write_without_the_integration_is_not_a_traceback(self, hass_instance):
        r = self._run(["--json", "cloud", "alexa", "sync"], hass_instance, check=False)
        assert "Traceback" not in r.stderr
        self._skip_if_absent(r, "cloud/alexa/sync")

    def test_cloud_set_prefs_with_no_flags_never_reaches_the_wire(self, hass_instance):
        """Refused client-side, so it fails the same way with or without cloud."""
        r = self._run(["--json", "cloud", "set-prefs"], hass_instance, check=False)
        assert r.returncode == 1
        assert "Nothing to update" in r.stderr

    def test_cloud_remove_data_dry_run_is_offline(self, hass_instance):
        """The dry run must not send anything — it answers without the integration."""
        r = self._run(["--json", "cloud", "remove-data"], hass_instance, check=False)
        assert r.returncode == 0, r.stderr
        assert json.loads(r.stdout)["applied"] is False

    def test_cloud_entity_id_guard_is_client_side(self, hass_instance):
        r = self._run(
            ["--json", "cloud", "alexa", "entity", "notanentity"], hass_instance, check=False
        )
        assert r.returncode == 1
        assert "Not an entity_id" in r.stderr


class TestThreadLive:
    """The `thread` group against a live boot (v1.50.0).

    The e2e instance does NOT load the `thread` integration: it needs
    `zeroconf`, `python-otbr-api` and `pyroute2`, none of which are harness
    dependencies. That is exactly the state most of these tests are for — a
    real instance where the integration is absent, where a READ must still be
    a well-formed answer and a WRITE must be a sentence rather than a
    traceback. Where the integration IS loaded (a real installation with a
    border router), `_skip_if_absent` steps aside and the success shape is
    asserted instead.

    The wire behaviours these commands wrap were measured on a 2025.1.4 booted
    WITH `thread:` and the three requirements installed; those measurements
    are pinned by `tests/test_thread_network.py` against `FakeClient`.
    """

    def _env(self, hass_instance):
        env = dict(os.environ)
        env["HASS_URL"] = hass_instance["url"]
        env["HASS_TOKEN"] = hass_instance["token"]
        return env

    def _run(self, args, hass_instance, check=False):
        return subprocess.run(
            CLI_BASE + args,
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            check=check,
            timeout=60,
        )

    def _thread_loaded(self, hass_instance) -> bool:
        r = self._run(["--json", "thread", "datasets"], hass_instance)
        return r.returncode == 0 and json.loads(r.stdout).get("available") is True

    def test_the_group_is_registered_on_a_live_boot(self, hass_instance):
        """Commands defined after the `__main__` guard never register."""
        r = self._run(["--help"], hass_instance)
        assert r.returncode == 0
        assert "thread" in r.stdout
        sub = self._run(["thread", "--help"], hass_instance)
        assert sub.returncode == 0
        for name in ("datasets", "dataset", "decode", "add-dataset", "audit", "otbr"):
            assert name in sub.stdout, f"missing {name!r}"

    def test_datasets_is_an_answer_with_or_without_the_integration(self, hass_instance):
        r = self._run(["--json", "thread", "datasets"], hass_instance)
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert set(data) >= {"available", "datasets", "count", "preferred", "note"}
        if not data["available"]:
            assert data["datasets"] == []
            assert "not set up" in data["note"]

    def test_otbr_info_is_an_answer_without_a_border_router(self, hass_instance):
        r = self._run(["--json", "thread", "otbr", "info"], hass_instance)
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert isinstance(data["routers"], list)

    def test_audit_is_read_only_and_never_crashes(self, hass_instance):
        r = self._run(["--json", "thread", "audit"], hass_instance)
        assert r.returncode == 0, r.stderr
        assert "Traceback" not in r.stderr
        assert "available" in json.loads(r.stdout)

    def test_decode_needs_no_integration_at_all(self, hass_instance):
        """A local decode of a credential: it must not touch the network."""
        tlv = (
            "0e080000000000010000000300000f35060004001fffe002081111111122222222"
            "0708fd33333333444444051000112233445566778899aabbccddeeff030a4861726e6573734e6574"
            "010212340410445f2b5ca6f2a93a55ce570a70efeecb0c0402a0f7f8"
        )
        r = self._run(["--json", "thread", "decode", tlv], hass_instance)
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert data["network_name"] == "HarnessNet"
        assert data["channel"] == 15
        assert data["insecure_default_network_key"] is True
        assert "00112233445566778899aabbccddeeff" not in r.stdout

    def test_decode_reveal_prints_the_key_when_asked(self, hass_instance):
        r = self._run(
            [
                "--json",
                "thread",
                "decode",
                "0e080000000000010000051000112233445566778899aabbccddeeff",
                "--reveal",
            ],
            hass_instance,
        )
        assert r.returncode == 0, r.stderr
        assert "00112233445566778899aabbccddeeff" in r.stdout

    def test_a_malformed_tlv_is_a_sentence_not_a_traceback(self, hass_instance):
        r = self._run(["--json", "thread", "decode", "zzzz"], hass_instance)
        assert r.returncode == 1
        assert "not valid hex" in r.stderr
        assert "Traceback" not in r.stderr

    def test_a_write_without_the_integration_names_the_remedy(self, hass_instance):
        r = self._run(["--json", "thread", "set-preferred", "01ABC", "--apply"], hass_instance)
        assert "Traceback" not in r.stderr
        if self._thread_loaded(hass_instance):
            assert "No Thread dataset with id" in r.stderr
        else:
            assert r.returncode == 1
            assert "not set up" in r.stderr

    def test_an_out_of_band_channel_never_reaches_the_wire(self, hass_instance):
        r = self._run(["--json", "thread", "otbr", "set-channel", "aabb", "30"], hass_instance)
        assert r.returncode == 1
        assert "between 11 and 26" in r.stderr

    def test_create_network_dry_run_does_not_prompt_or_send(self, hass_instance):
        """A dry run has to be safe to run blind, including with no tty."""
        r = self._run(["--json", "thread", "otbr", "create-network", "aabb"], hass_instance)
        assert "Traceback" not in r.stderr
        # Without an OTBR the address cannot resolve; with one, it is a dry run.
        if r.returncode == 0:
            assert json.loads(r.stdout)["applied"] is False
        else:
            assert "border router" in r.stderr

    def test_a_subcommand_timeout_is_not_eaten_by_the_root_option(self, hass_instance):
        """Regression: the argv hoister used to hand `--timeout` to the root."""
        r = self._run(["--json", "thread", "routers", "--timeout", "1.5"], hass_instance)
        assert "not a valid integer" not in (r.stderr or "")
        assert r.returncode == 0, r.stderr
        assert json.loads(r.stdout)["timeout"] == 1.5


class TestMediaProxyLive:
    """The media-proxy refine pass against a real Home Assistant.

    WHAT CAN AND CANNOT BE PROVEN HERE, STATED PLAINLY
        The throwaway instance loads no camera, image or media_player
        platform, so there is no entity whose bytes could be fetched. What IS
        proven for real:

        * `camera proxy-url --signed` is a genuine round trip. `auth/sign_path`
          is a CORE websocket command, available on every instance regardless
          of which integrations are configured, so the signature this returns
          is one HA actually minted.
        * Every client-side refusal (a lone `--width`, a sub-floor
          `--interval`, a timeout too short for the frames asked for, half a
          browse-media pair, the wrong domain) never reaches the wire, and
          arrives as a sentence with no traceback.
        * A request for an entity that does not exist comes back as the
          NAMED 404, not a bare status.

        The framing itself — the two incompatible boundaries and the
        deliberate duplicate frames — is proven against HA's own stream writer
        over a real socket in `tests/test_media_proxy_stream.py`, which is a
        stronger test than this file could run without a camera platform.
    """

    def _env(self, hass_instance):
        env = dict(os.environ)
        env["HASS_URL"] = hass_instance["url"]
        env["HASS_TOKEN"] = hass_instance["token"]
        return env

    def _run(self, args, hass_instance, check=False):
        return subprocess.run(
            CLI_BASE + args,
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            check=check,
            timeout=60,
        )

    # ───────────────────────────────────────────────── a real signed URL

    def test_signed_camera_proxy_url_is_minted_by_home_assistant(self, hass_instance):
        r = self._run(["--json", "camera", "proxy-url", "camera.front"], hass_instance)
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert data["signed"] is True
        assert data["path"].startswith("/api/camera_proxy/camera.front")
        # HA appends its own signature parameter; the client does not fabricate it.
        assert "authSig=" in data["path"]
        assert data["url"].startswith(hass_instance["url"])

    def test_unsigned_camera_proxy_url_makes_no_call(self, hass_instance):
        r = self._run(
            ["--json", "camera", "proxy-url", "camera.front", "--unsigned"], hass_instance
        )
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert data["signed"] is False
        assert "authSig=" not in data["path"]
        assert data["expires"] is None

    def test_signed_stream_url_points_at_the_stream_view(self, hass_instance):
        r = self._run(["--json", "camera", "proxy-url", "camera.front", "--stream"], hass_instance)
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert data["path"].startswith("/api/camera_proxy_stream/camera.front")
        assert data["stream"] is True

    # ─────────────────────────────────────────── a missing entity is named

    def test_snapshot_of_a_missing_camera_is_a_named_404(self, hass_instance, tmp_path):
        dest = tmp_path / "nope.jpg"
        r = self._run(
            ["--json", "camera", "snapshot", "camera.does_not_exist", str(dest)], hass_instance
        )
        assert r.returncode == 1
        assert "Traceback" not in r.stderr
        assert "no such camera entity" in r.stderr
        # Nothing is written when the fetch fails.
        assert not dest.exists()

    def test_artwork_of_a_missing_player_does_not_traceback(self, hass_instance, tmp_path):
        r = self._run(
            [
                "--json",
                "media-player",
                "artwork",
                "media_player.does_not_exist",
                str(tmp_path / "a.jpg"),
            ],
            hass_instance,
        )
        assert r.returncode == 1
        assert "Traceback" not in r.stderr
        assert not (tmp_path / "a.jpg").exists()

    # ────────────────────────────────── refusals that never reach the wire

    @pytest.mark.parametrize(
        "args,needle",
        [
            (["camera", "snapshot", "camera.x", "OUT", "--width", "640"], "must be given together"),
            (["camera", "capture", "camera.x", "OUT", "--interval", "0.1"], "interval must be >="),
            (
                [
                    "camera",
                    "capture",
                    "camera.x",
                    "OUT",
                    "--frames",
                    "50",
                    "--interval",
                    "1.0",
                    "--timeout",
                    "2",
                ],
                "cannot capture",
            ),
            (["camera", "capture", "camera.x", "OUT", "--frames", "0"], "frames must be >= 1"),
            (["image", "capture", "camera.x", "OUT"], "not an image"),
            (["camera", "snapshot", "image.x", "OUT"], "not a camera"),
            (
                ["media-player", "artwork", "media_player.x", "OUT", "--content-type", "album"],
                "must be given together",
            ),
            (["media-player", "artwork", "camera.x", "OUT"], "not a media_player"),
        ],
    )
    def test_client_side_refusals_are_sentences(self, hass_instance, tmp_path, args, needle):
        out = str(tmp_path / "out")
        args = ["--json"] + [out if a == "OUT" else a for a in args]
        r = self._run(args, hass_instance)
        assert r.returncode == 1, r.stdout
        assert needle in r.stderr
        assert "Traceback" not in r.stderr
        assert not os.path.exists(out)

    def test_refusing_to_clobber_a_file_is_a_sentence_not_a_traceback(
        self, hass_instance, tmp_path
    ):
        """A safety check that ends in a stack trace reads as a crash."""
        dest = tmp_path / "taken.jpg"
        dest.write_bytes(b"do not lose me")
        r = self._run(["--json", "camera", "snapshot", "camera.front", str(dest)], hass_instance)
        assert r.returncode == 1
        assert "Traceback" not in r.stderr
        assert "--overwrite" in r.stderr
        assert dest.read_bytes() == b"do not lose me"

    def test_the_new_commands_are_registered(self, hass_instance):
        for group, command in (
            ("camera", "snapshot"),
            ("camera", "capture"),
            ("camera", "proxy-url"),
            ("image", "capture"),
            ("media-player", "artwork"),
        ):
            r = self._run([group, command, "--help"], hass_instance)
            assert r.returncode == 0, f"{group} {command}: {r.stderr}"
            assert "Usage:" in r.stdout


# ────────────────────────────────────────── supervisor (add-ons / host / OS)
#
# The instance these tests boot is a CORE install: no Supervisor, no add-ons,
# and the `hassio` integration is not loaded. That is not a limitation here —
# it is the ONE thing a fake client cannot prove. A FakeClient answers
# `unknown_command` because a test told it to; a real Home Assistant answers
# it because the websocket command genuinely is not registered, and the HTTP
# proxy genuinely is not routed. Both of those refusals are what this harness
# has to turn into a sentence, and both are exercised for real below.


class TestLiveSupervisorAbsent:
    """A Core install has no Supervisor. Every command must say so, once."""

    def test_available_is_false_rather_than_an_error(self, live_client):
        out = supervisor_core.available(live_client)
        assert out["available"] is False
        assert out["version"] is None
        assert "Home Assistant OS" in out["note"]

    def test_the_websocket_command_really_is_unregistered(self, live_client):
        """The premise of every other assertion in this class.

        If HA ever registered `supervisor/api` on a Core install, the
        `available: false` above would be measuring the wrong thing.
        """
        with pytest.raises(HomeAssistantError) as exc:
            live_client.ws_call(
                "supervisor/api", {"endpoint": "/supervisor/info", "method": "get", "timeout": 10}
            )
        assert exc.value.code == "unknown_command"

    def test_status_short_circuits_on_the_first_component(self, live_client):
        out = supervisor_core.status(live_client)
        assert out["available"] is False
        assert out["components"] == {}

    def test_info_raises_the_explanation_not_the_raw_code(self, live_client):
        with pytest.raises(HomeAssistantError) as exc:
            supervisor_core.info(live_client)
        assert "unknown_command" not in str(exc.value)
        assert "system components" in str(exc.value)

    def test_addon_list_raises_the_same_explanation(self, live_client):
        with pytest.raises(HomeAssistantError, match="has no Supervisor"):
            supervisor_core.addon_list(live_client)

    def test_the_http_log_proxy_is_not_routed_either(self, live_client):
        """A 404 from `/api/hassio/...` is "no Supervisor", not "no such log".

        Measured, not assumed: the view is registered by the `hassio`
        integration, so on a Core install the path falls through to HA's
        catch-all and the status is a 404 with no body.
        """
        with pytest.raises(HomeAssistantError) as exc:
            supervisor_core.logs(live_client, "core")
        assert "has no Supervisor" in str(exc.value)

    def test_boots_is_explained_the_same_way(self, live_client):
        with pytest.raises(HomeAssistantError, match="has no Supervisor"):
            supervisor_core.boots(live_client)


class TestLiveSupervisorClientSideRefusals:
    """Refusals that must happen HERE, because HA's version of them is unreadable.

    Home Assistant compares the endpoint against its own normalisation and
    answers any mismatch with `unknown_error` and an EMPTY message. These
    calls never leave the process.
    """

    def test_a_relative_endpoint_never_reaches_the_wire(self, live_client):
        with pytest.raises(ValueError, match="must start with"):
            supervisor_core.api(live_client, "supervisor/info")

    def test_a_query_string_never_reaches_the_wire(self, live_client):
        with pytest.raises(ValueError, match="query string"):
            supervisor_core.api(live_client, "/addons?x=1")

    def test_traversal_never_reaches_the_wire(self, live_client):
        with pytest.raises(ValueError, match=r"'\.' or '\.\.'"):
            supervisor_core.api(live_client, "/../etc/passwd")

    def test_a_bad_log_component_never_reaches_the_wire(self, live_client):
        with pytest.raises(ValueError, match="component must be one of"):
            supervisor_core.logs(live_client, "zigbee")


class TestLiveRangeHeaderTransport:
    """The `--lines` limit rides a header, and headers were not sendable before.

    `client.get()` gained a `headers` argument for exactly this: Supervisor
    takes its line limit as `Range: entries=:-N:` and `HassIOView` forwards
    that header for log paths only. A limit that silently never left the
    process would look identical to one the server ignored, so this asserts
    the header reaches a real HTTP server.
    """

    def test_the_range_header_is_actually_transmitted(self, hass_instance):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        seen: dict = {}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                seen["path"] = self.path
                seen["range"] = self.headers.get("Range")
                seen["auth"] = self.headers.get("Authorization")
                body = b"entry one\nentry two\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = HomeAssistantClient(
                url=f"http://127.0.0.1:{server.server_port}", token="tkn", timeout=10
            )
            out = supervisor_core.logs(client, "supervisor", lines=42)
        finally:
            server.shutdown()
            server.server_close()
        assert seen["path"] == "/api/hassio/supervisor/logs"
        assert seen["range"] == "entries=:-42:"
        # The bearer must survive the per-request header merge — a `headers`
        # argument that REPLACED the session's would drop it silently.
        assert seen["auth"] == "Bearer tkn"
        assert out["entries"] == ["entry one", "entry two"]
        assert out["lines_requested"] == 42


class _SupervisorCliRunner:
    """Subprocess helper.

    Deliberately NOT a subclass of `TestCLISubprocess`: inheriting it would
    re-run every one of that class's tests once per subclass, tripling the
    slowest part of the suite to gain nothing.
    """

    def _env(self, hass_instance):
        env = os.environ.copy()
        env["HASS_URL"] = hass_instance["url"]
        env["HASS_TOKEN"] = hass_instance["token"]
        env["HASS_VERIFY_SSL"] = "0"
        return env

    def _run(self, args, hass_instance, check=True):
        return subprocess.run(
            CLI_BASE + args,
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            check=check,
            timeout=60,
        )


class TestCLISupervisorSubprocess(_SupervisorCliRunner):
    """The `supervisor` group through the installed command."""

    def test_every_new_command_is_registered(self, hass_instance):
        for args in (
            ["supervisor", "--help"],
            ["supervisor", "available", "--help"],
            ["supervisor", "status", "--help"],
            ["supervisor", "info", "--help"],
            ["supervisor", "component", "--help"],
            ["supervisor", "stats", "--help"],
            ["supervisor", "resolution", "--help"],
            ["supervisor", "logs", "--help"],
            ["supervisor", "boots", "--help"],
            ["supervisor", "api", "--help"],
            ["supervisor", "watch", "--help"],
            ["supervisor", "addon", "--help"],
            ["supervisor", "addon", "list", "--help"],
            ["supervisor", "addon", "info", "--help"],
            ["supervisor", "addon", "start", "--help"],
            ["supervisor", "addon", "stop", "--help"],
            ["supervisor", "addon", "restart", "--help"],
            ["supervisor", "addon", "rebuild", "--help"],
            ["supervisor", "addon", "update", "--help"],
            ["supervisor", "addon", "options", "--help"],
            ["supervisor", "addon", "logs", "--help"],
        ):
            r = self._run(args, hass_instance)
            assert r.returncode == 0, f"{args}: {r.stderr}"
            assert "Usage:" in r.stdout

    def test_available_is_json_and_exits_zero_without_a_supervisor(self, hass_instance):
        r = self._run(["--json", "supervisor", "available"], hass_instance)
        data = json.loads(r.stdout)
        assert data["available"] is False
        assert data["version"] is None

    def test_status_is_json_and_exits_zero_without_a_supervisor(self, hass_instance):
        r = self._run(["--json", "supervisor", "status"], hass_instance)
        data = json.loads(r.stdout)
        assert data["available"] is False
        assert data["updates_available"] == []

    def test_a_missing_supervisor_is_a_sentence_not_a_traceback(self, hass_instance):
        r = self._run(["--json", "supervisor", "info"], hass_instance, check=False)
        assert r.returncode == 1
        assert "Traceback" not in r.stderr
        assert r.stderr.startswith("error: ")
        assert "system components" in r.stderr

    @pytest.mark.parametrize(
        "args,needle",
        [
            (["supervisor", "api", "supervisor/info"], "must start with"),
            (["supervisor", "api", "/addons?x=1"], "query string"),
            (["supervisor", "api", "/addons/../x"], "'.' or '..'"),
            (["supervisor", "api", "/addons", "--timeout", "0"], "must be positive"),
            (["supervisor", "stats", ""], "cannot be empty"),
            (["supervisor", "logs", "zigbee"], "component must be one of"),
            (["supervisor", "logs", "core", "--lines", "0"], "lines must be positive"),
            (["supervisor", "logs", "core", "--addon", "x"], "not both"),
            (["supervisor", "addon", "info", ""], "slug cannot be empty"),
            (["supervisor", "addon", "info", "a/b"], "one path segment"),
            (["supervisor", "addon", "options", "x"], "Nothing to change"),
            (
                ["supervisor", "addon", "options", "x", "--set", "a=1", "--remove", "a"],
                "set and remove the same key",
            ),
            (["supervisor", "watch", "--duration", "0"], "duration must be positive"),
        ],
    )
    def test_client_side_refusals_are_sentences(self, hass_instance, args, needle):
        r = self._run(["--json", *args], hass_instance, check=False)
        assert r.returncode == 1, r.stdout
        assert needle in r.stderr, r.stderr
        assert "Traceback" not in r.stderr

    def test_an_invalid_component_choice_is_rejected_by_click(self, hass_instance):
        r = self._run(["supervisor", "component", "addons"], hass_instance, check=False)
        assert r.returncode == 2
        assert "Invalid value" in r.stderr

    def test_an_invalid_method_choice_is_rejected_by_click(self, hass_instance):
        r = self._run(
            ["supervisor", "api", "/addons", "--method", "patch"], hass_instance, check=False
        )
        assert r.returncode == 2
        assert "Invalid value" in r.stderr

    def test_data_json_that_is_not_json_is_a_usage_error(self, hass_instance):
        r = self._run(
            ["supervisor", "api", "/addons", "--data-json", "{oops"], hass_instance, check=False
        )
        assert r.returncode == 2
        assert "not valid JSON" in r.stderr

    def test_the_subcommand_timeout_is_not_stolen_by_the_root_one(self, hass_instance):
        """`--timeout 2.5` on `supervisor api` is the SUPERVISOR's timeout.

        The root group declares an int `--timeout`; hoisting used to move any
        `--timeout` to the front, so a float died with "is not a valid
        integer". The subcommand declares its own, so it must keep it — the
        proof is that a float parses and the command reaches the wire (and
        then fails for the real reason: there is no Supervisor).
        """
        r = self._run(
            ["--json", "supervisor", "api", "/supervisor/info", "--timeout", "2.5"],
            hass_instance,
            check=False,
        )
        assert r.returncode == 1
        assert "not a valid integer" not in r.stderr
        assert "has no Supervisor" in r.stderr

    def test_watch_bounded_by_duration_returns_an_empty_stream(self, hass_instance):
        """`supervisor/subscribe` is unregistered here, so this must refuse fast.

        The point is that it does not HANG: an unbounded subscription against
        an instance that never sends anything is the failure mode this
        command's duration bound exists to prevent.
        """
        r = self._run(
            ["--json", "supervisor", "watch", "--duration", "3"], hass_instance, check=False
        )
        assert r.returncode == 1
        assert "Traceback" not in r.stderr


class TestCLISupervisorWorkflow(_SupervisorCliRunner):
    """Compose the new group with commands that were already here."""

    def test_availability_agrees_with_the_loaded_integration_list(self, hass_instance):
        """The two commands read the same fact from opposite ends.

        `supervisor available` is false exactly when the `hassio` integration
        is not loaded — that integration is what registers `supervisor/api`
        and the `/api/hassio/…` proxy. `system components` reports the loaded
        list independently. A harness where these disagreed would be lying in
        one of the two places.
        """
        components = json.loads(self._run(["--json", "system", "components"], hass_instance).stdout)
        loaded = components if isinstance(components, list) else components.get("components", [])
        avail = json.loads(self._run(["--json", "supervisor", "available"], hass_instance).stdout)
        assert ("hassio" in loaded) is avail["available"]
        assert avail["available"] is False

    def test_the_group_appears_in_the_root_help(self, hass_instance):
        r = self._run(["--help"], hass_instance)
        assert "supervisor" in r.stdout


class TestLiveZwaveAbsent:
    """The test instance has no Z-Wave controller, so `zwave_js` never loads.

    Same discipline as TestLiveSupervisorAbsent: prove the premise first (the
    websocket commands really are unregistered), then check that every
    surface answers the absence cleanly instead of leaking a bare
    `unknown_command` — and that `zwave available` turns the same fact into
    an answer a script can branch on.
    """

    def test_available_is_false_rather_than_an_error(self, live_client):
        out = zwave_js_core.available(live_client)
        assert out["available"] is False
        assert "zwave_js" in out["note"]

    def test_the_websocket_command_really_is_unregistered(self, live_client):
        """The premise of every other assertion in this class."""
        with pytest.raises(HomeAssistantError) as exc:
            live_client.ws_call("zwave_js/network_status", {"entry_id": "x"})
        assert exc.value.code == "unknown_command"

    def test_network_status_raises_the_explanation_not_the_raw_code(self, live_client):
        with pytest.raises(HomeAssistantError) as exc:
            zwave_js_core.network_status(live_client, entry_id="x")
        assert "no Z-Wave controller" in str(exc.value)
        assert "unknown_command" not in str(exc.value)

    def test_node_commands_raise_the_same_explanation(self, live_client):
        with pytest.raises(HomeAssistantError, match="no Z-Wave controller"):
            zwave_js_core.node_status(live_client, "dev-1")

    def test_service_commands_raise_it_too(self, live_client):
        with pytest.raises(HomeAssistantError, match="no Z-Wave controller"):
            zwave_js_core.ping(live_client, "lock.front")

    def test_resolve_device_id_is_independent_of_the_integration(self, live_client):
        """Entity→device resolution uses the registry, which works everywhere."""
        entries = live_client.ws_call("config/entity_registry/list") or []
        linked = [e["entity_id"] for e in entries if e.get("device_id")]
        if not linked:  # a bare test HA may register no devices at all
            pytest.skip("no registry-linked entities on this instance")
        device_id = zwave_js_core.resolve_device_id(live_client, linked[0])
        assert isinstance(device_id, str) and device_id

    @staticmethod
    def _env(hass_instance):
        env = os.environ.copy()
        env["HASS_URL"] = hass_instance["url"]
        env["HASS_TOKEN"] = hass_instance["token"]
        env["HASS_VERIFY_SSL"] = "0"
        return env

    def test_available_cli_branch_point(self, hass_instance):
        r = subprocess.run(
            CLI_BASE + ["--json", "zwave", "available"],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert r.returncode == 0, r.stderr
        out = json.loads(r.stdout)
        assert out["available"] is False
        assert "zwave_js" in out["note"]

    def test_status_cli_says_so_cleanly(self, hass_instance):
        r = subprocess.run(
            CLI_BASE + ["--json", "zwave", "status", "--entry", "x"],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert r.returncode == 1
        assert "no Z-Wave controller" in r.stderr
        assert "Traceback" not in r.stderr

    def test_the_group_appears_in_the_root_help(self, hass_instance):
        r = subprocess.run(
            CLI_BASE + ["--help"],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert "zwave" in r.stdout

    # ── v1.63.0 refine pass: the pairing / provisioning / CC / firmware group ──
    #
    # The same absence discipline, extended to the commands the pass added:
    # every one of them must translate the bare `unknown_command` into the
    # named "no Z-Wave controller" explanation, because the raw code says
    # nothing about WHICH half of the invocation went wrong.

    @staticmethod
    def _new_surface_calls():
        """One call per command the v1.63 pass added — all of them must run."""
        return [
            ("add_node", lambda c: zwave_js_core.add_node(c, "x", timeout=5)),
            ("remove_node", lambda c: zwave_js_core.remove_node(c, "x", timeout=5)),
            ("stop_inclusion", lambda c: zwave_js_core.stop_inclusion(c, "x")),
            ("stop_exclusion", lambda c: zwave_js_core.stop_exclusion(c, "x")),
            ("replace_failed_node", lambda c: zwave_js_core.replace_failed_node(c, "dev-1")),
            (
                "grant_security_classes",
                lambda c: zwave_js_core.grant_security_classes(c, "x", ["s2_authenticated"]),
            ),
            (
                "validate_dsk_and_enter_pin",
                lambda c: zwave_js_core.validate_dsk_and_enter_pin(c, "x", "12345"),
            ),
            (
                "cancel_secure_bootstrap_s2",
                lambda c: zwave_js_core.cancel_secure_bootstrap_s2(c, "x"),
            ),
            (
                "provision_smart_start_node",
                lambda c: zwave_js_core.provision_smart_start_node(c, "x", qr_code_string="90:1,1"),
            ),
            (
                "unprovision_smart_start_node",
                lambda c: zwave_js_core.unprovision_smart_start_node(c, "x", dsk="d"),
            ),
            ("get_provisioning_entries", lambda c: zwave_js_core.get_provisioning_entries(c, "x")),
            (
                "parse_qr_code_string",
                lambda c: zwave_js_core.parse_qr_code_string(c, "x", "90:1,1"),
            ),
            (
                "refresh_node_cc_values",
                lambda c: zwave_js_core.refresh_node_cc_values(c, "dev-1", 112),
            ),
            ("invoke_cc_api", lambda c: zwave_js_core.invoke_cc_api(c, "dev-1", 112, "get")),
            (
                "get_raw_config_parameter",
                lambda c: zwave_js_core.get_raw_config_parameter(c, "dev-1", 7),
            ),
            (
                "get_node_firmware_update_capabilities",
                lambda c: zwave_js_core.get_node_firmware_update_capabilities(c, "dev-1"),
            ),
            (
                "is_any_ota_firmware_update_in_progress",
                lambda c: zwave_js_core.is_any_ota_firmware_update_in_progress(c, "x"),
            ),
            ("abort_firmware_update", lambda c: zwave_js_core.abort_firmware_update(c, "dev-1")),
        ]

    def test_every_new_command_raises_the_explanation(self, live_client):
        for name, call in self._new_surface_calls():
            with pytest.raises(HomeAssistantError, match="no Z-Wave controller"):
                call(live_client)

    def test_supports_feature_raises_it_too(self, live_client):
        with pytest.raises(HomeAssistantError, match="no Z-Wave controller"):
            zwave_js_core.supports_feature(live_client, "x", 0)

    @pytest.mark.parametrize(
        "args",
        [
            ["add-node", "--entry", "x"],
            ["prov-list", "--entry", "x"],
            ["raw-config-get", "dev-1", "7"],
            ["fw-status-any", "--entry", "x"],
            ["s2-pin", "--entry", "x", "--pin", "12345"],
        ],
    )
    def test_new_cli_commands_refuse_cleanly(self, hass_instance, args):
        r = subprocess.run(
            CLI_BASE + ["--json", "zwave", *args],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert r.returncode == 1, r.stdout + r.stderr
        assert "no Z-Wave controller" in r.stderr
        assert "Traceback" not in r.stderr

    def test_new_commands_refuse_invalid_arguments_before_the_wire(self, live_client):
        """Client-side validation is wired IN FRONT of the absence guard: a bad
        argument must be a ValueError even though the integration is absent."""
        with pytest.raises(ValueError, match="at most one"):
            zwave_js_core.add_node(live_client, "x", qr_code_string="90:1", dsk="d", timeout=1)
        with pytest.raises(ValueError, match="smart_start"):
            zwave_js_core.add_node(live_client, "x", strategy="smart_start", timeout=1)
        with pytest.raises(ValueError, match="exactly one"):
            zwave_js_core.unprovision_smart_start_node(live_client, "x")
        with pytest.raises(ValueError, match="unknown security class"):
            zwave_js_core.grant_security_classes(live_client, "x", ["s2_titanium"])
        with pytest.raises(ValueError, match="PIN"):
            zwave_js_core.validate_dsk_and_enter_pin(live_client, "x", "  ")

    # ── v1.64.0 refine pass: the live-monitoring subscriptions ─────────────
    #
    # The `subscribe_*` family, same absence discipline. A subscription
    # surfaces the refusal at ws_subscribe time (the handshake succeeds, the
    # ack fails) — the guard must still translate it, and the CLI must not
    # hang: an absent surface answers immediately, never with an idle socket.

    @staticmethod
    def _subscribe_surface_calls():
        """One call per command the v1.64 pass added — all of them must run."""
        sink = lambda event: None  # noqa: E731
        return [
            (
                "subscribe_node_status",
                lambda c: zwave_js_core.subscribe_node_status(
                    c, "dev-1", on_event=sink, max_events=1
                ),
            ),
            (
                "subscribe_node_statistics",
                lambda c: zwave_js_core.subscribe_node_statistics(
                    c, "dev-1", on_event=sink, max_events=1
                ),
            ),
            (
                "subscribe_firmware_update_status",
                lambda c: zwave_js_core.subscribe_firmware_update_status(
                    c, "dev-1", on_event=sink, max_events=1
                ),
            ),
            (
                "subscribe_controller_statistics",
                lambda c: zwave_js_core.subscribe_controller_statistics(
                    c, "x", on_event=sink, max_events=1
                ),
            ),
            (
                "subscribe_rebuild_routes_progress",
                lambda c: zwave_js_core.subscribe_rebuild_routes_progress(
                    c, "x", on_event=sink, max_events=1
                ),
            ),
            (
                "subscribe_log_updates",
                lambda c: zwave_js_core.subscribe_log_updates(c, "x", on_event=sink, max_events=1),
            ),
            (
                "subscribe_s2_inclusion",
                lambda c: zwave_js_core.subscribe_s2_inclusion(c, "x", on_event=sink, max_events=1),
            ),
        ]

    def test_every_subscription_raises_the_explanation_immediately(self, live_client):
        """Absence is answered at the ack — never an idle open-ended socket."""
        for name, call in self._subscribe_surface_calls():
            with pytest.raises(HomeAssistantError, match="no Z-Wave controller"):
                call(live_client)

    @pytest.mark.parametrize(
        "args",
        [
            ["watch-node", "dev-1"],
            ["watch-node-stats", "dev-1"],
            ["watch-fw", "dev-1"],
            ["watch-controller", "x"],
            ["watch-routes", "x"],
            ["watch-logs", "x"],
            ["watch-s2", "x"],
        ],
        ids=["node", "node-stats", "fw", "controller", "routes", "logs", "s2"],
    )
    def test_watch_cli_commands_refuse_cleanly(self, hass_instance, args):
        r = subprocess.run(
            CLI_BASE + ["--json", "zwave", *args],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert r.returncode == 1, r.stdout + r.stderr
        assert "no Z-Wave controller" in r.stderr
        assert "Traceback" not in r.stderr
        assert r.stdout == ""  # the stream printed nothing on a dead surface


class TestLiveMatterAbsent:
    """The test instance has no Matter controller, so `matter` never loads.

    Same discipline as TestLiveZwaveAbsent: prove the premise first (the
    websocket commands really are unregistered), then check that every
    surface answers the absence cleanly instead of leaking a bare
    `unknown_command` — and that `matter available` turns the same fact into
    an answer a script can branch on. On a Core install the absence is
    DOUBLY real: the integration is not configured AND the
    `python-matter-server` package it imports is not installed.
    """

    def test_available_is_false_rather_than_an_error(self, live_client):
        out = matter_core.available(live_client)
        assert out["available"] is False
        assert "matter" in out["note"]

    def test_the_websocket_command_really_is_unregistered(self, live_client):
        """The premise of every other assertion in this class."""
        with pytest.raises(HomeAssistantError) as exc:
            live_client.ws_call("matter/commission", {"code": "MT:x", "network_only": True})
        assert exc.value.code == "unknown_command"

    def test_node_commands_raise_the_explanation_not_the_raw_code(self, live_client):
        with pytest.raises(HomeAssistantError, match="no Matter controller"):
            matter_core.ping_node(live_client, "dev-1")

    def test_node_scoped_accepts_an_entity_id_independently(self, live_client):
        """Resolution uses the registry, which works without the integration."""
        entries = live_client.ws_call("config/entity_registry/list") or []
        linked = [e["entity_id"] for e in entries if e.get("device_id")]
        if not linked:
            pytest.skip("no registry-linked entities on this instance")
        device_id = matter_core.resolve_device_id(live_client, linked[0])
        assert isinstance(device_id, str) and device_id

    def test_nodes_listing_works_without_the_integration(self, live_client):
        """The listing reads the device registry — no Matter command involved."""
        nodes = matter_core.list_nodes(live_client)
        assert isinstance(nodes, list)

    @staticmethod
    def _env(hass_instance):
        env = os.environ.copy()
        env["HASS_URL"] = hass_instance["url"]
        env["HASS_TOKEN"] = hass_instance["token"]
        env["HASS_VERIFY_SSL"] = "0"
        return env

    def test_available_cli_branch_point(self, hass_instance):
        r = subprocess.run(
            CLI_BASE + ["--json", "matter", "available"],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert r.returncode == 0, r.stderr
        out = json.loads(r.stdout)
        assert out["available"] is False
        assert "matter" in out["note"]

    def test_ping_cli_says_so_cleanly(self, hass_instance):
        r = subprocess.run(
            CLI_BASE + ["--json", "matter", "ping", "dev-1"],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert r.returncode == 1
        assert "no Matter controller" in r.stderr
        assert "Traceback" not in r.stderr

    def test_nodes_cli_lists_the_registry(self, hass_instance):
        r = subprocess.run(
            CLI_BASE + ["--json", "matter", "nodes"],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert r.returncode == 0, r.stderr
        assert isinstance(json.loads(r.stdout), list)

    def test_the_group_appears_in_the_root_help(self, hass_instance):
        r = subprocess.run(
            CLI_BASE + ["--help"],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert "matter" in r.stdout


class TestLiveInsteonAbsent:
    """The test instance has no Insteon modem (and no `pyinsteon` package),
    so `insteon` never loads.

    Same discipline as TestLiveZwaveAbsent / TestLiveMatterAbsent: prove the
    premise first (the websocket commands really are unregistered), then
    check that every surface answers the absence cleanly instead of leaking
    a bare `unknown_command` — and that `insteon available` turns the same
    fact into an answer a script can branch on. On a Core install the
    absence is DOUBLY real: no modem is configured AND the `pyinsteon`
    package the integration imports is not installed.
    """

    def test_available_is_false_rather_than_an_error(self, live_client):
        out = insteon_core.available(live_client)
        assert out["available"] is False
        assert "insteon" in out["note"]

    def test_the_websocket_command_really_is_unregistered(self, live_client):
        """The premise of every other assertion in this class."""
        with pytest.raises(HomeAssistantError) as exc:
            live_client.ws_call("insteon/config/get")
        assert exc.value.code == "unknown_command"

    def test_reads_raise_the_explanation_not_the_raw_code(self, live_client):
        with pytest.raises(HomeAssistantError) as exc:
            insteon_core.get_config(live_client)
        assert "no Insteon modem" in str(exc.value)
        assert "unknown_command" not in str(exc.value)

    def test_device_commands_raise_it_too(self, live_client):
        with pytest.raises(HomeAssistantError, match="no Insteon modem"):
            insteon_core.get_aldb(live_client, "1a.2b.3c")
        with pytest.raises(HomeAssistantError, match="no Insteon modem"):
            insteon_core.get_scenes(live_client)

    def test_writes_raise_it_before_any_queue_is_touched(self, live_client):
        with pytest.raises(HomeAssistantError, match="no Insteon modem"):
            insteon_core.add_aldb_record(
                live_client,
                "1a.2b.3c",
                {
                    "mem_addr": 4095,
                    "in_use": True,
                    "group": 0,
                    "is_controller": True,
                    "target": "44.45.55",
                    "data1": 0,
                    "data2": 0,
                    "data3": 255,
                },
            )

    def test_resolve_device_id_is_independent_of_the_integration(self, live_client):
        """Entity→device resolution uses the registry, which works everywhere."""
        entries = live_client.ws_call("config/entity_registry/list") or []
        linked = [e["entity_id"] for e in entries if e.get("device_id")]
        if not linked:  # a bare test HA may register no devices at all
            pytest.skip("no registry-linked entities on this instance")
        device_id = insteon_core.resolve_device_id(live_client, linked[0])
        assert isinstance(device_id, str) and device_id

    @staticmethod
    def _env(hass_instance):
        env = os.environ.copy()
        env["HASS_URL"] = hass_instance["url"]
        env["HASS_TOKEN"] = hass_instance["token"]
        env["HASS_VERIFY_SSL"] = "0"
        return env

    def test_available_cli_branch_point(self, hass_instance):
        r = subprocess.run(
            CLI_BASE + ["--json", "insteon", "available"],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert r.returncode == 0, r.stderr
        out = json.loads(r.stdout)
        assert out["available"] is False
        assert "pyinsteon" in out["note"]

    def test_config_cli_says_so_cleanly(self, hass_instance):
        r = subprocess.run(
            CLI_BASE + ["--json", "insteon", "config"],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert r.returncode == 1
        assert "no Insteon modem" in r.stderr
        assert "Traceback" not in r.stderr

    def test_x10_cli_refuses_before_the_wire_when_the_input_is_bad(self, hass_instance):
        """A bad housecode dies as click usage, with no HA round-trip."""
        r = subprocess.run(
            CLI_BASE + ["insteon", "add-x10", "z", "3", "light"],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert r.returncode != 0
        assert "'z' is not one of 'a'" in (r.stderr + r.stdout)

    def test_the_group_appears_in_the_root_help(self, hass_instance):
        r = subprocess.run(
            CLI_BASE + ["--help"],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert "insteon" in r.stdout


class TestLiveLcnAbsent:
    """The test instance has no LCN bus (and no pchk connection), so `lcn`
    never loads.

    Same discipline as TestLiveInsteonAbsent: prove the premise first (the
    websocket commands really are unregistered), then check that every
    surface answers the absence cleanly instead of leaking a bare
    `unknown_command` — and that `lcn available` turns the same fact into
    an answer a script can branch on (exit 0). Address parsing and the
    client-side refusals work with NO integration at all, because they
    never touch the wire.
    """

    def test_available_is_false_rather_than_an_error(self, live_client):
        out = lcn_core.available(live_client)
        assert out["available"] is False
        assert "lcn" in out["note"]

    def test_the_websocket_command_really_is_unregistered(self, live_client):
        """The premise of every other assertion in this class."""
        with pytest.raises(HomeAssistantError) as exc:
            live_client.ws_call("lcn/devices", {"entry_id": "none"})
        assert exc.value.code == "unknown_command"

    def test_reads_raise_the_explanation_not_the_raw_code(self, live_client):
        with pytest.raises(HomeAssistantError) as exc:
            lcn_core.devices(live_client, "abc123")
        assert "no LCN bus" in str(exc.value)
        assert "unknown_command" not in str(exc.value)

    def test_writes_raise_it_too(self, live_client):
        with pytest.raises(HomeAssistantError, match="no LCN bus"):
            lcn_core.add_device(live_client, "abc123", "1.7")

    def test_address_parsing_needs_no_integration(self, live_client):
        """Pure client-side: same answers with or without an LCN bus."""
        assert lcn_core.parse_address("1.7") == [1, 7, False]
        assert lcn_core.parse_address("1.g12") == [1, 12, True]
        with pytest.raises(ValueError):
            lcn_core.parse_address("bogus")

    def test_entity_add_refuses_before_the_wire_when_the_payload_is_bad(self, live_client):
        """A blank name dies client-side even on a real connection."""
        with pytest.raises(ValueError, match="name"):
            lcn_core.add_entity(
                live_client,
                "abc123",
                "1.7",
                name="",
                domain="light",
                domain_data={"output": "OUTPUT1"},
            )
        with pytest.raises(ValueError, match="scene"):
            lcn_core.add_entity(
                live_client, "abc123", "1.7", name="x", domain="scene", domain_data={"register": 0}
            )

    @staticmethod
    def _env(hass_instance):
        env = os.environ.copy()
        env["HASS_URL"] = hass_instance["url"]
        env["HASS_TOKEN"] = hass_instance["token"]
        env["HASS_VERIFY_SSL"] = "0"
        return env

    def test_available_cli_says_so_with_exit_0(self, hass_instance):
        r = subprocess.run(
            CLI_BASE + ["--json", "lcn", "available"],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert r.returncode == 0, r.stderr
        out = json.loads(r.stdout)
        assert out["available"] is False
        assert "lcn" in out["note"]

    def test_devices_cli_says_so_cleanly(self, hass_instance):
        r = subprocess.run(
            CLI_BASE + ["--json", "lcn", "devices", "abc123"],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert r.returncode == 1
        assert "no LCN bus" in r.stderr
        assert "Traceback" not in r.stderr

    def test_entity_add_cli_refuses_before_the_wire_when_the_input_is_bad(self, hass_instance):
        """A bad domain dies as click usage, with no HA round-trip."""
        r = subprocess.run(
            CLI_BASE
            + [
                "lcn",
                "entity-add",
                "abc123",
                "1.7",
                "--domain",
                "input_boolean",
                "--name",
                "x",
                "--data",
                "{}",
            ],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert r.returncode != 0
        assert "input_boolean" in (r.stderr + r.stdout)

    def test_the_group_appears_in_the_root_help(self, hass_instance):
        r = subprocess.run(
            CLI_BASE + ["--help"],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert "lcn" in r.stdout


class TestLiveDynaliteAbsent:
    """The test instance has no Dynalite bridge (and no config entry), so
    `dynalite` never loads.

    Same discipline as TestLiveLcnAbsent: prove the premise first (the
    websocket commands really are unregistered), then check that every
    surface answers the absence cleanly instead of leaking a bare
    `unknown_command` — and that `dynalite available` turns the same fact
    into an answer a script can branch on (exit 0).
    """

    def test_available_is_false_rather_than_an_error(self, live_client):
        out = dynalite_core.available(live_client)
        assert out["available"] is False
        assert "dynalite" in out["note"]

    def test_the_websocket_command_really_is_unregistered(self, live_client):
        """The premise of every other assertion in this class."""
        with pytest.raises(HomeAssistantError) as exc:
            live_client.ws_call("dynalite/get-config", {})
        assert exc.value.code == "unknown_command"

    def test_read_raises_the_explanation_not_the_raw_code(self, live_client):
        with pytest.raises(HomeAssistantError) as exc:
            dynalite_core.read(live_client)
        assert "no Dynalite bridge" in str(exc.value)
        assert "unknown_command" not in str(exc.value)

    def test_a_merge_refuses_on_the_read_before_anything_writes(self, live_client):
        with pytest.raises(HomeAssistantError, match="no Dynalite bridge"):
            dynalite_core.save(live_client, "abc123", {"port": 12346})

    def test_a_replace_reaches_wire_and_gets_the_same_fate(self, live_client):
        """--replace skips the read, so the wire refusal lands directly."""
        with pytest.raises(HomeAssistantError, match="no Dynalite bridge"):
            dynalite_core.save(live_client, "abc123", {"host": "bridge"}, replace=True)

    def test_key_validation_needs_no_integration(self, live_client):
        """Pure client-side: same answers with or without a bridge."""
        with pytest.raises(ValueError, match="'bogus'"):
            dynalite_core.check_keys({"host": "bridge", "bogus": 1})
        with pytest.raises(ValueError, match="host"):
            dynalite_core.check_config({"port": 1})

    @staticmethod
    def _env(hass_instance):
        env = os.environ.copy()
        env["HASS_URL"] = hass_instance["url"]
        env["HASS_TOKEN"] = hass_instance["token"]
        env["HASS_VERIFY_SSL"] = "0"
        return env

    def test_available_cli_says_so_with_exit_0(self, hass_instance):
        r = subprocess.run(
            CLI_BASE + ["--json", "dynalite", "available"],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert r.returncode == 0, r.stderr
        out = json.loads(r.stdout)
        assert out["available"] is False
        assert "dynalite" in out["note"]

    def test_get_config_cli_says_so_cleanly(self, hass_instance):
        r = subprocess.run(
            CLI_BASE + ["--json", "dynalite", "get-config"],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert r.returncode == 1
        assert "no Dynalite bridge" in r.stderr
        assert "Traceback" not in r.stderr

    def test_save_config_cli_refuses_before_the_wire_when_the_input_is_bad(self, hass_instance):
        """An unknown key dies as click usage, with no HA round-trip."""
        r = subprocess.run(
            CLI_BASE
            + ["dynalite", "save-config", "abc123", "--set", "bogus=1", "--set", "host=bridge"],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
            input="y\n",
        )
        assert r.returncode != 0
        assert "bogus" in (r.stderr + r.stdout)

    def test_the_group_appears_in_the_root_help(self, hass_instance):
        r = subprocess.run(
            CLI_BASE + ["--help"],
            capture_output=True,
            text=True,
            env=self._env(hass_instance),
            timeout=60,
        )
        assert "dynalite" in r.stdout


class TestLiveUserAndMfaLifecycle:
    """v1.66.0 surface: user deletion (`config/auth/delete`) and the
    MFA-module setup/removal flow (`auth/setup_mfa` / `auth/depose_mfa`).

    The MFA lifecycle runs against a THROWAWAY pilot user, not the owner:
    `auth/setup_mfa` and `auth/depose_mfa` act on the connection user and
    there is no user_id on either wire command, so a token belonging to the
    pilot is what makes the flow act on the pilot. The owner's own MFA
    state — and every other test in this session that logs in as the
    owner's credentials — is never touched.
    """

    PILOT_USERNAME = "cli-mfa-pilot"
    PILOT_PASSWORD = "pilot-test-password"

    @pytest.fixture
    def anon_client(self, hass_instance):
        return HomeAssistantClient(url=hass_instance["url"], token=None, timeout=30)

    def _run(self, hass_instance, *args, token=None):
        env = os.environ.copy()
        env["HASS_URL"] = hass_instance["url"]
        env["HASS_VERIFY_SSL"] = "0"
        if token is not None:
            env["HASS_TOKEN"] = token
        return subprocess.run(
            CLI_BASE + ["--json", *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
        )

    def _mfa_enabled_for(self, client):
        """True iff `totp` shows `enabled` for the account owning this
        connection — `auth/current_user` reports every registered module with
        a per-user `enabled` flag. The caller must hold a connection for the
        user whose enrolment it is asserting on."""
        me = client.ws_call("auth/current_user")
        for mod in me.get("mfa_modules", []):
            if mod.get("id") == "totp":
                return bool(mod.get("enabled"))
        return False

    def test_owner_self_delete_is_refused_with_the_named_reason(self, live_client):
        """HA refuses the account that would carry out the deletion."""
        me = auth_tokens_core.current_user(live_client)
        with pytest.raises(HomeAssistantError) as excinfo:
            user_admin_core.delete_user(live_client, user_id=me["id"])
        assert excinfo.value.code == "no_delete_self"

    def test_setup_mfa_unknown_module_names_no_module(self, hass_instance):
        r = self._run(
            hass_instance, "auth", "mfa", "setup", "--module", "totypo",
            token=hass_instance["token"],
        )
        assert r.returncode != 0
        assert "no_module" in r.stderr
        assert "Traceback" not in r.stderr

    def test_depose_unknown_module_id_answers_disable_failed(self, hass_instance):
        r = self._run(
            hass_instance, "auth", "mfa", "depose", "does-not-exist", "--yes",
            token=hass_instance["token"],
        )
        assert r.returncode != 0
        assert "disable_failed" in r.stderr

    def test_depose_module_owner_never_enabled_is_a_silent_done(
        self, hass_instance, live_client
    ):
        """HA answers `done` even when nothing was enabled — the documented
        silent success. The owner must stay WITHOUT totp afterwards."""
        me_before = auth_tokens_core.current_user(live_client)
        enabled_before = self._mfa_enabled_for(live_client)
        r = self._run(
            hass_instance, "auth", "mfa", "depose", "totp", "--yes",
            token=hass_instance["token"],
        )
        assert r.returncode == 0, r.stderr
        assert json.loads(r.stdout) == "done"
        me_after = auth_tokens_core.current_user(live_client)
        assert me_after["id"] == me_before["id"]
        assert self._mfa_enabled_for(live_client) == enabled_before

    def test_full_enroll_depose_and_delete_workflow(
        self, hass_instance, live_client, anon_client
    ):
        """Pilot user, end to end:

        create user + credential → log in AS the pilot → start the totp
        flow (secret comes back in description_placeholders) → finish it
        with a real pyotp code → MFA shows enabled → depose → disabled →
        delete the pilot → a second delete answers not_found.
        """
        created = user_admin_core.create_user(live_client, name="MFA pilot")
        user_id = created["user"]["id"]
        try:
            user_admin_core.create_credential(
                live_client,
                user_id=user_id,
                username=self.PILOT_USERNAME,
                password=self.PILOT_PASSWORD,
            )
            pilot_login = auth_login_core.login(
                anon_client,
                username=self.PILOT_USERNAME,
                password=self.PILOT_PASSWORD,
            )
            pilot = HomeAssistantClient(
                url=hass_instance["url"], token=pilot_login["access_token"], timeout=30
            )

            form = user_admin_core.setup_mfa(pilot, mfa_module_id="totp")
            assert form["type"] == "form"
            secret = form["description_placeholders"]["code"]
            code = pyotp.TOTP(secret).now()

            done = user_admin_core.setup_mfa(
                pilot, flow_id=form["flow_id"], user_input={"code": code}
            )
            assert done["type"] == "create_entry"
            assert self._mfa_enabled_for(pilot) is True

            # The CLI can do the same steps against the pilot's token.
            r_start = self._run(
                hass_instance, "auth", "mfa", "setup", "--module", "totp",
                token=pilot_login["access_token"],
            )
            assert r_start.returncode == 0, r_start.stderr
            form2 = json.loads(r_start.stdout)
            assert form2["type"] == "form"

            r_depose = self._run(
                hass_instance, "auth", "mfa", "depose", "totp", "--yes",
                token=pilot_login["access_token"],
            )
            assert r_depose.returncode == 0, r_depose.stderr
            assert json.loads(r_depose.stdout) == "done"
            assert self._mfa_enabled_for(pilot) is False

            # Re-enrol via the CLI to prove the finish step works from the
            # command line too, then clean up for the delete.
            r_start2 = self._run(
                hass_instance, "auth", "mfa", "setup", "--module", "totp",
                token=pilot_login["access_token"],
            )
            form3 = json.loads(r_start2.stdout)
            code3 = pyotp.TOTP(form3["description_placeholders"]["code"]).now()
            r_finish = self._run(
                hass_instance, "auth", "mfa", "setup",
                "--flow-id", form3["flow_id"], "--input", f"code={code3}",
                token=pilot_login["access_token"],
            )
            assert r_finish.returncode == 0, r_finish.stderr
            assert json.loads(r_finish.stdout)["type"] == "create_entry"
            assert self._mfa_enabled_for(pilot) is True

            r_depose2 = self._run(
                hass_instance, "auth", "mfa", "depose", "totp", "--yes",
                token=pilot_login["access_token"],
            )
            assert r_depose2.returncode == 0, r_depose2.stderr
        finally:
            admin_client = HomeAssistantClient(
                url=hass_instance["url"], token=hass_instance["token"], timeout=30
            )
            try:
                user_admin_core.delete_user(admin_client, user_id=user_id)
            except HomeAssistantError:
                pass
            with pytest.raises(HomeAssistantError) as excinfo:
                admin_client.ws_call("config/auth/delete", {"user_id": user_id})
            assert excinfo.value.code == "not_found"

    def test_user_create_delete_roundtrip_via_cli(self, hass_instance):
        """The user created by CLI can be retired by CLI."""
        created = user_admin_core.create_user(
            HomeAssistantClient(
                url=hass_instance["url"], token=hass_instance["token"], timeout=30
            ),
            name="Cli delete target",
        )
        user_id = created["user"]["id"]
        r_users = self._run(hass_instance, "auth", "users", token=hass_instance["token"])
        assert r_users.returncode == 0, r_users.stderr
        assert user_id in [u["id"] for u in json.loads(r_users.stdout)]
        r = self._run(
            hass_instance, "auth", "user", "delete", user_id, "--yes",
            token=hass_instance["token"],
        )
        assert r.returncode == 0, r.stderr
        with pytest.raises(HomeAssistantError) as excinfo:
            HomeAssistantClient(
                url=hass_instance["url"], token=hass_instance["token"], timeout=30
            ).ws_call("config/auth/delete", {"user_id": user_id})
        assert excinfo.value.code == "not_found"
