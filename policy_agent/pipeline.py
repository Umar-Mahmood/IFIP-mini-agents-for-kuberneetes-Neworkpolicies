"""Main pipeline orchestrator: Generator → Critic → Verifier → Refiner loop."""

from __future__ import annotations
from typing import Callable

from policy_agent.agents import critic, generator, refiner, verifier
from policy_agent.config import MAX_ITERATIONS
from policy_agent.models import (
    CriticReport,
    IterationResult,
    PipelineResult,
    PolicyIntent,
    VerifierReport,
)


def run(
    intent: PolicyIntent,
    on_iteration: Callable[[int, str, CriticReport, VerifierReport], None] | None = None,
) -> PipelineResult:
    """
    Execute the full multi-agent pipeline.

    Flow per iteration:
      1. Generator  → YAML
      2. Critic     → CriticReport (static analysis)
      3. Verifier   → VerifierReport (dry-run + runtime)
      4. if success → done
         else       → Refiner produces improved YAML for next iteration
    """
    history: list[IterationResult] = []
    current_yaml = ""

    for iteration in range(1, MAX_ITERATIONS + 1):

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

        # Optional callback for live UI updates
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

        # ── Step 4: Refine for next iteration ───────────────────────────────
        if iteration < MAX_ITERATIONS:
            current_yaml = refiner.refine(
                intent, current_yaml, critic_report, verifier_report
            )

    # Max iterations reached
    all_tests_ok = history[-1].verifier_report.all_tests_passed
    return PipelineResult(
        intent=intent,
        final_yaml=current_yaml,
        success=all_tests_ok,
        iterations=MAX_ITERATIONS,
        iteration_history=history,
        message=(
            "Max iterations reached. "
            + ("Runtime tests passed despite critic warnings."
               if all_tests_ok else "Some tests still failing.")
        ),
    )
