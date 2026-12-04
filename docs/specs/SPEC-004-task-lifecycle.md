# SPEC-004: Task lifecycle state machine and gates

Status: draft
Last reviewed: 2026-12-04
Affected paths: src/superharness/engine/next_action.py, src/superharness/engine/lifecycle_rules.py

The task lifecycle is the transition table in `engine/next_action.py` and the
time-based rules in `engine/lifecycle_rules.py`. Every writer (CLI, MCP, state
writer) validates against that one table; the dashboard reads its column
mapping from the same module.

## Requirements

- [REQ-401] A status change through the CLI or MCP is validated against the transition table, and an illegal transition such as `todo` to `done` is rejected on both surfaces.
- [REQ-402] The state database rejects any status value outside the canonical status set.
- [REQ-403] Deadline enforcement measures an in-progress task's age from when work started, not from when the task was created.

- [REQ-404] A task can be rewound from `in_progress` to `plan_proposed` and sent back from `report_ready` to `in_progress`; the rewind to `plan_proposed` is refused on both surfaces while an agent is launched or running for the task.
- [REQ-405] Deadline enforcement never fails a `report_ready` task whose report is verified; the task stays in that status until its owner closes it.
- [REQ-406] Moving a task into `in_progress` or `plan_proposed` clears its verification, through the state writer and the MCP surface.

## Scoped Invariants

- [INV-401] For every status, the recommended next status is either none or a member of that status's legal transitions.
- [INV-402] `done` is terminal: it recommends nothing and accepts no transition.

## Known gaps

- The `validate_status_transition` docstring says terminal statuses accept no transitions, but `failed` and `stopped` have legal exits in the table. The code is the behaviour; the docstring is wrong. Owner decision pending.
- An unknown current status accepts any transition (fail open), by design as written in the code.

## Verification & Validation

- REQ-401 -> tests/state_machine/test_status_transitions.py::test_cli_and_mcp_both_reject_done_from_todo
- REQ-402 -> tests/unit/db/test_status_constraint.py::test_invalid_status_is_rejected
- REQ-403 -> tests/unit/test_deadline_in_progress_at.py::test_running_task_not_failed_when_recently_started
- REQ-404 -> tests/state_machine/test_status_transitions.py::test_cli_rejects_rewind_while_agent_is_dispatched
- REQ-405 -> tests/unit/test_deadline_skips_verified.py::test_verified_report_ready_task_survives_deadline
- REQ-406 -> tests/unit/test_deadline_skips_verified.py::test_sending_a_task_back_to_work_clears_verification
- INV-401 -> tests/unit/test_next_action.py::TestNextActionInvariants::test_recommended_is_member_of_legal_or_none
- INV-402 -> tests/unit/test_next_action.py::TestNextActionBasicMapping::test_done_is_terminal
