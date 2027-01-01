# Changelog

## [Unreleased]

### Added

- Publish released multi-architecture container images to
  `ghcr.io/thystra/activity-relay` from the GitHub release assets. The GitHub
  workflow checks `SHA256SUMS`, copies the original image without rebuilding,
  and verifies the published digest. Existing releases can be published with a
  manual run. See `docs/RELEASING.md`.

### Fixed

- The GitHub release mirror no longer uses the Forgejo runner's
  `GITHUB_API_URL` and `GITHUB_UPLOAD_URL` variables, which point at
  Forgejo and caused the first `v3.1.1` mirror run to fail. It targets the
  GitHub API by default and refuses to send credentials when the GitHub and
  Forgejo hosts are the same.

### CI

- Publish Forgejo releases automatically when a `v*` version tag is pushed.
  The **Canonical Release** workflow checks that the tag matches the repository
  version and is on `master`, re-runs the release validation, builds the
  canonical artifacts, and publishes the release with those assets and the
  versioned release notes. The manual dispatch remains available to rebuild an
  existing tag. See `docs/RELEASING.md`.
- Copy each published Forgejo release to the GitHub mirror
  `thystra/Activity-Relay` with the same body, prerelease flag, and asset
  bytes. The copy waits for the push mirror to deliver the tag and never
  creates a tag on GitHub. It uses the `GH_RELEASE_MIRROR_TOKEN` Actions
  secret and is skipped with a warning when that secret is absent. A
  mirror-only manual dispatch copies an existing release without rebuilding.
  See `docs/RELEASING.md`.

## [3.1.1] - 2026-12-31

### Security

- Update the extended Go libraries, including `golang.org/x/crypto`,
  `golang.org/x/sys` and `golang.org/x/text`, to releases with security fixes.

### Build

- Require Go 1.26 or later for building from source, and build CI, container
  and release artifacts with Go 1.26.

### CI

- Remove the ignored `permissions:` blocks from the Forgejo workflows.

## [3.1.0] - 2026-10-06

### Stable promotion

- Promote the accepted `3.1.0-rc4` behavior to stable `3.1.0` without runtime
  changes.
- Promote negotiated Activity-Relay Directory Protocol v2 profile synchronization
  and Protocol v3 participating-site telemetry, with v1 compatibility retained.
- Promote immediate startup Directory reconciliation and scheduler-aware manual
  register, heartbeat, and sync commands.
- Promote the bounded Directory-client hardening, configuration validation,
  operator documentation split, and deterministic canonical artifact carrier.

## [3.1.0-rc4] - 2026-10-05

### Added

- Add Activity-Relay Directory Protocol v3 with bounded
  `participating_instance_count` telemetry sourced from the public relay
  `status.json` connected-instance count and a synchronized cross-project
  signed v3 fixture.

### Changed

- Restore Protocol v2 to profile synchronization only: v2 registration sends
  the complete profile and v2 heartbeat is identity-only. Telemetry is sent
  only when a Directory explicitly advertises Protocol v3.
- Negotiate the highest explicitly advertised lifecycle protocol while
  retaining v1/v2 compatibility during rolling upgrades.
- Persist Protocol v3 profile-sync scheduler state and reconcile the profile when
  a negotiated v2/v3 heartbeat reports a different protocol version than the
  version that last carried the stored profile digest.
- Reconcile every enabled Directory once when the API/server process starts,
  even when Redis contains a future normal heartbeat deadline. Existing failure
  and rate-limit deadlines remain authoritative.
- Coordinate manual Directory register, heartbeat, and sync commands through
  the scheduler lease when file-backed scheduling is enabled, and persist
  successful manual operations so the background scheduler does not immediately
  repeat them.
- Keep `participation_url` in the Directory profile but stop rendering it on
  the relay's local static landing page.
- Install the static-site rebuild wrapper in the container image and document
  explicit relay-config handling for package and container deployments.
- Wrap the Forgejo canonical `public/` and `evidence/` trees in a deterministic
  tar carrier before Actions artifact upload so the outer transport cannot
  replace release-file timestamps with its legacy 1979/1980 metadata.

### Documentation

- Reduce the project README to a concise overview and move installation,
  operator/CLI, and development/testing material into focused documents.

## [3.1.0-rc3] - 2026-10-04

### Added

- Add bounded receiving-site telemetry to Directory Protocol v2 register and
  heartbeat requests. The count is derived from the same deduplicated receiving
  instance set used by `/status.json`; it is descriptive telemetry only.
- Add `-t` / `--test-config` with optional `--strict` validation and line-aware
  warnings for invalid optional `DIRECTORY_PROFILE` metadata.
- Add malicious-Directory containment tests and a dedicated bounded outbound
  Directory HTTP transport.

### Changed

- Restrict `DIRECTORY_PROFILE.participation_mode` to `open`, `restricted`, or
  `closed`. Invalid optional profile values are omitted, never transmitted, and
  do not prevent the relay from starting.
- Harden Directory status handling against control-character/terminal injection,
  oversized version lists and headers, redirect abuse, compression bombs,
  special-address dialing, and unbounded reconciliation time.
- Preserve Directory failures as isolated optional-integration failures; they do
  not alter relay delivery/follow behavior or stop the ActivityPub service.

## [3.1.0-rc2] - 2026-10-04

### Changed

- Render the local `DIRECTORY_PROFILE` near the top of the bundled static relay
  landing page, grouping registration/contact information separately from relay
  type/topics and declared language/country/region focus. Empty geographic and
  language lists no longer need synthetic `any` values.
- Display `participation_mode` as `Registration status` and
  `participation_url` as `About this relay` without changing Protocol v2 field
  names or semantics.

### Added

- Add an optional, collapsed `Support this relay` block backed by up to eight
  provider-neutral `SUPPORT` entries containing a title and exactly one HTTPS
  URL or escaped plain-text value. The block is static-site presentation only
  and is never sent through ActivityPub or Directory Protocol v2.

## [3.1.0-rc1] - 2026-10-03

### Added

- Add negotiated Activity-Relay Directory Protocol v2 profile synchronization
  with schema-4 capability discovery, v1 fallback, complete signed registration
  profiles, digest-based scheduler reconciliation, and explicit operator sync.

## [3.0.1] - 2026-09-30

### Fixed

- Validate follower-style registration as a complete state transition, prevent
  stale mutual-follow responses from recreating deleted Redis follower hashes,
  ignore incomplete persisted followers, and isolate malformed delivery targets
  so one bad receiver cannot abort otherwise healthy fan-out.

### Build

- Update Forgejo container validation for Debian Trixie's split `docker-cli`
  and `docker-buildx` packages, and use the client-only Docker package in the
  canonical release workflow for its isolated TCP Docker engine.

## [3.0.0] - 2026-09-02

### Changed

- Select destination-aware `dual` as the Activity-Relay 3.0 omitted/default
  outbound HTTP-signature policy after mixed Mastodon, Friendica, WordPress,
  NodeBB, and two-relay acceptance testing. Explicit `legacy` and `rfc9421`
  fixed modes remain supported.

### Fixed

- Stamp Debian-built binaries with the Activity-Relay application version rather
  than the Debian package revision, so `3.0.0~rcN-1` reports `3.0.0-rcN` and
  stable `3.0.0-1` reports `3.0.0` through `relay --version`, status, and build
  metrics. Canonical and mirror release validation now assert that invariant.

### Documentation

- Add a community-maintained Activity-Relay Directory index, include the public
  `https://directory.argentwolf.org` service as a disabled opt-in example, and
  clarify that Directory listings are discovery aids rather than trust or
  endorsement.
- Reconcile the HTTP-signature architecture, negotiation, security, package,
  interoperability, FEP-ae0c, integration-testing, and release documentation
  with the implemented 3.0 runtime, including the bounded unknown-GET HTTP 400
  fallback path and the `dual` stable default.
- Record the stock NodeBB 4.15.1 RFC 9421 Announce rejection as upstream
  [NodeBB #14732](https://github.com/NodeBB/NodeBB/issues/14732) without treating
  it as an Activity-Relay release blocker.
- Update Directory status documentation to describe schema versions 2 and 3.
- Document the accepted containerized Directory unregister/re-register sequence:
  atomic replacement of the stock single-file `config.yml` bind requires
  server recreation before scheduler state is trusted, authenticated unregister
  keeps the public actor endpoint online, and workers are recreated afterward so
  all long-running containers observe the current bind inode.
- Record completion of natural Directory heartbeat aging and the controlled
  unregister/re-register functional soak; final evidence packaging remains a
  post-deployment retention task rather than a stable runtime blocker.

## [3.0.0-rc2] - 2026-09-01

### Fixed

- Accept Activity-Relay Directory public status schema version 3 while retaining
  schema version 2 compatibility, and expose the schema-3 public-listing
  enabled/available fields through the Directory client status model.

### RC1 acceptance completed

- Validate and publish the exact canonical RC1 artifact set without rebuilding
  accepted bytes.
- Verify the upstream NodeBB 4.15.1 application-actor authorized-fetch fix with
  a fresh Mastodon-to-relay-to-NodeBB delivery while the relay used `dual`
  outbound signature negotiation; the receiving delivery succeeded without a
  new 401, 403, or 424 failure.
- Register the RC1 test relay with Activity-Relay Directory RC4, retain its
  scheduler state across API restart, and verify the public Directory projection
  reports the relay healthy.
- Identify the RC1 remote `directory status <origin>` failure as a strict status
  schema mismatch rather than a lifecycle-signing or registration failure.

### Release-candidate validation still required

- Build and inspect the canonical Forgejo RC2 artifact/evidence bundle and prove
  exact-byte publication before creating `v3.0.0-rc2`.
- Deploy the accepted RC2 to the test relay and verify remote Directory status
  against schema version 3.
- Complete the remaining Mastodon, Friendica, WordPress, production-relay, and
  two-relay interoperability/Directory gates before selecting the stable 3.0
  outbound-signature default.

## [3.0.0-rc1] - 2026-09-01

### Added

- Add RFC 9421 HTTP Message Signature and RFC 9530 `Content-Digest` primitives,
  inbound verification, authenticated actor-key resolution, replay protection,
  and bounded verification metrics alongside the existing legacy Fediverse
  signature profile.
- Add explicit `legacy`, `rfc9421`, and destination-aware `dual` outbound
  signature modes. `dual` keeps fetch and delivery evidence separate, persists
  bounded capability state in Redis, permits at most one legacy GET fallback
  after explicit compatibility evidence, and never re-sends a delivery POST
  under another signature grammar.
- Persist the concrete selected signature profile in new delivery tasks so
  delayed retries retain the same wire profile while older two-argument tasks
  remain readable.
- Add an opt-in Activity-Relay Directory version 1 client contract with a
  separate expiring RFC 9421/RFC 9530 profile, strict bounded responses,
  redirect refusal, and a shared server-accepted cryptographic fixture.
- Accept at most eight independently enabled canonical HTTPS `DIRECTORIES`
  entries while retaining an empty default and a separate false-by-default
  scheduler gate.
- Add explicit `relay directory status`, `register`, `heartbeat`, `unregister`,
  and `sync` commands with strict enabled-entry gates, bounded retry behavior,
  and fresh signed requests for every attempt.
- Make file-backed unregister durably disable its entry before network traffic,
  preserve unrelated YAML and file metadata, retain a recoverable backup, and
  optionally remove the entry only after remote success.
- Add an API-process-only Directory scheduler with startup reconciliation,
  stable-jittered daily heartbeats, bounded retry, persisted closed state,
  renewable per-directory Redis leases, clean cancellation, and aggregate
  metrics without origin labels. Workers never schedule directory traffic.
- Coordinate scheduled lifecycle operations and unregister through the same
  lease so durable disable and suppression precede remote unregister and a
  failed unregister cannot trigger registration on restart.
- Fence every scheduler state mutation with the current Redis lease token,
  treat runtime gate disablement and entry removal as durable suppression,
  coordinate unregister after gate disablement while Redis remains configured,
  and fail closed on malformed persisted state.
- Align automatic Directory retry at a 30-second local start and 15-minute
  local cap while allowing validated `Retry-After` guidance to lengthen retry
  up to 24 hours, and add signal-aware graceful API and scheduler shutdown.
- Add `PUBLIC_ADDRESS_DISTRIBUTION_POLICY` with `explicit_public_only` and
  `public_and_unlisted` values, fatal validation for unknown values, and
  effective-policy startup reporting.
- Expose the effective public-address distribution policy and human-readable
  label through `/status.json` schema version 5 and the generated website.

### Changed

- Fresh example configurations explicitly select `explicit_public_only`;
  omitted configuration retains the pre-3.0 `public_and_unlisted` behavior for
  upgrade compatibility.
- Under `explicit_public_only`, Public appearing only in `cc` is acknowledged
  and publisher-accounted without public relay fan-out. Explicit
  relay-addressed relationship traffic remains separate.
- Keep the RC1 outbound-signature default at `legacy` pending the mixed-profile
  Mastodon, Friendica, NodeBB, WordPress, and two-relay interoperability gate.
- Move authoritative repository, CI, and release-artifact construction to
  Forgejo while retaining GitHub as a downstream public mirror and independent
  validation surface.

### Fixed

- Render the configured `operator_name` for `{{OPERATOR_NAME}}` website content
  tokens, and reject generated pages that retain unresolved uppercase template
  tokens.
- Retry an unknown idempotent RFC 9421 actor or object fetch once with the
  legacy HTTP-signature profile when a remote implementation returns a generic
  HTTP 400, and cache the short-lived legacy preference only after that retry
  succeeds.
- Remove URI fragments such as `#main-key` from RFC 9421 request targets before
  signing and sending, so `@target-uri` matches the fragment-free HTTP target
  verified by secure-mode ActivityPub servers.
- Wrap unsigned public activities for relay subscribers so the emitted
  ActivityPub actor and HTTP signing identity remain aligned.

### Release-candidate validation still required

- Build and inspect the canonical Forgejo artifact/evidence bundle for the exact
  RC1 preparation commit before creating `v3.0.0-rc1`.
- Deploy RC1 first to the test relay and then to the production relay before
  registering either with Activity-Relay Directory.
- Retest the NodeBB secure-mode canonical-object path on NodeBB 4.15.1, which
  includes upstream commit `8e61543` restoring signing for application actor
  ID `0`.
- Complete mixed-profile Mastodon, Friendica, NodeBB, WordPress, and two-relay
  interoperability before selecting a 3.0 stable outbound-signature default.

## [2.5.1] - 2026-08-02
### Fixed
- Prevent authenticated relay-to-relay `Announce` reflection by excluding
  the supplying relay and canonical origin from fan-out.
- Atomically suppress repeated canonical activity references for the retained
  delivery horizon without storing raw activity URLs in the marker key.
- Acknowledge duplicate references without minting another relay-authored
  wrapper, and release reservations after known queue-admission failures.
- Add a required real-process two-relay invariant with independent API,
  worker, Redis, actor-key, TLS, and signed-origin boundaries.

## [2.5.0] - 2026-08-01

### Stable release
- Promote the production-soaked RC2 application code and corrected delivery
  retry lifecycle to stable `v2.5.0`.
- Preserve the established relay actor ID, `#main-key` identity, endpoints,
  configuration, Redis data, queued work, and operator-owned website content.
- Confirm Mastodon authorized-fetch and secure-mode operation during the
  production soak without relay-specific signature, private-address, queue,
  Redis, or resource regressions.
- Confirm that receiver-side HTTP failures remain isolated per target while
  successful receivers continue to accept deliveries.
- Publish stable `2.5.0` container tags, the `2.5.0-1` native package, reviewed
  release notes, and updated operator and maintainer documentation.

## [2.5.0-rc2] - 2026-07-31
### Added
- Add bounded structured delivery-attempt diagnostics containing task and
  activity correlation identifiers, origin and receiver domains, attempt
  counters, elapsed time, HTTP status, error class, retry schedule, body digest,
  and bounded non-success response text.
- Add regression tests proving a retriable receiver failure preserves the shared
  activity body and a later retry can deliver it successfully.
### Changed
- Give each `relay-v2` fan-out target five delayed retries using Machinery's
  Fibonacci schedule after the initial delivery attempt.
- Retain shared fan-out activity bodies for fifteen minutes, exceeding the full
  retry horizon with an operational margin.
### Fixed
- Decrement a shared activity's `remain_count` only after successful delivery or
  final retry exhaustion, rather than after every failed attempt.
- Prevent transient receiver timeouts from deleting the payload required by
  their own delayed retries or by other receivers.

## [2.5.0-rc1] - 2026-07-30

### Added
- Sign remote actor and ActivityPub object `GET` requests with the relay actor
  identity for Mastodon authorized-fetch and secure-mode interoperability.
- Add focused regression tests for signed actor and object fetches, exact `Host`
  authority signing, redirect re-signing, signature verification, and bounded
  remote errors.
- Record durable per-receiver delivery success and failure timestamps, total
  counters, and consecutive failures after each relay fan-out attempt.
- Expose delivery health for current receivers through `/status.json` schema
  version 4 without exposing inbox URLs, actor IDs, error text, or departed
  receiver history.
- Add an optional separately bound observability listener exposing Prometheus
  metrics, process-only liveness, and Redis-backed readiness.
- Add private-registry Go, process, build, Redis-readiness, and public API HTTP
  metrics with bounded method, route, and status labels.
- Add relay-wide accepted/rejected activity, queue-admission, fan-out, delivery,
  Redis-failure, queue-depth, receiver, publisher, and receiver-health metrics.
- Aggregate API and worker counters through a bounded Redis ledger so worker
  processes do not open or contend for the observability listener.
- Add a host-neutral container and native-package integration test matrix,
  including queue interruption, Redis recovery, identity preservation, rollback,
  federation, metrics, and evidence requirements.
- Document the current HTTP-signature compatibility profile and an additive RFC
  9421 and RFC 9530 interoperability roadmap.

### Changed
- Publish the relay actor as an ActivityStreams `Application` rather than a
  `Service` so current Friendica relay discovery accepts `/actor` while
  preserving the actor ID, endpoints, collections, and `#main-key` identity.
- Use one shared HTTP-signature implementation for authorized fetch and outbound
  delivery while preserving the established signed POST header set.
- Include bounded non-success response text in remote actor and object fetch
  errors without allowing unbounded response bodies.
- Keep registration deliveries outside receiver fan-out health accounting and
  preserve existing short-lived worker error diagnostics.
- Migrate asynchronous task transport from `yukimochi/machinery-v1` v1.10.10
  to the thystra Redis-only fork of `RichardKnop/machinery/v2` v2.0.16,
  pinned to reliable-claims commit
  `5efae3f700cd1d6118a564d6dab75a1bc7adc403`.
- Move ready work atomically into leased in-flight Redis claims, renew active
  leases, acknowledge only after successful processing, and recover expired
  claims to their original ready queue.
- Define task execution as at-least-once: abrupt termination after remote
  success but before local acknowledgement may produce an expected duplicate,
  while silent loss of the claimed task is prevented.
- Preserve the existing `relay` queue, task-signature JSON, delayed-retry set,
  result-state format, Redis database selection, and v1/v2 producer/consumer
  compatibility across the migration.
- Validate queued work, graceful shutdown, abrupt termination during delivery,
  abrupt termination after remote HTTP success, delayed retry recovery, clean
  final claim state, and bidirectional NodeBB/Mastodon relay interoperability.

### Validation
- Confirm real Mastodon secure-mode behavior with an unsigned canonical-object
  request rejected and the same request accepted when signed by the relay actor.
- Confirm fresh Friendica 2026.05 relay discovery, follow/accept registration,
  Mastodon-to-relay delivery, canonical-object retrieval, media and hashtag
  preservation, and final Friendica presentation.
- Record a NodeBB 4.14.2 receiving-side limitation: application-context object
  fetches are unsigned, so secure-mode canonical objects can produce HTTP 424
  even when the relay-signed delivery itself is valid.

## [2.4.0] - 2026-07-29

### Stable release

- Promote the production-validated RC6 application code to stable `v2.4.0`
  after its soak period, without changing relay identity or stored Redis data.
- Publish stable container, source-build, Debian-package, interoperability, and
  release-note references.
- Add an optional Caddy 2 reverse-proxy and static-site example alongside the
  existing Nginx and Apache examples, without adding a runtime dependency.
- Add `ARCHITECTURE.md` and `TODO.md`, and strengthen `AGENTS.md` with staged,
  transactional, rollback-safe development and release practices.

### RC6
- Preserve a tested matching Debian changelog revision during tagged release builds, so an RC tag cannot publish an older package revision.
- Fan out public same-domain `Announce` activities with embedded objects, as
  emitted by NodeBB categories, by sending one relay-signed `Announce` wrapper
  to both traditional and follower-style receivers. This keeps the authenticated
  HTTP signer aligned with the activity actor for strict Mastodon processing.
- Keep string-object and cross-domain public `Announce` activities publisher-only
  to avoid relay-to-relay loops and unintended boost amplification.
- Log inbound ActivityPub decode, actor-resolution, signature, digest, and JSON
  failures with bounded request metadata before returning `400 Bad Request`.
- Publish the relay actor RSA key as X.509 SubjectPublicKeyInfo PEM
  (`BEGIN PUBLIC KEY`) for broader ActivityPub HTTP-signature interoperability.
- Continue accepting both SubjectPublicKeyInfo and legacy PKCS#1
  (`BEGIN RSA PUBLIC KEY`) actor public keys during inbound verification.
- Preserve the existing `actor.pem`, relay actor ID, and `#main-key` key ID;
  this changes only the public serialization of the same RSA key.
- Fix outbound HTTP signatures so the signed `Host` exactly matches the
  authority transmitted on the wire, including non-default ports.
- Accept `Application` and `Service` server actors at implementation-defined
  paths, including NodeBB `/actor`, when they follow the relay actor.
- Preserve bounded remote error-response text in worker diagnostics so
  signature and interoperability failures are actionable.
- Advertise the required ActivityPub actor outbox, recommended followers and
  following collections, and `endpoints.sharedInbox`.
- Serve privacy-filtered empty `OrderedCollection` documents for the actor
  inbox, outbox, followers, and following endpoints, including HEAD and proper
  method handling.
- Update Nginx, Apache, and endpoint documentation for the actor collection
  routes.
- Replace the ambiguous once-per-day summary hour with one or more explicit
  server-local `HH:MM` delivery slots.
- Send only the most recent due slot after downtime, list skipped slots in the
  catch-up email, retain skipped-slot history, and archive successful reports.
- Add summary preview, immediate-send, state-inspection, per-slot reset, and
  daily-reset administrative commands.
- Preserve deprecated `DAILY_SUMMARY_HOUR` compatibility while allowing a new
  configured time to send after another slot has already completed that day.
- Add Python and systemd mail timeouts, preserve scheduled state after failures,
  and permit tested local-MTA queue access from the hardened systemd unit.
- Include resource-guard tests and the administrative CLI in Debian and
  container release validation.

### RC5

- Build the optional website from current package-managed sources while keeping
  operator rules and other content in upgrade-safe override directories.
- Use `RELAY_ICON` and `RELAY_IMAGE` as default website logo and banner values.
- Add `FEDIVERSE_OPERATOR_ID` and optional `FEDIVERSE_OPERATOR_URL` footer
  metadata, with legacy hyphenated aliases accepted by the static-site builder.
- Remove successful `/status.json` loader text from the production dashboard
  and add defensive hidden-element styling.
- Add a package-managed `activity-relay-rebuild-site` command and document
  every supported customization location.

### RC4

- Make the bundled public frontend explicitly optional and document bundled,
  disabled, redirected, and custom-site deployments.
- Include editable website sources in the published container image and
  document generation with a temporary Python container.
- Replace the stale upstream Compose defaults with a production-oriented
  GHCR deployment and an explicit local-build override.
- Make required Compose file mounts fail when `actor.pem` or `config.yml` is
  missing, add a preflight helper, and document the Redis overcommit setting.
- Hide the successful `/status.json` loader diagnostic while retaining visible
  failure information.
- Add a minimal custom `/status.json` frontend example.
- Add public `AGENTS.md` contributor guidance, remove an accidental tracked
  pager-output file, neutralize the root configuration example, and refresh
  release documentation.

### RC3

- Add optional `activitypub_contact` and `activitypub_contact_url` website
  settings for a public relay-operator fediverse account.
- Add a one-command static-site rebuild wrapper and preserve operator-owned
  copies during package upgrades.

### RC2

- Count the unique union of relay receivers and accepted publishers in
  `connected_instances`, and expose the narrower fan-out set as
  `receiving_instances`.
- Fix relay activity storage by returning success from the Redis Lua script,
  allowing worker task creation to continue.
- Make the generated dashboard list every participating domain, remain usable
  across mixed HTML/JavaScript deployments, and cache-bust its assets.
- Publish Debian release assets with GitHub-safe filenames while retaining the
  Debian version inside the package.

- Remove legacy upstream branding from the CLI, give the root command the `relay` name, and expose the compiled version through `relay --version`.
- Accept valid signed public `Create`, `Update`, `Delete`, and `Move`
  activities from unsubscribed ActivityPub publishers.
- Persist observed publisher domains with first-seen, last-seen, activity type,
  and accepted-activity count metadata.
- Add publisher role and relay-receipt state to `/status.json` schema version 2
  and the generated landing dashboard.
- Bind HTTP signature key hosts to activity actor hosts before accepting open
  publisher traffic, while retaining blocked, limited-domain, and person-only
  policy enforcement.
- Publish multi-architecture release containers to GHCR with semantic-version,
  major/minor, major, and `latest` tags; publish `edge` and commit tags from
  `master`.
- Make the published GHCR image the default Compose deployment and provide a
  separate `compose.build.yml` overlay for local source builds.
- Continue building, linting, installing, and attaching the native Ubuntu 24.04
  `amd64` Debian package for tagged releases.

## [2.4.0-rc6] - 2026-07-28

- Published the application release candidate later promoted to stable
  `v2.4.0` after production interoperability and operational soak validation.

## [2.3.1] - 2026-07-22

- Report whether active Activity-Relay services restarted after a Debian
  package upgrade and provide a diagnostic command if restarting fails.
- Avoid showing initial-install guidance during package upgrades.

## [2.3.0] - 2026-07-22

- Add opt-in HTTP/3/QUIC directives to the Nginx deployment example.
- Make relay state reads concurrency-safe and replace blocking Redis key scans
  and per-field reloads with `SCAN` and pipelined hash reads.
- Add atomic queue-capacity reservations and bounded concurrent fan-out
  publication.
- Reuse bounded HTTP clients, limit remote JSON responses, harden API server
  timeouts, and propagate command and delivery errors correctly.

## [2.2.0] - 2026-07-22

- Add configurable request and fan-out limits, bounded Redis/container resource
  settings, host storage/cache paths, disk budget email alerts, Nginx admission
  controls and log rotation guidance.
- Add optional landing-site logo URL and alternative text settings.
- Add safe, non-overwriting RSA actor identity generation through
  `relay generate-key`.
- Add an optional daily administrator summary with connected-server changes and
  storage usage versus configured caps.
- Support selectable `mail` and `sendmail` alert transports, defaulting to the
  `mailutils` mail command.
- Add an opt-in Apache 2.4 HTTPS, static-site, and reverse-proxy example.

All notable changes to the maintained `thystra/Activity-Relay` fork are documented in this file.

The project is based on [`yukimochi/Activity-Relay`](https://github.com/yukimochi/Activity-Relay).

## [2.1.0] - 2026-07-22

Based on upstream Activity-Relay `v2.0.10`.

### Added

- Public `GET /status.json` endpoint.
- Relay registration state, service endpoints, software metadata, connected-instance count, and sorted connected-domain list in the status response.
- Optional generated landing website.
- Editable home, about, rules, privacy, and footer content.
- Searchable connected-instance dashboard populated from `/status.json`.
- Generic Nginx virtual-host template.
- Deployment documentation explaining how the site-builder output directory maps to the Nginx document root.
- Tests for public status output and supported follower actor paths.

### Changed

- The public status response identifies this maintained fork's source repository.
- The README now distinguishes the maintained fork from upstream and documents build, test, web deployment, and release procedures.

### Fixed

- Friendica server actors using `/friendica` can follow and unfollow the relay.
- Actor paths with a trailing slash are normalized before follower-path validation.

### Compatibility

- Existing ActivityPub endpoints remain unchanged.
- Existing YAML and environment-variable configuration remains compatible.
- Existing Redis data and control commands remain compatible.
- At v2.1.0, the Go module path still matched upstream; the maintained fork later adopted `github.com/thystra/Activity-Relay` in v2.4.0.
