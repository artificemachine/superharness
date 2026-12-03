# PLAN — Cost-aware, cross-provider model routing (Superharness + Bifrost + price sheet)

**Status:** draft, awaiting owner approval (2026-12-03)
**Branches already prepared (staged, not committed — the pre-commit hook needs the Mac):**
- `fix/model-defaults-deepseek-pricing` (`.worktrees/model-defaults-fix`): retired `deepseek-chat` replaced, Haiku 4.5 price fixed, current Claude 5.x / DeepSeek V4 rates added.
- `feat/cross-provider-fallback` (`.worktrees/cross-provider`): opt-in `fallback_providers:` per harness in `model-bindings.yaml`; SPEC-006 REQ-605 amended. Iteration 1 below.

## Goal

Each task gets the cheapest model that can do its tier, from any provider, with
one price list that stays current by itself.

## Decisions (owner, 2026-12-03)

- **Gateway = Écluse, our own renamed fork of Bifrost** (repo/binary name `ecluse`), stripped down, never merged back from upstream; upstream security advisories are watched and relevant fixes ported by hand. It replaces LiteLLM (same job); per-call routers (vLLM Semantic Router, RouteLLM) are not needed for agents because superharness chooses per task.
- **Claude Code and Codex stay on their subscriptions, never on API billing.** They are launched exactly as today, with their own login, and **never** pointed at the gateway (no `ANTHROPIC_BASE_URL` / `OPENAI_API_BASE` override, no API key). Their model choice stays inside their own provider (Claude models for Claude Code, OpenAI models for Codex); no `fallback_providers` for them.
- **The gateway serves only API-billed traffic:** opencode, **pi, Goose and Hermes** (owner, 2026-12-03), superharness's own classifier calls, and stateless app calls (marketing agent, summaries). Cross-provider fallback (`fallback_providers`) applies to these harnesses only.
- When a subscription harness hits its quota, superharness falls back at the **harness** level (dispatch the task to opencode/pi through the gateway, existing `set_agent_quota_limited` path), not by switching Claude Code to API billing.

- **To check before iteration 4:** superharness itself has code paths that can bill the Anthropic API when `ANTHROPIC_API_KEY` is set (`engine/summarizer_providers.py`, `engine/sdk_runner.py` via the Claude Agent SDK, `engine/env_snapshot.py`). Audit them so Claude/OpenAI calls use the subscription login only, or go through the gateway with a capped virtual key; never a raw API key by accident.

Flow:
```
superharness ──(subscription login)──> Claude Code ──> Anthropic (plan)
             ──(subscription login)──> Codex ───────> OpenAI (ChatGPT plan)
             ──(virtual key)──> opencode / pi / Goose / Hermes / classifier / apps ──> Écluse ──> Squid ──> granted providers
```

## Where the price/model table lives (owner decision, 2026-12-03)

- **The machine copy of the sheet lives in superharness, not in Écluse.** Path: `$SUPERHARNESS_CONFIG_DIR/model-catalog.json` (next to `model-bindings.yaml`), with a JSON schema in this repo.
- **superharness generates everything from it** with one command (iteration 3): its own `model-bindings.yaml`, its cost table, and **Écluse's local price file** (`datasheet.json` + `model-parameters.json`) written into Écluse's read-only config directory.
- **Écluse only reads that local file** (`pricing_url: file:///…`). It has no catalog logic, no access to the sheet, and no outbound call for prices.
- Daily cycle: 06:47 sheet check → export → `shux models sync --from-catalog` → Écluse reloads the file on its next sync.

## Roles (one job each)

| Piece | Job | Does NOT |
|---|---|---|
| Price sheet ("Modèles IA par compagnie", Claude Sheets) | Human-readable source of truth: models, tiers, prices, API ids, status. Re-checked daily by a scheduled task (06:47 Europe/Madrid). | Run anything |
| `model-catalog.json` (generated) | Machine copy of the sheet, kept by superharness; Écluse only gets the price file generated from it | Get edited by hand |
| Superharness | Classifies the task (tier + effort), picks the tier's model from bindings, launches the agent | Call model APIs itself |
| Écluse (gateway, our Bifrost fork) | Holds provider keys, makes the call, fallbacks, cost per request, budgets per virtual key | Pick a model mid-session for agents |

## Rules

- Agents get **one fixed model per session** (prompt cache, coherence). Use Bifrost
  aliases per tier (`sh-mini`, `sh-standard`, `sh-max`), not Bifrost's per-request
  complexity router, for agent sessions.
- Bifrost's per-request model routers are only for stateless calls (apps,
  marketing agent, summaries).
- Cross-provider only where the harness can speak to the gateway; the ladder stays
  opt-in (`fallback_providers`).

## Iterations

### 1 — Cross-provider binding ladder (done, branch `feat/cross-provider-fallback`)
- `fallback_providers: [..]` per harness; ladder = default provider, then each fallback provider, same tier first.
- Fallback providers count for the `verified` staleness check.
- DoD: 4 new tests in `tests/unit/test_model_bindings.py`; unit suite green apart from known environment-only failures.

### 2 — Sheet → `model-catalog.json` export
- **Status 2026-12-03:** repo created and first export pushed (`a686e9c`); Z.ai rows committed locally (`e868c1a`), not pushed yet. The daily task still updates only the sheet: it will also commit the JSON once GitHub is linked in claude.ai Connectors. Snapshot copied into this repo: `docs/reference/model-catalog.json` + schema, table in `docs/reference/REFERENCE-model-catalog.md`.
- The daily scheduled task, after updating the sheet, also writes a JSON export
  (one row per model: provider, model id, tier, input/output $/M, status, verified date).
- **Where it lands (decided 2026-12-03): a private repo in the `artificemachine` GitHub org**, `artificemachine/ai-model-catalog`.
  - The daily scheduled task commits `model-catalog.json` there (one commit per change, so every price or model change has history).
  - The Mac only pulls (read-only deploy key); it never needs access to the sheet. Data only, no code.
  - `shux models sync` shows the diff and asks for approval when a model disappears or a price moves more than a set threshold; otherwise it applies.
  - If GitHub or the sheet is down, the last good copy stays in use.
  - Setup by the owner: create the repo, give the scheduled task write access, add a read-only deploy key for the Mac.
- DoD: file validates against a JSON schema checked into this repo.

### 3 — `shux models sync --from-catalog <path|url>`
- **Status 2026-12-03:** first cut done on branch `feat/models-sync-from-catalog` (`5a4ca40d`, worktree `.worktrees/cross-provider`): path only (no URL yet), dry run by default, `--apply` with backup, exit 1 on a retired model with no replacement. Follow-ups (final-review → frontier, `other-tier` action, provider aliases) are uncommitted in that worktree. Not done yet: price source for `cost_estimator`, Écluse datasheet, `catalog-sync.json`.
- Reads `model-catalog.json`, writes `model-bindings.yaml` (with backup, comments kept, like `update --apply`):
  per harness and tier, the cheapest **active** model the harness can reach,
  other providers as `fallback_providers`.
- Replaces the `pricing:` table in `engine/models.yaml` and `MODEL_PRICING` in `sdk_runner.py`
  as the price source for `cost_estimator`.
- Also writes Écluse's `datasheet.json` / `model-parameters.json` (Bifrost datasheet format) into Écluse's config directory; never writes Écluse's main config.
- DoD: dry-run by default, `--apply` writes; tests for cheapest-per-tier, retired models skipped, unknown harness untouched.

### 3b — No tool reads models.dev (owner decision 2026-12-03)
- crossprose's daily models.dev job is uninstalled (crossprose `PLAN-retire-model-management.md`).
- Still to do here: `shux models update --catalog` reads models.dev on demand (`engine/model_catalog.py`). Switch its source to `ai-model-catalog` (same file `shux models sync` reads), or retire `update --catalog` in favour of `sync`.
- DoD: `rg -n "models.dev" src/` finds nothing outside comments/CHANGELOG.

### 4 — Écluse as the gateway (API-billed harnesses only)
- Run Bifrost locally (Docker, bound to localhost; set `setup_token` and `encryption_key`).
- Apply `docs/PLAN-ecluse-hardening.md` first (all checks V1–V10 green); background in `docs/reports/REPORT-2026-12-03-model-routing-bifrost.md` section 8 (cut every call to getbifrost.ai / Maxim, disable remote plugins, content logging, MCP extras, webhooks).
- DoD includes: one day with no outbound connection except to the configured model providers.
- Generate Bifrost config from the same catalog: provider keys by env var, one alias per tier,
  fallbacks, `framework.pricing.pricing_url` pointing at a `file://` datasheet generated from the catalog
  (Bifrost supports `file://` and a configurable sync interval) or `governance.pricing_overrides`.
- Launchers point **only API-billed harnesses** at the gateway (OpenCode `API_BASE_URL`, pi, Gemini CLI if API-billed). Claude Code and Codex launchers are unchanged and must never receive a gateway URL or API key (add a launcher test that asserts this).
- One Bifrost virtual key per harness (budget, cost breakdown).
- DoD: one dispatched task per harness reaches its model through Bifrost and shows a cost row.

### 4b — Data for Écluse's dashboard (see Écluse `PLAN-cleanup.md` step 11)
- Launchers of gateway harnesses add `x-ecluse-task-id` and `x-ecluse-tier` headers (or the harness's equivalent metadata) so Écluse can show cost per task and per tier.
- `shux models sync` writes a `catalog-sync.json` report (last sync date, changed prices, retired models pending approval) next to Écluse's price file.

### 5 — Cost feedback
- Import Bifrost cost per request into Superharness's token/cost accounting
  (see `PLAN-token-cost-accounting.md`), so `shux insights` shows cost per tier and provider.

## Bindings in use (crossprose `config/model-bindings.yaml`, owner decision 2026-12-03)
- Keys owned: DeepSeek API key and the Alibaba plan only (no GLM, Moonshot or MiniMax).
- OpenCode: Qwen through the Alibaba plan (`alibaba-token-plan`), `fallback_providers: [deepseek]`.
- Pi: DeepSeek models.
- Change is uncommitted in crossprose (config, rendered reference doc, 2 tests, CHANGELOG); then `bash scripts/install-bindings.sh --install`.

## Open decisions
1. ~~Where the daily JSON export lives~~ **Decided:** private repo `artificemachine/ai-model-catalog`.
2. ~~Subscription harnesses and the gateway~~ **Decided:** Claude Code and Codex stay on subscriptions, off the gateway.
3. Peak vs. off-peak DeepSeek prices in the catalog (today: peak, worst case).
4. Squid on the Mac or on a Proxmox VM.
5. Whether Omnigent is a gateway client.
6. Écluse Go module path (proposed `github.com/artificemachine/ecluse`).
