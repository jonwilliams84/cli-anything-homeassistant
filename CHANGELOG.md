# Changelog

All notable changes to `cli-anything-homeassistant` are documented here.

The project versions follow semver (MAJOR.MINOR.PATCH).

## [1.66.1] — 2026-12-25

### Fixed

- **Security Scan "Tests + Coverage" job failed to collect the suite with
  `ModuleNotFoundError: No module named 'pyotp'`.** The workflow's install
  step ran `pip install -e ".[dev]"`, but setup.py only ever declared a
  `test` extra — pip silently ignores an unknown extra, so the step installed
  nothing beyond the runtime dependencies and the MFA e2e tests'
  module-level `import pyotp` killed collection. The previous attempt added
  pyotp to the `test` extra, which was correct but unreachable from this
  job. The install step now uses `pip install -e ".[test]"`, the same extra
  the blocking `ci.yml` Tests job (and the documented
  `pip install -e '.[test]'` incantation) already uses, so every dependency
  the suite declares — pytest, homeassistant, pyotp — is actually installed.
  Matters because a main-branch scan that cannot even import the tests
  produces no coverage and no confidence.

## [1.66.0] — 2026-12-23

### Added

- **`auth user delete` — the user lifecycle finally closes.** Wraps
  `config/auth/delete`: until now `auth user` could create and mutate
  accounts but never remove one, and this websocket command is the ONLY
  user-deletion surface Home Assistant registers (there is no REST
  equivalent), so an account created by CLI could be retired only through
  the UI. Admin-only and irreversible — every credential, session and
  token of that user goes with it and HA does not ask twice, so the
  confirmation gate is in the CLI. Deleting your own id answers HA's named
  `no_delete_self` (the deletion would be carried out by the user it
  removes); the wrapper says so and points at logging in as another admin,
  and an unknown id is named `not_found` with the pointer to `auth users`.

- **`auth mfa setup` / `auth mfa depose` — MFA modules as script.** Wraps
  `auth/setup_mfa` / `auth/depose_mfa` from `components/auth`'
  `mfa_setup_flow`. This is NOT the login second factor
  (`auth login --mfa-code` already does that) — it is SETUP and REMOVAL of
  a multi-factor module on an account:
  - `auth mfa setup --module totp` starts HA's one-call data-entry flow and
    the result carries the generated secret (in
    `description_placeholders.code`) plus `flow_id`; **the secret is in the
    output**, so enrolment is fully scriptable end to end — compute the
    6-digit code from it and finish with
    `auth mfa setup --flow-id <id> --input code=NNNNNN` (`--input
    NAME=VALUE`, repeatable). `create_entry` means the module is ON, and
    after that `auth login` against that account needs `--mfa-code`.
  - `auth mfa depose <module>` removes the module from the caller's OWN
    account: the wire command takes no user_id — HA disables it for the
    connection user — and this CLI deliberately takes no passwords beyond
    `auth login`, so there is no "depose someone else's". HA answers
    `done` even when the module was never enabled for you (the depose only
    saves when a key was actually popped), so a silent success is not proof
    anything happened — the wrapper says to verify with
    `auth me`/`auth users`, and a module id HA does not know answers
    `disable_failed`.

### Tests

- `tests/test_user_admin.py` (+28, core + wiring) — payloads for all three
  wire commands (including the Exclusive exclusivity: module and flow_id
  can never travel together, neither can be omitted, `user_input` only
  ever travels with `flow_id`), the named-error translations
  (`no_delete_self` → the remedy; `not_found` → `auth users`;
  `no_module`; `disable_failed`), pass-through of other codes, and the CLI
  wiring (options reach the core functions, confirmation gates reject
  before any wire call, `--input` NAME=VALUE parsing including a value
  containing `=`, and a registration check that the three commands are
  attached — a group defined and never attached looks fine in source and
  does not exist).
- `tests/test_full_e2e.py` (+6, against a real booted HA) — owner
  self-delete is refused with the named reason; unknown module names
  `no_module`, unknown module id answers `disable_failed`; depose of a
  module the owner never enabled is silent-success WITH the MFA state
  unchanged; and the full lifecycle: a throwaway pilot user is created,
  enrolled into real TOTP completion (secret from the flow output → pyotp
  code → `create_entry` → `enabled: true` in `auth/current_user`), deposed
  via the CLI (`enabled: false`), re-enrolled, and finally deleted — the
  way the MFA flow acts on the CONNECTION user was proven with a token
  belonging to the pilot, never the owner's.

### Why this one

A re-enumeration of HA 2026.x websocket commands against everything this
harness sends left exactly this account-security seam unwrapped: the
remaining candidates were either duplicates of REST the harness already
wraps (`get_states`, `get_services`, `fire_event`) or integration-specific
(`notify/html5/appkey`, `webhook/handle`). `config/auth/delete` and the
`auth/*_mfa` pair are core, they complete a surface (`auth user`) the
harness already owns, and together they turned out to be fully scriptable —
the enrolment secret comes back in the flow result, which made a real
enrol→depose→delete E2E possible rather than an error-path-only test.

## [1.65.0] — 2026-12-15

### Added

- **`system watch-bootstrap` — the live answer to "what is STILL setting up?"**
  Wraps the `subscribe_bootstrap_integrations` websocket command
  (admin-only on HA's side), the generic `websocket_api` subscription the
  v1.60 coverage pass left out: every integration-SCOPED command was
  reachable, this generic one was not. Each event maps
  `domain -> seconds` for the integrations HA is still setting up while
  starting; an empty dict means the bootstrap queue drained. This is the
  scripted answer to "the dashboard has been down three minutes since the
  restart — what is still loading?", which `system integrations` cannot
  answer because it only lists integrations that FINISHED loading.
- **`frontend watch-extra-js` — the frontend's URL-manager channel.** Wraps
  the `frontend/subscribe_extra_js` websocket subscription — the
  subscription the frontend's URL manager itself keeps, and the LAST
  frontend websocket command this harness did not wrap. Every event is one
  change (`{"change_type": "added" | "removed", "item": {…}}`) to the
  extra-module lists a dashboard loads alongside itself; on a HACS-managed
  instance that is the live "a dashboard plugin just changed" channel —
  pair it with `lovelace resources` reads before/after an install. The
  subscription ACKs without an initial snapshot: silence means no module
  list changed, not that the command failed.
- **`cloud logout` — the account write the harness never had.** Wraps
  `POST /api/cloud/logout`: `cloud remove-data` REFUSES while logged in and
  tells you to sign out first, and until now only the UI could sign out. A
  dry run by default (`--apply` to commit, confirmation-gated only when
  applying); signing in again is deliberately NOT in this harness (no
  account password on a command line), so the prompt says the undo lives
  only in the UI. Not signed in? The named answer from `cloud status`, not
  a bare HTTP 401.
- **`cloud google sync` — the REST twin of `cloud alexa sync`.** Wraps
  `POST /api/cloud/google_actions/sync`: push the exposed-entity list
  Google already caches, needed after `expose set --assistant
  cloud.google_assistant` or `cloud google set-2fa`. HA writes this one
  through REST, not websocket (there is no
  `cloud/google_assistant/sync` WS command), which is why it arrived late.

### Tests

- `tests/test_v165_surface_wiring.py` (25 cases, new) — both subscription
  wrappers' payloads and event streaming, the lifetime contract before the
  wire (neither `stop_event` nor `max_events`, or a non-positive
  `max_events`, or a non-callable callback is refused client-side with no
  `ws_subscribe` call), the cloud writes' payloads and named errors
  (log-out-while-logged-out as ValueError, the Google sync 401/503
  splits), the CLI wiring for all four commands (streamed events as JSON
  lines then the summary block, the `--max-events` defaults, logout's
  dry-run-by-default / confirmed-apply / refused-confirmation paths) and
  the inline explanation of every named error — no traceback.

### Version

- `cli_anything/homeassistant/__init__.py` and `setup.py` bump to 1.65.0.

## [1.64.0] — 2026-12-06

### Added

- **`zwave watch-*` — the live-monitoring panel.** The seven
  `zwave_js/subscribe_…` websocket commands — the surfaces Home Assistant's
  Z-Wave configuration panel itself uses for its live views — were the last
  unregistered part of the integration's API; v1.54 covered the reads and
  writes, v1.63 the pairing runs, and every event-streaming command the
  integration registers is now reachable:
  - **Node-scoped** (device id OR entity id, resolved through the registry
    like every other node command): `zwave watch-node` (status transitions —
    asleep/awake/dead, interview and wake-up progress), `zwave watch-node-stats`
    (mesh link-quality counters: commands sent/received, failed pings, RSSI)
    and `zwave watch-fw` (OTA firmware-transfer progress, one event per step
    — a large update makes a large stream).
  - **Entry-scoped** (`--entry`-style config-entry id as the argument):
    `zwave watch-controller` (the controller's statistics, streamed instead
    of the snapshot `zwave status` reads once), `zwave watch-routes`
    (progress while a route rebuild walks the network — pair it with
    `zwave begin-rebuild-routes` from a second terminal), `zwave watch-logs`
    (the zwave-js-server logger's own stream; HA stops the server-side
    listener when the subscription ends) and `zwave watch-s2` (the
    controller-initiated "validate dsk and enter pin" prompt, for S2 devices
    that join on their own — answer the PIN with `zwave s2-pin` as before).
  - **The subscription lifetime contract is the `state-stream` one**: one
    JSON line per event on stdout, then a summary
    (`{"stopped": true, "max_events": N}`), ending on `--max-events`
    (per-command defaults sized to the stream's typical density; `watch-fw`
    and the watch-logs/watch-routes default to 50). Under the CLI, core
    functions accept an explicit `stop_event` XOR `max_events` — passing
    neither is a client-side `ValueError` BEFORE anything reaches the wire,
    which is what keeps a cancelled subscription from leaving an idle
    open-ended socket behind. The absent-integration guard applies at
    `ws_subscribe` time too: an instance with no Z-Wave controller answers
    every watch command with the same "no Z-Wave controller" sentence as the
    request/response commands, immediately, with `--json` output on both the
    events and the summary.

### Fixed

- **`ws_subscribe` failures now carry the machine-readable error code.** The
  backend's subscription client raised the ack-failure error without the
  `code` attribute (the shape every other websocket failure carries), so the
  absent-integration guards in the core modules — which branch on the code,
  not the message — never fired on a subscription and the raw
  `unknown_command` ack leaked through. The `str()` of the error is
  unchanged; the code is additive, matching `_ws_run`.

### Documented

- README: the `zwave` group row extended with the `watch-*` surface, plus a
  "Live monitoring" example block. HOMEASSISTANT.md: the `zwave` SOP row
  extended with the subscription lifetime contract. tests/TEST.md: a
  "v1.64.0 refine pass" section with the subscription test matrix.

### Tests

- `tests/test_zwave_js.py` (133 cases, +24) — payload shapes for every
  subscription (device_id vs entry_id, exact WS command each wraps), entity-id
  resolution on the node-scoped ones, blank-identifier refusals before the
  wire, the lifetime contract (`stop_event` XOR `max_events`, max_events
  trims the stream at the count), non-callable callback refusal, and the
  absent-integration guard raising the explanation (not the raw code) — with
  a passthrough check that a NON-absence code is never rewritten.
- `tests/test_cli_zwave_wiring.py` (79 cases, +21) — every watch command
  wired with its argument kind, streamed events as JSON lines, the summary
  block, the documented `--max-events` defaults, entity-id resolution inline,
  an unresolvable entity refused as ValueError (no traceback), and all seven
  commands refusing cleanly against an absent integration.
- `tests/test_full_e2e.py` — `TestLiveZwaveAbsent` extended with the v1.64
  surface: every `subscribe_*` core function raises the "no Z-Wave
  controller" explanation IMMEDIATELY on the real instance (absence is
  answered at the ack — never an idle open-ended socket), and seven `watch-*`
  CLI commands exit 1 with the explanation and an empty stdout.

Why it matters: Z-Wave debug scripts previously had to poll —
`zwave node` in a sleep loop — to follow a dead node's recovery or watch a
route rebuild; the panel's live views now exist in the CLI, and the
subscription shape (bounded `--max-events`, one JSON line per event) is the
same agent-friendly shape every other streaming command in this harness uses.

## [1.63.0] — 2026-11-20

### Added

- **`zwave` — the full pairing surface.** Everything in the Z-Wave
  configuration panel's "add device" flow, driven from a shell. v1.54
  wrapped the reads and the config write; v1.63 adds the commands the
  flow itself is made of:
  - **Pairing, run-to-completion.** `zwave add-node` / `remove-node` /
    `replace-failed-node` are ACK-then-stream commands — the controller
    stays in pairing mode emitting events until the device joins — so a
    plain request/response read would close the socket at the ack and
    CANCEL the pairing server-side. The harness runs them through
    `ws_run_events` with the pairing outcome event
    (`node added` / `node removed` / `inclusion stopped` / `inclusion
    failed` / `exclusion stopped` …) as the terminal condition, and
    returns `{result, outcome, events, note}` — `pending` plus a
    "retry with a longer --timeout" note when the run ends silent,
    because a device that was never put into pairing mode looks
    identical to a slow one. Pairing waits for a physical button press:
    the default timeout is 300 s, not the usual 10.
  - **The S2 callbacks a run pauses on.** An S2 inclusion pauses mid-run
    waiting for the grant or the DSK PIN; `add-node` keeps streaming, so
    the answer goes in FROM A SECOND TERMINAL: `zwave s2-grant`
    (the security classes by NAME — `s2_authenticated`, `s0_legacy`, … —
    or the zwave-js-server ids 0–3; a typo is refused client-side),
    `zwave s2-pin` (the device's printed 5-digit PIN, NOT the DSK) and
    `zwave s2-cancel` (abort a stuck bootstrap with
    `cancel_secure_bootstrap_s2`).
  - **SmartStart provisioning.** `zwave prov-add --qr '90:00000,1'`
    (+ `prov-list` / `prov-remove` by `--dsk` or already-included
    `--node-id`, exactly one, `qr-parse`, `qr-dsk` — the DSK, best-effort,
    `{}` when unreadable). A provisioned device joins AUTOMATICALLY when
    powered on — no button press, no add-node run.
  - **Command classes.** `zwave cc-refresh <node> 112` (the targeted
    re-read after e.g. a lock's config change via another channel) and
    `zwave cc-invoke dev1 64 get` (`invoke_cc_api` — the escape hatch for
    CC methods the CLI does not wrap; `--wait-for-result` takes the
    method's return value), plus `supports-feature` (the entry's
    zwave-js-server capability probe).
  - **Raw config parameters.** `zwave raw-config-get` / `raw-config-set`
    for parameters the device database does not describe — the caller
    SUPPLIES the wire shape (`--value-size` 1–4 bytes, `--value-format`
    signed-integer / unsigned-integer / enumerated / bitfield) and the
    write is a REAL write with no metadata sanity check behind it, which
    the help says out loud.
  - **Firmware state.** `zwave fw-capabilities` / `fw-status` /
    `fw-status-any` (entry-wide probe: is ANY node on this controller
    mid-OTA) and `fw-abort` (confirmation-gated: an abort can leave the
    device on the old firmware or unresponsive).
  - Pairing strategies (`--strategy`) accept the documented names
    (`default`, `s2`, `legacy`, `qr`, `smart_start` — the last REFUSED by
    `add-node`, because SmartStart pairing is entered through a
    provisioning option, not a strategy) or a raw zwave-js-server id.
    `--qr` / `--dsk` provisioning options ride the `add-node` run but are
    mutually exclusive, as upstream's schema makes them. Node-scoped
    commands keep the v1.54 contract: an entity id resolves through the
    registry, and an instance with no Z-Wave controller gets every one of
    the new commands' refusal as one sentence instead of
    `unknown_command` — with client-side validation in front of the
    absence guard, so a bad argument still fails as a `ValueError` even
    where the integration is missing.

### Documented

- README: the `zwave` group row and a "Pairing, S2 and SmartStart"
  example block. HOMEASSISTANT.md: the `zwave` SOP row extended with the
  pairing surface. tests/TEST.md: a "v1.63.0 refine pass" section with
  the pairing test matrix.

### Tests

- `tests/test_zwave_js.py` (100 cases) — the run-to-completion
  collection (terminal events, outcome → `result`/`note` mapping,
  `pending` on a silent run), strategy/name coercion, provisioning
  mutual exclusion, S2 class-name validation, raw-config wire shapes,
  firmware reads, absent-integration translation, blank entry refusals.
- `tests/test_cli_zwave_wiring.py` (56 cases) — every new command wired,
  options parsed and validated, the `s2-grant` "at least one class" rule,
  `prov-remove` exactly-one-input rule, the `fw-abort` confirmation gate.
- `tests/test_full_e2e.py` — `TestLiveZwaveAbsent` extended with the new
  surface: every new command raises the "no Z-Wave controller"
  explanation against a real HA, five new CLI commands refuse cleanly
  (exit 1, no traceback), and bad arguments fail client-side even though
  the integration is absent.

## [1.62.0] — 2026-11-11

### Added

- **`event stream` — the event bus over REST.** `GET /api/stream` is Home
  Assistant's Server-Sent-Events event bus: admin-only, one
  `data: {json}` frame per event with a `data: ping` keepalive every
  50 s, server-side filterable with `?restrict=a,b`. The CLI now has an
  HTTP-only twin for `event subscribe`:
  `cli-anything-homeassistant event stream --type state_changed --type
  automation_triggered --duration 10 --max-events 5` — the same live
  event dicts over a plain GET, one JSON event per line on stdout, for
  environments where the websocket is proxied away or a shell script
  just wants `while read event; do …; done` (README). The command ends
  on whichever comes first — `--max-events` reached, the next event
  arriving after `--duration` seconds, or `--duration` of dead silence
  (the SSE read times out and the silence is treated as a normal end,
  not an error, because HA pings an idle stream only every 50 s: a
  healthy, quiet bus is silent).
- **`client.event_stream()`** — the SSE reader in
  `utils/homeassistant_backend.py`: streams and decodes
  `text/event-stream` frames, skips the `ping` keepalive and SSE
  comments, hands a non-JSON frame through as `{"event": …, "raw": …}`
  instead of silently dropping it, and takes the read timeout as a
  second tuple member next to the connect timeout so it can outlive the
  50 s keepalive gap.
- `events_core.stream_events()` validates `--type` values up front — a
  comma inside a type would silently widen the `restrict` filter into
  "a list" on the wire, so it refuses instead — and returns a
  `{count, restrict, stopped_reason, events}` summary.

### Documented

- README + HOMEASSISTANT.md: the `/api/stream` endpoint row, the
  `event stream` group (incl. when to prefer it over `event
  subscribe`), and the v1.62 coverage-table row for HTTP-only live
  events; tests/TEST.md notes the stream test matrix.

## [1.61.2] — 2026-11-04

### Fixed

- **The release pipeline refused to cut v1.61.1.** The v1.61.1 commit bumped
  `setup.py` but left `__version__ = "1.61.0"` in
  `cli_anything/homeassistant/__init__.py`, so the Release workflow's
  "Read the version main declares" step failed loudly — a package that
  reports one version while pip installs another is a bug, not something
  to paper over. Both now agree (and a test pins that agreement so a
  future bump that touches only one file fails the suite, not the
  release).

## [1.61.1] — 2026-11-02

### Fixed

- **`template-helper update` never updated anything.** It opened an OPTIONS
  flow and then submitted to the CONFIG-flow endpoint
  (`config/config_entries/flow/<id>`), which does not know that flow id, so
  every call failed with 404 "Invalid flow specified" and nothing changed.
  It now submits to `config/config_entries/options/flow/<id>`. The unit
  tests had asserted the wrong endpoint, which is how it shipped.
- **`template-helper show` left an options flow open on every call.** Its
  abort called `client.request()`, which the client does not have; the
  `AttributeError` was logged as a warning. It now calls `client.delete()`.

## [1.61.0] — 2026-11-02

Refine pass driven the same way as the last one: enumerate every
`websocket_command` the installed Home Assistant registers and diff it
against a string the harness sends. Of 236 commands on 2025.1.4, exactly
two belonged to an integration with no command group — **`dynalite/
get-config` and `dynalite/save-config`**, the config panel of the Dynalite
lighting bus. The v1.60 pass called LCN the last hole in the bus-integration
set; it was the second-to-last.

### New group: `dynalite` (3 commands, 2 WS commands + `available`)

- **`available`** — a read that answers with exit 0 either way, like every
  integration group before it: the integration's presence in the loaded-
  components list, not a round-trip to a command that does not exist.
- **`get-config`** — every Dynalite config entry's config (the panel's
  `RELEVANT_CONFS` per entry, keyed by entry_id) plus the panel's built-in
  defaults (default name and port, the cover device classes an area's
  `class` may take). The per-entry keys are EXACTLY what a write keeps, so
  a read is a valid template for a write.
- **`save-config <entry_id>`** — write the entry's config with repeatable
  `--set KEY=VALUE` (values JSON-decode: `port=12346` arrives an int,
  `autodiscover=true` a bool) and/or a `--data` JSON object.

### The write is a REPLACE, so the harness makes it a merge by default

`save-config` calls `async_update_entry` with the message's config — the
entry's ENTIRE data goes, the same class of footgun as Supervisor's options
POST (v1.52) and the powercalc options flow. The default therefore reads the
entry's current config back and overlays the given keys on top;
`--replace` is the explicit verbatim escape hatch. Confirmation is always
asked. Two more traps are handled client-side, because upstream is silent
about both:

- **HA drops keys outside `RELEVANT_CONFS` without a word.** The client
  refuses them instead, naming the offenders and the allowed list.
- **An unknown `entry_id` answers `{"error": True}` with the success flag
  STILL SET** — the handler logs it and sends a success result. Surfaced as
  a real error naming the id and `dynalite get-config`.

`host` — the one key HA's `BRIDGE_SCHEMA` requires — is checked on the
config that actually goes out, i.e. POST-merge: a delta that omits `host`
is fine when the entry already has one.

### Why it matters

With this, a diff of the installed HA's registered websocket commands
against the harness finds no integration-scoped commands left: every
bundled integration that registers any (`zwave_js`, `matter`, `knx`,
`insteon`, `lcn`, `dynalite`) has a matching group, and the generic
`websocket_api` commands still uncovered are all reachable through the
harness's REST surface. Dynalite owners get what the config panel gives —
and, for the first time, a scripted write with guardrails the panel does
not have (it lets you paste any JSON; the harness validates keys, merges
unless you insist, and asks).

## [1.60.0] — 2026-10-26

Refine pass "ha-2", driven by a websocket-command diff against the installed
Home Assistant: the last bus integration without a command group was **LCN** —
the European building-automation bus that sits beside KNX (v1.57) and Insteon
(v1.58). The harness could read its raw states and registry rows, but nothing
the `lcn` config panel actually does.

### New group: `lcn` (8 commands, 7 WS commands + `available`)

All seven websocket commands `homeassistant/components/lcn/websocket.py`
registers, all admin-only upstream, against the `lcn` config entry:

- **Devices** — `devices` (address triple, name, hardware/software serial, hw
  type — the panel's Devices view), `scan` (a device per address pchk knows,
  serials refreshed; also REWRITES the device and entity registries from the
  bus), `device-add` (one address by hand; an exact duplicate is an *answer*,
  not an error) and `device-delete` (the child entities go with it;
  confirmation-gated).
- **Entities** — `entities` (`--address` drill-down, like the panel's row
  click), `entity-add` (`--domain` binary_sensor/sensor/switch/light/climate/
  cover/scene plus `--data` domain_data JSON — required keys are checked
  client-side, allowed port/register values left to LCN's server-side schema,
  which names the offending key) and `entity-delete` (address + domain +
  resource; confirmation-gated).
- **`available`** — a read that answers with exit 0 either way, like every
  integration group before it.

### The address and the two False traps

- An LCN address is the triple `(segment, address, is_group)`. The CLI form is
  `SEG.ADDR` for a module (`1.7`) and `SEG.gADDR` for a group (`1.g12`,
  case-insensitive); the JSON 3-list wire form is accepted everywhere. Only
  segment ≥ 0 and address ≥ 1 are checked client-side — LCN's own ranges
  stay with HA.
- HA answers bare `result: False` — success with a false payload — in three
  different situations: an **unknown `entry_id`**, a **duplicate**
  `device-add`, and an **unknown or duplicate** `entity-add` (no device at
  that address, or the unique_id already taken). Read as JSON that is all
  "no devices" / "no rows"; the harness names which of the three happened,
  with the drill-down (`lcn entities`) in the message.

### Why it matters

The bus-integration set — zwave_js, matter, knx, insteon, zha — now has no
obvious hole: every integration that ships its own websocket configuration
surface is reachable through a matching command group, and LCN owners can
finally build their entities from a script (`lcn scan` → `lcn entity-add`)
the way they can build KNX entity-store rows with `knx create-entity`.

### Tests

`tests/test_core.py` gained 53 tests: the address parser (module/group/list
forms, bounds, refusals naming the expected shape), the absent-integration
guard (unknown_command → one clean sentence, unrelated codes untouched),
payload shapes for every WS command, the three False traps, and 13 CLI wiring
tests (confirmation gates fire before the wire, `--domain` enforced by
Click, bad JSON in the consistent error shape, no tracebacks). E2E:
`tests/test_full_e2e.py::TestLiveLcnAbsent` proves against the live instance
that the WS commands really are unregistered, that every command answers the
absence cleanly, that client-side refusals need no integration, and that
`lcn available` is a script branch point (exit 0, `available: false`).


## [1.59.0] — 2026-10-22

Refine pass "ha-1", driven by gaps found against a live Home Assistant
2026.10.2.

### What changed

- **`backup create` now sends the 2026.10 payload** (fixes #52). HA's
  `backup/generate` REQUIRES `agent_ids` — the harness now sends every
  configured agent (`backup.local` and friends, read from
  `backup/agents/info`) unless `--agent` narrows the list — and the
  database flag is `include_database`, not the pre-2025
  `database_included`, which HA rejects as an extra key (likewise
  `include_addons` / `include_folders` for the old `addons_included` /
  `folders_included`). A pre-2025 HA that answers "extra keys not allowed"
  is retried with the old field names, so older installs still work.
- **`service call --raw key=value`** sends the value **verbatim as a
  string**, with no JSON decoding. `-D 'payload={"id":"x"}'` still turns
  the value into an object, which `mqtt.publish` answers 400 to; the
  dedicated `mqtt publish <topic> [payload] [--retain] [--qos]` command
  already sent a string and is documented as such.
- **`lovelace prune --entity-prefix` now removes ENTRIES**, not whole
  cards: the matching members of an `entities: [...]` list and of a
  picture-elements card's `elements: [...]` are dropped, and the card is
  dropped only when nothing is left in it. A card with a single `entity`
  is still dropped whole. The counters gained `removed_entities` and
  `removed_elements`.
- **`automation delete` accepts the automation's numeric config id** as
  well as its entity_id. The destructive commands (`automation delete`,
  `config-entry delete`, `config-entry remove-device`, `lovelace config
  save`) all take `--yes`; the first two already did, and the set is now
  pinned by tests.
- **New `http` group** — Home Assistant's own HTTP server configuration:
  `http config` (stable vs pending), `http set KEY=VALUE` (stores a
  pending config and restarts HA) and `http promote` (accepts the pending
  config as stable), over the `http/config`, `http/config/configure` and
  `http/config/promote` websocket commands.
- **`repairs ignore` uses the real websocket command.** It was sending
  `repairs/ignore`, which does not exist; HA's command is
  `repairs/ignore_issue`. The CLI also takes the domain positionally —
  `repairs ignore DOMAIN ISSUE_ID` — with the old
  `repairs ignore ISSUE_ID --domain DOMAIN` still working.

### Tests

`tests/test_refine_ha1.py` (25 tests) pins the new behaviour end to end
through the CLI; `tests/test_backup.py` and `tests/test_coverage_boost.py`
were extended for the new payloads and the new prune semantics, and
`tests/test_repairs.py` for the corrected websocket command.

## [1.58.1] — 2026-10-19

Bugfix release for **GitHub issue #50**: `history-ext with-stats-fallback`
crashed with ``TypeError: can't compare offset-naive and offset-aware
datetimes`` whenever `--start` was given without a timezone:

    cli-anything-homeassistant history-ext with-stats-fallback sensor.temperature \
      --start 2026-04-01T00:00:00

The `--end` option defaults to *now* (UTC, timezone-aware), so comparing the
naive `--start` against it raised before the command ever went to the wire.
This mattered because naive ISO-8601 is what people type — the `history`
command had always accepted it (treating it as UTC), so the same timestamp
worked in `history` and crashed in `history-ext with-stats-fallback`.

### What changed

- **New shared time parser — `core/timeparse.py`** (the root fix, not a
  workaround): `parse_time_arg()` and `parse_time_range()` give every
  command that takes `--start`/`--end` identical parsing rules: naive
  datetimes are treated as UTC, an explicit `Z`/`z` suffix is accepted,
  offsets like `+02:00` are preserved, invalid input fails fast with an
  error that names the offending option (e.g. `invalid --start`), and a
  naive/aware pair is normalised on BOTH sides *before* any comparison —
  the mixed `--start`/`--end` case that used to raise the offset-naive
  vs offset-aware `TypeError`.
- **`history-ext with-stats-fallback`** now parses its `--start`/`--end`
  through `parse_time_range()` — the exact command from issue #50 works
  with a bare naive `--start`, with naive or aware `--end`, and with them
  mixed either way. `--start` after `--end` is still refused, now with a
  clear message instead of a traceback.
- **`history`** now parses `--start`/`--end` through the same parser too —
  same naive-is-UTC semantics it always had, plus the previously missing
  `Z`-suffix/whitespace/invalid-input handling.
- **`core/history_ext.history_with_stats_fallback`** (the library layer)
  was also reordered to normalise timezone-naive `start`/`end` to UTC
  *before* the `start >= end` validation, so direct Python callers of the
  API hit the same fix.

### Checked, unaffected

- `history-ext retention-estimate` and `history-ext stats-to-samples` take
  no `--start`/`--end` (the first derives its probe window from `now()`,
  the second reads epoch-ms buckets); their internal `_parse_dt` already
  treats naive timestamps as UTC.
- The `history-logbook` group (`history-during-period`, `history-stream`,
  `logbook-events`, `logbook-stream`) forwards raw RFC 3339 strings
  straight to HA's WebSocket API and never parses or compares start/end,
  so the crash class does not apply.

### Tests

`tests/test_history_time_parsing.py` (25 tests) pins the regression: the
shared parser (naive→UTC, `Z` suffix, offset preservation, defaults,
option-named errors, ordering validation), the no-crash core path for
naive/aware/mixed arguments, and end-to-end CLI runs of both
`history-ext with-stats-fallback` and `history` with naive, aware,
`Z`-suffixed and mixed timestamps.

Fixes #50

## [1.58.0] — 2026-10-09

A coverage-refine pass that closes the last mainstream integration surface
without a command group: **Insteon**. The pattern is the one v1.54
(`zwave_js`), v1.56 (`matter`) and v1.57 (`knx`) established — Insteon, the
whole-estate lighting protocol whose configuration is a separate
`insteon_frontend` panel, was reachable only through raw state reads and
registry dumps. This pass adds `core/insteon.py` and an `insteon` command
group wrapping ALL 30 WS commands
`homeassistant/components/insteon/api/*.py` registers (device, aldb,
properties, config, scenes — 2026.8.x).

Also fixed in passing: the KNX group landed in v1.57 without a README
command-table row or SOP row; both now exist.

### New group: `insteon` (31 commands, 30 WS commands + `available`)

- **Devices** — `device` (an entity id or device id; the address, battery
  flag and ALDB status the panel's row shows), `device-add` (start
  all-linking; run-to-completion, `device_added` events collected and
  `linking_stopped` ends it — linking waits for the device's set button, so
  pass a long `--timeout`), `device-add-cancel`, `device-remove`
  (destructive, confirmation-gated; `--remove-all-refs` scrubs the device's
  ALDB references, without them they linger as broken links), `add-x10`
  (housecode a–p, unitcode 1–16, platform switch/light/binary_sensor,
  `--dim-steps` for lights).
- **All-Link Database** — the change-then-write cycle the panel drives:
  `aldb` (the table, with pending changes merged in and flagged `dirty`),
  `aldb-add` / `aldb-change` (queue new / modified records — validated
  client-side against the upstream schema, the missing or out-of-range key
  named before HA ever sees it), `aldb-write` (push the queue + reload),
  `aldb-load`, `aldb-reset` (drop the whole queue; confirmation-gated),
  `aldb-default-links` (clears the queue first and says so;
  confirmation-gated), and the two LIVE subscriptions `aldb-watch` /
  `aldb-watch-all` (`record_loaded` / `status_changed` feeds,
  `--max-events` bounded).
- **Device properties** — `properties` (per-property values + the value
  schema the panel renders its forms from; `--advanced` un-hides the
  read-only and advanced flags), `property-set` (queued; VALUE parses as
  JSON first and falls back to a bare string — a toggle mode IS a string),
  `properties-write` / `properties-load` / `properties-reset`
  (the reset is destructive to the queue and confirmation-gated).
- **Modem configuration** — `config` (modem config + X10 + overrides),
  `modem-schema` (the form the panel shows — the shape
  `modem-config-set` wants), `modem-config-set` (re-points the modem; the
  new connection is TRIED FIRST and a failure leaves the entry untouched;
  confirmation-gated because it changes how every device is reached),
  `override-add` / `override-remove` (force cat/subcat for an address the
  modem misreads), `broken-links` and `unknown-devices` (the two halves of
  the link-consistency scan — the fix for the first is
  `device-remove --remove-all-refs`).
- **Scenes** — `scenes`, `scene`, `scene-save` (a JSON list of
  `{address, data1, data2, data3}` device links — validated client-side;
  REPLACES the stored definition, a partial list drops devices),
  `scene-delete` (confirmation-gated).

### Notable behaviour

- **`insteon available` is a READ** — 'not loaded' is an answer with exit 0,
  checked against the loaded-components list. Every other command turns
  `unknown_command` (no configured modem; on a Core install also the
  `pyinsteon` / `insteon_frontend` packages being missing) into one sentence
  naming both routes, instead of leaking the bare code a typo gets.
- **Two queues, one habit**: both the ALDB and the device properties follow
  pyinsteon's edit-then-push cycle, and `aldb get` is the only place the
  difference between what the device holds and what is queued is visible
  (the `dirty` flag). The destructive halves (`aldb-reset`,
  `properties-reset`, `aldb-default-links`) name what they drop.
- Everything is admin-only upstream (every command is `@require_admin`);
  the client does not duplicate the check, it surfaces what a non-admin
  connection gets back.

### Tests

- `tests/test_insteon.py` (62) — payload shapes against the upstream
  schemas, ALDB record and scene-link validation refusals, X10 clamps,
  entity→device resolution, the absent-integration guard on both
  transports, and the scalar parsing of `property-set`.
- `tests/test_cli_insteon_wiring.py` (33) — every command wired through the
  real Click decorators, option parsing and Choice clamps; all six
  destructive confirmation gates; subscription ergonomics; workflow
  round-trips (read → queue → write → reload; broken links → remove with
  references).
- `tests/test_full_e2e.py` `TestLiveInsteonAbsent` (10) — proven against a
  real Home Assistant the same way the supervisor/zwave/matter classes are:
  the instance genuinely has no Insteon modem and no `pyinsteon` package, so
  the premise (unregistered commands) is real, and `insteon available` is a
  branch point a script can exit on while the CLI explains the install
  rather than the code.

### Results

```
5103 passed, 33 skipped, 84.17% cover (gate: --cov-fail-under=77)
```

## [1.57.0] — 2026-10-02

A pass that closes the last mainstream bus-integration surface: **KNX**. The
pattern is the one v1.54 (`zwave_js`) and v1.56 (`matter`) established —
`zwave_js`, `matter`, the Supervisor and `zha` all already had command groups,
but KNX, the bus protocol most European building installations run on, was
reachable only through raw state reads. This pass adds `core/knx.py` and a
`knx` command group wrapping the 14 WS commands
`homeassistant/components/knx/websocket.py` registers on 2025.1.x.

### New group: `knx` (15 commands)

- **Information** — `available` (an answer with exit 0 whether or not the
  integration is loaded, checked against the loaded-components list), `info`
  (xknx version, tunnel connection state, current address, loaded project
  metadata), `group-monitor`, `group-telegrams` and `subscribe-telegrams`
  (a LIVE telegram feed, `--max-events` bounded).
- **ETS project** — `project-get` (the whole parsed project), `project-process`
  (parse an ETS project file uploaded via `file upload`, `--password` for the
  protected export) and `project-remove`.
- **Entity store** — the surface the KNX panel's "Entities" view drives:
  `validate-entity` (safe dry run, writes nothing), `create-entity`,
  `update-entity`, `delete-entity` (destructive, confirmation-gated),
  `entities` and `entity-config`. Platforms are limited upstream to switch and
  light (`SUPPORTED_PLATFORMS_UI`); anything else is surfaced as the server's
  validation error, with the failing action named.
- **Devices** — `create-device`, a KNX pseudo-device row (`knx_vdev_…`
  identifier) to collect entities under, with an optional area.

### Notable behaviour

- **The name/device_info one-of, stated up front.** The entity schema demands
  one of `name` or `device_info` and the server's refusal ("One of `Device`
  or `Name` is required") names neither option's CLI spelling. `validate` /
  `create` / `update` reject that case client-side with a message that says
  what to pass.
- **When the integration is not loaded** (no bus configured, or the `xknx` /
  `xknxproject` packages missing on a Core install), the `knx/…` commands are
  never registered and the websocket layer answers `unknown_command` — the
  same code a typo gets. Every core function turns that into an
  `ABSENT_NOTE` naming both routes; `knx available` makes it a plain answer
  with exit 0.
- Everything is admin-only upstream (every command is `@require_admin`); the
  client does not duplicate the check, it surfaces what a non-admin
  connection gets back.

## [1.56.1] — 2026-09-24

### Fixed

- **Security Scan / Dependency Audit no longer goes red on a transient PyPI
  outage.** On 2026-09-24 PyPI answered `503 Backend is unhealthy`, pip-audit
  raised `ServiceError` and exited without writing `pip-audit.json`, and the
  SARIF-conversion step crashed with `FileNotFoundError`. The pip-audit job now
  retries the scan (5 attempts, 15 s apart) and falls back to an empty report
  if PyPI stays down; a nonzero exit that *did* write a report (i.e.
  vulnerabilities were found) is still kept. The conversion step now runs the
  reviewed `.github/scripts/pip_audit_to_sarif.py` — which degrades to a valid
  empty SARIF when the report is absent or malformed — instead of the inline
  YAML Python that had no such handling. No new commands; behaviour of the
  audit itself is unchanged.

## [1.56.0] — 2026-09-14

A coverage-refine pass that closes the last missing mainstream integration
surface: **Matter**. Every other integration with an API of its own already
had a group — alarmo, HACS, MQTT, powercalc, the Supervisor, `zwave_js` — but
Matter, the integration that runs the hub most smart-home purchases ship with,
had nothing. This pass adds `core/matter.py` and a `matter` command group
wrapping the nine websocket commands `homeassistant/components/matter/api.py`
registers on 2026.8.x.

### New group: `matter` (12 commands)

- **Availability & inventory** — `available` (is `matter` loaded; 'no' is an
  answer, not an error, checked against the loaded-components list — an
  unreachable instance never masquerades as "not loaded"), `nodes` (device
  registry, with `node_id`, `fabric_id` and — for bridged devices — `endpoint`
  decoded out of HA's `("matter", "deviceid_<fabric:016X>-<node:016X>-…")`
  identifiers).
- **Commissioning** (admin) — `commission` (QR payload or manual pairing
  code; `--no-network-only` to let the device change networks),
  `commission-on-network` (setup PIN, `--ip` skips discovery),
  `set-wifi` (password prompted hidden, never echoed), `set-thread` (TLV hex
  or TLR JSON as the border router reports it). The Wi-Fi credentials and the
  Thread dataset are stored on the CONTROLLER for later commissioning —
  nothing already on the network moves, and the wrappers say so.
- **Node operations** — `node-diagnostics` (full data-model dump), `ping`
  (mesh round-trip), `interview` (re-read the data model),
  `open-commissioning-window` (pair THIS device to a DIFFERENT controller —
  the ack is the product: the parameters the other side needs),
  `remove-fabric` (confirmation-gated; the prompt names what stops working).
  Every node-scoped command accepts a device id or any entity id on the
  device, resolved through the entity registry.

### What the wire does that the wrappers now name

- **A successful commissioning answers an EMPTY result** — no node id, no
  device id. The wrapper wraps it as `{result, note}` pointing at `matter
  nodes`, so the empty ack never reads as "nothing happened". The new device
  row lands in the registry (via the generic registry commands, not a Matter
  command) within seconds.
- **`node_not_found` means two different things** — "no such device id" and
  "that device id is not a Matter device" — and HA's message names neither
  remedy. Both are re-raised as a `ValueError` pointing at `matter nodes`;
  every other Matter error passes through with its code preserved.
- **`unknown_command` has a Core-install second meaning.** Without the
  `python-matter-server` package the integration cannot even be set up —
  the absence note names both routes, and `matter available` turns the same
  fact into an answer with exit 0 so scripts branch on it.
- **HA's schema is looser than the truth, so the client is stricter**:
  `pin` must be the 8- or 11-digit setup PIN as an integer (a pairing code
  pasted into the wrong argument is refused here, not by the server),
  `fabric_index` must be an integer in 1..254, a blank code or dataset is
  refused before the wire.
- **Commissioning takes as long as the device takes** — the client's
  websocket timeout applies on top, and the command help says to raise it.

### Tests

- `tests/test_matter.py` (45) — payload shapes against the upstream schemas,
  identifier decoding (including unparseable rows → `None`, never a wrong
  zero), the absent-integration guard, `node_not_found` translation,
  pin/fabric validation, empty-ack envelopes.
- `tests/test_cli_matter_wiring.py` (20) — every command wired through the
  real Click decorators; the confirmation gate on `remove-fabric`; the hidden
  password prompt; the clean-error contract.
- `tests/test_full_e2e.py` `TestLiveMatterAbsent` (9) — the premise proven
  against a real Home Assistant: the websocket commands genuinely are
  unregistered on the test instance, the listing still works off the device
  registry, and the CLI turns the absence into one clean sentence.

### Results

```
before ......................... 4855 passed, 31 skipped
after .......................... 4928 passed, 32 skipped  (83.86% cover)
```

## [1.55.0] — 2026-09-08

- Updated `cli_anything/homeassistant/homeassistant_cli.py`. (1 file changed, 467 insertions(+))

## [1.54.0] — 2026-09-06

A coverage-refine pass that closes the biggest remaining integration gap: the
**`zwave_js` integration's own WebSocket + service surface** — the API the
Z-Wave configuration panel drives — is now a `zwave` command group. Every other
mainstream integration surface already had one (alarmo, HACS, MQTT, powercalc,
the Supervisor); Z-Wave had nothing but an incidental `zha-permit-join`.

### New group: `zwave` (24 commands)

- **Reads** — `available` (is the integration loaded; 'no' is an answer, not an
  error, checked against the components list), `nodes` (device registry, with
  the Z-Wave `node_id` extracted from HA's identifier tuples), `status`
  (`zwave_js/network_status`; `--entry` XOR `--device`, as upstream's
  `vol.Exclusive` demands), `node` / `node-metadata` / `node-alerts` /
  `capabilities` / `config` (all config parameters with metadata + current
  values), `log-config`, `data-collection`, `config-updates`,
  `integration-settings`.
- **Writes** — `config-set` (int, `0x…` hex or JSON bitmask object; optional
  `--property-key` / `--endpoint`), `refresh` (re-interview),
  `refresh-values`, `rebuild-routes` (node) / `begin-rebuild-routes` /
  `stop-rebuild-routes` (network), `remove-failed`, `log-config-set` (partial —
  only passed fields change), `data-collection-opt --in/--out`,
  `config-updates-install`, plus `hard-reset` (factory reset of the
  controller — confirmation-gated, and the prompt says what it destroys).
- **Services** — `ping` (mesh round-trip for one device), `lock-usercode` /
  `lock-clear-usercode` (program / wipe a lock's user code slot),
  `lock-configuration` (constant vs timed relock behaviour).
- Ergonomics: every node-scoped command accepts a device id **or any entity id
  on the device**, resolved through the entity registry (which works whether
  or not `zwave_js` is loaded).

### When there is no Z-Wave controller

An instance without `zwave_js` answers every `zwave_js/…` websocket command
with `unknown_command` — the same code a typo gets — and a `zwave_js` REST
service call with a 400 and an EMPTY body, indistinguishable from any other
bad request. Both are translated into one sentence naming the integration and
pointing at `system components`. `zwave available` turns the same fact into an
answer with exit 0, so scripts branch on it. A failed availability probe
surfaces the ORIGINAL error rather than a wrong "not loaded" claim.

### Tests

- `tests/test_zwave_js.py` (59) — payload shapes against the upstream schemas,
  identifier exclusivity, the absent-integration guard on both transports,
  entity→device resolution, value validation.
- `tests/test_cli_zwave_wiring.py` (29) — every command wired through the real
  Click decorators; confirmation gates; the clean-error contract.
- `tests/test_full_e2e.py` `TestLiveZwaveAbsent` (9) — the same discipline as
  the supervisor class: the test instance genuinely has no Z-Wave controller,
  so the premise (unregistered commands, 400-empty-body service calls) is
  proven against a real Home Assistant, not a fake.

## [1.53.0] — 2026-09-06

A coverage-refine pass. No commands were added or changed; the work was
closing test gaps on surfaces whose behaviour was already shipped but whose
failure paths had never been executed: the wire client, the REPL skin, and
the media-search functions.

### Tests added — 113 new tests, 0 changed, 0 skipped

- `tests/test_backend_http.py` (54 tests) — `HomeAssistantClient` pointed at a
  REAL `http.server` socket and a scripted fake websocket. This exercises the
  branches `FakeClient` structurally cannot: the 401 root-probe that tells
  "bad token" from "admin-only endpoint" (both sides of the probe), the
  `{"template": …}` wrapping of a string POST body, the multipart upload whose
  `Content-Type: application/json` session header must NOT ride along, the
  streamed download that must NOT truncate the destination file on a 4xx, the
  timeout and connection-error messages on every verb, and the websocket
  handshake failures (`auth_invalid`, unexpected handshake, failed result with
  machine-readable `code`, socket drop named as "the connection closed",
  missing `websocket-client` install hint on all four WS methods, `cert_reqs`
  sslopt when `--no-verify-ssl`).
- `tests/test_repl_skin.py` (45 tests) — the REPL skin was at 19% with no test
  file at all. Covers banner box-width invariants, prompt/context/modified
  markers with colors ON and OFF, color-detection matrix (`NO_COLOR`,
  `CLI_ANYTHING_NO_COLOR`, non-tty, tty), every message/status/progress/table
  method including the zero-total and empty-input edge cases, prompt-toolkit
  tokens/style/session, `get_input` on both paths, and the bottom-toolbar
  callback.
- `tests/test_media_source.py` (+14 tests) — `search_media` and
  `player_search` shipped untested. Covers payload shapes, both nested and
  flat result shapes, `filter_classes`, the `search_not_supported` rewrite
  that names the scope and suggests a working one, pass-through of unrelated
  errors, and the client-side refusals (empty query, non-`media_player.*`
  entity, the mutually-inclusive `media_content_id`/`type` pair).

### Results

```
before ......................... 4549 passed, 30 skipped  (81.80% cover)
after .......................... 4662 passed, 30 skipped  (83.41% cover)

utils/homeassistant_backend.py .  65% ->  93%
utils/repl_skin.py .............  19% ->  96%
core/media_source.py ...........  33% -> 100%
```

## [1.52.0] — 2026-09-06

The harness covered Home Assistant Core completely and the other half of a
Home Assistant OS install not at all: **the Supervisor** — the thing that
installs the add-ons, owns the host and ships the OS updates. Add-ons are what
most people actually run on Home Assistant, and until now nothing here could
list one, let alone restart it.

### Why the gap survived three coverage passes

The v1.51.0 report said websocket coverage was 204/235 with the remainder
belonging to unreachable integrations. That report was produced by a scan that
matched `vol.Required("type")` against a **literal string**. The `hassio`
integration declares its three commands through constants —
`vol.Required(WS_TYPE): WS_TYPE_API` — so the scan never saw them and reported
full coverage of a surface it had not enumerated. All three were missing:
`supervisor/api`, `supervisor/subscribe`, `supervisor/event`.

`supervisor/api` is not one endpoint. It proxies an **arbitrary** Supervisor
path with an arbitrary method, which is the entire Supervisor REST API behind
a single websocket command.

### Added — `supervisor` command group

Reads:

- `supervisor available` — is there a Supervisor at all. A READ: on a Core or
  Container install it answers `available: false` and exits 0, so scripts
  branch on a field instead of on the text of an error.
- `supervisor status` — Supervisor, Core, host and OS versions side by side
  and which of them is stale. Each part degrades on its own: `os/info` failing
  on a Supervised box (there is no HA OS under it) leaves the other three.
- `supervisor info` — version, channel, health, `supported`, installed add-ons.
- `supervisor component <host|os|core|network|supervisor>` — `/<component>/info`.
- `supervisor stats <component|addon-slug>` — CPU, memory, network, block I/O.
- `supervisor resolution` — the issues and suggestions that explain why an
  install or update gets refused.
- `supervisor logs <component>` / `supervisor addon logs <slug>` /
  `supervisor boots` — journals, with `--lines`, `--boot` and `--text`.
- `supervisor watch` — Supervisor's progress events, bounded by `--duration`
  and `--max-events`.
- `supervisor api <endpoint>` — the escape hatch onto any Supervisor endpoint
  (`--method`, `--data k=v`, `--data-json`, `--timeout`/`--no-timeout`).

Add-ons (`supervisor addon …`):

- `list` (`--state`, `--updates-only`), `info` (`--reveal`), `logs`.
- `start` / `stop` / `restart` / `rebuild` / `update` — **dry-run until
  `--apply`**, and the dry run reports the state the add-on is in NOW,
  including `no_op: true` when the verb would do nothing.
- `options` — `--set k=v` / `--remove k`, dry-run by default.

### Added — `core/supervisor.py`

The transport details that make this surface different from every other one
here, each turned into a refusal or a sentence rather than a symptom:

- **The error channel is one bit wide.** `websocket_supervisor_api` reports
  every failure as `unknown_error`. A genuine Supervisor error carries a
  message; a path Home Assistant will not normalise raises `HassioAPIError`
  **with no arguments**, so the message is the empty string; and a Supervisor
  timeout or connection error is worse than either — `HassIO.send_command`
  catches `TimeoutError`/`aiohttp.ClientError` and then falls off the end of
  the function, returning `None`, whereupon the handler does `None.get(…)` and
  the websocket layer reports the resulting `AttributeError` as
  `unknown_error` / "Unknown error". `_normalise_endpoint` refuses the second
  class locally (no leading slash, a query string, `..`, anything `yarl` would
  re-encode) and `_explain` names the third, because HA's default timeout is
  **ten seconds** and installs, updates and backups take minutes.
- **`/api/hassio/…` is not a general door.** For an authenticated admin its
  allowlist permits only backups, `<component>/logs` and
  `addons/<slug>/(logs|changelog|documentation)`; `/addons`,
  `/supervisor/info` and every management endpoint are a **401 with an empty
  body** through it. Management therefore goes over the websocket command —
  and the logs cannot, because that path parses every body as JSON and logs
  are `text/plain`. Both transports are used, and the split is load-bearing.
- **`POST /addons/<slug>/options` REPLACES the options object.** `addon
  options` reads the current options, merges the change in, and writes the
  FULL object; `keys_preserved` names what a naive POST would have silently
  reset. The dry run asks Supervisor's own validator
  (`/addons/<slug>/options/validate`, which writes nothing) whether the result
  is legal, so a change that would leave an add-on unable to boot is refused
  before it can. `--remove` drops a key rather than nulling it, because
  Supervisor reads `null` as "back to the default".
- **A lifecycle action returns nothing.** The handler hands back
  `result["data"]`, and `{"result": "ok"}` has none — so success is an empty
  dict. `addon_action` re-reads `/addons/<slug>/info` and reports the state it
  actually reached rather than printing `{}`.
- **`addon info` withholds `options`** unless `--reveal`; that object is where
  an add-on's database password and API keys live. `options_keys` says what is
  set without saying what it is set to.
- **No `--follow`.** Those paths are in HA's `NO_TIMEOUT` list and stream
  until the client disappears.

### Changed — `HomeAssistantClient.get()` takes `headers`

Merged over the session's for one request. Supervisor takes its log line limit
as `Range: entries=:-N:` — journal-gateway syntax, forwarded by `HassIOView`
for log paths and nothing else — and there is no query parameter for it. The
merge is per-request, so the bearer survives; an e2e test asserts both the
`Range` and the `Authorization` header against a real HTTP server, because a
header that never left the process is indistinguishable from one the server
ignored.

### Tests

+131 (4417 → 4548 passing, 30 skipped, 0 regressions). 95 unit tests against
`FakeClient`, which grew `set_supervisor(endpoint, …)` — canned answers keyed
by Supervisor endpoint, since every call in this group is the same websocket
command and keying by command name cannot tell `/addons` from `/host/info`.

The e2e suite is evidence here rather than decoration: the instance it boots
is a **Core** install, so `supervisor/api` is genuinely an unregistered
websocket command and `/api/hassio/…` a genuinely unrouted path. The two
refusals this group exists to translate are produced by a real Home Assistant
rather than by a fake told to produce them, and a test asserts the premise
(`exc.code == "unknown_command"` straight off the wire) so the rest cannot
quietly start measuring the wrong thing.

## [1.51.0] — 2026-08-30

Refine pass scoped by re-enumerating the running version's surface (235
websocket commands, 88 REST views on 2025.1.4) and diffing it against every
string this harness sends. Websocket coverage came back 204/235, and the
remainder belongs to integrations this harness cannot reach (KNX, LCN,
dynalite). **The REST side had a real hole, and it was the one that returns
pixels:** four binary GET views that nothing here called.

### Added — get the BYTES an entity is serving

The harness could describe a camera in complete detail and could not show you
what it sees. `camera capabilities` / `stream` / `prefs-get` read the wiring
and `camera_ws` negotiates WebRTC, but none of them returns an image.
`image snapshot` existed for `image.*` entities only.

- `camera snapshot ENTITY_ID OUTPUT_PATH` — `/api/camera_proxy/<entity_id>`.
  `--width`/`--height` (refused unless BOTH are given, see below),
  `--overwrite`, `--signed`/`--direct`, `--expires`. Reports `resized` — did
  HA actually rescale, not did you ask it to.
- `camera capture ENTITY_ID OUTPUT_DIR` — N distinct frames off
  `/api/camera_proxy_stream/<entity_id>`. `--frames`, `--interval`,
  `--timeout`, `--prefix`, `--overwrite`, `--signed`, `--expires`.
- `image capture ENTITY_ID OUTPUT_DIR` — the same for
  `/api/image_proxy_stream/<entity_id>`, which has no interval.
- `camera proxy-url ENTITY_ID` — signed (default) or plain URL for the still
  or, with `--stream`, the MJPEG view. Mirrors `image proxy-url`.
- `media-player artwork ENTITY_ID OUTPUT_PATH` —
  `/api/media_player_proxy/<entity_id>`: the cover art for what is playing,
  or with `--content-type`/`--content-id` the thumbnail for one node of the
  `media_player browse` tree, whose URLs point straight back at this endpoint.

### Added — `core/media_proxy.py`

One module for all four views, with the transport details that make them
different from every other endpoint in this harness:

- **`requires_auth = False` does not mean unauthenticated.** All three views
  check `request[KEY_AUTHENTICATED]` or a per-entity access token by hand.
  The refusal differs from the rest of the API: with an `Authorization`
  header present HA answers 401, with none at all it answers **403**. A
  signed request therefore has to have the bearer header REMOVED, or a
  signature failure is reported as a token failure.
- **A camera that is off is a 503 with an empty body.** `CameraView.get`
  checks `camera.is_on` before taking a picture. The error now names
  `camera turn-on <entity_id>` instead of repeating a bare status.
- **Bounded capture.** Both streams run forever by design, so handing either
  to `client.download()` writes an infinitely growing file. Every capture is
  limited by a frame budget AND a deadline, and closes the response — which
  is what makes HA stop.
- **Duplicate frames are collapsed.** HA sends the first frame twice
  (camera) or every frame twice (image) because Chrome renders the n-1 frame
  of a multipart stream. Reported as `duplicates_skipped`.
- **Length-driven multipart parsing** rather than boundary-driven, because
  the two views declare incompatible boundaries (see below).

### Fixed — a wire failure in these commands was a traceback, not a message

`_HandledGroup` catches `HomeAssistantError`, `ValueError` and now
`FileExistsError`. The new core functions raise `HomeAssistantError` (which
subclasses `RuntimeError`) rather than a bare `RuntimeError`, so a 404/503/500
from a proxy view is presented as `error: …` from every entry point. Refusing
to clobber an existing file — a normal outcome of any command that writes one,
including the pre-existing `image snapshot` — is now a sentence carrying its
own remedy instead of a stack trace. Caught by the live e2e test, not by
review.

### Tests

+99 (3,885 → 3,984 passing, 30 skipped).

- `tests/test_media_proxy.py` — 50 unit tests: URL and query construction,
  the signed/bearer split, every bodyless status translated, all client-side
  refusals.
- `tests/test_media_proxy_stream.py` — 10 tests against **Home Assistant's own
  stream writer over a real socket**. The camera route calls
  `homeassistant.components.camera.async_get_still_stream` — the actual
  function that serves `/api/camera_proxy_stream` — and the image route is
  built from the image component's own constants. This found two bugs a
  hand-written fixture would have agreed with.
- `tests/test_cli_media_proxy_wiring.py` — 24 CliRunner tests.
- `tests/test_full_e2e.py::TestMediaProxyLive` — 15 tests against a real HA:
  a genuinely HA-minted signed URL (`auth/sign_path` is a core command and
  needs no camera platform), named 404s, and every refusal proven to stop
  before the wire.

## [1.50.0] — 2026-08-27

Refine pass scoped by re-enumerating HA's websocket + REST surface and diffing
it against every string this harness sends. Of the commands still missing,
almost all belong to integrations this harness cannot reach (KNX, LCN, iOS,
Nest, UniFi Protect, Plex, Reolink, hassio/supervisor). **One core command was
missing, and it was the one that makes a voice assistant do anything:**
`assist_pipeline/run`.

### Added — run an Assist pipeline end to end (`assist run`)

The harness could describe a voice assistant in complete detail and could not
make one speak. `assist pipelines` / `pipeline-get` read the wiring, `assist
stt-engines` / `tts-engines` / `wake-words` enumerate the parts, `assist ask`
reaches the conversation agent — but `conversation/process` is ONE stage of
four. It never runs speech-to-text and never invokes the pipeline's own TTS
engine, so the question you actually have after wiring a pipeline together —
*does this pipeline work?* — had no command.

- `assist run [TEXT]` — runs `start_stage` through `end_stage` of a pipeline
  and reports what each stage produced: `stt_text`, `speech`,
  `conversation_id`, `tts_url`, `error`, `completed`.
  - `--start-stage / --end-stage` from `wake_word | stt | intent | tts`
    (default `intent` → `tts`).
  - `--audio FILE` — a 16-bit mono PCM WAV, required by the `stt` and
    `wake_word` start stages, streamed to HA as binary websocket frames.
  - `--save-tts FILE` — download the audio the run produced.
  - `--stream` — print each event as it arrives, on **stderr**, so `--json`
    stdout stays parseable.
  - `--events`, `--pipeline`, `--conversation-id`, `--device-id`,
    `--wake-word-phrase`, `--sample-rate`, `--timeout`.

### Added — a third websocket shape: `ws_run_events`

HA has three shapes of websocket command and this harness only had clients for
two. Request/response (`ws_call`) and open-ended subscription (`ws_subscribe`)
were covered; **run-to-completion** — an empty ack, then events, then the run
ends *on its own* — was not, and neither existing client can fake it:

- through `ws_call` the run returns `None` at the empty ack and **closes the
  socket, which cancels the run server-side** before it produces anything (HA
  registers `connection.subscriptions[msg["id"]] = run_task.cancel`);
- through `ws_subscribe` it never returns, because nothing outside the stream
  knows the run ended.

`HomeAssistantClient.ws_run_events(...)` takes the missing piece — a terminal
condition read from the DATA (`is_terminal`) — and adds an `on_ack(send_binary)`
hook that runs on a daemon thread, which is how audio is pushed into a pipeline
*while* its events arrive. Sending it inline would deadlock the moment HA's
send buffer filled, because nothing would be draining the socket.

### Gotchas measured this pass

- **The ack is not the start.** HA sends the empty `result` and only *then*
  emits `run-start`, which is where `stt_binary_handler_id` lives. A sender
  that reads the collected events straight after the ack finds an empty list
  every time; it has to wait for `run-start`.
- **The binary handler id is 1-based and framed as the first byte.** HA does
  `index = handler_id - 1` against `connection.binary_handlers`, and a wrong
  first byte is answered with a server-side log line and *nothing at all* on
  the wire. The id is never guessed — a `run-start` without one is refused.
- **The empty frame is not optional.** HA's reader is `while chunk := await
  audio_queue.get()`, so a frame carrying the handler byte *alone* is what ends
  the audio stream. Omit it and the run hangs until its timeout.
- **`end` is a valid `PipelineStage` and an invalid argument.** The enum has
  five members; the ordering table `PIPELINE_STAGE_ORDER` has four. Passing
  `end_stage="end"` clears voluptuous and then dies on a bare `list.index`
  ValueError inside `PipelineRun.__post_init__`. Both stage arguments are
  restricted to the four ordered stages client-side.
- **Don't race HA's own timeout.** `--timeout` is the *pipeline's* timeout, and
  HA answers it with an `error` event (code `timeout`) followed by `run-end` —
  an actual diagnosis. The collector therefore gets a 5s grace margin, or a
  local "did not finish" would replace the server's answer.

### Testing

- `tests/test_ws_run_events.py` (12 tests) runs the new transport against a
  **real websocket server** that implements HA's protocol from the other side:
  the `auth_required` handshake, an empty ack, and binary frames decoded as
  `handler = data[0]; payload = data[1:]`. A WAV goes in and the server
  reassembles it byte for byte. Wrong framing hangs or fails there, which is
  precisely what a FakeClient cannot tell you.
- `tests/test_assist_pipeline_run.py` (50) pins payloads, framing, WAV
  validation and the event summary; `tests/test_cli_assist_run_wiring.py` (18)
  pins the CLI options and the clean-error contract; 6 e2e tests.
- **The live e2e test SKIPS here, and that is the honest outcome.**
  `assist_pipeline` requires `pyspeex-noise`, whose wheel does not build in
  this environment, so the test instance never loads the integration and the
  command answers `unknown_command`. The event payload *shapes* were read off
  `components/assist_pipeline/websocket_api.py` and `pipeline.py` and should be
  treated as version-sensitive; the framing was measured and is not.

## [1.49.0] — 2026-08-11

Refine pass scoped by enumerating the WebSocket + REST surface of the RUNNING
2026.8.1 instance (`/usr/src/homeassistant` inside the pod) and diffing it
against every string this harness sends. HA registers **304** websocket
commands and serves **113** REST views; this closes three clusters of the
remainder. Every command below was exercised against that live instance.

*(Method note: matching `vol.Required("type")` finds 309 commands. Requiring
the `websocket_command(` decorator in scope drops five false positives —
`solar`, `gas`, `battery`, `water`, `grid` are energy SOURCE kinds inside a
schema, not commands.)*

*(Overlap note: this was written on a branch that had never been rebased —
1.48.0 had already covered `validate_config`, `test_condition`,
`execute_script`, `entity/source` and device-class units as the `action` group,
`entity source` and `entity convertible-units`. They are NOT duplicated here:
`target source` and a `validate`/`units` group were written, measured, and then
dropped in favour of what 1.48.0 shipped.)*

### Added — what a target actually hits (`target`)

A service call takes an area/device/floor/label and HA expands it. The harness
could send that target and could not ask what it would resolve to.

- **`target extract`** — `extract_from_target`, through HA's own
  `async_extract_referenced_entity_ids`. Returns the referenced entities,
  devices and areas plus **`missing_areas` / `missing_labels` /
  `missing_devices`** — the parts a real service call ignores in silence.
- **`target services` / `triggers` / `conditions`** — the three `*_for_target`
  commands: what can be done with this target. An empty list is a real answer.
- **`target slugify`** — HA's own slugify, asked rather than reimplemented
  (`Living Room — Lamp #2` -> `living_room_lamp_2`).

`expand_group` defaults FALSE on `extract` and TRUE on the other three. That
asymmetry is HA's and is preserved rather than smoothed over.

### Added — getting bytes in and out

The harness could `backup create|list|show|restore` and could not get a backup
**off the box** — the wrong half for the only reason a backup exists.

- **`backup download` / `backup upload`** — the real tarball, streamed to disk
  and pushed back. Verified against a live 195MB backup: 204523520 bytes
  matching HA's `Content-Length`, opening cleanly with `tarfile` and containing
  `backup.json` + `homeassistant.tar.gz`.
- **`file upload`** — `/api/file_upload`, returning the `file_id` a config flow
  wants for a certificate or a keyfile.
- **`media upload` / `image upload`** — into the media library and the
  image_upload integration.
- **`media search` / `media-player search`** — HA's own search instead of
  recursing `browse` client-side.
- **`tts get-url`** — synthesise and return a playable URL without playing it.
- **`intent handle`** — fire an intent by name, skipping the sentence parser,
  which is what separates a sentence-match failure from a handler failure.

New on the client: `download()` (streamed, so a multi-GB backup never lands in
memory) and `upload()` (multipart). Three things had to be read out of HA's
source, each producing an unhelpful failure otherwise:

1. **`agent_id` is required and REPEATABLE** (`query.getone()`/`getall()`), so
   it is passed as a list of PAIRS — a dict cannot express it. A missing one is
   a **bare 400 with no body**, so it is refused client-side with the remedy.
2. **The multipart field name matters for one endpoint and not the other.**
   `/api/file_upload` rejects any part not called `file`; `/api/backup/upload`
   reads the first part whatever it is called.
3. **The media endpoint filters by CONTENT TYPE and logs the reason
   server-side only.** It checks `content_type.startswith(("image/","video/",
   "audio/"))` and answers a bare 400; "Content type not allowed" appears in
   HA's log and never in the response. The client now guesses the type from the
   filename and `media upload` refuses a non-media file locally.

### Added — preferences that explain odd behaviour

- **`labs list|show|set`** — HA 2026 preview features. One of these changes
  behaviour underneath everything else this harness reports and there was no
  way to see it was on. `--create-backup` is explicit because a preview feature
  can migrate storage.
- **`prefs ai-task`** — which AI Task entity serves `generate_data` /
  `generate_image`. A job that reached the wrong model is nearly always this.
- **`prefs http`** — the stored HTTP config and its STABLE/PENDING split. A
  CORS or trusted-proxy change that "did not take" is usually sitting in
  `pending`, unpromoted.
- **`prefs entity-naming` / `prefs auto-entity-id`** — the automatic entity-id
  rule, and what HA WOULD call an entity. Run before renaming.
- **`prefs recorded`** — `recording_disabled_by`. An entity excluded from the
  recorder has no history and no statistics, which every history command here
  would otherwise report as an empty result indistinguishable from a quiet
  entity. Measured: `sun.sun` is disabled by `user` on a real instance.
- **`device-links splits|split-for|linked`** — composite splits and linked
  devices, topology the flat registry cannot show. A device-scoped target
  applies to ONE registry entry, so a split device is a silent partial hit;
  `split-for` names the `siblings` a call would miss.

### Fixed

- **`tts list` reported `supported_languages: []` for every engine.** It read
  the entity attributes, which do not carry the list; HA keeps it on
  `tts/engine/list`. On a real instance that meant printing an empty list next
  to an engine supporting 81 languages. Now merged from the WS command with
  `languages_from` naming the source, falling back to the old behaviour rather
  than raising if that command is absent.
- **A 500 from `/api/tts_get_url` is now caught before it happens.** HA answers
  a bare `500: Internal Server Error` with no body when the engine does not
  declare the language. Measured across four engines:

  | engine | (no language) | `en_GB` | `en-GB` |
  |---|---|---|---|
  | tts.piper | 200 | 200 | 500 |
  | tts.omnivoice | 200 | 500 | 200 |
  | tts.chatterbox_wyoming | 200 | 500 | 200 |
  | tts.google_ai_tts | 200 | 500 | 500 |

  **Omitting `language` works everywhere** — which corrects the belief that a
  missing `language` field causes the 500. What causes it is a string the
  engine does not declare, and there is no rule to infer: piper's 50 languages
  include both `en_GB` and `en-us`, the Wyoming pair declare only `en-GB`, and
  google_ai_tts declares 81 with no British English at all. `tts get-url`
  checks the engine's own list first and names the near matches.
- **Error presentation depended on the entry point.** `HomeAssistantError` and
  `ValueError` were caught in `main()` only, so a core function's validation
  message was a clean `error: …` under the console script and an uncaught
  traceback under `python -m`, under an embedding caller, and under Click's
  CliRunner — where `result.output` came back EMPTY. Handling moved onto the
  root group (`_HandledGroup`), so presentation is a property of the CLI rather
  than of how it was launched. `main()` keeps its own handler for anything
  raised before the group is entered.
- **`media search` on the root is an ERROR, not an empty result.** Measured:
  the root and `media-source://frigate` answer `search_not_supported`,
  `media-source://music_assistant` answers `search_media_failed`, and only
  `media-source://media_source` returns a list. The first is re-raised with the
  scope named and a working one suggested, because HA's own message is two
  words.

### Tests

3193 -> **3238** unit tests across `test_targets.py`, `test_transfer.py`,
`test_prefs_labs.py` and `test_cli_refine_wiring_v4.py`, plus 13 live-instance
tests in `test_full_e2e.py`. All 29 commands were additionally run against the
production 2026.8.1 instance: **29 passed, 0 failed**.

## [1.48.0] — 2026-08-11

### Added — script-engine primitives (`action` group + `entity source`)

The four core `websocket_api` commands that back Home Assistant's automation
and script *editor* were the last big unwrapped surface in `commands.py`:
`execute_script`, `validate_config`, `test_condition` and `entity/source`.
Together they close the authoring loop — until now an agent could only write
an automation blind, save it, and find out from the error log whether HA
accepted it.

New core module `core/script_engine.py` (pure functions, `FakeClient`-testable)
and a new `action` command group:

- **`action run`** — execute an ad-hoc action sequence via WS `execute_script`.
  Runs through HA's script engine rather than a flat REST service call, so the
  run is traced, gets a script context, supports full script syntax
  (`choose`/`repeat`/`delay`/`wait_template`/`stop`) and can collect a
  `response_variable` payload — all without creating a `script.*` entity.
  Input via `--sequence` JSON, `--sequence-file`, or the
  `--service domain.service -t k=v -d k=v` shorthand; `--var k=v` injects
  script variables; `--dry-run` prints the WS payload and sends nothing.
- **`action validate`** — WS `validate_config` on any combination of
  `--triggers` / `--conditions` / `--actions` (each also `-file`). Returns
  HA's own `{valid, error}` verdict per block.
- **`action validate-automation <file>` / `action validate-script <file>`** —
  pre-flight a whole config file before `automation save` / `script save`.
  Legacy singular `trigger:` / `condition:` / `action:` keys are upgraded to
  the plural spelling `validate_config` expects; results are folded into
  `{valid, checked, results, errors}` and the command **exits non-zero when
  invalid**, so it chains: `action validate-automation a.json && automation
  save automation.x a.json --yes`.
- **`action test-condition`** — WS `test_condition`: evaluate a condition
  config against *live* state. A JSON list is evaluated per-item and is
  error-tolerant (one bogus condition reports its error instead of aborting
  the batch, mirroring `entity prune`). `--exit-code` turns a false result
  into exit 1 for shell chaining; `--var k=v` injects variables.
- **`entity source [entity_id]`** — WS `entity/source`: which integration
  actually supplies an entity. This is provenance, not registry — only
  entities whose integration is loaded appear, so a registry entry with no
  source is a strong orphan signal that complements `entity orphans` /
  `entity restored` before an `entity prune`. `--by-integration` groups
  entity ids per integration, `-i <domain>` filters.

### Fixed

- New CLI commands appended to `homeassistant_cli.py` must land **above** the
  `if __name__ == "__main__": main()` guard. Anything defined after it is
  never registered when the CLI is invoked as
  `python -m cli_anything.homeassistant.homeassistant_cli` (the guard runs
  `main()` before the rest of the module body executes) — the e2e suite's
  `_resolve_cli` fallback path. Caught by the new live subprocess tests.

### Tests

- `tests/test_script_engine.py` (71) — every function against `FakeClient`:
  payload shapes, sequence coercion, legacy-key normalization, per-item error
  tolerance, and each `ValueError` guard.
- `tests/test_cli_action_wiring.py` (42) — full CliRunner coverage of the new
  commands: inline vs file input, mutually-exclusive flags, dry-run, exit
  codes on invalid configs / false conditions, plain and `--json` output.
- `tests/test_full_e2e.py` (+18) — live against a real booted HA: a real
  `execute_script` that creates a persistent notification, a real
  `validate_config` rejecting a bogus trigger platform, real `test_condition`
  template evaluation (true → exit 0, false + `--exit-code` → exit 1), real
  `entity/source` cross-checked against the grouped view, and a
  validate → run → verify workflow.
- Suite: 2,910 → 3,041 passing, 0 regressions.

## [1.47.0] — 2026-07-19

### Security
- **`blueprint import`** (`blueprints.import_blueprint`) previously only checked
  that a supplied URL started with `http://`/`https://` before handing it to
  HA's `blueprint/import` WebSocket command — which makes HA itself fetch that
  URL server-side. Nothing stopped it pointing at `http://169.254.169.254/...`
  (a cloud metadata endpoint), `http://localhost:...`, or any RFC1918 private
  address — a classic SSRF (Server-Side Request Forgery). Added
  `_is_internal_host()` (loopback/link-local/private/reserved/unspecified/
  multicast, IPv6-aware, plus bare `localhost`) and reject any import URL
  resolving to one before the WS call is made. Genuine public URLs (GitHub,
  gist, raw file hosts) are unaffected. 9 new tests: 8 parametrized rejection
  cases (`127.0.0.1`, `169.254.169.254`, `localhost`, `10.x`, `::1`, `::`,
  `192.168.x`, `172.16.x`) + 1 confirming a real public URL still passes
  through unchanged.

## [1.46.4] — 2026-07-19

### Fixed
- **`service call`** in plain (non-`--json`) mode printed nothing at all
  when the service response was an empty list — which is exactly what
  many stateless service calls return on success (HA's REST response for
  `rest_command.*`/`shell_command.*`/anything that changes no entity
  state is literally `[]`, the empty "changed_states" array). That made a
  successful call visually indistinguishable from a hang or a silently
  swallowed error. `service_call`'s existing `result if result is not
  None else {"called": ...}` fallback only caught `None`, not `[]`.
  Changed to `result if result else {"called": ...}` so any falsy result
  (`None`, `[]`, `{}`) now falls back to the `{"called": ...}` message,
  while genuinely populated results (e.g. `--return-response` payloads, or
  services that do report `changed_states`) still pass through unchanged.
  Scoped to `service_call` only — `emit()` itself is untouched, since an
  empty list legitimately means "nothing found" for many other commands
  (e.g. `entity list`).

## [1.46.3] — 2026-07-19

### Added
- **`automation delete <entity_id>`** / **`script delete <entity_id>`** —
  proper delete for UI-managed automations/scripts, hitting HA's real
  `DELETE config/automation/config/{id}` / `DELETE config/script/config/
  {object_id}` REST endpoints (the same URL shape `get`/`save` already use,
  just DELETE instead of POST/GET). Previously the only way to remove one
  was the generic `entity remove` (WS `config/entity_registry/remove`),
  which only tears out the registry entry, not the underlying automation/
  script config, and isn't documented as the delete path for these.
  Confirmation-gated like the other destructive verbs (`--yes` to skip the
  prompt when scripted).

## [1.46.2] — 2026-07-04

### Documentation
- Document the `alarmo` command group in the packaged `SKILL.md` — the
  command-group index row and a pitfall note on the destructive sensor/area/
  config writes (weaken a home alarm; `--dry-run`/`--yes`; ghost-sensor
  removal). The 1.46.0 group shipped without its skill-doc entry.

## [1.46.1] — 2026-07-04

### Fixed
- `render_template` (frontend-prefs / template-preview path) posted to
  `api/template`, which the backend's `_url()` double-prefixed to
  `/api/api/template` — the render request never hit HA's real
  `/api/template` endpoint. Corrected to `client.post("template", …)`,
  matching `core/template.py`. Tests updated (they had asserted the
  double-prefixed path, so the bug stayed green).

## [1.46.0] — 2026-07-04

New **`alarmo`** group: full CLI coverage for the [Alarmo](https://github.com/nielsfaber/alarmo)
custom integration (HACS alarm system). Alarmo exposes three API surfaces —
the `alarmo` domain services, WebSocket reads (`alarmo/config`,
`alarmo/areas`, …), and REST writes (`/api/alarmo/*`) — all now wrapped.

### Added
- **`alarmo arm <entity>`** — call the `alarmo/arm` service with `--mode`
  (away/night/home/vacation/custom), `--code`, `--skip-delay`, `--force`.
- **`alarmo disarm <entity>`** — `alarmo/disarm` service with `--code`,
  `--skip-delay`.
- **`alarmo enable-user <name>`** / **`alarmo disable-user <name>`** —
  grant/revoke arm/disarm permissions for an Alarmo user.
- **`alarmo config`** — read Alarmo's global config via the `alarmo/config`
  WS command (code requirements, MQTT, master, ...).
- **`alarmo config-set --data-json`** — partial config update via the
  `/api/alarmo/config` REST view. Destructive — `--dry-run` previews the
  body, `--yes` skips confirmation (required non-TTY).
- **`alarmo areas`** / **`alarmo area-create`** / **`alarmo area-delete`** —
  list, create/rename, and delete Alarmo areas (the `alarmo/areas` WS read +
  `/api/alarmo/area` REST write). `area-delete` is destructive: `--dry-run`
  previews, `--yes` skips confirmation.
- **`alarmo sensor-show <entity>`** — read one sensor's full Alarmo config
  via the `alarmo/sensors` WS command. Validates `binary_sensor.*` /
  `sensor.*` entity domain.
- **`alarmo sensor-remove <entity>`** — remove a sensor from Alarmo via
  `POST /api/alarmo/sensors {"entity_id":..., "remove": true}`. The
  original use case: removing a dead/ghost sensor that no longer exists in
  HA but still blocks arming. Safety: `--dry-run` previews the REST body,
  `--yes` skips confirmation; in a TTY without `--yes` it prints the
  sensor's current config first, then prompts naming the entity and effect.
- **`alarmo sensor-update <entity>`** — update fields on an Alarmo sensor
  via `POST /api/alarmo/sensors`. Typed flags: `--type`
  (door/window/motion/tamper/environmental/other), `--modes`
  (comma-separated armed_away/armed_home/armed_night/armed_vacation/
  armed_custom_bypass), `--allow-open`/`--no-allow-open`,
  `--always-on`/`--no-always-on`, `--auto-bypass`/`--no-auto-bypass`,
  `--trigger-unavailable`/`--no-trigger-unavailable`,
  `--arm-on-close`/`--no-arm-on-close`, `--area`, `--enabled`/`--disabled`,
  `--group`. Only fields the user actually passed on the command line are
  sent (Click `ParameterSource` detection) — unset fields are never
  clobbered. Same `--dry-run` / `--yes` / TTY-confirm safety as
  `sensor-remove`.
- **`alarmo sensors`** / **`alarmo users`** / **`alarmo automations`** /
  **`alarmo sensor-groups`** / **`alarmo entities`** — five WS-backed list
  readers for Alarmo's internal registries.
- New core module `cli_anything/homeassistant/core/alarmo.py` (pure
  functions, one per operation, callable from Python directly).
- 93 unit tests covering core functions + CLI wiring + safety guards
  (`tests/test_alarmo.py`).

## [1.45.0] — 2026-06-24

### Added
- `automation trace` / `script trace`: accept the **run_id positionally**
  (`automation trace <entity> <run_id>`, matching `traces` output) in addition to
  `--run-id`, and a new **`--vars`** flag that flattens the trace to per-step
  changed variables + service calls — the `line`/`description`/`say`/persona
  values and the notify/tts/script calls — instead of forcing a hand-dig of the
  deeply-nested `trace[step][].changed_variables` / `result.params`.

## [1.44.0] — 2026-06-20

Gap surfaced while migrating the Haier hOn integration off the dead
`Andre0512/hon` onto a maintained fork: the `hacs` group could `install`/
`remove`/`refresh` but had **no way to register a custom repository**, forcing a
hand-rolled `hacs/repositories/add` WebSocket call.

### Added
- **`hacs add <owner/repo> [--category]`** — register a custom repository (the
  frontend's "Custom repositories" dialog) via the `hacs/repositories/add` WS
  command. `install` only works on repos HACS already knows, so a brand-new
  fork must be added here first. Validates the `owner/repo` slug and the
  category (`integration` default; also `plugin`/`theme`/`appdaemon`/
  `python_script`/`netdaemon`/`template`). Typical flow:
  `hacs add owner/repo` → `hacs refresh owner/repo` → `hacs install owner/repo`.
  Note HACS's own API is plural for `repositories/list` + `repositories/add`
  but singular (`repository/*`) for everything else.

## [1.43.0] — 2026-06-12

Gaps surfaced during a long session building a switchable HA TTS-persona
(input_select + script + multi-voice Wyoming). Three friction points fixed.

### Added
- **`helpers input-select update`** — PERSISTENT option/name/icon/initial edit
  via the `input_select/update` storage-collection WS command. Unlike
  `set-options` (the `input_select.set_options` *service*, runtime-only — it
  silently reverts on HA restart), this survives restart. The wrapper was
  missing even though the `input_select_update` core fn already existed.
- **`ws <type>`** — raw WebSocket escape hatch. Sends any WS command with a
  payload built from repeatable `-D key=value` (JSON-parsed) and/or
  `--data-json`, handling the connect/auth/`id` handshake. Covers WS commands
  that have no dedicated subcommand (storage-collection updates, niche calls).

### Fixed
- **No more Python traceback on a wrong-domain entity.** Typed-group commands
  (e.g. `select set input_select.foo`) raise `ValueError` from the core
  domain-prefix check; `main()` only caught `HomeAssistantError`, so it dumped
  a raw traceback. It now catches `ValueError` too and prints a clean
  `error: expected select.* entity_id, got 'input_select.foo'`.
- **`input_select_update` options-only update no longer rejected.** HA's
  `input_select/update` REPLACES the whole item and *requires* `name`, so an
  options-only update failed with `required key not provided @ data['name']`.
  It now backfills `name`/`icon` from the current state when omitted, so you
  can change just the options.

## [1.42.0] — 2026-06-03

Safe powercalc **group membership** editing. A 2026-06-02 session migrated 30
spotlights linear→fixed by delete+recreate and silently lost them from their
area + energy rollups: the recreate didn't re-add them, a repair via the old
`add_group_members` wrote the *resolved leaf list* back into the wrong field
and never persisted across a restart, and nothing ever touched the energy
side. This release rebuilds the group wrappers so that can't happen, and
restores the rollups.

### Fixed
- **`get_group_config` reads the configured lists correctly.** The current
  values live under each form field's `description.suggested_value`; the old
  code read the top-level `suggested_value`/`default`, which powercalc leaves
  empty here, so reads silently came back blank. `read_entry` had the same bug
  and is fixed too.
- **Writes preserve every field you don't touch.** The group `group_custom`
  form clears any optional field you omit, so setting only the energy list used
  to blank the member/power lists. `set_group_members` now reads the current
  config and resends all membership fields (member_sensors, power, energy,
  sub_groups) plus area/floor, mutating only what you asked.
- **Writes are reloaded and read-back-verified.** An options-flow
  `create_entry` doesn't guarantee the entry reloaded, so a membership could
  read correct in-session yet evaporate on the next HA restart. Writers now
  reload the entry and re-read the stored config, raising if it didn't persist.
- **Power and energy roll up together.** `add_group_members` /
  `set_group_members` take `energy_entities` alongside `power_entities`, and
  `member_sensors` (powercalc config-entry ids) rolls up both automatically.

### Added
- **`powercalc group config <entry>`** — show a group's configured membership
  lists (the editable source of truth), distinct from `group members` (the
  resolved leaf list a group power sensor actually sums).
- **`powercalc group groups-of`** — list every group whose config references a
  given member/sensor: the snapshot a safe delete+recreate restores from.
- **`energy_siblings_for` / `find_groups_containing` /
  `recreate_preserving_groups`** — helpers to derive a power sensor's matching
  energy sensor, discover a member's groups, and (because powercalc's options
  flow exposes no in-place mode change) wrap a `linear→fixed` delete+recreate
  with snapshot→delete→recreate→restore so the round-trip can't strip rollups.

### Changed
- `powercalc group add-members` / `remove-members` now take `--member`
  (config-entry id), `--power-entity`, and `--energy-entity` instead of the old
  `--sensor` + `--member` (power-only) form, and reload + verify by default
  (`--no-verify` to skip). `set-members` likewise gained `--member` /
  `--energy-entity`.

## [1.41.0] — 2026-06-02

Powercalc editing gaps exposed while setting a lamp's standby power. The only
way to set off-state power on an existing entry was hand-driving the options
flow; there was no way to read an entry's configured options back; and
`set-power` could be silently shadowed by a stale template.

### Added
- **`powercalc set-standby <entry> <watts>`** — set the OFF-state
  `standby_power` on an existing virtual_power entry. It lives on the
  `basic_options` step (not `fixed`), so `set-power`/`set-template` never
  reached it. The source `entity_id` is auto-resolved and re-sent so the
  submit can't blank the entry's source (`--source` to override). Pairs with
  `set-power`: on-state W vs off-state W.
- **`powercalc show <entry>`** — read an entry's live + configured state
  (`calculation_mode`, `source_entity`, current W, and best-effort
  `power`/`power_template`/`standby_power`). The config-entry list doesn't
  expose powercalc options; previously you had to infer them from the sensor.

### Changed / fixed
- **`set-power` now clears any stale `power_template`** before writing the
  constant — powercalc gives a template precedence over the fixed value, so a
  leftover template silently shadowed the new number.
- **`set-power` / `set-template` now auto-reload the entry** after writing
  (`reload=False` to skip) so the change lands on the sensor immediately — an
  options-flow `create_entry` didn't always reload on its own, the usual
  reason a freshly-written value "didn't take".

## [1.40.0] — 2026-06-02

Noise rejection for the **active** powercalc calibrators (`calibrate`,
`calibrate-template`). Previously they computed `delta = load − baseline`
against the whole-home smart meter and blindly trusted the device under test
was the only thing moving — so a kettle/microwave/another light switching
mid-window silently poisoned the result. Now each measurement window is
gated two ways and re-measured (then excluded) if either trips:

### Added
- **Variance gate** — rejects a window whose spread (max − min) exceeds
  `--max-variance-w` (default 50 W). Catches large spikes from **untracked**
  loads (no powercalc profile, no native sensor) — they show up as a blown
  spread on the whole-home meter.
- **Confounder watch** — before/after each window we snapshot OTHER tracked
  devices and reject the window if any moved:
  - source entities of other **powercalc** profiles (discrete on/off/bright
    state change), and
  - **natively-metered** entities (`device_class: power`, non-powercalc) whose
    value moves beyond a 5 W epsilon.
  Catches a neighbour toggling even when its draw is too small to trip the
  variance gate.
- `--max-variance-w` / `--max-retries` flags on both commands (set
  `--max-variance-w 0` to disable the gate — legacy behaviour).
- New result fields: `calibrate` → `noisy`; `calibrate-template` →
  `baseline_noisy`, `excluded_steps`, and per-step `spread`/`attempts`/
  `excluded`/`confounder`. Each measurement carries `spread`/`stdev`/
  `attempts`/`accepted`/`confounder`.

### Changed
- A noisy run **never auto-applies**: `calibrate` skips the write when
  `noisy`; `calibrate-template` fits the template only from clean steps and
  refuses to apply on a poisoned baseline.

## [1.39.0] — 2026-05-29

Safety + correctness refine. The headline change: most v6-listed agent
footguns are now closed. `whoami` no longer crashes, WS subscriptions don't
leak server-side state on exit, lovelace card writes auto-validate before
posting, and every destructive verb now accepts `--yes` for non-interactive
use. Plus 17 previously library-only modules got CLI surfaces.

### Fixed — bugs that would burn an agent

- **`whoami` was broken at runtime.** It called `auth_core.current_user`
  which doesn't exist; the real implementation is in
  `auth_tokens_core.current_user`. Every cold-start agent that followed
  SKILL.md hit `AttributeError`. Now wired correctly + smoke-tested.
- **WS subscriptions leaked server-side ids on exit.** `ws_subscribe()`
  closed the socket without sending `unsubscribe_events`, so Ctrl-C'd
  `event subscribe` / `state watch` / `mqtt subscribe` left the HA
  server tracking dangling subscriptions until the next restart. Now
  unsubscribes before close. Backend: `utils/homeassistant_backend.py`.
- **`entity prune --protect-user-disabled` was bypassed by `--entity-id`.**
  The early-return branch for explicit entity lists skipped the safety
  filter loop, so a typo deleted a user-disabled entry despite the flag.
  Now honored in both branches. CLI: `entity_prune` at homeassistant_cli.py.
- **`mqtt subscribe --limit 0 --out FILE` grew memory unboundedly.** The
  in-memory `seen[]` buffer was populated even when messages streamed to
  a file. Now skips the buffer in streaming-only mode; the final JSON
  emit reports `{"streamed_only": true, "received": N}` instead of the
  message array.
- **`project.save_config()` had a token-write race.** It wrote the JSON
  then `chmod 0o600`'d it — a permissive umask left the token briefly
  world-readable. Now uses `os.open(O_CREAT, mode=0o600)` so the file is
  never less than 0600.

### Changed — safety / correctness

- **`automation save` / `script save` no longer silently overwrite.**
  Both gain `--dry-run` (prints a unified diff vs the live config) and
  `--yes` (skips the new interactive prompt). Without either, the command
  prompts; without a TTY, it aborts.
- **`lovelace card insert` and `card delete` gain `--dry-run`.** Matches
  `card replace` which already had it.
- **`lovelace config save` requires `--yes` when scripted.** Adds
  `--dry-run` (full unified diff vs live dashboard) and `--yes`
  (skips prompt). Wholesale dashboard overwrite is destructive — typos
  here wipe entire dashboards.
- **`lovelace_card_validate` is now wired** (was implemented + tested
  but never called). `lovelace card insert`, `card replace`,
  `section set`, `view set`, `view add` all run the validator first
  and refuse the write on `error`-severity issues. Pass `--no-validate`
  to bypass (e.g. when the HACS plugin will be installed later).
- **Four destructive verbs gain confirmation prompts** (Click
  `@confirmation_option`, accepts `--yes` to skip): `shopping-list
  remove`, `shopping-list clear-completed`, `todo remove`,
  `todo clear-completed`.
- **`system reload-core-config` and `system reload-all` gain
  confirmation prompts.** They're mutating; match the pre-existing
  `system restart` / `system stop` pattern.

### Added — surface

- **`state delete <entity_id>`** wires the long-documented but never-
  implemented `DELETE /api/states/<entity_id>` (HOMEASSISTANT.md and
  SKILL.md both promised it). Tears an entity out of the state machine
  without touching the registry. Confirmation-gated.
- **`tag create` and `tag delete`.** Tags went from list/find/update
  only to full CRUD (`tag/create` and `tag/delete` WS namespaces).
- **`event subscribe --filter 'key.path=value'`.** Repeatable client-
  side filter that runs after HA's server-side event_type filter.
  SKILL.md already documented it; now implemented.
- **`history` flags `--no-attributes` and `--significant-changes-only`.**
  HA's REST API supports both — exposes the size/speed knobs to agents
  hitting big installs.
- **`_TOGGLABLE_DOMAINS` covers 5 more domains**: `valve`,
  `lawn_mower`, `lock`, `alarm_control_panel`, `group`. Means the
  generic `domain turn-on valve.x` now works.
- **17 previously-unwired core modules now have CLI surfaces** (sprint
  artifacts that landed code without wiring): `backup_advanced`
  (subgroup), `calendar_ws`, `diagnostics_dl`, `entity_registry_extras`,
  `frontend_prefs`, `network`, `energy_advanced`, `statistics_admin`,
  `helper_previews`, `history_ext`, `history_logbook` (the
  `history_during_period` WS path that bypasses the REST "first 24h
  only" gotcha), `lovelace_layout_lint`, `lovelace_sections_ext`,
  `lovelace_views`, `state_stream`, `trace_debug`, `trace_debugger`.

### Changed — internals

- **`backend.HomeAssistantClient.post()` and `.delete()` now accept
  `params=`.** `core/services.py::call_service` switched from a hand-
  built `?return_response` suffix to `params={"return_response": "true"}`.
- **`backend.HomeAssistantClient.ws_subscribe()` sends
  `unsubscribe_events` on exit** (see Fixed above).

### Docs

- **README.md**: corrected env var names from `CLI_HA_URL`/`CLI_HA_TOKEN`
  (didn't exist) to the actual `HASS_URL`/`HASS_TOKEN`/`HASS_VERIFY_SSL`/
  `HASS_TIMEOUT`. Also flagged the 0600 profile mode.
- **HOMEASSISTANT.md**: dropped `pyyaml` from the dependencies list
  (not installed, not imported).
- **SKILL.md**: documented the new safety surface, the 17 newly-wired
  command groups, and the `--no-validate` escape hatch.

### Tests

- **`tests/test_v6_refine_fixes.py`** — 41 new regression tests covering
  every behaviour change above: whoami fix, WS unsubscribe, entity
  prune safety, mqtt buffer, project.py file perms, automation/script
  save `--dry-run`/`--yes`, lovelace card insert/delete `--dry-run`,
  lovelace validation wiring, lovelace config save `--yes` gate,
  shopping-list/todo confirmation, system reload confirmation,
  `state delete` wiring, new toggleable domains, `tag create`/`delete`,
  services params, history flags, `event subscribe --filter`.
- **`tests/test_v6_core_coverage.py`** — 26 new tests for previously-
  untested core modules: `groups`, `lovelace_mirror` (pure-Python
  paths), `mqtt_discovery`, `template_helpers` (validation paths),
  `watch`, `_ws_subscribe_utils`.
- **`tests/conftest.py::FakeClient`**: `post()` and `delete()` now
  accept `params=` to match the real backend signature change.
- Existing tests adjusted for the new confirmation prompts (added
  `--yes` where appropriate) and the new params-shape on services
  return_response.
- **2024 tests pass** (was 1957 before the refine, +67 v6 fixtures).
  4 skipped (real-HA fixtures), 0 failures.

## [1.38.0] — pre-refine

(See git log for prior changes.)
