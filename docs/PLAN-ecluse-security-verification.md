# PLAN — Gateway Écluse (our Bifrost fork) security verification (scan, verify, gate)

**Status:** draft, awaiting owner approval (2026-12-03)
**Goal:** no build of Bifrost runs on our machines unless every check below passes. Findings and fixes come from
`docs/reports/REPORT-2026-12-03-model-routing-bifrost.md` (sections 4, 8, 9); hardening steps are in
`docs/PLAN-ecluse-hardening.md`. This plan is the **gate** in front of that one.

**Honest limit:** no scan proves the absence of every flaw. The plan combines (1) finding known and likely flaws,
(2) proving our hardening holds, and (3) containment, so an unknown flaw still cannot reach keys, data or the network.

## Scope note (2026-12-03)

The target is Écluse, our renamed, stripped fork of Bifrost (never merged with upstream). "Every Bifrost upgrade" below means every change to our fork, including each hand-ported upstream fix. Section 2.3 (`mcp-go` fork review) is replaced by verifying MCP is fully removed from the build (no `mcp-go` in `go list -m all`). Add a check: Claude Code and Codex launchers never receive the gateway URL or an API key.

## 0. Ground rules

- Scans run in a **separate scanner environment** (container or VM), never in the Bifrost runtime container.
- Scanner tools are installed once, pinned by version and checksum, and kept locally (same "nothing downloads by itself" rule).
  Exception, explicit: vulnerability databases (Go vuln DB, OSV, Trivy/Grype DB) are refreshed by a dedicated, logged step in the
  scanner environment only; Bifrost never gets that access.
- Every run writes a dated report to `docs/reports/bifrost-security/<date>-<commit>.md` (local, not tracked) with tool versions,
  DB dates, results and the decision (pass / fail / accepted risk with reason and expiry).
- Severity gate: **any Critical or High that is reachable = fail.** Medium needs a written reason to accept, with an expiry date.

## 1. Inventory (what exactly we run)

| Step | How | Output |
|---|---|---|
| 1.1 Pin the source | Record Bifrost commit, our fork commit, patches applied (Layer 4b) | `inventory.md` |
| 1.2 SBOM | `go version -m` on our binary + `syft` on the image (CycloneDX) | `sbom.cdx.json` |
| 1.3 Dependency tree | `go list -m all` per module; vendored tree hash | `deps.txt` |
| 1.4 Outbound URL inventory | Script greps every hard-coded `http(s)://` in non-test Go/TS code, diffs against the last approved list | `urls.diff` — any new URL = review |
| 1.5 Exec / native-code inventory | Grep `exec.Command`, `plugin.Open`, `os/exec`, `syscall`, `unsafe`, cgo usage; diff against last approved list | `exec.diff` — any new entry = review |
| 1.5b Hidden binaries | Every tracked non-text file and every native/executable extension in the repo, `vendor/` and the npm cache; compressed/embedded data decompressed and inspected; prebuilt npm binaries (esbuild, fsevents) rebuilt or replaced where possible | `binaries.diff` — any new non-text file = review |
| 1.6 Feature-flag / default inventory | Diff `transports/config.schema.json` defaults and descriptions against the last approved version | `defaults.diff` — any default turned on = review |

## 2. Supply-chain verification

| Check | Tool / method | Pass when |
|---|---|---|
| 2.1 Module integrity | `go mod verify` in every module; vendored tree matches `go.sum` | all verified |
| 2.2 No build-time download | Build in `--network none` with `GOPROXY=off GOFLAGS=-mod=vendor GOTOOLCHAIN=local` | build succeeds offline |
| 2.3 Fork review: `maximhq/mcp-go` | Diff fork commit `b7da3bc145a1` against upstream `mark3labs/mcp-go` base tag; read every hunk; record verdict | every hunk explained, nothing network/exec-related unexplained |
| 2.4 Other replaces / forks | List all `replace` and non-canonical module paths | only reviewed ones |
| 2.5 Known vulnerabilities (Go) | `govulncheck ./...` (call-graph aware) in `core`, `framework`, `plugins/*` used, `transports` | no reachable vuln |
| 2.6 Known vulnerabilities (all) | `osv-scanner` on `go.sum` files and `ui/package-lock.json` (dashboard is kept); `npm audit --omit=dev` | no Critical/High |
| 2.7 Image vulnerabilities | `grype` or `trivy image` on our image | no Critical/High fixable |
| 2.8 Licenses | `go-licenses` report | no copyleft surprise in the binary |
| 2.9 Reproducible build | Build twice from clean state; compare binary hashes (`-trimpath`, fixed `SOURCE_DATE_EPOCH`) | identical, or differences explained |
| 2.10 Secrets in repo | `gitleaks detect` on the fork | none |

## 3. Static analysis of the code

| Check | Tool | Focus | Pass when |
|---|---|---|---|
| 3.1 Go security linter | `gosec ./...` | injection, weak crypto, file perms, TLS, SSRF patterns | no unreviewed High |
| 3.2 Go correctness | `staticcheck ./...`, `go vet ./...` | bugs that become vulns | no new issues vs baseline |
| 3.3 Semantic rules | `semgrep` with Go security rules + our custom rules (below) | data flows | no unreviewed match |
| 3.4 Custom rules | Semgrep rules for: new `http.Get`/`http.NewRequest` to constants outside the allowlist; `exec.Command`; `plugin.Open`; `InsecureSkipVerify: true`; logging of `Authorization`/API keys; `0.0.0.0` defaults | every match reviewed |
| 3.5 Manual review (risk-based) | Read these paths at each upgrade diff: auth middleware (`transports/bifrost-http/handlers/middlewares.go`), key storage/encryption (`framework/encrypt`, configstore), SSRF fetch (`core/providers/utils/fetch.go`), proxy/TLS (`core/providers/utils/utils.go`), plugin loader, MCP STDIO and code mode, governance (virtual keys, budgets) | reviewer sign-off |

## 4. Configuration and container verification

| Check | Tool / method | Pass when |
|---|---|---|
| 4.1 Config schema | Validate our `config.json` against the local `config.schema.json` | valid |
| 4.2 Config policy | Script asserting: `encryption_key` set, `enforce_auth_on_inference: true`, `disable_content_logging: true`, no plugins, no MCP clients, no webhooks/relays/agents/skills, no `allowed_origins: "*"`, no `skip_tls_verify`/`insecure_skip_verify`, pricing/schema/openapi/MCP sources local, `source_of_truth: config.json` | all assertions true |
| 4.3 Dockerfile lint | `hadolint` | no error |
| 4.4 Image hygiene | `dockle` | no FATAL/WARN unexplained |
| 4.5 Runtime settings | `docker inspect` assertions: non-root, read-only rootfs, `cap-drop ALL`, `no-new-privileges`, port `127.0.0.1` only, internal network, only data volume mounted, resource limits | all true |
| 4.6 Host benchmark | `docker-bench-security` (or Docker Desktop equivalent settings check) | no relevant failure |

## 5. Dynamic verification (Bifrost running, isolated, fake provider)

Run against a **test** instance with a mock provider (no real keys).

| Check | Method | Pass when |
|---|---|---|
| 5.1 Port exposure | `lsof`/`nmap` from the Mac and from another LAN machine | only `127.0.0.1:8080` |
| 5.2 Egress | Squid access log during the whole test run; plus `tcpdump` on the internal network | zero hosts outside the allowlist; zero DNS for getbifrost.ai / getmaxim.ai / maxim.ai |
| 5.3 Direct Internet blocked | From inside the container, connect to a public host | fails |
| 5.4 Inference auth | Calls with no key, wrong key, revoked key, key over budget, key for a disallowed model | all refused |
| 5.5 Admin API auth | `/api/*` without session/setup token; with wrong token; CSRF from a foreign origin | all refused |
| 5.6 CORS | Preflight from a foreign origin | refused |
| 5.6b Dashboard | Open the dashboard with browser devtools: zero requests to any host but `127.0.0.1`; CSP header present; login required; cut features absent from the UI | all true |
| 5.7 SSRF | Requests whose content carries URLs to `127.0.0.1`, `169.254.169.254`, `10.x`, IPv6-mapped, DNS-rebinding host, redirect to private IP | all refused |
| 5.8 Dangerous features off | Try to add an MCP STDIO client, a `.so` plugin, a webhook through the API | refused (patched build) or blocked by read-only config |
| 5.9 Secrets at rest | Search DB and volume for API-key patterns (`sk-`, `sk-ant-`, …) and a unique test key | not found in clear |
| 5.10 No content in logs | Send a prompt with a unique marker; grep logs, DB, volume | marker absent |
| 5.11 DAST scan | `OWASP ZAP` baseline (or `nuclei` with pinned templates) against `127.0.0.1:8080` | no High |
| 5.12 Fuzzing | `go test -fuzz` (time-boxed) on request parsers and the SSRF URL validator; plus malformed JSON/SSE bodies to the HTTP API | no crash, no panic leak |
| 5.13 Resource abuse | Large bodies, many streams, slowloris-style clients | limits hold, no OOM of the host |

## 6. When it runs (the gate)

| Trigger | Scope |
|---|---|
| First adoption | Everything (sections 1–5), plus full manual review of section 3.5 paths |
| Every Bifrost upgrade | Sections 1–5; manual review limited to the upgrade diff, with 1.4–1.6 diffs mandatory |
| Every config change / new privilege (grant log) | Sections 4 and 5 |
| Weekly | 2.5–2.7 with fresh vuln DBs; 5.2 egress review of the last 7 days of Squid logs |
| Monthly | Grant review (revoke unused); full section 5 |
| Bifrost or Go security advisory | Sections 2 and 5 within 7 days; stop the gateway if a reachable Critical has no fix |

## 7. Automation

- `scripts/bifrost-security-gate.sh` runs sections 1, 2, 3, 4 and the automatable parts of 5, writes the dated report, and exits non-zero on failure.
- The build script refuses to tag an image unless the gate passed on the same commit; the run script refuses an image without a passing report.
- Superharness can schedule the weekly run and journal results like other checks.

## 8. Iterations

1. Scanner environment: pinned tools (govulncheck, osv-scanner, gosec, staticcheck, semgrep, syft, grype, gitleaks, hadolint, dockle, ZAP), offline install, DB refresh step. DoD: tools run offline, versions recorded.
2. Inventory and supply chain (sections 1–2), including the `mcp-go` fork review. DoD: first report, all pass or accepted with reasons.
3. Static analysis + custom Semgrep rules (section 3). DoD: baseline recorded, no unreviewed High.
4. Config/container checks (section 4) wired to the hardening plan's compose file. DoD: all assertions true.
5. Dynamic tests with a mock provider (section 5). DoD: all checks pass.
6. Gate script + schedule (sections 6–7). DoD: a failing check blocks build and run.

## 9. Sign-off criteria for "no known security flaw"

- Every finding in report section 9 is fixed, or accepted in writing with an expiry.
- Sections 1–5 all pass on the exact commit and image digest we run.
- Two independent reviews of the section 3.5 paths and the `mcp-go` fork diff (one can be an agent with no access to this audit, so it does not grade its own work).
