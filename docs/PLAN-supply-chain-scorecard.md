# PLAN — OpenSSF Scorecard and CI egress hardening

Owner decision: 2026-12-03. Status: not started. Idea taken from Bifrost's `.github/workflows/scorecards.yml` (read during the Écluse audit).

## Why
- Superharness is public and published to PyPI: its supply chain (workflows, release, dependencies) is what users trust.
- Already in place: every action pinned by full SHA, `permissions:` set in all 11 workflows, CodeQL, gitleaks, `security.yml`, Dependabot, PyPI Trusted Publishing.
- Missing: an external score that watches these practices over time (branch protection, review, pinning, token permissions, signed releases), and a block on unexpected outbound traffic from CI runners.

## Steps (one PR each)
1. **Scorecard workflow** — `.github/workflows/scorecards.yml`: `ossf/scorecard-action` + `github/codeql-action/upload-sarif`, both pinned by SHA; triggers `push` on `main`, weekly `schedule`, `branch_protection_rule`; `permissions: read-all` at top, job gets only `security-events: write` and `id-token: write`; `publish_results: true` (public repo). Results land in the Security tab and on scorecard.dev.
   - DoD: first run green; score and each failing check listed in this plan with a fix or an accepted reason.
2. **Harden-runner, audit first** — add `step-security/harden-runner` (SHA-pinned) as the first step of every job with `egress-policy: audit`; collect the hosts each workflow really contacts over a week.
   - DoD: per-workflow host list recorded here.
3. **Harden-runner, block** — switch to `egress-policy: block` with the recorded `allowed-endpoints` (PyPI/TestPyPI, GitHub, Sigstore, the package index, nothing else).
   - DoD: all workflows green with `block`; a test workflow run that curls an unlisted host fails.
4. **Fix what Scorecard reports** — typical items: branch protection settings, `CODEOWNERS`, signed release artifacts (already Sigstore via Trusted Publishing; check the "Signed-Releases" check sees them), `SECURITY.md` contact.
5. **Security audit skill (optional, reference only)** — Bifrost's `.claude/skills/security-audit/` is a well-structured guide (findings need a concrete trust-boundary violation and source proof; target code runs only in a sandbox with no network; no dependency installs). Read it, then decide whether to write our own short version for superharness reviews. Never vendor it as-is or load it automatically: it is instructions written by another project for agents.

## Out of scope
- Changing the release flow (`candidate.yml` → `release.yml` → `publish.yml`) beyond adding harden-runner.
