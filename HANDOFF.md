# Session Handoff — 2026-12-03 (model catalog, cross-provider routing, dashboard panel, Écluse)
Agent: Claude (Opus 5.5, Cowork, voice) | Primary checkout `fix/keep-audit-reports-local` untouched apart from this handoff block | All branches below pushed, none merged | Owner merges

## Done this session
- **Branches pushed (PRs not opened yet):**
  - `fix/model-defaults-deepseek-pricing` (`6ee97901`): opencode mini `deepseek/deepseek-v4-flash`, fallback default `deepseek-flash`, Haiku 4.5 at $1/$5, dead `_FLEET_CACHE` removed.
  - `feat/cross-provider-fallback` (`c6d9058a`): opt-in `fallback_providers` (SPEC-006 REQ-605).
  - `feat/models-sync-from-catalog` (`420db84c`), on top of the previous one:
    - `shux models sync --from-catalog PATH [--apply] [--json]` (REQ-616): final-review → frontier, `other-tier` action, operator provider aliases, marks catalog-confirmed providers `verified` (date never moves back).
    - Fix `shux models check --probe`: each bound model probed on its own (a probe chain stopped at the first working model, so the rest read "unavailable"); `provider/model` ids from native discovery (opencode, pi) now match.
    - Dashboard "model bindings" panel: one selector per harness × tier (default provider only), choices = bound ids + active catalog models from `model-catalog.json` next to the bindings file; `POST /api/model-bindings` refuses anything else, needs the mutation token, writes with backup. Also defines the missing `escapeHtml`.
  - `docs/model-routing-ecluse-plans` (`574f2aea`, from `origin/main`): routing, Écluse hardening and verification plans, catalog snapshot `docs/reference/model-catalog.json` + schema + `REFERENCE-model-catalog.md`.
- **Live config (Mac):** `~/.config/superharness/model-bindings.yaml` imported from crossprose (`shux models init --from`), then synced: Fable 5.2, Codex 6.2 Sol/Astra, Qwen 3.8-Max / Qwen4-Max for opencode (alibaba-token-plan, deepseek fallback), pi on DeepSeek. `uv run shux models check --probe`: all 20 bindings available. Backups `model-bindings.yaml.bak-*`.
- **crossprose** (`config/opencode-qwen-deepseek`, pushed): opencode on Qwen; AGENTS.md single instruction file, GEMINI.md dropped from the doctrine guard. Daily models.dev launchd job uninstalled and its SessionStart hook removed. Plan `docs/PLAN-retire-model-management.md`: steps 0–2 done.
- **Catalog:** `artificemachine/ai-model-catalog` pushed (35 models incl. Z.ai).
- **crossprose stays** (checked late in the session): `skills-canonical` needs its recipe runtime `~/.crossprose/recipes` for 13 skills (`/prose-run`, `/ship*`, `/deep-research`, `/gauntlet`, `/modrouter`…). Only crossprose's model management is retired; `/modrouter` must read superharness's bindings before crossprose's bindings file is removed. Uninstalling the refresh job also removed the `crossprose` uv tool (`modrouter-refresh`): confirm with `python3 install/crossprose_runtime.py --pack-root . --runtime-root ~/.crossprose` in `skills-canonical` (status must be `complete`).
- **Écluse:** on GitHub (private, 1-commit import of Bifrost `a256fe7`, docs/media left out), Actions and Dependabot off, inherited CI removed (PR #19), step 0 baseline merged (PR #20), step 1 (vendoring, offline build proven) being committed. Upstream Vertex redaction bug found. See its own `HANDOFF.md`, `PLAN-cleanup.md` and `audit/sessions/2026-12-03-session.md`.

## Owner to do
1. Commit and push the Scorecard plan (worktree `.worktrees/docs-model-routing`): `git add docs/PLAN-supply-chain-scorecard.md CHANGELOG.md HANDOFF.md docs/PLAN-cost-aware-model-routing.md && git commit -m "docs: Scorecard plan, handoff and routing plan update" && ALLOW_PUSH=1 git push`.
2. Rebase the two `feat/` branches on `main` before opening their PRs (they start from `fix/keep-audit-reports-local`, so a PR would show its commits too): `git rebase --onto origin/main fix/keep-audit-reports-local feat/models-sync-from-catalog` (carries `feat/cross-provider-fallback`'s commit along), then force-push that branch only with your approval.
3. Open PRs: `fix/model-defaults-deepseek-pricing`, `feat/models-sync-from-catalog` (replaces `feat/cross-provider-fallback`), `docs/model-routing-ecluse-plans`, crossprose `config/opencode-qwen-deepseek`.
4. Copy the catalog next to the bindings for the dashboard panel: `cp docs/reference/model-catalog.json ~/.config/superharness/`.
5. Link GitHub in claude.ai Connectors so the daily scheduled task (06:47 Madrid) also commits `model-catalog.json` to `ai-model-catalog`.

## Next session — first moves (all in `docs/PLAN-cost-aware-model-routing.md`)
1. **Cut models.dev:** `shux models update --catalog` still reads models.dev on demand; switch its source to `ai-model-catalog` (then no tool reads models.dev).
2. **Écluse data (plan 4b):** launchers send `x-ecluse-task-id` / `x-ecluse-tier`; `shux models sync` writes `catalog-sync.json`; catalog becomes the price source for `cost_estimator` (iteration 3 leftovers).
3. **Audit API-billing paths** when `ANTHROPIC_API_KEY` is set (`summarizer_providers.py`, `sdk_runner.py`): Claude Code and Codex stay on subscriptions.
4. **Hermes adapter** (none yet); Goose/Hermes need a custom OpenAI-compatible base URL to reach Écluse.
5. **Dashboard panel follow-up:** fallback-provider ladders are shown but not editable.
6. **Scorecard plan** `docs/PLAN-supply-chain-scorecard.md` (5 steps).

### Notes
- Commits must run on the Mac: the Cowork VM cannot run the pre-commit hooks (Mac paths) and has no GitHub access. Never bypass hooks.
- `sync`/`dashboard` changes are not in the pipx `shux` until a release: use `uv run shux …` from the branch worktree.
- Worktrees made from the VM need `git worktree repair` on the Mac and `ln -s ../../.venv .venv`.
- `gh` pager: `gh config set pager cat`.

---

