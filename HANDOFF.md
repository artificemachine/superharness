# Session Handoff — 2026-12-03 (model catalog, cross-provider routing, Écluse plans)
Agent: Claude (Opus 5.5, Cowork, voice) | Primary checkout `fix/keep-audit-reports-local` untouched apart from this handoff block and the untracked docs below | Nothing pushed from this repo | Owner commits

## Done this session
- `fix/model-defaults-deepseek-pricing` (`6ee97901`, `.worktrees/model-defaults-fix`): opencode mini `deepseek/deepseek-v4-flash`, fallback default `deepseek-flash`, Haiku 4.5 at $1/$5 (models.yaml, sdk_runner.py, dashboard.html), dead `_FLEET_CACHE` removed.
- `feat/cross-provider-fallback` (`c6d9058a`): opt-in `fallback_providers` per harness (SPEC-006 REQ-605), tests, CHANGELOG.
- `feat/models-sync-from-catalog` (`5a4ca40d`, `.worktrees/cross-provider`): `shux models sync --from-catalog PATH [--apply] [--json]` (`engine/model_catalog_sync.py`, REQ-616). Run with `uv run shux …` (global pipx CLI does not have it).
- Price catalog: private repo `artificemachine/ai-model-catalog` (`~/DevOpsSec/ai-model-catalog`). Snapshot copied here: `docs/reference/model-catalog.json`, `model-catalog.schema.json` (validates), table `docs/reference/REFERENCE-model-catalog.md` (35 models).
- Plans (untracked): `docs/PLAN-cost-aware-model-routing.md` (status per iteration, bindings in use, open decisions), `docs/PLAN-ecluse-hardening.md`, `docs/PLAN-ecluse-security-verification.md`, `docs/reports/REPORT-2026-12-03-model-routing-bifrost.md`, `docs/reports/models-sync.patch`.
- Écluse fork: `~/DevOpsSec/ecluse` (its own `HANDOFF.md` and `PLAN-cleanup.md` steps 0–11).

## Owner to do (from the Mac)
1. Commit the sync follow-ups in `.worktrees/cross-provider`: `git add -A && git commit -m "feat(models): sync maps final-review to frontier, other-tier report, operator provider aliases"`.
2. Push catalog `e868c1a`: `cd ~/DevOpsSec/ai-model-catalog && ALLOW_PUSH=1 git push`.
3. crossprose: commit the bindings change on a new branch (config/model-bindings.yaml, docs/REFERENCE-model-selection-block.md, 2 tests, CHANGELOG; not AGENTS/CLAUDE/GEMINI.md), then `bash scripts/install-bindings.sh --install`; check opencode knows `alibaba-token-plan`.
4. Decide whether to commit the docs/reference catalog snapshot and the plans (on a docs branch, not on `fix/keep-audit-reports-local`).
5. Link GitHub in claude.ai Connectors so the daily scheduled task (`trig_01DQ9krxFYnotWLr4z6xh4Pk`, 06:47 Madrid) can also commit `model-catalog.json`.
6. Open PRs for the three branches (merge to main needs owner approval).

## Next session — first moves
1. `uv run shux models sync --from-catalog docs/reference/model-catalog.json` on the installed bindings; then `shux models check --probe` (Codex 6.x ids may not be on the ChatGPT plan).
2. Plan iteration 3 leftovers: catalog as price source for `cost_estimator`; Écluse datasheet; `catalog-sync.json` (plan 4b).
3. Audit API-billing paths when `ANTHROPIC_API_KEY` is set (`summarizer_providers.py`, `sdk_runner.py`): Claude Code and Codex must stay on subscriptions.
4. Hermes has no adapter yet; Goose/Hermes need a custom OpenAI-compatible base URL to use Écluse.

### Notes
- Worktrees made from the Cowork VM had `/sessions` paths: run `git worktree repair` on the Mac; each worktree needs `ln -s ../../.venv .venv` for the pre-commit pytest hook.
- SPEC-006 review date must stay current or the doctrine guard blocks commits.

---

