# Changelog

## [2.1.1]

### Fixed
- **2.1.0 did not start** (`ModuleNotFoundError: No module named 'proxyfilter'`): the AppArmor profile allowed the files
  in `/app` but not reading the folder itself, which Python needs to find the code.

### Development
- CI now starts the add-on image under the AppArmor profile, with the data, config and Home Assistant folders mapped
  as on Home Assistant OS, and fails on any permission problem.

## [2.1.0]

### Added
- **AppArmor profile**: the add-on can only read the dashboards and registries in Home Assistant's `.storage` folder,
  its own data and its config folder. `secrets.yaml` and the rest of the configuration are not readable. This also
  raises the security rating shown for the add-on.

### Changed
- **No pauses while the filter reloads**: dashboards and registries (several MB on large installations) are read in a
  worker thread, so the panel keeps getting updates while a changed dashboard or registry is parsed.
- **Store subtitle**: "Sends a wall panel, tablet or photo frame only the updates its dashboards need, so small CPUs
  stay responsive."

- **Monitoring card** in the web UI: Home Assistant response time, memory and CPU of the add-on, updates received,
  forwarded and removed, updates held back and merged by throttling, and disconnects by cause.
- **auto-entities**: filters on `domain` and `integration` are understood, so those entities are protected. Filters
  that depend on runtime values (state, attributes, name, label, regex, template) give an orange warning naming the
  dashboard, instead of being silently ignored.
- **Stricter settings check**: an invalid Home Assistant URL (scheme, host, port, path) stops the add-on with a clear
  message; numbers outside their limits are corrected with a warning.

### Security
- **Forwarded addresses read from the right**: with `trusted_proxies`, `X-Forwarded-For` is read from the right, trusted
  proxies are skipped and anything left of the first other address (which that client could have forged) is dropped.
  After an entry that is not an IP address the rest of the header is ignored.
- **`local_only`** decides with Python's `is_global`: CGNAT/Tailscale (`100.64.0.0/10`) and IPv6 link-local addresses
  with a zone are accepted, IPv4-mapped IPv6 addresses are judged by their IPv4 part.
- The forwarding check only counts a successful answer from Home Assistant (a 404 or 500 no longer counts as "accepts
  forwarded addresses"; a 5xx is retried later).

### Fixed
- With aiohttp 3.8 (Debian-based images) HTTP requests through the proxy failed (`auto_decompress` per request is not
  supported there); with aiohttp older than 3.10 an error while closing a connection raised a second error. Both
  versions are now tested in CI.
- Background jobs that stop with an error now say so in the log instead of failing silently; a failed throttle flush no
  longer stops held updates for that connection.
- `unsubscribe_events` from the frontend is handled: the add-on stops filtering that subscription.

### Development
- The code is split into the `proxyfilter` package (one module per subject: proxies, filtering, throttling, Home
  Assistant files, health, monitoring, web UI, configuration). Behaviour is unchanged; the entry point is the same.
- Throttling is a separate class with tests for changes, removals and re-adds while updates are held.
- CI: Ruff, AppArmor syntax check, tests against aiohttp 3.8, 3.9 and latest, and Docker builds for amd64 and aarch64
  on the Home Assistant base images (amd64 also runs the full test suite inside the image).

## [2.0.0]
First public release of **Proxyfilter for photo/wallpanel**: a filtering proxy between Home Assistant and a wall
panel, tablet or photo frame running the Companion app. It forwards only the updates the panel's dashboards need, so
small CPUs stay responsive.

### Highlights
- Web UI in the sidebar: pick the panel's dashboards, choose how the panel is recognised (dedicated port 8124 or by
  Home Assistant user), see live statistics and the *traffic removed* percentage.
- Exclude list with one-click suggestions for the noisiest entities, wildcards and a *Check an entity* tool.
- Throttling per entity (one update per 5 s up to 10 min); the latest value is always delivered.
- Self-test and orange warnings for heavy dashboard entities and risky setups.
- Fail-open: entities on the selected dashboards always pass, and when in doubt the panel gets the normal stream.
- Security: Home Assistant config mapped read-only, `local_only` by default, client forwarding headers removed, no
  tokens or query strings in the log, web UI only through ingress.
- English interface with Dutch option texts; Dutch guide in `docs/HANDLEIDING.md`.

### Requirements
Home Assistant OS or Supervised (add-ons), on `aarch64` or `amd64`. The container is built on your device.

### Upgrading
- From a development version (installed before 2.0.0; Home Assistant may show it as 2.0.1 – 2.0.6): Home Assistant
  does not offer 2.0.0 as an update, because the installed number is higher. Note your dashboards and exclude list in
  the web UI, uninstall the add-on, refresh the add-on store (⋮ → **Check for updates**) and install it again.

### Changed since 1.0.6
- Option `verify_ssl` (default on) and self-test hints for a Home Assistant that serves HTTPS itself.
- An upstream error while a response is streaming ends that response cleanly.
- Exclude patterns pasted with capitals are converted to lower case.
- The handling of options left over from development versions is removed.
- Releases are built by a workflow, with `proxyfilter_wallpanel.zip` and a `.sha256` checksum next to it.
- Workflows for lint, tests (Python 3.11–3.13) and one-click releases; Dependabot; issue templates.
- Example entities in docs and tests are generic; the tests guard against personal data in published files.

## Development versions
The versions below came before the first public release 2.0.0.

## [1.0.6]

### Fixed
- **Supervisor warnings** `Option 'dashboards' / 'scope' / 'users' does not exist in the schema`, repeated every
  15 minutes: these options belonged to an earlier release and stay in your saved add-on options after an update.
  They are not used any more (dashboards, scope and users are chosen in the web UI). The add-on now logs one orange
  notice with the old values and the *Self-test* card shows it; to clear the warnings open **Configuration → ⋮ →
  Edit in YAML**, remove `dashboards`, `scope` and `users` and save.

## [1.0.5]

### Changed
- **Release stage is now stable** (was experimental).
- **Store subtitle** is now "Proxy for photo/wallpanels. Better hardware focus of cpu, memory on the specific
  dashboards you use on this device."
- **Documentation tab rewritten** with a contents line and four parts: quick start, how filtering works, everyday use
  (exclude list, *Check an entity*, throttling) and reference (options, warnings, self-test, log reports), followed by
  troubleshooting, advanced settings and updating.
- **Web UI titles and descriptions reworded** to match: new subtitle, "Dashboards this device uses", "How is the panel
  recognised?", "Connect the panel", "Exclude list: what the panel does not need", "Throttling: slow down busy
  entities".
- **Default port 8124** is documented under *Network* and in the quick start; every option already ships with a default
  value in the Configuration tab.
- **Companion app instructions**: step-by-step how to point the wall panel to port 8124.
- **Add-on linter clean-up** (Home Assistant 2025.12 and later): the Supervisor `watchdog` option is replaced by a
  Docker `HEALTHCHECK` on `/__health`; the deprecated `armv7` architecture and options that only repeat the default
  value (`stage`, `startup`, `boot`, `ingress_port`, `panel_admin`) are removed from `config.yaml`.
- Repository links now point to `GruttePier013/NSPanel-ProxyFilter-Wallpanel`.
- **Add-on page (README) rewritten** in the order a new user needs it: what you gain, what you can configure,
  how to use it, which devices it suits. The "start the web UI" step is now step 1 of *How to use*.

## [1.0.4]

### Added
- **Self-test** at startup and on demand (web UI → *Self-test* → *Run again*): Home Assistant reachable, `.storage`
  readable, dashboards found, selected dashboards still exist, exclude file readable and writable, data folder
  writable, aiohttp version. The log shows one summary line and a warning per problem.
- **Failure counter**: repeated failures of the upstream connection, the reload job or the forwarding probe are
  counted, logged at the 1st, 5th and 20th failure in a row (then rarely), shown in the UI and reported when the
  problem has recovered.
- **Connection limit** (`max_connections`, default 20): extra websocket connections through port 8124 get a short
  `503` instead of using up memory; a warning (at most once a minute) and a counter in the UI show it happened.
- **Upstream message cap**: messages from Home Assistant are limited to 64 MB (was unlimited).
- **Web UI rate limit**: 120 GET and 60 POST requests per minute; beyond that the UI API answers `429`.

### Changed
- **Texts reorganised** so nothing is said twice: one-sentence description, add-on README (features, devices, first steps),
  documentation (guide and reference), a lean GitHub README, and the data-access details in `SECURITY.md`.
  Option descriptions in the Configuration tab are one sentence with the default value.
- **Web UI re-ordered for readability and efficiency**:
  - A **summary** with the traffic statistics and the panel status ("86% of the updates removed, 310 → 42 per min")
    is now at the top; *traffic removed* comes first.
  - Dashboards, filter scope and panel URL are grouped in one collapsible **Setup** block. It starts open until a
    dashboard is selected and a panel has connected, then stays closed and shows a one-line summary.
  - **Throttling** moved to the bottom, with a count of active throttles; the *Self-test* is a collapsible block whose
    title shows the result and which opens by itself when something needs attention.
  - More than four notices are folded into "N more notice(s)".
  - The page stops polling while its tab is hidden, and does not redraw while a drop-down is open (it used to close
    every 5 seconds).
- The one-off "Home Assistant reachable" startup line is now part of the self-test.

## [1.0.3]

### Fixed
- **Automatic updates**: the add-on now records which version wrote its settings and, after an update, logs
  `updated from X to Y` and keeps your dashboards, scope, throttles and exclude file. The version in `config.yaml`,
  the script and this changelog are checked to be identical by the tests and CI, so a release can no longer ship
  with a mismatched or missing version bump.
- Settings written by older versions are read without losing anything.

### Documentation
- New *Updating* section: how to install from the repository (not as a local add-on), enable *Auto update* and force
  a refresh of the add-on store.

## [1.0.2]

### Changed
- The first line of the add-on description, the options help, the README and the documentation now say:
  **Start the WEB-UI to complete the configuration** (pick your dashboards there).
- Dashboards, filter scope and users are chosen in the web UI (pills), so the available dashboards can be offered as
  suggestions.

### Fixed
- Stopping the add-on closes panel connections first and exits within a second with exit code 0, so Home Assistant
  no longer reports an error after a manual stop.

## [1.0.1]

### Added
- **Exclude list editor** in the web UI: the file is created automatically in the add-on's own config folder
  (`addon_config`), validated on save, a `.bak` copy is kept, pasted log lines are converted to patterns.
- **Dashboard protection**: entity ids, wildcards (`sensor.climate_living_*`) and the entities of devices/areas used on your
  dashboards always pass, even when an exclude pattern matches them. Overlaps are reported in the UI and log.
- **Check an entity**: shows exactly why an entity passes or is blocked.
- **Clickable lists** behind the *dashboard entities* and *exclude patterns* counters.
- **Throttling card** with the busiest entities and a drop-down per entity.

## [1.0.0]

First version of **Proxyfilter for photo/wallpanel**: a filtering proxy that forwards only the traffic a
wall panel, photo frame or other small device running the HA Companion app needs, so weak CPUs stay responsive.

### Added
- **Web UI in the Home Assistant sidebar** (ingress) with live statistics.
- **Dashboard pills**: pick one or more dashboards your wall panel opens; their entities always pass.
- **Two ways to recognise the panel**: a *dedicated port* (everything on port 8124 is filtered; recommended, no token
  handling) or *by Home Assistant user* (pills; one port serves everybody).
- Modes: `exclude` (default; everything passes except the exclude list) and `include` (only dashboard entities pass).
- **Throttling**: at most one update per 5/10/30/60 s (up to 10 min) for busy entities; the latest value is always
  delivered.
- **Noisiest entities** table and wildcard suggestions with one-click "add to exclude list".
- **Orange warnings** in the log and UI for heavy dashboard entities (camera/image/media_player and entities that
  update more often than a configurable rate), unknown or auto-generated dashboards, missing exclude file, unknown
  users, Home Assistant not set up for reverse proxies and `local_only` switched off.
- Health endpoint with Supervisor watchdog, log timestamps in the Home Assistant time zone, new icon and logo.

### Security
- Home Assistant config folder mapped **read-only**; the add-on writes only in its own config folder and its private
  `/data`.
- The web UI is reachable only through Home Assistant ingress (admins) and writes only the exclude file and the
  add-on's private settings.
- `local_only` (default on): connections from public IP addresses are refused. Never forward port 8124.
- Client-supplied `X-Forwarded-For`, `X-Real-IP` and `Forwarded` headers are removed; the verified client address
  is passed on only when Home Assistant is set up for it (detected automatically). `trusted_proxies` is an explicit
  opt-in.
- Request bodies are streamed (no buffering); client websocket messages are limited to 16 MB.
- Control characters in URLs and names are neutralised in the log; query strings and tokens are never logged.
- In by-user mode the extra user lookup happens only after Home Assistant accepted the token, so invalid tokens
  cannot provoke failed-login bans. Failed lookups fall back to the normal stream, so nobody is locked out.
- Web UI: strict Content-Security-Policy, `nosniff`, no referrer, JSON-only POSTs, answers only the ingress gateway.
- `/__health` returns only `{"status":"ok"}`.

### Notes
- Experimental: tested end-to-end against a mock Home Assistant, not yet against every real setup.
- The container installs Python and aiohttp through the package manager of the Supervisor's base image.
- The filter reduces traffic; it is not an access control. Use a restricted HA user for that.
