"""Main pipeline orchestrator: Generator → Critic → Verifier → Refiner loop."""

from __future__ import annotations
from typing import Callable, Literal

from policy_agent.agents import critic, generator, refiner, verifier
from policy_agent.config import MAX_ITERATIONS
from policy_agent.models import (
    CriticReport,
    IterationResult,
    PipelineResult,
    PolicyIntent,
    VerifierReport,
)

PipelineMode = Literal["full", "generator_only", "no_refine"]


def run(
    intent: PolicyIntent,
    on_iteration: Callable[[int, str, CriticReport, VerifierReport], None] | None = None,
    mode: PipelineMode = "full",
) -> PipelineResult:
    """
    Execute the multi-agent pipeline.

    mode="full"           – Generator → Critic → Verifier → Refiner loop (default)
    mode="generator_only" – Generator only, no validation (baseline: naive LLM)
    mode="no_refine"      – Generator → Critic → Verifier once, no refinement loop
    """
    history: list[IterationResult] = []

    # ── GENERATOR-ONLY baseline ──────────────────────────────────────────────
    if mode == "generator_only":
        yaml_out = generator.generate(intent)
        # Return a stub report — no validation performed
        stub_critic   = CriticReport(has_errors=False, errors=[], confidence=1.0)
        stub_verifier = VerifierReport(dry_run_passed=True, dry_run_error="skipped")
        history.append(IterationResult(
            iteration=1,
            yaml_policy=yaml_out,
            critic_report=stub_critic,
            verifier_report=stub_verifier,
        ))
        return PipelineResult(
            intent=intent,
            final_yaml=yaml_out,
            success=True,          # assumed correct — no validation
            iterations=1,
            iteration_history=history,
            message="Generator-only mode: no validation performed.",
        )

    current_yaml = ""
    max_iters = MAX_ITERATIONS if mode == "full" else 1   # no_refine = 1 shot

    for iteration in range(1, max_iters + 1):

        # ── Step 1: Generate ────────────────────────────────────────────────
        current_yaml = generator.generate(intent, previous_yaml=current_yaml)

        # ── Step 2: Critic (static analysis) ────────────────────────────────
        critic_report = critic.analyze(intent, current_yaml)

        # ── Step 3: Verifier (dry-run + runtime) ────────────────────────────
        verifier_report = verifier.verify(current_yaml)

        # Record this iteration
        iter_result = IterationResult(
            iteration=iteration,
            yaml_policy=current_yaml,
            critic_report=critic_report,
            verifier_report=verifier_report,
        )
        history.append(iter_result)

        if on_iteration:
            on_iteration(iteration, current_yaml, critic_report, verifier_report)

        # ── Decision: done? ──────────────────────────────────────────────────
        if verifier_report.all_tests_passed and not critic_report.has_errors:
            return PipelineResult(
                intent=intent,
                final_yaml=current_yaml,
                success=True,
                iterations=iteration,
                iteration_history=history,
                message="All tests passed. Policy is valid and verified.",
            )

        # ── Step 4: Refine for next iteration (full mode only) ───────────────
        if mode == "full" and iteration < MAX_ITERATIONS:
            current_yaml = refiner.refine(
                intent, current_yaml, critic_report, verifier_report
            )

    # Max iterations reached (or no_refine failed its single shot)
    all_tests_ok = history[-1].verifier_report.all_tests_passed
    return PipelineResult(
        intent=intent,
        final_yaml=current_yaml,
        success=all_tests_ok,
        iterations=len(history),
        iteration_history=history,
        message=(
            "Max iterations reached. "
            + ("Runtime tests passed despite critic warnings."
               if all_tests_ok else "Some tests still failing.")
        ),
    )
