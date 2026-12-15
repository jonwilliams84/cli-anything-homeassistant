# cli-anything-homeassistant — Test Plan

## Test Inventory

| File              | Purpose                                                   | Planned tests |
|-------------------|-----------------------------------------------------------|---------------|
| `test_core.py`    | Unit tests with a mocked HTTP/WebSocket backend           | ~30           |
| `test_full_e2e.py`| E2E tests against a real Home Assistant instance + CLI    | ~12           |

Total target: **~42** tests.

## Unit Test Plan (`test_core.py`)

All unit tests use a synthetic `FakeClient` that records calls and returns
prepared responses. No real Home Assistant required.

### `core/project.py`
- Defaults applied when no config file exists.
- File values overridden by env vars (`HASS_URL`, `HASS_TOKEN`,
  `HASS_VERIFY_SSL`, `HASS_TIMEOUT`).
- Save round-trip: write → load → values match.
- `redact()` masks the token.
- File permissions set to 0600 after save.

### `core/system.py`
- `status()`, `config()`, `core_state()` return the expected payload.
- `error_log()` honors the `lines` tail argument.
- `components()` returns a list even when the API returns nothing.
- `system_health()` calls the right WS message type.

### `core/states.py`
- `list_states()` returns all; with `domain` filters correctly.
- `get_state()` rejects empty entity_id.
- `set_state()` builds payload with optional attributes.
- `list_domains()` and `count_by_domain()` aggregate by entity_id prefix.

### `core/services.py`
- `list_services()` honors `domain`.
- `call_service()` folds `target` and `service_data` into the body.
- `return_response=True` appends the query parameter.

### `core/events.py`
- `list_listeners()` returns list.
- `fire_event()` sends payload to the right path.
- `stream_events()` (v1.62) — the REST event bus (`GET /api/stream`, SSE):
  queued events replay in order and the per-event callback fires before any
  return; `types` becomes one comma-joined `restrict` query parameter
  (a comma inside a type is refused — it would silently widen the filter);
  stops at `max_events` with reason `max_events`; validates `duration_seconds > 0`,
  `max_events >= 1`, `on_event` callable, non-empty types; the client gets
  `read_timeout` = the duration, because the plain per-request timeout would
  kill an idle-but-healthy stream between HA's 50 s keepalives.
- CLI wiring (v1.62) — `event stream` echoes one JSON line per event and the
  summary carries `count` + `stopped_reason`; `--type` repeatable, `--max-events 0`
  means unlimited, `--duration` rides along as `read_timeout`.

### `core/template.py`
- `render()` returns the rendered text.
- Empty template raises ValueError.

### `core/registry.py`
- `list_areas()`/`list_devices()`/`list_entities()` invoke the right WS types.
- Entity domain filter and area filter helpers work.

### `core/automation.py`
- `trigger()` rejects non-`automation.*` IDs.
- `trigger(skip_condition=True)` includes the flag.
- `toggle/turn_on/turn_off/reload` call the right service.

### `core/script.py`
- `run()` rejects non-`script.*` IDs.
- `run(variables={...})` includes them.

### `core/domain.py`
- `turn_on`/`turn_off`/`toggle` reject unknown domains.
- Pass through to the right service call when valid.

### `core/history.py`
- `history()` builds path with start time.
- `logbook()` translates `hours` → start.

### `utils/homeassistant_backend.py`
- URL normalization (`localhost:8123` → `http://localhost:8123`).
- ws URL conversion (`http://` → `ws://`, `https://` → `wss://`).
- Bearer header attached to the requests session when token is set.
- `HomeAssistantError` raised on connection refused.
- `HomeAssistantError` raised on 401 with helpful message.

### CLI helpers
- `parse_kv_pairs()` JSON-decodes values when possible, falls back to strings.
- `parse_kv_pairs()` rejects malformed input.

## E2E Test Plan (`test_full_e2e.py`)

E2E tests boot a **real Home Assistant** instance using the installed
`homeassistant` Python package, in a temporary config directory. The fixture:

1. Creates a tmp config with `default_config:`.
2. Boots `python -m homeassistant --config <tmp>` in a subprocess.
3. Waits for `/api/` to become reachable.
4. Programmatically creates a long-lived access token by hitting the auth
   endpoints.
5. Runs CLI commands and verifies live behaviour.
6. On teardown, terminates the HA process.

### Workflow scenarios

1. **Connection workflow** — `config set` saves token; `config test`
   confirms the round trip; profile file has 0600 permissions.
2. **System introspection** — `system info` returns version; `system config`
   returns `latitude`/`longitude`/etc.; `system core-state` reports
   `running`; `system components` includes `default_config`.
3. **State read/write** — `state set sensor.test_temp 21.5
   --attr unit_of_measurement="°C"` then `state get sensor.test_temp`
   round-trips state and attribute.
4. **Service registry** — `service list` non-empty; `service domains`
   contains expected core domains (`homeassistant`, `persistent_notification`).
5. **Service call** — call `persistent_notification.create` with a unique
   message; verify a `persistent_notification.*` entity exists with the
   right attributes.
6. **Event fire** — fire a custom event and verify the bus accepted it
   (returned message includes the event type).
7. **Template render** — render `{{ now() }}` and verify the result is a
   non-empty ISO-ish string; render `{{ states("sensor.test_temp") }}`
   and verify it matches the value set earlier.
8. **Registry queries (WS)** — `area list`, `device list`, `entity list`
   each return JSON arrays and at least the entity registry has entries
   we created via `state set`.
9. **Domain helpers** — create `input_boolean.test_flag` via service call
   to `input_boolean.toggle` (exercising the dry-run path first).
10. **History/logbook** — `logbook --hours 24` returns a list (may be
    empty on a fresh instance).
11. **Subprocess CLI smoke** — `cli-anything-homeassistant --help`,
    `--json system info`, `--json state list --domain sensor` via the
    installed entry point using `_resolve_cli()`.
12. **End-to-end JSON output** — every command run with `--json` produces
    valid JSON that `json.loads()` accepts.

### Verified properties

- HTTP responses match expected JSON schemas.
- WebSocket messages produce valid registry entries.
- The CLI never silently drops mutations (state set is observable on read).
- `--dry-run` never reaches the API (verified by checking state didn't change).
- `_resolve_cli()` finds the installed `cli-anything-homeassistant` and the
  `[_resolve_cli]` line shows up in `-s` test output.

## Realistic Workflow Scenarios

### Scenario A: "Smart-home agent inspection"

Simulates an agent that lands in a fresh HA install and wants to learn
what's there:

```
config set → config test → system info → system components →
state domains → state counts → entity list --domain sensor
```

Verified: every step succeeds with valid JSON and the agent can build a
mental model of the install with no GUI.

### Scenario B: "Set a sensor and read it back"

Simulates a script that publishes external data into HA and then queries
it:

```
state set sensor.outdoor_temperature 18.3 --attr unit_of_measurement="°C" \
  --attr friendly_name="Outdoor"
state get sensor.outdoor_temperature
template render '{{ states("sensor.outdoor_temperature") | float }}'
```

Verified: the value persisted, the attributes round-tripped, the template
engine sees the new state immediately.

### Scenario C: "Trigger a service"

Simulates an agent reacting to an event:

```
service call persistent_notification create \
  --data title="Agent" --data message="Hello from CLI" --data notification_id="cli_test"
state get persistent_notification.cli_test
```

Verified: the persistent notification entity exists with the agent's
message in `attributes.message`.

### Scenario D: "Dry-run safety"

Simulates an agent that wants to inspect a request before sending it:

```
service call light turn_on --target entity_id=light.does_not_exist --dry-run --json
```

Verified: the response includes `"dry_run": true` and the API was not
contacted (HA error log unchanged).

## Notes / Limitations

- Home Assistant requires Python 3.13+; if the test environment has an older
  Python, the E2E tests will skip with a clear message and the suite should
  flag this as a coverage gap.
- The first boot of HA installs default_config dependencies; the fixture
  pre-installs them via `requirements_test_all.txt` to avoid surprise
  network calls during the test run.

---

## Test Results

Run with:

```bash
pip install -e .
pip install pytest requests-mock
pip install homeassistant home-assistant-frontend
CLI_ANYTHING_FORCE_INSTALLED=1 pytest tests/ -v
```

### Summary

| Metric                | Value           |
|-----------------------|-----------------|
| Total tests           | **95**          |
| Passing               | **95** (100%)   |
| Failing               | 0               |
| Execution time        | ~5.5 seconds    |
| Python                | 3.12.3          |
| Home Assistant        | 2025.1.4        |

### Pytest output (`pytest -v --tb=no`)

```
============================= test session starts ==============================
platform linux -- Python 3.12.3, pytest-9.0.3, pluggy-1.6.0
rootdir: /home/jonwi/CLI-Anything/homeassistant/agent-harness
configfile: pytest.ini
plugins: requests-mock-1.12.1

tests/test_core.py::TestProjectConfig::test_defaults_when_no_file PASSED
tests/test_core.py::TestProjectConfig::test_env_override PASSED
tests/test_core.py::TestProjectConfig::test_save_and_load_roundtrip PASSED
tests/test_core.py::TestProjectConfig::test_save_sets_0600 PASSED
tests/test_core.py::TestProjectConfig::test_redact PASSED
tests/test_core.py::TestSystem::test_status PASSED
tests/test_core.py::TestSystem::test_status_non_dict_wraps_message PASSED
tests/test_core.py::TestSystem::test_config_returns_dict PASSED
tests/test_core.py::TestSystem::test_core_state PASSED
tests/test_core.py::TestSystem::test_error_log_full PASSED
tests/test_core.py::TestSystem::test_error_log_tail PASSED
tests/test_core.py::TestSystem::test_components_list PASSED
tests/test_core.py::TestSystem::test_components_empty PASSED
tests/test_core.py::TestSystem::test_system_health_uses_ws PASSED
tests/test_core.py::TestStates::test_list_all PASSED
tests/test_core.py::TestStates::test_list_filter_domain PASSED
tests/test_core.py::TestStates::test_get_state_empty_id_raises PASSED
tests/test_core.py::TestStates::test_set_state_payload PASSED
tests/test_core.py::TestStates::test_set_state_no_attributes PASSED
tests/test_core.py::TestStates::test_list_domains PASSED
tests/test_core.py::TestStates::test_count_by_domain PASSED
tests/test_core.py::TestServices::test_list_all PASSED
tests/test_core.py::TestServices::test_list_filter_domain PASSED
tests/test_core.py::TestServices::test_list_domains PASSED
tests/test_core.py::TestServices::test_call_service_payload PASSED
tests/test_core.py::TestServices::test_call_service_return_response PASSED
tests/test_core.py::TestServices::test_call_service_validates PASSED
tests/test_core.py::TestEvents::test_list_listeners PASSED
tests/test_core.py::TestEvents::test_fire_event PASSED
tests/test_core.py::TestEvents::test_fire_event_validates PASSED
tests/test_core.py::TestTemplate::test_render PASSED
tests/test_core.py::TestTemplate::test_render_with_vars PASSED
tests/test_core.py::TestTemplate::test_render_validates PASSED
tests/test_core.py::TestRegistry::test_areas PASSED
tests/test_core.py::TestRegistry::test_devices PASSED
tests/test_core.py::TestRegistry::test_entities PASSED
tests/test_core.py::TestRegistry::test_filter_entities_by_domain PASSED
tests/test_core.py::TestRegistry::test_filter_devices_by_area PASSED
tests/test_core.py::TestAutomation::test_trigger_validates_id PASSED
tests/test_core.py::TestAutomation::test_trigger_skip_condition PASSED
tests/test_core.py::TestAutomation::test_toggle PASSED
tests/test_core.py::TestAutomation::test_reload PASSED
tests/test_core.py::TestScript::test_run_validates_id PASSED
tests/test_core.py::TestScript::test_run_with_vars PASSED
tests/test_core.py::TestDomainHelpers::test_turn_on_unknown_domain PASSED
tests/test_core.py::TestDomainHelpers::test_turn_on_light PASSED
tests/test_core.py::TestDomainHelpers::test_toggle_switch PASSED
tests/test_core.py::TestHistory::test_history_with_start PASSED
tests/test_core.py::TestHistory::test_logbook_with_hours PASSED
tests/test_core.py::TestBackend::test_normalize_base_no_scheme PASSED
tests/test_core.py::TestBackend::test_normalize_base_scheme PASSED
tests/test_core.py::TestBackend::test_normalize_base_invalid_raises PASSED
tests/test_core.py::TestBackend::test_ws_url_http PASSED
tests/test_core.py::TestBackend::test_ws_url_https PASSED
tests/test_core.py::TestBackend::test_bearer_header_set PASSED
tests/test_core.py::TestBackend::test_no_bearer_when_token_empty PASSED
tests/test_core.py::TestBackend::test_connection_refused_raises PASSED
tests/test_core.py::TestCLIHelpers::test_parse_kv_string PASSED
tests/test_core.py::TestCLIHelpers::test_parse_kv_int PASSED
tests/test_core.py::TestCLIHelpers::test_parse_kv_bool PASSED
tests/test_core.py::TestCLIHelpers::test_parse_kv_object PASSED
tests/test_core.py::TestCLIHelpers::test_parse_kv_invalid PASSED
tests/test_full_e2e.py::TestLiveSystem::test_status PASSED
tests/test_full_e2e.py::TestLiveSystem::test_config PASSED
tests/test_full_e2e.py::TestLiveSystem::test_core_state PASSED
tests/test_full_e2e.py::TestLiveSystem::test_components PASSED
tests/test_full_e2e.py::TestLiveSystem::test_error_log PASSED
tests/test_full_e2e.py::TestLiveStates::test_set_and_get PASSED
tests/test_full_e2e.py::TestLiveStates::test_list_with_domain PASSED
tests/test_full_e2e.py::TestLiveStates::test_count_by_domain PASSED
tests/test_full_e2e.py::TestLiveServices::test_list_includes_persistent_notification PASSED
tests/test_full_e2e.py::TestLiveServices::test_call_persistent_notification PASSED
tests/test_full_e2e.py::TestLiveServices::test_call_homeassistant_check_config PASSED
tests/test_full_e2e.py::TestLiveEvents::test_list_listeners PASSED
tests/test_full_e2e.py::TestLiveEvents::test_fire_event PASSED
tests/test_full_e2e.py::TestLiveTemplate::test_render_now PASSED
tests/test_full_e2e.py::TestLiveTemplate::test_render_state PASSED
tests/test_full_e2e.py::TestLiveRegistry::test_area_list PASSED
tests/test_full_e2e.py::TestLiveRegistry::test_device_list PASSED
tests/test_full_e2e.py::TestLiveRegistry::test_entity_list PASSED
tests/test_full_e2e.py::TestLiveAutomation::test_reload_succeeds PASSED
tests/test_full_e2e.py::TestLiveScript::test_reload_succeeds PASSED
tests/test_full_e2e.py::TestLiveLogbook::test_logbook_returns_list PASSED
tests/test_full_e2e.py::TestCLISubprocess::test_help_runs PASSED
tests/test_full_e2e.py::TestCLISubprocess::test_config_show_json PASSED
tests/test_full_e2e.py::TestCLISubprocess::test_config_test_json PASSED
tests/test_full_e2e.py::TestCLISubprocess::test_system_info_json PASSED
tests/test_full_e2e.py::TestCLISubprocess::test_system_config_json PASSED
tests/test_full_e2e.py::TestCLISubprocess::test_state_set_get_via_cli PASSED
tests/test_full_e2e.py::TestCLISubprocess::test_service_call_dry_run PASSED
tests/test_full_e2e.py::TestCLISubprocess::test_service_call_via_subprocess PASSED
tests/test_full_e2e.py::TestCLISubprocess::test_template_render_via_cli PASSED
tests/test_full_e2e.py::TestCLISubprocess::test_area_list_json_via_cli PASSED
tests/test_full_e2e.py::TestCLISubprocess::test_state_counts_via_cli PASSED
tests/test_full_e2e.py::TestCLISubprocess::test_state_list_ids_only PASSED

======================== 95 passed, 7 warnings in 5.51s ========================
```

### Coverage Notes

- **Core REST surface (`/api/`, `/api/config`, `/api/states`, `/api/services`,
  `/api/events`, `/api/template`, `/api/error_log`, `/api/components`,
  `/api/core/state`)** — fully covered by both unit and live E2E tests.
- **WebSocket registry surface (`config/area_registry/list`,
  `config/device_registry/list`, `config/entity_registry/list`,
  `system_health/info`)** — covered by unit tests + live E2E tests.
- **WebSocket subscriptions (`subscribe_events`)** — implementation is wired in
  the CLI (`event subscribe`) but full streaming verification requires a
  longer-running test; not in the automated suite.
- **Service domains tested live**: `homeassistant.check_config`,
  `persistent_notification.create`, `automation.reload`, `script.reload`.
- **Templating**: live render via the real Jinja engine.
- **Subprocess CLI**: 12 tests via `_resolve_cli("cli-anything-homeassistant")`
  with `CLI_ANYTHING_FORCE_INSTALLED=1` to guarantee the installed entry
  point is used.

### Known Limitations

- HA's `recovery_mode` requires the `home-assistant-frontend` package even
  though our test config doesn't enable `frontend`. This is documented in
  the README install notes.
- HA `2025.1.4` is the last release supporting Python 3.12; newer HA versions
  require Python 3.13+. The CLI itself supports Python 3.10+.

---

## Refine pass — daily-driver action shortcuts

This pass exposed orphan core modules that were already implemented but not
wired into the CLI, plus added a new `scenes` core module.

### New CLI groups wired

| Group              | Backing core module(s)                 | New tests added |
|--------------------|-----------------------------------------|-----------------|
| `scene`            | new `core/scenes.py`                    | unit + wiring + 2 live E2E |
| `weather`          | `core/weather_advanced.py`              | wiring + 1 live E2E |
| `shopping-list`    | `core/shopping_list.py`                 | wiring |
| `todo`             | `core/todos.py`                         | wiring |
| `lock`             | `core/service_shortcuts.py`             | wiring |
| `alarm`            | `core/service_shortcuts.py` (+`alarm_arm_vacation`) | unit + wiring |
| `search`           | `core/singletons.py::search_related`    | wiring + 1 live E2E |
| `entity expose`    | `core/expose_entity.py`                 | wiring + 1 live E2E |

### New / extended functions

- `core/scenes.py` (new): `list_scenes`, `activate`, `apply`, `create`,
  `reload`.
- `core/service_shortcuts.py`: added `alarm_arm_vacation`.

### Test results — refine pass

```
$ python3 -m pytest tests/ -q --tb=no --ignore=tests/test_full_e2e.py
1511 passed in 1.14s

$ python3 -m pytest tests/test_full_e2e.py -q --tb=no
39 passed in 7.45s
```

- **Before refine:** ~733 unit tests, 33 live E2E.
- **After refine:** 1,511 unit + 39 live E2E (added ~778 unit + 6 live tests).
- **Regressions:** 0.

The new tests live in:

- `tests/test_scenes.py` — unit tests for the new `core/scenes.py` module.
- `tests/test_cli_refine_wiring.py` — Click `CliRunner` wiring tests for all
  eight new groups; uses `make_client` monkey-patch to inject `FakeClient`.
- `tests/test_service_shortcuts.py` — three new tests for `alarm_arm_vacation`.
- `tests/test_full_e2e.py::TestCLISubprocess` — six new live tests:
  `test_scene_create_and_activate`, `test_scene_apply_adhoc`,
  `test_search_related_entity`, `test_entity_expose_list`,
  `test_weather_list_filters_to_domain`, `test_help_lists_new_groups`.

---

## Refine pass v2 — voice & multi-modal

This pass wired six more orphan modules into the CLI.

### New CLI groups wired

| Group              | Backing core module(s)                  | Tests added |
|--------------------|------------------------------------------|-------------|
| `camera`           | `core/camera_ws.py`                      | wiring (8)  |
| `device-automation`| `core/device_automation.py`              | wiring (4)  |
| `assist` (extensions: `agents`, `sentences`, `debug`, `satellites`, `languages`) | `core/conversation_advanced.py` | wiring (6) + 3 live (skip on older HA) |
| `assist-satellite` | `core/assist_satellite.py`               | wiring (4)  |
| `mobile-app`       | `core/mobile_app.py`                     | wiring (1)  |
| `media`            | `core/media_source.py`                   | wiring (5) + 1 live |

### Test config change

To exercise the new groups against a live HA boot, `tests/conftest.py` now
loads two more lightweight integrations into the test config:

- `conversation:` — required for the `assist` group's WS commands
- `media_source:` — required for `media browse`/`resolve`/`remove`

`assist_pipeline:` was NOT added (it pulls heavy STT/TTS dependencies).
The three live tests that need `assist_pipeline/*` WS commands or the
newer `conversation/agent/list` (introduced in HA versions after 2025.1.4)
skip cleanly via `_skip_if_unknown_command` rather than fail.

### Test results — refine pass v2

```
$ python3 -m pytest tests/ -q --ignore=tests/test_full_e2e.py
1539 passed in 1.19s

$ python3 -m pytest tests/test_full_e2e.py -q
41 passed, 3 skipped in 8.73s
```

- **Before pass v2:** 1,511 unit + 39 live E2E.
- **After pass v2:** 1,539 unit + 41 live E2E (+ 3 conditional skips).
- **Regressions:** 0.

The new tests live in:

- `tests/test_cli_refine_wiring_v2.py` — 28 CliRunner wiring tests covering
  camera, device-automation, assist extensions, assist-satellite, mobile-app,
  media.
- `tests/test_full_e2e.py::TestCLISubprocess` — 5 new live tests:
  `test_help_lists_v2_groups`, `test_media_browse_root_live`,
  `test_assist_languages_live`, `test_assist_satellites_live`,
  `test_assist_agents_live` (the last three skip on HA builds that don't
  ship the corresponding WS command).

---

## Refine pass v3 — sysadmin & auth

This pass wired the operations-and-auth orphans: per-integration WS log
control, refresh-token administration, full user CRUD with credentials,
category registry, integration manifests, analytics, OAuth application
credentials, repairs issue introspection, USB / Zigbee discovery, hardware
info, and the runtime error log.

### New CLI groups/subgroups wired

| Surface                       | Backing module        | Tests added |
|-------------------------------|-----------------------|-------------|
| `auth me`, `auth sign-path`   | `core/auth_tokens.py` | wiring (2) + 2 live |
| `auth tokens` extensions      | `core/auth_tokens.py` | wiring (6) + 1 live |
| `auth user` subgroup          | `core/user_admin.py`  | wiring (7) |
| `category`                    | `core/categories.py`  | wiring (6) + 1 live |
| `logger info-ws / level-get / level-set` | `core/logger_ws.py` | wiring (4) + 1 live |
| `system manifest`             | `core/system_ops.py`  | wiring (2) + 1 live |
| `system analytics`            | `core/system_ops.py`  | wiring (3) + 1 live |
| `system app-credentials`      | `core/system_ops.py`  | wiring (2) |
| `system issue`                | `core/system_ops.py`  | wiring (3) |
| `system usb-scan`, `zha-permit-join` | `core/singletons.py` | wiring (2) |
| `system hardware-info / board-info / cpu-info` | `core/hardware_info.py` | wiring (3) |
| `system log errors / clear / write` | `core/system_log.py` | wiring (4) + 1 live |

### Test results — refine pass v3

```
$ python3 -m pytest tests/ -q --ignore=tests/test_full_e2e.py
1583 passed in 1.25s

$ python3 -m pytest tests/test_full_e2e.py -q
50 passed, 3 skipped in 11.26s
```

- **Before pass v3:** 1,539 unit + 41 live E2E.
- **After pass v3:** 1,583 unit + 50 live E2E.
- **Regressions:** 0.

New tests in:

- `tests/test_cli_refine_wiring_v3.py` — 44 CliRunner wiring tests across
  auth core extensions, auth tokens, auth user, category, logger WS variants,
  system extensions, and the system_log subgroup.
- `tests/test_full_e2e.py::TestCLISubprocess` — 9 new live tests:
  `test_help_lists_v3_groups`, `test_auth_me_live`, `test_auth_sign_path_live`,
  `test_auth_tokens_list_live`, `test_logger_info_ws_live`,
  `test_system_manifest_list_live`, `test_system_log_errors_live`,
  `test_system_analytics_get_live`, `test_category_list_live`. Each `WS`-
  backed one skips cleanly via `_skip_if_unknown_command` on older HA builds.


## Refine pass v4 — entity-control shortcuts

Added ergonomic per-domain shortcut groups so agents don't have to hand-craft
`service call <domain> <svc> -d '<json>'` for everyday entity control. Each
group is a thin wrapper over `services/<domain>/<service>` with typed Click
options and prefix-validated entity_ids.

### New CLI groups wired

| Group          | Backing module        | Subcommands |
|----------------|-----------------------|-------------|
| `light`        | `core/entity_control.py` | `on`, `off`, `toggle` |
| `media-player` | `core/entity_control.py` | `play`, `pause`, `stop`, `play-pause`, `next`, `previous`, `volume-set`, `volume-up`, `volume-down`, `mute`, `select-source`, `select-sound-mode`, `play-media`, `shuffle`, `repeat`, `clear-playlist`, `turn-on`, `turn-off`, `join`, `unjoin` |
| `climate`      | `core/entity_control.py` | `set-temperature`, `set-hvac-mode`, `set-fan-mode`, `set-preset`, `set-humidity`, `set-swing`, `turn-on`, `turn-off` |
| `cover`        | `core/entity_control.py` | `open`, `close`, `stop`, `toggle`, `set-position`, `set-tilt`, `open-tilt`, `close-tilt`, `stop-tilt` |
| `fan`          | `core/entity_control.py` | `turn-on`, `turn-off`, `toggle`, `set-percentage`, `set-preset`, `set-direction`, `oscillate`, `increase`, `decrease` |
| `vacuum`       | `core/entity_control.py` | `start`, `stop`, `pause`, `return-to-base`, `locate`, `clean-spot`, `set-fan-speed`, `send-command` |
| `humidifier`   | `core/entity_control.py` | `turn-on`, `turn-off`, `toggle`, `set-humidity`, `set-mode` |
| `water-heater` | `core/entity_control.py` | `turn-on`, `turn-off`, `set-temperature`, `set-operation-mode`, `set-away-mode` |
| `valve`        | `core/entity_control.py` | `open`, `close`, `stop`, `toggle`, `set-position` |
| `lawn-mower`   | `core/entity_control.py` | `start`, `pause`, `dock` |
| `siren`        | `core/entity_control.py` | `on`, `off`, `toggle` |
| `remote`       | `core/entity_control.py` | `turn-on`, `turn-off`, `toggle`, `send-command`, `learn-command`, `delete-command` |
| `number`       | `core/entity_control.py` | `set` |
| `select`       | `core/entity_control.py` | `set`, `next`, `previous`, `first`, `last` |
| `button`       | `core/entity_control.py` | `press` |
| `text`         | `core/entity_control.py` | `set` |
| `notify`       | `core/entity_control.py` | `send` |

### Test results — refine pass v4

```
$ python3 -m pytest tests/ -q --ignore=tests/test_full_e2e.py
1755 passed in 1.53s
```

- **Before pass v4:** 1,583 unit tests.
- **After pass v4:** 1,755 unit tests (+172).
- **Regressions:** 0.

New tests in:

- `tests/test_entity_control.py` — 120 unit tests against the `entity_control`
  core module. Each function is exercised for happy path, prefix validation,
  drop-None semantics, and range/value validation where applicable.
- `tests/test_cli_entity_control_wiring.py` — 52 Click-runner wiring tests
  covering every new subcommand against the recorded `service_calls` log of
  the shared `FakeClient`.

## Refine pass v5 — powercalc CLI + entity prune + recorder top + backup size

This pass addressed gaps that surfaced during real-world sessions:

1. **No `powercalc` CLI group** — `core/powercalc.py` already had the safety
   wrappers, but every operation went through ad-hoc `python3 <<PY`. Wired a
   full Click surface: `list`, `create`, `set-template`, `set-power`,
   `reload`, plus nested `group` (members/add-members/remove-members/set-members).
2. **No entity-prune command** — the 96.7k UniFi cleanup was hand-rolled.
   Added `entity restored`, `entity orphans`, and `entity prune` (with
   `--platform`/`--restored`/`--orphan`/`--disabled-by`/`--entity-id`
   filters, default-dry-run, user-disabled protection, per-entity
   error tolerance via `bulk_remove_entities`).
3. **`backup list/show` always returned `size: null`** — HA stores `size`,
   `protected`, and `agent_ids` per agent. Added `_enrich()` in
   `core/backup.py` that promotes these to top-level fields, and updated
   the CLI list view to read them.
4. **No "what's eating the recorder" probe** — added `recorder top`
   (state-change count per entity over `--hours`, with `--domain` scope).

### New CLI groups / commands wired

| Surface                              | Backing module          |
|--------------------------------------|-------------------------|
| `powercalc list/create/set-template/set-power/reload` | `core/powercalc.py` |
| `powercalc group {members,add-members,remove-members,set-members}` | `core/powercalc.py` |
| `entity restored / orphans / prune`  | `core/registry.py` (new: `remove_entity`, `bulk_remove_entities`, `find_restored_entities`, `find_orphan_entities`) |
| `recorder top`                       | `core/recorder.py` (new: `top_entities`) |
| `backup list` (size promotion fix)   | `core/backup.py` (new: `_enrich`) |

### Test results — refine pass v5

```
$ python3 -m pytest tests/ -q --ignore=tests/test_full_e2e.py
1797 passed in 1.54s
```

- **Before pass v5:** 1,755 unit tests.
- **After pass v5:** 1,797 unit tests (+42).
- **Regressions:** 0.

New tests in:

- `tests/test_v5_refine_core.py` — 26 unit tests against the new core
  helpers (backup enrichment, powercalc list/reload/set-template/set-power
  flow incl. the fixed-step menu traversal, registry remove/bulk-remove
  with per-entity error tolerance + progress callback, find_restored and
  find_orphan classification, recorder.top_entities ordering/domain
  filter/limit/unknown-mode rejection).
- `tests/test_v5_refine_cli_wiring.py` — 16 CliRunner wiring tests
  covering every new CLI surface end-to-end against the recorded
  FakeClient `service_calls`/`ws_calls` log.

## Refine pass v6 — powercalc calibration & audit (v1.37.0)

Driven by the EV-charger fix session, which surfaced two things:
the powercalc Home Total was sitting at 20 % coverage of the smart
meter, and there was no way to know which sub-groups deserved attention
without eyeballing the energy dashboard. Built four new commands:

1. **`powercalc audit`** — passive coverage report. Reads `--hours` of
   history for the smart-meter and the Home Total powercalc rollup,
   computes time-weighted means, gap, and coverage ratio. Then ranks
   every `Power · …` sub-group by its mean contribution. Read-only.

2. **`powercalc calibrate <entry_id>`** — active single-shot. Takes a
   baseline measurement → calls `--service-on` against `--target` →
   waits for stabilisation → takes a load measurement → computes delta.
   Optional `--service-off` returns the device to baseline after. With
   `--apply`, writes the delta into the entry's fixed power via
   `powercalc set-power`.

3. **`powercalc calibrate-template <entry_id>`** — active multi-step
   for variable devices. Walks the device through each value in
   `--states`, measures delta per state, fits a piecewise Jinja
   template keyed on `--attribute`, and optionally writes via
   `powercalc set-template`.

4. **`powercalc auto-calibrate`** — *passive median-of-transitions*.
   Scans recorder history over `--hours`, finds clean ON→OFF / OFF→ON
   transitions for every powercalc virtual_power entry's source entity
   (rejecting any whose smart-meter delta is contaminated by other
   tracked devices changing within `±--quiet-seconds`), takes the
   median across N clean samples, and proposes a fixed_power update.
   Default dry-run; `--apply` commits.

The four together cover all three calibration shapes:
"actively flip a switch", "actively walk through states", and "passively
mine my history".

### Test results — v1.37.0

```
$ python3 -m pytest tests/ -q --ignore=tests/test_full_e2e.py
1814 passed in 1.55s
```

- **Before:** 1,797 unit tests.
- **After:** 1,814 (+17). 0 regressions.

New tests in `tests/test_powercalc_calibration.py`:

- `TestMeasure` (2) — averaging across multiple reads + skipping
  unavailable readings.
- `TestTimeWeightedMean` (3) — basic time-weighted math, empty input,
  single-point degenerate case.
- `TestAudit` (1) — full end-to-end: smart-meter mean, home-total
  mean, coverage ratio, group ranking by contribution.
- `TestCalibrate` (2) — baseline+load delta computation + service-call
  recording; `--apply` writes via `powercalc.set_fixed_power`.
- `TestCalibrateTemplate` (1) — walks five state values, builds
  template referencing the source entity, mid-point cuts as expected.
- `TestAutoCalibrate` (3) — finds clean transitions while rejecting
  noisy ones (other-device within ±quiet-seconds), `--apply` writes
  the median, low-sample-count is reported with a `skip_reason`.
- `TestCli` (5) — CLI wiring for all four commands.

### Live verification (against home.k8s.home)

```
$ cli-anything-homeassistant --json powercalc audit --hours 1 --top 5
window: 1.0h
smart_meter: mean=5634W min=798 max=10830
home_total:  mean=4017W min=914 max=10936
delta_mean: 1617W  coverage: 0.713
top 5 groups by contribution:
   40.1%  mean=2288W  Power · Outside
   20.2%  mean=1152W  Power · Ground Floor
   15.1%  mean= 860W  Power · Office
   10.2%  mean= 584W  Power · Appliances
    5.3%  mean= 302W  Power · Upstairs
```

The Outside group's 40 % share confirms the EV-charger fix from the
prior session is now the dominant contribution. Coverage is 71 % over
this window (was 20 % before the fix).

## Refine pass v7 — Tier-2 regression calibration (v1.38.0)

Where v1.37.0's `auto-calibrate` does median-of-clean-transitions, this
pass fits a linear regression of the smart-meter signal against the
binary on/off state of every tracked device simultaneously. Two cases
this catches that the median approach misses:

* Devices that always switch in concert with another device — the
  transition filter rejects too many candidates.
* Devices with no clean OFF→ON transitions (e.g. fridges that cycle
  continuously).

The per-device regression coefficient is the expected smart-meter
delta when that device is on, holding every other tracked device
fixed — which is what powercalc's fixed_power should be set to.
Output also reports R² (model quality) and per-coefficient 95 %
confidence interval.

### Implementation

* `core/powercalc_regression.py::regress(client, *, hours,
  interval_seconds, ...)` — pulls per-device + smart-meter history,
  resamples to a 1-min grid, drops always-on / always-off devices,
  fits OLS via `numpy.linalg.lstsq`, reports per-coefficient std-err
  + CI, and optionally writes via `powercalc.set_fixed_power`.

* `core/powercalc_regression.py::_fit_ols(X, y)` — pure-numpy OLS:
  adds the intercept column, computes residuals, R², and the
  variance-covariance matrix for per-coefficient standard errors.

* CLI: `powercalc regress [--hours 168] [--interval 60]
  [--title-contains <substr>] [--min-on 0.005] [--min-off 0.005]
  [--apply]`. Default dry-run.

New dependency: `numpy>=1.24` (already a transitive of Home Assistant
core, so no fresh install impact).

### Test results — v1.38.0

```
$ python3 -m pytest tests/ -q --ignore=tests/test_full_e2e.py
1826 passed in 1.57s
```

- **Before:** 1,814 unit tests.
- **After:** 1,826 (+12). 0 regressions.

New tests in `tests/test_powercalc_regression.py`:

- `TestEncoders` (2) — binary on/off classification of state strings.
- `TestResample` (2) — forward-fill onto a fixed grid; numeric encoder
  for the smart-meter target.
- `TestFitOls` (1) — recovers known coefficients from synthetic data
  to within ±2W and R² > 0.99.
- `TestRegress` (5) — end-to-end:
  - Two-device synthetic dataset (800W + 200W); regression recovers
    both to within ±5W including per-coef CI computation.
  - Always-on device is dropped with `drop_reason` (no variance).
  - `--apply` writes via `set_fixed_power`.
  - Empty-history input short-circuits with a warning.
  - Title-filter is forwarded to `powercalc.list_entries`.
- `TestCli` (2) — `powercalc regress --hours/--interval/--title-contains
  /--min-on/--min-off/--apply` flag wiring.

---

## v1.39.0 — refine pass: zone / webhook / image / profiler

Four new command groups + core modules, all wired into the CLI's main Click
tree and covered by isolated FakeClient unit tests.

### New core modules

* `core/zone.py` — storage zone CRUD via `config/zone/*` WS, plus
  `list_state_zones()` and `entities_in_zone()` helpers built off the
  state machine.
* `core/webhook.py` — webhook discovery (aggregates `webhook/list` WS,
  automation YAML triggers, and `mobile_app/list_for_user`) + `trigger`
  (POST/PUT/GET/HEAD on `/api/webhook/<id>`) + `generate_id` + cloudhook
  CRUD via `cloud/cloudhook/*`.
* `core/image.py` — `image.*` entity domain: listing with attribute
  scrubbing, `auth/sign_path`-minted proxy URLs, binary snapshot to disk
  (signed or direct), and `subscribe_updates` for state-changed events.
* `core/profiler.py` — thin service wrappers over every `profiler.*`
  service plus a `status` probe that reads `/api/components` and
  `/api/services` to confirm the integration is loaded.

### New CLI groups

| Group | Commands |
|-------|----------|
| `zone` | `list`, `state-list`, `find`, `create`, `update`, `delete`, `entities` |
| `webhook` | `list`, `trigger`, `generate-id`, `cloudhooks`, `cloudhook-create`, `cloudhook-delete` |
| `image` | `list`, `show`, `snapshot`, `proxy-url`, `subscribe` |
| `profiler` | `start`, `memory`, `dump-log-objects`, `log-thread-frames`, `log-event-loop-scheduled`, `log-current-tasks`, `lru-stats`, `set-asyncio-debug`, `log-events`, `status` |

### Test results — v1.39.0

```
$ python3 -m pytest tests/ -q --ignore=tests/test_full_e2e.py
1904 passed in 1.91s
```

- **Before:** 1,826 unit tests.
- **After:** 1,904 (+78). 0 regressions.

Breakdown of new tests:

- `tests/test_zone.py` (20) — `list/find/create/update/delete` happy paths
  + boundary cases (empty ident, missing coords, partial update payloads,
  passive flag) + `list_state_zones` filtering + `entities_in_zone`
  resolution by entity_id and by friendly_name.
- `tests/test_webhook.py` (21) — registered list, automation-trigger
  discovery (both `trigger` and `triggers` schema variants), aggregator
  totals, `trigger()` with POST happy path / unknown-id guard + bypass /
  bad-method / GET-via-session, `generate_id` uniqueness, cloudhooks dict
  flattening, cloudhook create/delete payload shape.
- `tests/test_image.py` (19) — listing with and without attributes,
  proxy-url signed and unsigned paths (verifies `auth/sign_path` call
  shape), `snapshot()` direct + signed (header-stripping check) +
  overwrite guard + missing-session error path, `subscribe_updates`
  entity-id filtering via `SubscribingFakeClient`.
- `tests/test_profiler.py` (18) — every `profiler.*` service has a
  payload-shape assertion, plus `seconds<=0` rejection on `start` /
  `memory`, plus a `status` test that reads from
  `/api/components` + `/api/services` and gracefully degrades when
  `client.get` raises.

All new code paths are exercised by FakeClient (no live HA required for
unit tests). E2E coverage against a real HA instance lands via the
existing `tests/test_full_e2e.py` harness when run with a populated
`homeassistant` install.

---

## Refine pass — v1.48.0 (script-engine primitives)

### Gap that motivated it

`websocket_api/commands.py` exposes 4 commands the harness had never wrapped —
the ones behind HA's automation/script *editor*:

| WS command        | Was covered? | Now                                   |
|-------------------|--------------|---------------------------------------|
| `execute_script`  | no           | `action run`                          |
| `validate_config` | no           | `action validate` / `validate-automation` / `validate-script` |
| `test_condition`  | no           | `action test-condition`               |
| `entity/source`   | no           | `entity source`                       |

### New module

* `core/script_engine.py` — `execute_script`, `build_service_action`,
  `run_service_action`, `validate_config`, `normalize_automation_config`,
  `validate_automation_config`, `validate_script_config`, `test_condition`,
  `condition_holds`, `test_conditions`, `entity_source`, `entity_source_for`,
  `sources_by_integration`.

### New CLI surface

| Group | Commands |
|-------|----------|
| `action` | `run`, `validate`, `validate-automation`, `validate-script`, `test-condition` |
| `entity` | `source` (new subcommand) |

### Test results — v1.48.0

```
$ python3 -m pytest tests/ -q
3041 passed, 4 skipped in 17.53s
```

- **Before:** 2,910 passed, 4 skipped.
- **After:** 3,041 passed, 4 skipped (+131). 0 regressions.

Breakdown of new tests:

- `tests/test_script_engine.py` (71) — `execute_script` sequence coercion
  (single mapping → list), variable inclusion/omission, `None`-result
  normalization, every `ValueError` guard (empty sequence, non-mapping step,
  bad `domain.service`, bad variables); `validate_config` block selection
  (including "an explicitly empty block must still be sent"); legacy
  `trigger:`/`condition:`/`action:` → plural normalization with plural
  winning on conflict; verdict folding (`valid`/`checked`/`errors`, including
  an invalid block with no error text); `test_condition` mapping + template-
  string shorthand + variables; `test_conditions` per-item error tolerance
  (first item raises, second still evaluates); `entity/source` flat map,
  single lookup, unknown-entity `None`, grouping, filtering, and a
  non-mapping source value falling into `unknown`.
- `tests/test_cli_action_wiring.py` (42) — CliRunner over every new command:
  inline JSON vs `-file` input, mutually-exclusive flag rejection
  (`--service` + `--sequence`, `--data` without `--service`, inline + file),
  invalid-JSON messaging, `--dry-run` making zero WS calls, `--exit-code`
  semantics on true/false conditions, non-zero exit + reason text on invalid
  automation/script configs, `entity source` in all four modes, plain
  (non-`--json`) output, and help-surface registration.
- `tests/test_full_e2e.py` (+18) — against a **real booted HA**:
  `execute_script` really creating a persistent notification (verified via
  `notifications list`), the `--service` shorthand, `--dry-run`,
  `validate_config` genuinely rejecting `trigger: not_a_real_trigger`,
  `validate-automation` on good and broken files (exit code checked),
  `test_condition` on true/false templates (exit 0 vs exit 1), `entity/source`
  cross-checked against `--by-integration` (counts must match) and a
  single-entity lookup, plus a validate → run → verify workflow. The
  `TestLiveScriptEngineCore` class exercises the same paths at core-module
  level, including live variable rendering and batch error tolerance.

### Regression caught by these tests

New commands appended to `homeassistant_cli.py` after the
`if __name__ == "__main__": main()` guard are silently never registered under
`python -m cli_anything.homeassistant.homeassistant_cli` (the e2e
`_resolve_cli` fallback), because `main()` runs before the rest of the module
body. All 8 new subprocess e2e tests failed with `No such command 'action'`
until the block was moved above the guard. Unit tests alone would not have
caught it — the CliRunner imports the module, so the guard never fires.

---

## Refine pass (v1.49.0) — target / transfer / prefs

### How the pass was scoped

Not from the docs: HA's own source ships inside the running container at
`/usr/src/homeassistant`, so the surface this instance ACTUALLY serves was
enumerated from it and diffed against every string this harness sends.

```
HA 2026.8.1 registers          304 websocket commands
  harness already sent         183
  not sent, integration loaded  86
  not sent, not loaded here     35   (knx, lcn, dynalite, hassio, history_stats)

113 REST views; 52 not referenced (loaded integrations only)
```

**The count needed a correction before it meant anything.** Matching
`vol.Required("type"): "..."` finds 309 — five of which are the energy
integration's SOURCE kinds (`solar`, `gas`, `battery`, `water`, `grid`) sitting
inside a schema, not commands. Requiring the `websocket_command(` decorator in
scope drops exactly those five.

### New unit tests

- `tests/test_targets.py` (12) — target building from repeatable options; the `expand_group` asymmetry
  (FALSE for `extract`, TRUE for the `*_for_target` trio — HA's own defaults);
  and `missing_*` surfacing.
- `tests/test_transfer.py` (16) — `agent_id` as repeated PAIRS rather than a
  dict (HA reads it with `getall()`); the directory-destination filename rule;
  the `file` field name `/api/file_upload` demands; the media content-type
  refusal; and that the download result does NOT claim the content was
  verified, only the size.
- `tests/test_prefs_labs.py` (28) — labs list/enabled-only/update with
  `create_backup` sent explicitly; AI Task partial updates (omitting a key
  leaves it alone, sending None clears it); the HTTP stable/pending split;
  automatic entity ids where `None` is an ANSWER; recorder `disabled_by`;
  the composite-split reverse index; intent slot shape;
  and both TTS corrections.
- `tests/test_cli_refine_wiring_v4.py` (38) — every new command through
  CliRunner, including that `prefs entity-naming` READS without prompting, and a registration check that
  every new group is actually attached to `cli` (a group defined and never
  attached looks fine in the source and does not exist).

### What testing changed

- **The CLI's error handling only worked from one entry point.** Three wiring
  tests failed with an EMPTY `result.output` while the message was plainly
  correct — because `HomeAssistantError`/`ValueError` were caught in `main()`
  alone, so the same failure was a clean `error: …` under the console script
  and an uncaught exception under `python -m`, under an embedding caller, and
  under CliRunner. Fixed by catching on the root group instead. Found by a
  test, not by review.
- **`split_for` could never find a device.** The composite-split map is keyed
  by a COMPOSITE id: measured on a live instance, 0 of 51 keys were also a
  `primary_id` and none of the 102 split ids was a key. The first version
  looked devices up as keys and returned an empty `split_ids` for a device
  that was genuinely split.
- **The download claimed too little.** The docstring said HA sends no
  `Content-Length`. It does — a real 195MB backup declared 204523520 and wrote
  exactly that — so a truncated transfer IS detectable and `size_matches`
  now reports it. The same result also had `encrypted` inferred from whether a
  password was passed, which is not the same thing and was simply wrong; the
  guess was removed rather than corrected.
- **`media search` on the root RAISES.** The first version's docstring said an
  unsupported source contributes nothing to an empty result. Measured: the root
  and `media-source://frigate` answer `search_not_supported`,
  `media-source://music_assistant` answers `search_media_failed`, and only
  `media-source://media_source` returns a list.
- **The media upload endpoint filters by content type** and the client was
  hard-coding `application/octet-stream`. HA answers a bare 400 and logs
  "Content type not allowed" server-side only — found by reading
  `kubectl logs`, not from the response.


### The base was never checked out, and three finished groups were binned

Work started on whichever branch the checkout was sitting on — a stale
`fix-ruff` — with no `git fetch` first. `origin/main` was **already 15 commits
ahead before the first line was written**, one of them a v1.48.0 that covered
`validate_config` / `test_condition` / `execute_script` / `entity/source` as
the `action` group and device-class units as `entity convertible-units`. A
`validate` group, a `units` group and `target source` were written, tested,
exercised against the live instance — and then deleted rather than shipped as a
second command for the same websocket call. Two commands for one job is worse
than either.

This was not drift discovered late; it was a base nobody looked at.
`git fetch origin && git checkout -b <branch> origin/main` is one command and
it goes first. Recorded in CLAUDE.md.

### Results

```
tests/ (unit lane) .................. 3238 passed in 5.2s   (was 3193)
tests/test_full_e2e.py .............. 160 collected, 13 new
live 2026.8.1 instance .............. 29 commands, 29 passed, 0 failed
```

**The e2e lane skips without the `homeassistant` package**, which boots a
throwaway HA in a temp config dir — it is not installed in this environment
and all 160 skip here. That is why every command was additionally run against
the production 2026.8.1 instance, including a real 195MB backup download
(opened with `tarfile`: `backup.json` + `homeassistant.tar.gz`), a real
multipart file upload, and a real media upload that was removed again
afterwards. A test that only skips is not evidence.

---

## v1.50.0 — `assist run` (`assist_pipeline/run`) and a third websocket shape

### Scope

Re-enumerated HA's websocket + REST surface from the installed source and
diffed it against every string this harness sends. 23 websocket commands and
37 REST views came back uncovered, and almost all of them belong to
integrations this harness cannot reach (KNX, LCN, iOS, Nest, UniFi Protect,
Plex, Reolink, hassio/supervisor, onboarding). **One core command was missing,
and it was the one that makes a voice assistant do anything:**
`assist_pipeline/run`.

### What could not be tested live, stated plainly

`assist_pipeline` requires `pyspeex-noise`, whose wheel does not build in this
environment (`pymicro-vad` does; `pyspeex-noise` fails to compile). The e2e
Home Assistant therefore never loads the integration, and `assist run` answers
`unknown_command` against it. `tests/test_full_e2e.py::test_assist_run_live`
**skips**, and the skip is the honest result — the alternative was a test that
asserts nothing and reads as green.

So the verification was moved to where it could be real.

### `tests/test_ws_run_events.py` — a real server, not another fake

The new transport is exercised against an **aiohttp websocket server that
implements HA's protocol from the other side**: the `auth_required` handshake,
an empty `result` ack, and binary frames decoded exactly as
`components/websocket_api/http.py` does them —
`handler = data[0]; payload = data[1:]`.

A WAV goes in through `assist run --start-stage stt` and the server reassembles
it and reports the byte count back through a `stt-end` event, which the test
compares against the file. Wrong framing does not produce a subtly wrong
assertion there — it hangs, or the handler byte is wrong, or the end-of-stream
frame never arrives. That is the class of bug a `FakeClient` structurally
cannot catch, because a fake built from the same misunderstanding agrees with
it.

Covered against the real socket: auth + command dispatch, terminal-event
collection, a failed ack carrying HA's `code`, a run that never ends becoming
an error rather than a hang, other subscription ids and server-sent binary
being ignored, live `on_event` delivery, handler-byte framing, empty-payload
termination, chunking of a 3-second file, and text runs sending no binary.

### Bugs the tests found while being written

- **The ack is not the start.** The first version read the binary handler id
  straight out of the collected events inside `on_ack`, and found an empty
  list every time: HA sends the empty `result` and only *then* emits
  `run-start`. Against a fake that delivered events before the ack this would
  have passed. The sender now waits on `run-start`.
- **The collector raced HA's own timeout.** Passing `--timeout` to both the
  pipeline and the transport meant the client gave up at the same instant the
  server was composing its `error`/`timeout` answer, replacing a real
  diagnosis with a local "did not finish". The transport now gets a 5s grace.
- **The protocol server leaked pending tasks.** The deliberately-silent
  behaviour left an awaiting task when the loop stopped, printing "Task was
  destroyed but it is pending!" into every test session. Teardown now runs on
  the loop's own thread after `run_forever` returns.

### Results

```
before ......................... 3799 passed, 28 skipped
after .......................... 3885 passed, 30 skipped   (+86, 0 regressions)

test_assist_pipeline_run.py .... 50 passed   (payloads, framing, WAV, summary)
test_ws_run_events.py .......... 12 passed   (real websocket server)
test_cli_assist_run_wiring.py .. 18 passed   (options + clean-error contract)
test_full_e2e.py ...............  6 added    (4 pass, 2 skip: no pipeline here)

ruff check cli_anything/ ....... All checks passed
```

The 2 new skips are `test_assist_run_live` (no `assist_pipeline` on this
build). The three local-refusal e2e tests — reversed stages, `stt` without
audio, `run` in `--help` — pass on any build, because those checks are
client-side by design.

---

## v1.51.0 — binary media proxy endpoints (`camera snapshot` / `capture`, `image capture`, `media-player artwork`)

Scoped by re-enumerating the running version's surface (235 websocket
commands, 88 REST views on 2025.1.4) and diffing it against every string the
harness sends. Websocket coverage was already 204/235 with the remainder
belonging to unreachable integrations (KNX, LCN, dynalite). The gap was on the
REST side: four binary GET views that nothing called — the ones that return
pixels.

### Why a FakeClient was not enough here

Every other command in this harness sends JSON and reads JSON, so a fake that
records the call proves the call. These commands implement a **wire format**:
multipart streams framed by Home Assistant's own writers. A fixture written by
the author of the parser encodes the same reading of the protocol twice and
agrees with itself.

`tests/test_media_proxy_stream.py` therefore serves the camera route by
calling `homeassistant.components.camera.async_get_still_stream` — the actual
function behind `/api/camera_proxy_stream` — over a real TCP socket, and
builds the image route from the image component's own `FRAME_SEPARATOR` /
`FRAME_BOUNDARY` constants. The client reads it with the same `requests`
session it uses in production.

### Bugs the tests found while being written

- **A stalled stream was a traceback, not a deadline.** `_iter_parts` checked
  its deadline only *between* socket reads, so a camera that stops sending
  (the normal state of a static entity — HA writes only when the image
  CHANGES) blocked until the socket read timeout and then let
  `requests.exceptions.ConnectionError` escape. Note the type: a read timeout
  surfaces as `ConnectionError` wrapping urllib3's `ReadTimeoutError`, *not*
  as `Timeout`, so catching `Timeout` alone would have left the bug in place.
  Now the stall ends the capture and the result says `complete: false`.
- **A wire failure was a traceback from every entry point.** The core
  functions raised bare `RuntimeError`, which `_HandledGroup` does not catch —
  so a 404/503/500 from a proxy view printed a stack trace instead of
  `error: …`. Caught by the live e2e test, not by review. They now raise
  `HomeAssistantError` (which subclasses `RuntimeError`, so no assertion
  changed), and `_HandledGroup` also presents `FileExistsError` — refusing to
  clobber a file is a normal outcome of every command that writes one,
  including the pre-existing `image snapshot`.
- **One test was wrong, not the code.** The image stream doubles every frame,
  so 3 images are 6 parts on the wire — but only 5 are READ, because the third
  distinct frame satisfies the budget and the capture stops before pulling its
  duplicate. `duplicates_skipped` is 2, not 3.

### What the framing tests pin

- The two views declare **incompatible boundaries**. Camera declares
  `boundary=--frameboundary` — dashes baked into the value — and writes
  `--frameboundary`; image declares `boundary=frame-boundary` and writes
  `\r\n--frame-boundary\r\n`. An RFC 2046 parser that prepends `--` to the
  declared value reads one and hangs forever on the other. The parser is
  length-driven instead, and a test asserts the trap still exists upstream.
- HA's **deliberate duplicate frames** (first frame twice for camera, every
  frame twice for image, both to work around Chrome rendering the n-1 frame)
  are collapsed rather than written twice.
- An endless stream is cut off by the deadline in seconds, not blocked on.

### Results

```
before ......................... 3885 passed, 30 skipped
after .......................... 3984 passed, 30 skipped   (+99, 0 regressions)

test_media_proxy.py ............ 50 passed   (URLs, params, signed/bearer,
                                              every bodyless status, refusals)
test_media_proxy_stream.py ..... 10 passed   (HA's OWN writer, real socket)
test_cli_media_proxy_wiring.py . 24 passed   (options + clean-error contract)
test_full_e2e.py ............... 15 added    (all pass against a real HA)
```

The e2e class states plainly what it cannot prove: the throwaway instance
loads no camera platform, so there is no entity whose bytes could be fetched.
What it proves for real is a genuinely HA-minted signed URL (`auth/sign_path`
is a core websocket command needing no camera integration), named 404s, and
that every client-side refusal stops before the wire. The framing is proven in
`test_media_proxy_stream.py`, which is the stronger test.

## v1.53.0 refine pass — transport/skin/media-search coverage

```
before ......................... 4549 passed, 30 skipped  (81.80% cover)
after .......................... 4662 passed, 30 skipped  (83.41% cover)

test_backend_http.py ........... 54 passed   (real http.server socket:
                                              401 probe both sides, template
                                              wrap, multipart header trap,
                                              download no-truncate, timeouts,
                                              scripted-WS handshakes/failures)
test_repl_skin.py .............. 45 passed   (banner box-width invariant,
                                              color matrix, every message/
                                              table/progress method, tokens,
                                              session, get_input, toolbar)
test_media_source.py ........... +14 passed  (search_media rewrites
                                              search_not_supported with a
                                              named scope; player_search
                                              enforces the mutually-inclusive
                                              content pair)
```

`utils/homeassistant_backend.py` 65%→93%, `utils/repl_skin.py` 19%→96%,
`core/media_source.py` 33%→100%.

## v1.54.0 refine pass — the `zwave` group (zwave_js integration)

The gap: every mainstream integration surface had a group — alarmo, HACS,
MQTT, powercalc, the Supervisor — but `zwave_js`, the WebSocket API the
Z-Wave configuration panel itself drives, had none. v1.54 adds `core/zwave_js.py`
and a `zwave` command group over the 20+ commands
`homeassistant/components/zwave_js/api.py` registers plus the domain's services.

```
before ......................... 4662 passed, 30 skipped  (83.41% cover)
after .......................... 4808 passed, 31 skipped  (83.5% cover)

test_zwave_js.py ............... 59 passed   (payload shapes, identifier
                                              exclusivity, absent-integration
                                              guard, entity→device resolution,
                                              int/hex/bitmask value validation)
test_cli_zwave_wiring.py ....... 29 passed   (every command wired, options
                                              parse, confirmations gate,
                                              clean-error contract)
test_full_e2e.py ............... +9 in TestLiveZwaveAbsent (all pass against
                                              a real HA; 1 skip when the test
                                              instance has no registry-linked
                                              entities)
```

Key behaviours pinned:

- `zwave available` is a READ — the integration being missing is an answer
  (`available: false`, exit 0), not an error, checked against the loaded
  components list rather than against a websocket command that does not exist.
- Every other command translates `unknown_command` (WS) and the 400-empty-body
  (REST service call to an unloaded domain) into one sentence naming the
  integration and pointing at `system components` — never leaking the bare
  code. A failed components probe surfaces the ORIGINAL error rather than a
  wrong "not loaded" claim.
- The two identifiers HA makes mutually exclusive are kept apart: node-scoped
  commands take `device_id`, entry-scoped ones `entry_id`, and `network_status`
  refuses both/neither exactly as `vol.Exclusive` does upstream.
- Node-scoped commands accept an entity id and resolve it through
  `config/entity_registry/get` (independent of the integration), naming the
  entity when it is not device-linked.
- `config-set` accepts an int, `0x…` hex or a JSON bitmask object — matching
  HA's `vol.Any(int, BITMASK_SCHEMA)`; anything else is refused before the wire.
- `hard-reset` and `config-updates-install` require confirmation; the
  factory-reset prompt says what it destroys.

## v1.56.0 refine pass — the `matter` group (Matter integration)

Every mainstream integration surface had a command group — alarmo, HACS, MQTT,
powercalc, the Supervisor, `zwave_js` — but Matter, the integration that runs
the hub most smart-home purchases ship with, had none. v1.56 adds
`core/matter.py` and a `matter` command group over the NINE websocket commands
`homeassistant/components/matter/api.py` registers (2026.8.x), plus a
device-registry read for listing nodes.

```
before ......................... 4855 passed, 31 skipped
after .......................... 4928 passed, 32 skipped  (83.86% cover)

test_matter.py ................. 45 passed   (payload shapes, identifier
                                              decoding, absent-integration
                                              guard, node_not_found
                                              translation, pin/fabric
                                              validation, empty-ack
                                              envelopes)
test_cli_matter_wiring.py ...... 20 passed   (every command wired, options
                                              parse, the confirmation gate on
                                              remove-fabric, the hidden
                                              password prompt, clean-error
                                              contract)
test_full_e2e.py ............... +9 in TestLiveMatterAbsent (all pass against
                                              a real HA; 1 skip when the test
                                              instance has no registry-linked
                                              entities)
```

Key behaviours pinned:

- `matter available` is a READ — the integration being missing is an answer
  (`available: false`, exit 0), checked against the loaded components list
  rather than against a websocket command that does not exist. A failed
  components probe surfaces the ORIGINAL error rather than a wrong "not
  loaded" claim.
- Every other command translates `unknown_command` (WS) into one sentence
  naming the integration AND the Core-install reason (the `python-matter-server`
  package) — never leaking the bare code.
- The upstream error code `node_not_found` has two different meanings ("no
  such device id" and "that device id is not a Matter device"); the wrappers
  re-raise it as a `ValueError` naming `matter nodes` as the remedy. Other
  Matter error codes pass through with their code preserved.
- `list_nodes` decodes the `("matter", "deviceid_<fabric:016X>-<node:016X>-…")`
  identifier into `node_id` / `fabric_id` / `endpoint`; `endpoint` is only set
  for bridged devices, and an unparseable identifier yields `None` — never a
  wrong non-zero claim.
- Commission commands are validated client-side where HA's schema is looser
  than the truth: `pin` must be the 8- or 11-digit setup PIN as an integer,
  `fabric_index` must be an integer in 1..254, `code` must be non-empty.
- Successful writes (commission, interview, remove-fabric) answer an EMPTY
  result; the wrappers wrap it in `{result, note}` so `{}` never reads as
  "nothing happened", each naming where to look next.
- `remove-fabric` requires confirmation; the prompt says what stops working.
  `set-wifi` prompts hidden for the password and never echoes it.

## v1.58.0 refine pass — the `insteon` group (Insteon integration)

The last mainstream integration surface without a command group: Insteon —
the whole-estate lighting protocol whose configuration is a separate
`insteon_frontend` panel, reachable only through raw state reads. v1.58 adds
`core/insteon.py` and an `insteon` command group over ALL 30 WS commands
`homeassistant/components/insteon/api/*.py` registers (device, aldb,
properties, config, scenes — 2026.8.x).

```
before ........................ 4998 passed, 32 skipped
after ......................... 5103 passed, 33 skipped  (84.17% cover)

test_insteon.py ................ 62 passed   (payload shapes, ALDB record +
                                              scene-link validation refusals,
                                              X10 clamps, entity→device
                                              resolution, absent guard on
                                              both transports, scalar parsing)
test_cli_insteon_wiring.py ..... 33 passed   (every command wired, Choice
                                              clamps, six confirmation gates,
                                              subscription ergonomics,
                                              workflow round-trips)
test_full_e2e.py ............... +10 in TestLiveInsteonAbsent (7 pass against
                                              a real HA; the premise — no
                                              modem AND no `pyinsteon` — is
                                              real, 1 skip when the test
                                              instance has no registry-linked
                                              entities)
```

Key behaviours pinned:

- `insteon available` is a READ — checked against the loaded components
  list, so a missing integration is an answer (`available: false`, exit 0)
  and a failed components probe surfaces the ORIGINAL error, not a wrong
  "not loaded" claim.
- Every other command turns `unknown_command` into one sentence naming the
  integration AND the Core-install reason (`pyinsteon` /
  `insteon_frontend` packages) — never the bare code a typo gets. The
  guard covers the streaming commands too (`device-add` through
  `ws_run_events`, the subscriptions through `ws_subscribe`).
- ALDB records are validated client-side against the upstream schema
  (mem_addr ≥ 0, in_use/is_controller strictly boolean, group 0–255,
  data1/2/3 0–255, target non-empty, unknown keys refused) — the refusal
  names the field instead of a bare `vol.Invalid` message.
- The edit-then-push queues are stated in the notes: `aldb-add` /
  `aldb-change` / `property-set` say `aldb-write` / `properties-write`
  pushes them; `aldb-reset` / `properties-reset` / `aldb-default-links`
  say what they drop (default-links clears the queue FIRST, then queues
  the factory set).
- `add-x10` validates housecode (a–p), unitcode (1–16), platform
  (switch/light/binary_sensor) and `--dim-steps` (0–255) client-side; a
  platform choice is also Clamped by Click for free.
- Scene links follow upstream `DeviceLinkSchema`: a JSON LIST of
  `{address, data1, data2, data3}` objects — a new `handle_json_list_arg`
  context manager parses it (the shared one requires an object), and the
  validation refusal names the missing key and its index.
- `device-add` is the run-to-completion websocket shape: `device_added`
  events collected, `linking_stopped` is the terminal predicate, and the
  help says linking waits for the device's set button — pass a long
  `--timeout`.
- Six destructive commands are confirmation-gated, each prompt naming what
  is lost: `device-remove`, `aldb-reset`, `aldb-default-links`,
  `properties-reset`, `modem-config-set`, `scene-delete`.

## v1.58.1 bugfix — shared `--start`/`--end` time parsing (issue #50)

`history-ext with-stats-fallback` crashed with ``TypeError: can't compare
offset-naive and offset-aware datetimes`` when `--start` had no timezone
and `--end` was left at its aware default (`now()`). Root fix: a new
`core/timeparse.py` (`parse_time_arg` / `parse_time_range`) shared by the
`history` command and every `history-ext` / `history-logbook` entry point
that parses times — naive = UTC, `Z` suffix accepted, offsets preserved,
invalid input named with its option, and naive/aware pairs normalised on
both sides before any comparison.

```
test_history_time_parsing.py ... 25 passed  (shared parser unit tests,
                                              naive/aware/mixed core
                                              no-crash paths, CLI runs of
                                              with-stats-fallback and
                                              history with naive, aware,
                                              Z-suffixed and mixed inputs)
after .......................... 5128 passed, 33 skipped  (84.27% cover)
```

Pinned behaviours:

- The exact issue-#50 invocation — `history-ext with-stats-fallback
  sensor.temp --start 2026-05-01T00:00:00` with no `--end` — exits 0 and
  emits the statistics back-fill instead of raising.
- Naive + aware mix in BOTH directions (naive start/aware end and aware
  start/naive end) reach the same result; naive `--start`/`--end` pairs
  work standalone; `Z`-suffixed RFC 3339 works everywhere.
- `history --start`/`--end` uses the same parser: a naive pair is sent to
  HA as `...+00:00` (same UTC semantics it always had), and invalid input
  fails fast with `error: invalid --start (...)` naming the option.
- `--start` after `--end` is refused with
  `error: --start must be before --end` (previously a ValueError
  traceback from the core validation path).
- At the library layer, `history_with_stats_fallback` normalises naive
  `start`/`end` to UTC BEFORE the `start >= end` check, so direct Python
  callers get the same fix.
- Checked, unaffected: `history-ext retention-estimate` and
  `history-ext stats-to-samples` take no `--start`/`--end`; the
  `history-logbook` group forwards RFC 3339 strings straight to the
  WebSocket API without parsing or comparing them.

---

## v1.61.0 refine pass — the `dynalite` group (Dynalite config panel)

### Scope

Re-enumerated the installed HA 2025.1.4's websocket-command registrations and
diffed every one against a string the harness sends. Of the 236 commands,
exactly two belonged to an integration with no harness group:
`dynalite/get-config` and `dynalite/save-config` — the config panel of the
Dynalite bus, which made LCN (v1.60) the second-to-last, not the last. The
other misses in the diff are generic `websocket_api` commands already
reachable through the REST surface (`get_states`, `get_services`,
`fire_event`), subscriptions the harness reaches through `watch`/`template`
machinery, and dynalite's dead sibling `dynalite`-panel commands — nothing
else. This pass closes the surface.

### The three things a FakeClient run alone would have missed

- **The write is a REPLACE, not a patch.** `save-config` calls
  `async_update_entry` with the message's config — the entry's ENTIRE data.
  Same family as Supervisor's options POST, so the default is a merge
  against the entry's current config read live first, `--replace` is the
  explicit verbatim path, and the write is confirmation-gated.
- **HA silently drops unknown keys.** The handler keeps only
  `RELEVANT_CONFS` (name/host/port/autodiscover/area/default/active/preset/
  template). Anything else is discarded without a word — refused client-side
  instead, naming the offenders and the allowed list.
- **An unknown entry id answers `{"error": True}` with `success` still true.**
  Not an error frame — the handler logs and answers a success result with an
  error flag. Surfaced as a ValueError naming the id and `dynalite
  get-config`; tested against the FakeClient AND stated in the SOP.

### New core module — `core/dynalite.py`

`available` (components-list read, exit 0 when absent), `read` (absent-guarded
`dynalite/get-config`), `save` (merge default / replace flag, `check_keys` /
`check_config` split so a merged delta may omit `host` as long as the entry
already has one, `{"error": True}` surfaced), `check_keys` / `check_config`
/ `merge_config` (None deletes, like Supervisor options).

### New tests

```
test_core.py       30 passed  (address-free group: available 3, read 2,
                              check_keys/config 5, merge 3, save 8 incl.
                              unknown-entry, silent-error, replace semantics,
                              CLI wiring 9 + confirmation gate)
test_full_e2e.py   10 passed  (premise: `dynalite/get-config` really is
                              unregistered on the Core test instance;
                              absent note on every surface; merge refuses on
                              the read, --replace reaches the wire; key
                              validation works with no integration; CLI
                              available exit 0, get-config clean exit 1,
                              bad --set is click usage, group in root help)
after .......................... 5281 passed, 33 skipped
```

## v1.63.0 refine pass — the `zwave` pairing surface

### Scope

v1.54 closed the `zwave_js` panel's reads and config writes; the "add
device" flow stayed UI-only. v1.63 closes that: the run-to-completion
pairing commands (`add_node` / `remove_node` / `replace_failed_node`),
the cancels (`stop_inclusion` / `stop_exclusion`), the S2 callbacks the
run pauses on (`grant_security_classes`, `validate_dsk_and_enter_pin`,
`cancel_secure_bootstrap_s2`), SmartStart provisioning
(`provision_smart_start_node` / `unprovision_smart_start_node` /
`get_provisioning_entries` / `parse_qr_code_string` /
`try_parse_dsk_from_qr_code_string`), command classes
(`refresh_node_cc_values` / `invoke_cc_api` / `supports_feature`),
raw config parameters (`get_raw_config_parameter` /
`set_raw_config_parameter`) and firmware state
(`get_node_firmware_update_capabilities` /
`is_node_firmware_update_in_progress` /
`is_any_ota_firmware_update_in_progress` / `abort_firmware_update`).

### The thing a FakeClient run alone would have missed

**`add_node` is not a request/response command.** The integration acks
immediately and then STREAMS controller events until the outcome — a
plain `ws_call` closes the socket at the ack and cancels the pairing
server-side; a subscription never returns. The run goes through
`ws_run_events` with the pairing outcome event as the terminal predicate
(`node added` / `inclusion failed` / `inclusion stopped`, mirrored for
exclusion), and the default timeout is **300 s**, because pairing waits
for a physical button press. An S2 pause is answered by a SECOND
invocation while the first still streams — the two commands exist
independently, exactly like the frontend's dialog over the run.

### New tests

```
test_zwave_js.py ........... 114 cases  (TestRunPairing: stream-to-outcome,
                                        named/strategies, smart_start
                                        refused, qr/dsk mutual exclusion,
                                        failure outcome, pending on a silent
                                        run; TestPairingControls, TestS2-
                                        Callbacks: name coercion + typos,
                                        blank inputs; TestSmartStart-
                                        Provisioning; TestCcCommands;
                                        TestRawConfig: wire shapes; firmware)
test_cli_zwave_wiring.py ...  56 cases  (every new command wired, options
                                        parsed, s2-grant "at least one
                                        class", prov-remove exactly-one,
                                        fw-abort confirmation gate)
test_full_e2e.py ...........  +5 in TestLiveZwaveAbsent (every new command
                                        raises the "no Z-Wave controller"
                                        explanation on the real instance;
                                        five new CLI commands refuse
                                        cleanly — exit 1, no traceback;
                                        bad arguments fail client-side even
                                        though the integration is absent)
after .......................... 5391 passed, 33 skipped
```

## v1.64.0 refine pass — the `zwave` live-monitoring surface

### Scope

v1.54 closed the `zwave_js` panel's reads and config writes, v1.63 its
pairing flow; what remained registered-but-unwrapped were the seven
`subscribe_…` websocket commands — the surfaces the panel uses for its live
views. v1.64 wraps them all as open-ended `watch-*` commands:
`subscribe_node_status` / `subscribe_node_statistics` /
`subscribe_firmware_update_status` (node-scoped) and
`subscribe_controller_statistics` / `subscribe_rebuild_routes_progress` /
`subscribe_log_updates` / `subscribe_s2_inclusion` (entry-scoped).

### The thing a FakeClient run alone would have missed

**A subscription is the opposite of a pairing run.** Where `add_node` must
NOT be read as a subscription (the pairing server-side gets cancelled),
these must BE subscriptions: a request/response read would close the socket
at the ack, and HA would stream nothing to a caller that never stopped
listening. The wrappers go through `ws_subscribe` with the `state-stream`
lifetime contract (`stop_event` XOR `max_events`, both missing is a
client-side `ValueError`), and the absent-integration guard fires at
`ws_subscribe` time — the ack fails before anything streams, so the refusal
is immediate, not an idle socket.

### New tests

```
test_zwave_js.py ........... 133 cases, +24  (TestSubscribeNodeScope: exact
                                              WS command + device_id payload,
                                              entity-id resolution; Test-
                                              SubscribeEntryScope; Test-
                                              SubscribeLifetime: stop_event
                                              XOR max_events, the count trims
                                              the stream, non-callable cb;
                                              TestSubscribeAbsenceGuard: the
                                              note, and a non-absence code is
                                              NOT rewritten)
test_cli_zwave_wiring.py ...  79 cases, +21  (all seven watch commands
                                              wired with their argument kind,
                                              JSON-line events + summary
                                              block, the --max-events
                                              defaults, unresolvable-entity
                                              inline refusal, all seven
                                              refuse cleanly on an absent
                                              integration)
test_full_e2e.py ...........  +8 in TestLiveZwaveAbsent (every subscribe_*
                                              core call raises the "no Z-Wave
                                              controller" explanation
                                              IMMEDIATELY on the real
                                              instance; seven watch-* CLI
                                              commands exit 1, empty stdout,
                                              no traceback)
after .......................... 5391+ tests pass
```

## v1.65.0 refine pass — the last unwrapped subscriptions + the cloud account writes

### Surface

| Command | Wire |
|---------|------|
| `system watch-bootstrap` | WS `subscribe_bootstrap_integrations` (admin-only upstream) |
| `frontend watch-extra-js` | WS `frontend/subscribe_extra_js` |
| `cloud logout` | REST `POST /api/cloud/logout` (dry-run default, confirm on `--apply`) |
| `cloud google sync` | REST `POST /api/cloud/google_actions/sync` |

Both subscriptions follow the `state-stream` lifetime contract (one JSON
line per event, then the `{"stopped": true, "max_events": N}` summary, the
contract validated client-side BEFORE the wire).

### New tests

```
test_v165_surface_wiring.py   25 cases, new  (both subscription wrappers'
                                              payloads + event delivery and
                                              the lifetime contract
                                              (no lifetime / max_events=0 /
                                              non-callable callback refused
                                              with no ws_subscribe call), the
                                              cloud writes' payloads + named
                                              errors (logout-while-logged-out,
                                              Google sync 401/503 splits),
                                              CLI wiring for all four
                                              commands: JSON-line events +
                                              summary, the --max-events
                                              defaults, logout's dry-run /
                                              confirmed-apply / refused-
                                              confirmation paths, every named
                                              error explained inline, no
                                              traceback)
```
