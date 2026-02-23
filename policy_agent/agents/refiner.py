"""Agent 4 — Refiner: Fix YAML using critic errors + verifier failures."""

from pathlib import Path
from policy_agent import ollama_client
from policy_agent.config import REFINER_MODEL
from policy_agent.models import CriticReport, PolicyIntent, VerifierReport

_SYSTEM_PROMPT = (Path(__file__).parent.parent / "prompts" / "refiner.txt").read_text()


def refine(
    intent: PolicyIntent,
    yaml_policy: str,
    critic_report: CriticReport,
    verifier_report: VerifierReport,
) -> str:
    """Return a corrected NetworkPolicy YAML."""

    # Build structured error summary
    error_lines = []

    if critic_report.has_errors:
        error_lines.append("=== STATIC ANALYSIS ERRORS ===")
        for e in critic_report.errors:
            error_lines.append(f"[{e.kind.upper()}] {e.message}")

    if not verifier_report.dry_run_passed:
        error_lines.append("\n=== API DRY-RUN ERROR ===")
        error_lines.append(verifier_report.dry_run_error)

    if verifier_report.failed_tests:
        error_lines.append("\n=== FAILED CONNECTIVITY TESTS ===")
        for t in verifier_report.failed_tests:
            expected = "ALLOWED" if t.expected_allowed else "BLOCKED"
            actual   = "ALLOWED" if t.actual_allowed else "BLOCKED"
            error_lines.append(
                f"  {t.description}: expected {expected}, got {actual}"
            )

    error_summary = "\n".join(error_lines) if error_lines else "No specific errors — improve clarity and security."

    user_prompt = (
        f"Intent: {intent.description}\n\n"
        f"Current YAML:\n{yaml_policy}\n\n"
        f"Errors to fix:\n{error_summary}\n\n"
        "Return corrected YAML only:"
    )

    raw = ollama_client.generate(REFINER_MODEL, user_prompt, system=_SYSTEM_PROMPT)

    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        text = "\n".join(l for l in lines if not l.startswith("```")).strip()

    return text
