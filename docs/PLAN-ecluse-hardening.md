# PLAN — Gateway Écluse (our Bifrost fork) least-privilege hardening

**Status:** draft, awaiting owner approval (2026-12-03)
**Source:** audit in `docs/reports/REPORT-2026-12-03-model-routing-bifrost.md` (sections 4 and 8), Bifrost `dev` @ `a256fe7`.
**Gate:** `docs/PLAN-ecluse-security-verification.md` must pass before any build runs.
**Prerequisite for:** `docs/PLAN-cost-aware-model-routing.md` iteration 4.

## Fork decision (owner, 2026-12-03)

- We fork Bifrost at the audited commit `a256fe7`, **rename it to Écluse** (repo, module path and binary `ecluse`; keep Apache-2.0 `LICENSE` and attribution/`NOTICE`, remove Maxim/Bifrost trademarks from names and UI), and **never merge upstream**.
- Because we never merge, we can cut deep: remove MCP (and with it the `maximhq/mcp-go` fork), the `.so` plugin loader, the `maxim` plugin, news feeds, datasheet/schema/OpenAPI downloads, Postgres `password_command`, webhooks/relays/A2A/skills/vector stores/semantic cache, and every provider we do not use. Target: a much smaller dependency tree.
- Upstream is **watched, not merged**: subscribe to its security advisories and releases; port only relevant fixes by hand, each through the verification gate.
- Clients: only API-billed harnesses: opencode, pi, Goose, Hermes, superharness's classifier, apps. One virtual key per harness. For Goose and Hermes, superharness adapters do not exist yet; each must be checked for an OpenAI-compatible custom base URL before it is granted. Claude Code and Codex stay on their subscriptions and never use the gateway.

## Principle

Bifrost may do exactly one thing: receive calls from superharness on this Mac and forward them to
the model providers we configured. Everything else is off, and two independent layers enforce it:
**configuration** (features disabled) and **containment** (the container physically cannot do more).
A config mistake must not be enough to leak data.

## Policy: deny by default, grant one privilege at a time (owner decision, 2026-12-03)

Bifrost starts with **no** privilege at all, and each one is added only when a concrete need appears.

- **Start state:** no provider, no egress host, no virtual key, no plugin, no MCP, no webhook, no news, no logging of content. Bifrost can only answer on `127.0.0.1` and reach nothing.
- **First grant (smallest useful):** one provider (the cheapest one used first), its single API host in the egress allowlist, one virtual key for one harness with a small budget.
- **Each new grant** (provider, host, key, feature, larger budget) needs:
  1. a reason (which task or harness needs it),
  2. a line in the grant log below (date, privilege, reason, how to revoke),
  3. the verification checks V1–V10 green again after the change.
- **Review:** every month, revoke any grant not used in the last 30 days (Bifrost's per-key cost logs show usage).
- The tables in Layers 1–3 list the *maximum* we expect to ever allow, not the starting point. Example: the egress allowlist starts empty, and a provider host is added only when that provider is granted.

### Grant log

| Date | Privilege granted | Reason | Revoke by |
|---|---|---|---|
| — | (none yet) | | |

## Policy: nothing downloads by itself (owner decision, 2026-12-03)

No dependency, plugin, catalog or data file may be fetched automatically, at build time or at run time. Every byte Bifrost uses is reviewed and placed by us.

**Build time**
- Go: run `go mod download` + `go mod vendor` **once, by hand**, review the result (diff of `vendor/` and `go.sum`), and commit `vendor/` to our own fork of Bifrost. Every later build runs with `GOFLAGS=-mod=vendor`, `GOPROXY=off`, `GOTOOLCHAIN=local`, inside a build container started with `--network none`. A build that tries to download fails.
- The `replace github.com/mark3labs/mcp-go => github.com/maximhq/mcp-go` line in `transports/go.mod` makes Go fetch Maxim's fork of the MCP library instead of the upstream one. With vendoring it is fetched once and reviewed like the rest; preferred: remove MCP from our build so this fork is not needed at all.
- Dependency updates are a manual, reviewed step (new vendor diff, `go mod verify`, `govulncheck`), never automatic.
- UI: **the dashboard is kept** (owner decision 2026-12-03). `npm ci --ignore-scripts` once from `ui/package-lock.json`, review, keep the offline npm cache in our fork; later builds run `npm ci --offline --ignore-scripts` with no network. Build with the OSS `build` script, never `build-enterprise`.
- Base images: pulled once, pinned by digest, saved with `docker save` to a local archive; builds use the local copy.

**Run time**
- No remote `.so` plugins, no MCP catalog sync, no datasheet/model-parameters/schema/OpenAPI downloads, no news feeds (Layer 3.1).
- The Squid egress proxy is the enforcement: even a misconfiguration cannot download from a host that is not an allowed model provider.

## Threat model (what we defend against)

1. Data leaving to Bifrost/Maxim servers or third parties (prices, schema, news, plugins, telemetry).
2. Provider API keys stolen from disk or the DB.
3. Someone on the LAN or a malicious local page spending the keys or reading prompts.
4. Remote code execution through plugins, MCP code mode or a compromised dependency.
5. Prompts/responses (code, secrets) persisted in logs.

## Layer 1 — Containment (Docker)

| Control | Setting | Defends |
|---|---|---|
| Bind to this Mac only | `-p 127.0.0.1:8080:8080` (never `0.0.0.0`) | 3 |
| No direct Internet | Bifrost on an `--internal` Docker network; its only way out is an egress proxy container | 1, 4 |
| Egress allowlist | Squid (decision 2026-12-03), **empty at start**; a provider API host is added only when that provider is granted. Possible hosts: `api.anthropic.com`, `api.openai.com`, `generativelanguage.googleapis.com`, `api.deepseek.com`, `dashscope-intl.aliyuncs.com`, `api.x.ai`, `api.mistral.ai`, `api.moonshot.ai`; everything else denied and logged. Bifrost's `proxy_config` (global outbound proxy) + `HTTPS_PROXY` point at it | 1, 4 |
| Non-root | Image already runs `USER 1000:0`; keep it | 4 |
| No privileges | `--cap-drop ALL --security-opt no-new-privileges` | 4 |
| Read-only image | `--read-only`, writable only `/app/data` (volume) and `/tmp` (`tmpfs`, `noexec`) | 4 |
| Resource limits | `--memory 1g --cpus 2 --pids-limit 256` | availability |
| Own image only | Built by us from the audited source (Layer 4). Never Bifrost's published binary or image (owner decision 2026-12-03). Base images pinned by digest. | 4 |
| No Docker socket, no host mounts | Mount only the data volume and the read-only config/datasheet files | 4 |

## Layer 2 — Secrets

| Control | Setting |
|---|---|
| DB encryption from day one | `BIFROST_ENCRYPTION_KEY` (32+ random bytes). Cannot be added later without wiping the DB. |
| Provider keys | Stored in macOS Keychain (or 1Password CLI), injected as env vars at container start; referenced in config as `env.OPENAI_API_KEY` etc. Never written into `config.json`. |
| Admin bootstrap | `BIFROST_SETUP_TOKEN` random; create the admin account, then keep the token in Keychain. |
| Separate, capped provider keys | Create dedicated API keys for Bifrost at each provider, with provider-side spend limits where offered, so a leak has a ceiling. |
| Rotation | Rotate provider keys and virtual keys every 90 days and after any incident. |

## Layer 3 — Configuration (features off)

### 3.1 Cut every call home
| Item | Setting |
|---|---|
| Pricing datasheet | `framework.pricing.pricing_url: "file:///app/config/datasheet.json"` (generated from the price sheet) |
| Model parameters | `framework.pricing.model_parameters_url: "file:///app/config/model-parameters.json"` |
| MCP catalog | `framework.pricing.mcp_library_sync_interval: 0` |
| OpenAPI for `/v1/mcp` | `framework.pricing.openapi_url: "openapi-oss.json"` (local copy) |
| Config schema at startup | `BIFROST_SCHEMA_URL=/app/config/config.schema.json` (copy from the audited clone) |
| News / RSS feeds | News switch off and every feed disabled in the dashboard (`rss_news_enabled=false`) |
| Maxim plugin | Never configured |
| Telemetry Push Gateway | Not configured (local Prometheus scrape only, if wanted) |
| Background model-list refresh | Allowed (only calls our providers through the proxy); set `live_models_sync_interval: 0` if not needed |

### 3.2 Least functionality
| Feature | Setting |
|---|---|
| Inference auth | `client.enforce_auth_on_inference: true`; one virtual key per harness, each limited to its allowed models, with a monthly budget and rate limit |
| Content logging | `client.disable_content_logging: true` (metadata and cost still logged) |
| Remote `.so` plugins | None. No `plugins` entries with URLs. |
| MCP | Not configured: no MCP clients, `mcp_server_auth_mode: headers`, `mcp_enable_temp_token_auth: false`, auto tool injection off, code mode unused |
| Webhooks, relays, A2A agents, skills registry, vector store, semantic cache, guardrails providers | Empty / disabled |
| OAuth gateways (incl. Claude Code telemetry pass-through) | Not configured |
| Source of truth | `source_of_truth: "config.json"`, so dashboard edits cannot silently re-enable features; config file mounted read-only and kept in a private Git repo |
| Dashboard | Reached only on localhost; admin password in Keychain; `disable_onboarding: true` |


### 3.3 Dashboard (kept, owner decision 2026-12-03)
| Control | Setting |
|---|---|
| Reach | Only on `127.0.0.1` (same port as the API); never published on the LAN |
| Login | Admin account required; password in Keychain; setup token disabled after the admin exists |
| Read-mostly | `source_of_truth: "config.json"`, config mounted read-only: dashboard shows costs, logs and keys but cannot durably turn features back on |
| No third-party requests from the browser | Remove remote images (RSS feed icons load external logos), fonts and any CDN; add a strict Content-Security-Policy (`default-src 'self'`) in our build |
| Cut features' pages | Remove MCP, plugins, news, webhooks, relays, agents, skills pages from the UI build |
| npm supply chain | 684 packages (3 with install scripts: core-js, esbuild, fsevents); offline reviewed cache, `--ignore-scripts`, `npm audit --omit=dev` at each build |

## Layer 4 — Supply chain: we build our own binary (owner decision 2026-12-03)

**Never run Bifrost's published binary or Docker image.** We compile from the audited clone (`~/DevOpsSec/bifrost`, commit recorded in the grant log).

1. **Build from local source, not from the module proxy.** `transports/go.mod` pulls `core`, `framework` and `plugins/*` as published module versions (e.g. `core v1.17.0`), not the files we audited. Build with a Go workspace over the local checkout (`make setup-workspace`, then `make build LOCAL=1`, or our own `go.work` listing `core`, `framework`, `plugins/*`, `transports`) so every Bifrost package comes from the audited tree.
2. **Pin and check dependencies.** `GOFLAGS=-mod=readonly`, `GONOSUMDB` unset, `GOSUMDB=sum.golang.org` on; `go mod verify` must pass. Note the replace `github.com/mark3labs/mcp-go => github.com/maximhq/mcp-go` (a Maxim fork): review it or remove MCP from the build.
3. **Trim the build where possible.** The `maxim` plugin (sends data to Maxim cloud) is compiled in by default; try a build that drops it from `transports/go.mod` and its registration in `server/plugins.go`. If that is too invasive, keep it unconfigured and covered by the egress proxy.
4. **UI (kept).** Their Dockerfile runs `npm ci` then `npm run build-enterprise` even for the OSS image. We run `npm ci --offline --ignore-scripts` from our reviewed cache and the OSS `npm run build`. Remove from the UI the pages for features we cut (MCP, plugins, news/RSS, webhooks, relays, agents), so nothing can be switched back on from the browser.
5. **Our Dockerfile.** Multi-stage: `golang:1.27.4` and `node` builder images pinned by digest; final stage minimal (Alpine or distroless with musl for CGO/SQLite), non-root, read-only. No `apk upgrade` at build time without pinning; record the resulting image digest.
6. **Reproducibility.** Record commit, Go version, `go.sum` hash and image digest in the grant log for every build.
7. Run `govulncheck ./...` in `core`, `framework`, `transports` before first use and on every upgrade; also `npm audit --omit=dev` for the UI if built.
8. Watch Bifrost security advisories (GitHub "Security" tab); upgrade within 7 days of a fix.
4. Upgrades: read the changelog diff for new outbound URLs or default-on features before deploying (grep for `https://` and `Enabled: true` in the diff).

## Layer 4b — Patches to our build (from report section 9)

Small, reviewed patches carried in our fork, each with a test:
1. **B2:** with the fork we remove MCP from `core` and every module (we never merge upstream, so a deep cut is fine), which also removes the `maximhq/mcp-go` dependency. Only if that proves too invasive: diff the fork against upstream `mark3labs/mcp-go` and review every change.
2. **R3:** reject MCP STDIO connections (no command execution from config).
3. **R2:** remove or disable the `.so` plugin loader (`framework/plugins/soloader.go`).
4. **R6:** drop the `maxim` plugin from `transports` if the patch stays small.
5. **R4:** no Postgres; SQLite in the data volume, so `password_command` is never used.

Config-only fixes added to Layer 3: never set `allowed_origins: "*"` (R15), never set `skip_tls_verify` / `insecure_skip_verify` (R16), leave `logging_headers` empty (R18), only grant providers we use (R19).

## Layer 5 — Verification (definition of done)

Each check is a script in `scripts/bifrost-hardening-check.sh` (to write), run after every change:

| # | Check | Pass when |
|---|---|---|
| V1 | Port exposure | `lsof -iTCP:8080 -sTCP:LISTEN` shows 127.0.0.1 only; LAN scan from another machine finds nothing |
| V2 | Egress | Proxy log over 24 h contains only allowlisted provider hosts; zero requests to `getbifrost.ai`, `getmaxim.ai`, `maxim.ai`, feed hosts |
| V3 | Direct Internet blocked | `docker exec bifrost wget -T5 https://example.com` fails |
| V4 | Inference auth | A call without a virtual key returns 401/403 |
| V5 | Admin auth | `/api/*` without session or setup token is refused |
| V6 | Encryption | Provider keys in the config DB are not readable as plain text (`strings` on the DB finds no `sk-`) |
| V7 | No content logs | A test prompt containing a unique marker is absent from logs and DB |
| V8 | Container | `docker inspect` shows read-only rootfs, no capabilities, no-new-privileges, non-root user, pinned digest |
| V9 | Budgets | A virtual key at its budget is refused |
| V10 | Vulnerabilities | `govulncheck` reports no reachable vulnerability |

## Iterations

1. **Own build** (Layer 4 steps 1–6): binary and image built from the audited clone. DoD: build reproducible, `go mod verify` OK, image digest recorded.
2. **Deny-all baseline + containment + secrets** (Layers 1–2), with zero providers granted: compose file with internal network, Squid egress proxy, read-only container, Keychain-injected env. DoD: V1, V3, V6, V8.
3. **Configuration** (Layer 3): hardened `config.json` (schema-validated against the local copy), local datasheet generated from the price sheet. DoD: V2, V4, V5, V7, V9.
4. **Vulnerability scan + upgrade checklist** (Layer 4 steps 7–8). DoD: V10.
5. **Check script + schedule**: `scripts/bifrost-hardening-check.sh`, run weekly and after upgrades; results journaled. DoD: all V1–V10 green in one run.

## Open decisions

1. ~~Egress proxy~~ **Decided: Squid**, deny-all with `dstdomain` ACLs on `CONNECT :443`. Reasons: per-domain allowlist and access log in a long-maintained tool, so check V2 can read exactly which host was contacted; tinyproxy is simpler but its filtering and logging are thinner and a use-after-free in its `Connection` header handling (CVE-2023-49606, disclosed May 2024) allowed remote code execution. Squid runs in its own container on the same internal network, as the only container with Internet access. Open: on the Mac or on a Proxmox VM.
2. ~~Source vs official image~~ **Decided: always build our own** (Layer 4).
3. ~~Which harnesses use the gateway~~ **Decided:** API-billed only; Claude Code and Codex stay on subscriptions.
