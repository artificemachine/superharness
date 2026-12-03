"""Orchestrator engine — cross-agent task decomposition and model routing.

The orchestrator selects the best available max-tier model from any agent
(Claude Opus, Codex GPT-5.4, Gemini Ultra) to decompose a task into subtasks,
assigns model tiers (mini/standard/max), estimates cost, and generates
dispatch instructions for sub-agents.

Orchestrator model selection uses random exploration with quality tracking:
each model in the chain gets scored on decomposition success rate. Over time,
preferred models get higher selection weight.
"""

from __future__ import annotations

import json
import logging
import random
import subprocess
from dataclasses import dataclass, field
from typing import Any

from superharness.engine import pi_runtime
from superharness.engine.cost_estimator import (
    estimate_task_cost,
    CostEstimate,
)
from superharness.engine.model_router import _resolve_configured_model
from superharness.engine.taxonomy import VALID_EFFORTS

logger = logging.getLogger(__name__)

DECOMPOSER_MODEL = _resolve_configured_model("claude-code", "max")
DECOMPOSER_FALLBACK = _resolve_configured_model("claude-code", "standard")

# Cross-agent orchestrator chain: (binary, model_id, label)
# Tries the best model from each agent. Randomly shuffled per call so
# different models get a chance — quality scores accumulate over time.
def _build_orchestrator_chain() -> list[tuple[str, str, str]]:
    """Resolve the orchestrator chain from the current model bindings."""
    return [
        ("claude", _resolve_configured_model("claude-code", "max"), "Claude max"),
        ("claude", _resolve_configured_model("claude-code", "standard"), "Claude fallback"),
        ("codex", _resolve_configured_model("codex-cli", "max"), "Codex max"),
        ("gemini", _resolve_configured_model("gemini-cli", "max"), "Gemini max"),
        ("opencode", _resolve_configured_model("opencode", "max"), "OpenCode max"),
        ("pi", _resolve_configured_model("pi", "max"), "Pi max"),
        ("hermes", _resolve_configured_model("hermes", "max"), "Hermes max"),
    ]


_ORCHESTRATOR_CHAIN: list[tuple[str, str, str]] = _build_orchestrator_chain()


def _build_agent_argv(binary: str, model: str, prompt: str) -> list[str]:
    """Build the correct CLI invocation for each agent binary.

    Each vendor CLI uses different flags (codex/opencode also require a
    subcommand). Using Claude's ``--model/-p`` form for all of them made the
    codex, gemini, and opencode chain entries fail on every call — silently
    collapsing the orchestrator to Claude-only. Mirrors model_router's
    _CLASSIFIER_AGENTS invocations.
    """
    if binary == "codex":
        return [binary, "exec", "-m", model, prompt]
    if binary == "opencode":
        return [binary, "run", "-m", model, prompt]
    if binary == "gemini":
        return [binary, "-m", model, "-p", prompt]
    if binary == "pi":
        return pi_runtime.build_command(
            prompt,
            model=model,
            pi_binary=binary,
            no_tools=True,
        )
    if binary == "hermes":
        # The `safe` toolset has no terminal or file tools, so a decomposition
        # call cannot modify the project it runs in (Pi's --no-tools role).
        return [
            binary, "chat", "-Q", "--oneshot", "--ignore-rules",
            "-t", "safe", "-m", model, "-q", prompt,
        ]
    # claude (and any unknown binary): Claude-style flags
    return [binary, "--model", model, "-p", prompt]


def _normalize_orchestrator_stdout(binary: str, stdout: str) -> str:
    """Normalize one runtime's successful stdout to its JSON response text."""
    if binary == "pi":
        terminal_text = pi_runtime.extract_terminal_text(stdout)
        try:
            decomposition = json.loads(terminal_text)
        except json.JSONDecodeError as exc:
            raise ValueError("Pi terminal text was not valid JSON") from exc
        if not isinstance(decomposition, dict):
            raise ValueError("Pi terminal JSON was not an object")
        _validate_routing_payload(decomposition)
        return terminal_text
    if binary == "hermes":
        # Hermes -Q may print banner lines (e.g. a model-normalization
        # warning) before the reply, so take the outermost JSON object.
        start, end = stdout.find("{"), stdout.rfind("}")
        if start == -1 or end < start:
            raise ValueError("Hermes reply contained no JSON object")
        payload_text = stdout[start : end + 1]
        try:
            decomposition = json.loads(payload_text)
        except json.JSONDecodeError as exc:
            raise ValueError("Hermes reply was not valid JSON") from exc
        if not isinstance(decomposition, dict):
            raise ValueError("Hermes reply JSON was not an object")
        _validate_routing_payload(decomposition)
        return payload_text
    return stdout.strip()


def _validate_routing_payload(payload: dict[str, Any]) -> None:
    """Fail closed unless a runtime returned the routing schema requested by the prompt."""
    owners = {"claude-code", "codex-cli", "gemini-cli", "opencode", "pi", "hermes"}
    tiers = {"mini", "standard", "max"}
    efforts = {"low", "medium", "high", "xhigh"}
    required = {"owner", "tier", "effort", "decompose", "rationale", "subtasks"}
    if not required.issubset(payload):
        raise ValueError("Routing payload omitted required fields")
    if not isinstance(payload["owner"], str) or payload["owner"] not in owners:
        raise ValueError("Routing payload had an invalid owner")
    if not isinstance(payload["tier"], str) or payload["tier"] not in tiers:
        raise ValueError("Routing payload had an invalid tier")
    if not isinstance(payload["effort"], str) or payload["effort"] not in efforts:
        raise ValueError("Routing payload had an invalid effort")
    if not isinstance(payload["decompose"], bool):
        raise ValueError("Routing payload decompose was not boolean")
    if not isinstance(payload["rationale"], str):
        raise ValueError("Routing payload rationale was not text")
    subtasks = payload["subtasks"]
    if not isinstance(subtasks, list):
        raise ValueError("Routing payload subtasks was not a list")
    if not payload["decompose"]:
        if subtasks:
            raise ValueError("Non-decomposition payload contained subtasks")
        return
    if not subtasks:
        raise ValueError("Decomposition payload contained no subtasks")

    subtask_required = {
        "id",
        "title",
        "owner",
        "tier",
        "effort",
        "blocked_by",
        "estimated_tokens",
    }
    for subtask in subtasks:
        if not isinstance(subtask, dict) or not subtask_required.issubset(subtask):
            raise ValueError("Decomposition contained an invalid subtask")
        if not isinstance(subtask["id"], str) or not subtask["id"]:
            raise ValueError("Decomposition subtask had an invalid id")
        if not isinstance(subtask["title"], str) or not subtask["title"]:
            raise ValueError("Decomposition subtask had an invalid title")
        if (
            not isinstance(subtask["owner"], str)
            or subtask["owner"] not in owners
        ):
            raise ValueError("Decomposition subtask had an invalid owner")
        if not isinstance(subtask["tier"], str) or subtask["tier"] not in tiers:
            raise ValueError("Decomposition subtask had an invalid tier")
        if (
            not isinstance(subtask["effort"], str)
            or subtask["effort"] not in efforts
        ):
            raise ValueError("Decomposition subtask had an invalid effort")
        blocked_by = subtask["blocked_by"]
        if blocked_by is not None and (
            not isinstance(blocked_by, str) or not blocked_by
        ):
            raise ValueError("Decomposition subtask had invalid blocked_by")
        estimated_tokens = subtask["estimated_tokens"]
        if (
            isinstance(estimated_tokens, bool)
            or not isinstance(estimated_tokens, int)
            or estimated_tokens < 0
        ):
            raise ValueError("Decomposition subtask had invalid estimated_tokens")


def _agent_is_explicitly_requested(task: dict[str, Any], agent: str) -> bool:
    """Return whether a task includes the exact `agent:<agent>` opt-in tag."""
    from superharness.engine.smart_dispatch import _task_keywords

    return f"agent:{agent}" in _task_keywords(task)


def _pi_is_explicitly_requested(task: dict[str, Any]) -> bool:
    """Return whether a task includes the exact opt-in tag for Pi execution."""
    return _agent_is_explicitly_requested(task, "pi")


# Quality scores per runtime/model pair.
# Higher success rate = higher selection weight for future decompositions.
# Initialized with neutral scores so new models get a fair chance.
_orchestrator_scores: dict[tuple[str, str], dict[str, Any]] = {}


def _shuffle_chain() -> list[tuple[str, str, str]]:
    """Shuffle the chain randomly, biased by quality scores.

    Models with higher success rates get duplicated entries in the pool,
    giving them proportionally higher chance of being picked first.
    """
    # Build a weighted pool: each model appears 1 + ceil(success_rate * 4) times
    pool: list[tuple[str, str, str]] = []
    for entry in _ORCHESTRATOR_CHAIN:
        binary, model, label = entry
        score = _orchestrator_scores.get((binary, model), {})
        successes = score.get("successes", 0)
        failures = score.get("failures", 0)
        total = successes + failures
        # New models (no history) get a bonus so they get tried
        if total == 0:
            weight = 3  # generous for exploration
        else:
            rate = successes / total
            weight = 1 + int(rate * 4)  # 1-5 entries
        pool.extend([entry] * weight)
    random.shuffle(pool)
    # Deduplicate: keep first occurrence of each runtime/model pair.
    seen: set[tuple[str, str]] = set()
    result: list[tuple[str, str, str]] = []
    for entry in pool:
        runtime_model = (entry[0], entry[1])
        if runtime_model not in seen:
            seen.add(runtime_model)
            result.append(entry)
    return result


def _record_orchestrator_score(binary: str, model: str, success: bool) -> None:
    """Update quality score for one runtime/model identity."""
    from datetime import datetime, timezone

    score = _orchestrator_scores.setdefault(
        (binary, model), {"successes": 0, "failures": 0}
    )
    if success:
        score["successes"] += 1
    else:
        score["failures"] += 1
    score["last_used"] = datetime.now(timezone.utc).isoformat()


def _log_orchestrator_error(error: str) -> None:
    """Log an orchestrator error to the project's watcher error log. Never raises."""
    try:
        logger.warning("Orchestrator error: %s", error)
    except Exception as e:
        logger.warning("orchestrator.py unexpected error: %s", e, exc_info=True)
        pass


_ORCHESTRATOR_MODEL = DECOMPOSER_MODEL
_DEFAULT_ESTIMATED_TOKENS = 30000
_FALLBACK_ESTIMATED_TOKENS = 50000
_ORCHESTRATOR_TIMEOUT = 60

_MODEL_TO_TIER: dict[str, str] = {
    # claude-code
    "haiku-4-5": "mini",
    "sonnet-4-6": "standard",
    "sonnet-4-5": "standard",
    "opus-4-6": "max",
    "opus-4-7": "max",
    "opus-4-8": "max",
    # codex-cli
    "codex-mini": "mini",
    "codex": "standard",
    "gpt-5.4": "max",
    # gemini-cli
    "gemini-flash": "mini",
    "gemini-pro": "standard",
    "gemini-ultra": "max",
}

_DECOMPOSE_PROMPT = """\
You are an orchestrator for a multi-agent coding system.
Your job: for any task, decide WHO executes it, at WHAT tier, with WHAT effort, and whether to SPLIT into subtasks.

Available executors:
  claude-code:
    max:      opus-4-8       ($5/$25 per MTok)  — best reasoning, architecture, safety-critical
    standard: sonnet-4-6     ($3/$15 per MTok)  — solid code gen, balanced
    mini:     haiku-4-5      ($1/$5 per MTok)   — simple edits, typo fixes
    effort:   low | medium | high               (reasoning depth — Opus uses adaptive thinking)

  codex-cli:
    max:      gpt-5.5                          — strongest code generation
    standard: gpt-5.3-codex                    — balanced code work
    mini:     gpt-5.1-codex-mini               — quick fixes
    effort:   low | medium | high | xhigh      (model_reasoning_effort — xhigh for hardest)

  gemini-cli:
    max:      gemini-3.1-pro                   — fast, large context, latest
    standard: gemini-2.5-pro                   — solid general purpose
    mini:     gemini-2.5-flash                 — fast turnaround
    effort:   unsupported (gemini CLI has no effort/thinking flags)

  opencode:
    max:      deepseek-v4-pro                  — budget-friendly deep reasoning
    standard: deepseek-v4-flash                — fast, budget option
    mini:     deepseek-v4-flash                — cheapest (deepseek-chat was retired)
    effort:   unsupported (opencode CLI has no effort flag)

  pi:
    max:      deepseek/deepseek-v4-pro         — approved best-effort worker
    standard: deepseek/deepseek-v4-flash       — approved balanced worker
    mini:     deepseek/deepseek-v4-flash       — approved cost-optimised worker
    effort:   low | medium | high | xhigh      (thinking level)

  hermes:
    max:      deepseek/deepseek-v4-pro         — Hermes Agent best-effort worker
    standard: deepseek/deepseek-v4-flash       — Hermes Agent balanced worker
    mini:     deepseek/deepseek-v4-flash       — Hermes Agent cost-optimised worker
    effort:   low | medium | high | xhigh      (reasoning level)

Owner selection rules:
  - Architecture, system design, safety, security   → claude-code
  - Heavy implementation, code generation           → codex-cli
  - Fast turnaround, large-context processing       → gemini-cli
  - Budget-constrained, non-critical                → opencode
  - Explicit Pi-specialized worker task             → pi
  - Task tagged agent:hermes                        → hermes
  - Cross-cutting concerns                          → claude-code (orchestrates), codex-cli (builds)

Tier selection rules:
  - Security audit, data migration, auth, payouts   → max
  - New feature, refactor, test suite               → standard (escalate to max if >6 criteria)
  - Typo fix, doc update, simple chore              → mini
  - Discussion topic (design/architecture)          → max (needs deep reasoning)
  - Previously failed task                          → escalate one tier up

Effort selection rules (only for claude-code, codex-cli, pi, and hermes):
  - Safety, security, complex architecture          → high
  - Feature implementation, test writing            → medium
  - Chore, refactor, doc update                     → low

Split decision rules:
  - AC <= 3 AND files <= 3 → do NOT split (decompose: false)
  - AC > 3 OR files > 3    → split into 2-4 subtasks
  - Cross-cutting (multiple modules) → split into 3-6 subtasks
  - Discussion → do NOT split (multi-agent rounds, not subtasks)

Task:
  ID:                  {task_id}
  Title:               {title}
  Effort:              {effort}
  Development method:  {development_method}
  Test types:          {test_types}
  Acceptance criteria:
{criteria}
  Out of scope:        {out_of_scope}
  Definition of done:  {definition_of_done}
  Context:             {context}

Reply with JSON only (no markdown fences):
{{
  "owner": "claude-code | codex-cli | gemini-cli | opencode | pi | hermes",
  "tier": "mini | standard | max",
  "effort": "low | medium | high | xhigh",
  "decompose": true,
  "rationale": "one sentence why",
  "subtasks": [
    {{
      "id": "<parent_id>.st<N>",
      "title": "...",
      "owner": "claude-code | codex-cli | gemini-cli | opencode | pi | hermes",
      "tier": "mini | standard | max",
      "effort": "low | medium | high | xhigh",
      "blocked_by": "<parent_id>.st<N-1>" | null,
      "estimated_tokens": <int>
    }}
  ]
}}

When decompose is false, return empty subtasks array.
"""


@dataclass
class DecompositionResult:
    """Result of orchestrator task decomposition."""

    subtasks: list[dict[str, Any]]
    cost_breakdown: list[CostEstimate] = field(default_factory=list)
    total_estimated_cost_usd: float = 0.0
    recommended_budget_usd: float = 0.0


@dataclass
class SubtaskDispatch:
    """Dispatch instructions for a single sub-agent."""

    subtask_id: str
    parent_task_id: str
    model: str
    tier: str
    prompt: str
    project_dir: str
    estimated_tokens: int = 0

    @classmethod
    def from_subtask(
        cls,
        subtask: dict[str, Any],
        task_id: str,
        project_dir: str,
    ) -> SubtaskDispatch:
        tier = subtask.get("model_tier", "standard")
        model = _resolve_configured_model("claude-code", tier)

        prompt = (
            f"You are a sub-agent executing subtask {subtask['id']} "
            f"of parent task {task_id}.\n\n"
            f"Subtask: {subtask['title']}\n"
            f"Scope: Complete this specific subtask only. Do not work on other parts "
            f"of the parent task.\n\n"
            f"When done, update .superharness/contract.yaml to mark subtask "  # shipguard:ignore PY-007
            f"{subtask['id']} as done and append to .superharness/ledger.md."
        )

        return cls(
            subtask_id=subtask["id"],
            parent_task_id=task_id,
            model=model,
            tier=tier,
            prompt=prompt,
            project_dir=project_dir,
            estimated_tokens=subtask.get("estimated_tokens", 0),
        )


@dataclass
class RoutingPlan:
    """Full routing decision: owner + tier + effort + decomposition."""

    owner: str
    tier: str
    effort: str
    decompose: bool
    rationale: str = ""
    subtasks: list[dict[str, Any]] = field(default_factory=list)
    total_estimated_cost_usd: float = 0.0
    recommended_budget_usd: float = 0.0


class Orchestrator:
    """Opus-level orchestrator that decomposes tasks for sub-agent dispatch."""

    def __init__(self, project_dir: str) -> None:
        self.project_dir = project_dir

    def decompose(self, task: dict[str, Any]) -> DecompositionResult:
        """Decompose a task into subtasks with model tier assignments.

        Calls the orchestrator model (Opus) to analyze the task,
        then validates and enriches the result with cost estimates.
        """
        prompt = self._build_decompose_prompt(task)
        raw = self._call_orchestrator_model(prompt)

        subtasks = self._parse_decomposition(raw, task)

        # Enrich with cost estimates
        cost_input = [
            {"model_tier": st["model_tier"], "estimated_tokens": st["estimated_tokens"]}
            for st in subtasks
        ]
        task_estimate = estimate_task_cost(cost_input)

        # Ensure owner is set
        for st in subtasks:
            st.setdefault("owner", "claude-code")

        return DecompositionResult(
            subtasks=subtasks,
            cost_breakdown=task_estimate.subtask_estimates,
            total_estimated_cost_usd=task_estimate.total_estimated_cost_usd,
            recommended_budget_usd=task_estimate.recommended_budget_usd,
        )

    def route(self, task: dict[str, Any]) -> RoutingPlan:
        """Full routing decision: owner + tier + effort + decomposition.

        Calls the orchestrator model to decide WHO executes the task,
        at WHAT tier, with WHAT effort, and whether to split into subtasks.
        Falls back to standard dispatch on failure.
        """
        prompt = self._build_decompose_prompt(task)
        raw = self._call_orchestrator_model(prompt)

        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
        except json.JSONDecodeError:
            logger.warning("Orchestrator returned invalid JSON, using fallback")
            return self._fallback_routing(task)

        if not isinstance(data, dict):
            return self._fallback_routing(task)

        owner = str(data.get("owner") or "claude-code")
        tier = str(data.get("tier") or "standard")
        effort = str(data.get("effort") or "medium")
        decompose = bool(data.get("decompose", False))
        rationale = str(data.get("rationale") or "")
        raw_subtasks = data.get("subtasks") or []
        # Opt-in-only owners: chosen only when the task carries agent:<name>.
        opt_in_owners = {"pi": "Pi", "hermes": "Hermes"}
        requested = {
            name for name in opt_in_owners if _agent_is_explicitly_requested(task, name)
        }
        fallback_owner = str(task.get("owner") or "claude-code")

        if owner in opt_in_owners and owner not in requested:
            rationale = (
                f"{rationale} {opt_in_owners[owner]} routing ignored because the task "
                f"lacks the exact agent:{owner} opt-in."
            ).strip()
            owner = fallback_owner

        subtasks: list[dict[str, Any]] = []
        if decompose and isinstance(raw_subtasks, list):
            for st in raw_subtasks:
                if isinstance(st, dict):
                    st_owner = st.get("owner", owner)
                    if st_owner in opt_in_owners and st_owner not in requested:
                        st_owner = owner
                    st_tier = st.get("tier", tier)
                    st_effort = st.get("effort", effort)
                    subtasks.append(
                        {
                            "id": str(
                                st.get(
                                    "id",
                                    f"{task.get('id', 'task')}.st{len(subtasks) + 1}",
                                )
                            ),
                            "title": str(st.get("title", "subtask")),
                            "owner": st_owner,
                            "model_tier": st_tier,
                            "effort": st_effort,
                            "blocked_by": st.get("blocked_by"),
                            "estimated_tokens": int(st.get("estimated_tokens", 0)),
                        }
                    )

        # Enrich with cost estimates
        if subtasks:
            cost_input = [
                {
                    "model_tier": st["model_tier"],
                    "estimated_tokens": st["estimated_tokens"],
                }
                for st in subtasks
            ]
            task_estimate = estimate_task_cost(cost_input)
            total_cost = task_estimate.total_estimated_cost_usd
            budget = task_estimate.recommended_budget_usd
        else:
            total_cost = 0.0
            budget = 0.0

        return RoutingPlan(
            owner=owner,
            tier=tier,
            effort=effort,
            decompose=decompose,
            rationale=rationale,
            subtasks=subtasks,
            total_estimated_cost_usd=total_cost,
            recommended_budget_usd=budget,
        )

    def _fallback_routing(self, task: dict[str, Any]) -> RoutingPlan:
        """Fallback routing when orchestrator fails."""
        return RoutingPlan(
            owner=task.get("owner", "claude-code"),
            tier="standard",
            effort="medium",
            decompose=False,
            rationale="Orchestrator unavailable — using standard dispatch",
        )

    def _build_decompose_prompt(self, task: dict[str, Any]) -> str:
        criteria = task.get("acceptance_criteria") or []
        criteria_str = (
            "\n".join(f"    - {c}" for c in criteria) if criteria else "    (none)"
        )

        out_of_scope = task.get("out_of_scope") or []
        out_str = ", ".join(out_of_scope) if out_of_scope else "none"

        test_types = task.get("test_types") or []
        test_str = ", ".join(test_types) if test_types else "none"

        return _DECOMPOSE_PROMPT.format(
            task_id=task.get("id", "unknown"),
            title=task.get("title", "untitled"),
            effort=task.get("effort") or "medium",
            development_method=task.get("development_method") or "none",
            test_types=test_str,
            criteria=criteria_str,
            out_of_scope=out_str,
            definition_of_done=", ".join(task.get("definition_of_done") or [])
            or "none",
            context=task.get("context") or "none",
        )

    def _call_orchestrator_model(self, prompt: str) -> str:
        """Call the best available model across all agents for decomposition.

        Shuffles the orchestrator chain randomly (biased by quality scores)
        and tries each model in order. First successful response wins.
        Quality scores are recorded for future selection weighting.
        """

        chain = _shuffle_chain()
        for binary, model, label in chain:
            try:
                command = _build_agent_argv(binary, model, prompt)
                if binary == "pi":
                    result = pi_runtime.capture_pi_command(
                        command,
                        cwd=self.project_dir,
                        timeout_seconds=_ORCHESTRATOR_TIMEOUT,
                    )
                else:
                    extra: dict[str, Any] = {}
                    if binary == "hermes":
                        # The worker launcher reads the provider key from the
                        # Keychain; a direct call has to do the same.
                        from superharness.harnesses import hermes as hermes_harness

                        extra["env"] = hermes_harness.keychain_env()
                    result = subprocess.run(
                        command,
                        cwd=self.project_dir,
                        capture_output=True,
                        text=True,
                        timeout=_ORCHESTRATOR_TIMEOUT,
                        check=False,
                        **extra,
                    )
                normalized = ""
                if result.returncode == 0 and result.stdout.strip():
                    try:
                        normalized = _normalize_orchestrator_stdout(
                            binary, result.stdout
                        )
                    except ValueError:
                        logger.debug(
                            "Orchestrator: %s (%s) returned invalid structured output",
                            label,
                            model,
                        )
                success = bool(normalized)
                _record_orchestrator_score(binary, model, success)

                if success:
                    logger.info("Orchestrator: %s (%s) succeeded", label, model)
                    return normalized
                stderr_detail = (
                    "<suppressed for structured runtime>"
                    if binary == "pi"
                    else result.stderr
                )
                logger.debug(
                    "Orchestrator: %s (%s) failed (rc=%d): %.200s",
                    label,
                    model,
                    result.returncode,
                    stderr_detail,
                )
            except FileNotFoundError:
                _record_orchestrator_score(binary, model, False)
                logger.debug("Orchestrator: %s binary not found, skipping", binary)
            except pi_runtime.PiCaptureError:
                _record_orchestrator_score(binary, model, False)
                logger.debug(
                    "Orchestrator: %s (%s) bounded capture failed", label, model
                )
            except subprocess.TimeoutExpired as exc:
                _record_orchestrator_score(binary, model, False)
                if binary == "pi":
                    logger.debug(
                        "Orchestrator: %s (%s) timed out", label, model
                    )
                else:
                    logger.debug(
                        "Orchestrator: %s (%s) error: %s", label, model, exc
                    )
            except OSError as exc:
                _record_orchestrator_score(binary, model, False)
                if binary == "pi":
                    logger.debug(
                        "Orchestrator: %s (%s) execution failed", label, model
                    )
                else:
                    logger.debug(
                        "Orchestrator: %s (%s) error: %s", label, model, exc
                    )

        logger.warning("Orchestrator: all models failed — decomposition skipped")
        _log_orchestrator_error("all models failed for decomposition")
        return ""

    def _parse_decomposition(
        self, raw: str, task: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Parse JSON decomposition, with fallback to single-subtask."""
        task.get("id", "unknown")

        if not raw:
            return self._fallback_subtask(task)

        # Strip markdown code fences if present
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            lines = cleaned.split("\n")
            lines = [line for line in lines if not line.strip().startswith("```")]
            cleaned = "\n".join(lines)

        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError:
            logger.warning("Failed to parse orchestrator JSON, using fallback")
            return self._fallback_subtask(task)

        subtasks = data.get("subtasks", [])
        if not isinstance(subtasks, list):
            return self._fallback_subtask(task)
        # Drop any non-dict elements — the model occasionally emits bare
        # strings, which would crash the field-normalization loop below.
        subtasks = [st for st in subtasks if isinstance(st, dict)]
        if not subtasks:
            return self._fallback_subtask(task)

        valid_tiers = {"mini", "standard", "max"}
        valid_efforts = set(VALID_EFFORTS)
        for st in subtasks:
            if "model_tier" not in st:
                # v2 model IDs take precedence over runtime-native tier fields.
                if "model" in st:
                    st["model_tier"] = _MODEL_TO_TIER.get(
                        st["model"], "standard"
                    )
                elif st.get("tier") in valid_tiers:
                    st["model_tier"] = st["tier"]
                else:
                    st["model_tier"] = "standard"
            elif st["model_tier"] not in valid_tiers:
                st["model_tier"] = "standard"

            if "estimated_tokens" not in st:
                st["estimated_tokens"] = _DEFAULT_ESTIMATED_TOKENS

            # Clamp effort to valid set
            if "effort" in st and st["effort"] not in valid_efforts:
                del st["effort"]

        return subtasks

    def _fallback_subtask(self, task: dict[str, Any]) -> list[dict[str, Any]]:
        """Fallback: treat the whole task as a single standard-tier subtask."""
        return [
            {
                "id": f"{task.get('id', 'unknown')}.0",
                "title": task.get("title", "untitled"),
                "model_tier": "standard",
                "estimated_tokens": _FALLBACK_ESTIMATED_TOKENS,
                "rationale": "Fallback — orchestrator decomposition unavailable",
            }
        ]
