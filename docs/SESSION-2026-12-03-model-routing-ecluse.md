# Session record — 2026-12-03 (model routing → Écluse)

Owner: Rocha (voice + chat, French). Assistant: Claude (Cowork, Opus 5.5). Written from the session; decisions are the owner's, quoted in French where they were spoken. Paths use `~`.

## 1. Model table and daily refresh
- Built the cross-provider model table (OpenAI, Anthropic, Alibaba, DeepSeek, xAI, Mistral, Google, Moonshot, Amazon, Microsoft, Z.ai), ordered largest → smallest, with API prices (Claude Sheet "Modèles IA par compagnie").
- Daily scheduled task (06:47 Europe/Madrid) re-checks availability and prices. Machine copy: private repo `artificemachine/ai-model-catalog` (`model-catalog.json`, schema 1, 35 models). The task will also commit the JSON once GitHub is linked in claude.ai.

## 2. Own model router → fork Bifrost as Écluse
- Owner wants his own router ("mon propre routeur"), open source, self-hosted, no subscription, choosing models by task type and cost per token.
- Research of open-source routers; chosen: **fork Bifrost** (Go, Apache-2.0), rename **Écluse**, strip it down, never merge upstream, port upstream fixes by hand.
- Scope: Écluse serves API-billed harnesses only (Pi → DeepSeek, OpenCode → Qwen via the Alibaba plan; Goose and Hermes later). **Claude Code and Codex stay on their subscriptions** ("je ne veux pas utiliser des appels API").

## 3. Security stance (owner decisions)
- Least privilege: everything blocked, privileges added one at a time ("on ajoutera des privilèges au fur et à mesure").
- Build our own binary, never Bifrost's ("jamais prendre leur binaire").
- Nothing downloads by itself ("je veux pas de dépendance qui se télécharge tout seul"); Squid as the egress allowlist proxy.
- Remove the plugin loader ("il faut absolument bloquer le chargeur de plugin"); keep the dashboard.
- Audit of Bifrost `dev@a256fe7`: calls home (datasheet, model parameters, MCP library, RSS, schema, OpenAPI), Maxim plugin, unsigned `.so` plugin loader, MCP STDIO command execution. Plans written in superharness: `PLAN-ecluse-hardening.md`, `PLAN-ecluse-security-verification.md`, report `REPORT-2026-12-03-model-routing-bifrost.md` (kept local).
- Écluse plan `PLAN-cleanup.md`: steps 0–11, plus step 0b (CI off) and step 11 (read-only dashboard panels: egress, grant log, catalog, cost per task/tier, budget alerts).

## 4. Superharness changes (branches pushed, not merged)
- `fix/model-defaults-deepseek-pricing`: DeepSeek defaults, Haiku 4.5 price.
- `feat/cross-provider-fallback`: opt-in `fallback_providers` (cross-provider ban removed, as asked).
- `feat/models-sync-from-catalog`: `shux models sync --from-catalog` (dry run by default, `--apply` with backup, marks catalog-confirmed providers verified); fix of `shux models check --probe` (it reported every model after the first working one as unavailable); dashboard **model bindings** panel (one selectable model per harness × tier, server-side allow-list, backup on write).
- `docs/model-routing-ecluse-plans`: plans, catalog snapshot `docs/reference/model-catalog.json`, handoff.
- Live bindings imported and synced; `shux models check --probe`: all 20 bindings available.

## 5. crossprose
- Its install script writes `~/.config/modrouter/`, not superharness's config: superharness does not depend on crossprose for models (earlier statement corrected).
- Bindings change committed (`config/opencode-qwen-deepseek`): OpenCode on Qwen, DeepSeek fallback; `AGENTS.md` single instruction file, `GEMINI.md` dropped from the doctrine guard.
- Daily models.dev download job uninstalled and its SessionStart hook removed.
- **crossprose stays**: `skills-canonical` needs its recipe runtime (`~/.crossprose/recipes`) for 13 skills (`/prose-run`, `/ship*`, `/deep-research`, `/gauntlet`, `/modrouter`…). Only its model management is retired (`docs/PLAN-retire-model-management.md`).

## 6. Écluse on GitHub (`artificemachine/ecluse`, private)
- Full Bifrost history (9 686 commits, 1.3 GB) judged too heavy ("on ne va pas committer tout l'historique parce que c'est trop lourd"). Published instead: one import commit of `a256fe7` without `docs/` (600 MB of GIFs/videos; `docs/openapi` kept), tag `bifrost-import-a256fe7` (35 MB). Full history kept locally in branch `bifrost-history`.
- `.gitignore`: Bifrost docs site, GIFs/videos, our build outputs; later `*.key`, `*.p12`, `*.pfx` (ShipGuard).
- README rewritten: credits Bifrost (Maxim AI, Apache-2.0), states non-affiliation and what Écluse changes; Bifrost's README kept as `README.bifrost.md` ("n'oublie pas de mentionner Bifrost").
- Step 0b: GitHub Actions disabled, inherited 24 workflows + Dependabot config + CODEOWNERS removed (PR #19), 18 Dependabot PRs closed. Workflows queued before the switch-off never got a runner (no secrets configured).
- Lesson: commits made from the Cowork VM skipped the owner's global hooks; from then on all commits run on the Mac, on branches.

## 7. Step 0 — baseline (PR #20)
- Go 1.27.4 from go.dev (SHA-256 checked), `GOTOOLCHAIN=local`, 695 modules downloaded once and logged; `bifrost-http` builds.
- Tests (`-short`, dead proxy): ≈ 38 500, ≈ 99.8 % pass; failures explained (MCP STDIO test servers not built, network/AWS/OAuth, Redis, timing) except the Vertex stream-redaction group.
- Calls home: 13 references, matching the audit; new: the Bifrost CLI self-updates from `downloads.getmaxim.ai` (CLI leaves the build in step 5).
- Hidden-binary check: no executable; 173 non-text files all explained.

## 8. Step 1 — vendoring and offline build (in progress)
- `go.work` (core, framework, transports, plugins; CLI left out), `vendor/` 240 modules (155 MB), npm cache 123 MB via one `npm ci --ignore-scripts`.
- Offline proof in a macOS sandbox (outbound network denied): `npm ci --offline`, UI build, Go build `-mod=vendor`, tests — all OK.
- **Vertex redaction bug confirmed upstream**: an e-mail in function-call arguments of Vertex "interactions" streams is not redacted (PII can reach logs). Tracked for the upstream watch; content logging stays off by default.
- Decision: commit `vendor/`, keep the npm cache local.
- Test volume reduced ("38 500, c'est énorme"): `scripts/ecluse/test-step.sh` tests only touched modules, skips MCP tests until step 4, keeps Go's test cache, smoke-tests `/health`; full suite only as a gate.
- ShipGuard findings fixed (secret patterns in `.gitignore`, `bash -c` with interpolated variables in the step scripts); `.shipguard.yml` excludes vendored third-party code (owner approved).
- `ai-forge init` ran; its files are set aside in `~/DevOpsSec/.ecluse-ai-forge-pending/` until step 1 is merged (its doctrine guard needs an Écluse `AGENTS.md`, `.gitignore` exceptions for `docs/SPEC.md`, real SPEC/invariants, and Bifrost's `.claude/skills` moved out of auto-load).

## Open items
1. Finish step 1: vendor commit (global sensitive-content scan is slow on ~9 000 files), `.shipguard.yml`, `.gitattributes` (`vendor/** -text`), push, PR, merge.
2. ai-forge integration on `chore/ai-forge-init`.
3. Superharness: commit Scorecard plan and handoff, rebase the `feat/` branches on `main`, open PRs; cut models.dev from `shux models update --catalog`; launchers send `x-ecluse-task-id` / `x-ecluse-tier`.
4. Link GitHub in claude.ai Connectors for the daily catalog commit.
5. Decisions: Squid on the Mac or a Proxmox VM; Omnigent as a gateway client; Go module path (`github.com/artificemachine/ecluse` proposed); Hermes adapter.
