#!/usr/bin/env python3
"""
CLI entry point for the multi-agent Kubernetes NetworkPolicy pipeline.

Usage:
  python3 main.py "Allow ingress from frontend to backend on port 8080 in namespace production"
  python3 main.py --namespace myapp "Deny all ingress to the myapp namespace"

For batch CSV processing:
  python3 run_batch.py kubernetes_policies.csv --limit 10
"""

import argparse
from rich.console import Console
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table

from policy_agent.models import CriticReport, PolicyIntent, VerifierReport
from policy_agent import pipeline

console = Console()


def _render_critic(report: CriticReport) -> None:
    if not report.has_errors:
        console.print("    [green]✔ No static errors found[/green]  "
                      f"(confidence: {report.confidence:.0%})")
        return
    console.print(f"    [yellow]⚠  {len(report.errors)} issue(s) found[/yellow]  "
                  f"(confidence: {report.confidence:.0%})")
    for e in report.errors:
        colour = {"syntax": "red", "semantic": "yellow", "security": "magenta"}.get(e.kind, "white")
        console.print(f"      [{colour}][{e.kind.upper()}][/{colour}] {e.message}")


def _render_verifier(report: VerifierReport) -> None:
    if not report.dry_run_passed:
        console.print(f"    [red]✘ Dry-run FAILED:[/red] {report.dry_run_error}")
        return
    console.print("    [green]✔ kubectl dry-run passed[/green]")

    if not report.runtime_tests:
        console.print("    [dim]  No runtime tests executed[/dim]")
        return

    tbl = Table(show_header=True, header_style="bold cyan", box=None, padding=(0, 2))
    tbl.add_column("Test")
    tbl.add_column("Expected", justify="center")
    tbl.add_column("Actual",   justify="center")
    tbl.add_column("Result",   justify="center")

    for t in report.runtime_tests:
        exp    = "[green]ALLOW[/green]" if t.expected_allowed else "[red]BLOCK[/red]"
        act    = "[green]ALLOW[/green]" if t.actual_allowed   else "[red]BLOCK[/red]"
        result = "[green]PASS ✔[/green]" if t.passed          else "[red]FAIL ✘[/red]"
        tbl.add_row(t.description, exp, act, result)

    console.print(tbl)


def _on_iteration(
    iteration: int,
    yaml_text: str,
    critic_report: CriticReport,
    verifier_report: VerifierReport,
) -> None:
    console.rule(f"[bold cyan]Iteration {iteration}[/bold cyan]")

    # YAML
    console.print("\n[bold]Generated YAML:[/bold]")
    console.print(Syntax(yaml_text, "yaml", theme="monokai", line_numbers=True))

    # Critic
    console.print("\n[bold]Agent 2 — Critic (static analysis):[/bold]")
    _render_critic(critic_report)

    # Verifier
    console.print("\n[bold]Agent 3 — Verifier (cluster):[/bold]")
    _render_verifier(verifier_report)
    console.print()


def _run_policy(intent_str: str, namespace: str = "") -> None:
    """Core logic: run single policy through pipeline and print results."""
    policy_intent = PolicyIntent(
        description=intent_str,
        target_namespace=namespace or None,
    )

    console.print(Panel(
        f"[bold white]{intent_str}[/bold white]",
        title="[bold cyan]🤖 NetworkPolicy Multi-Agent Pipeline[/bold cyan]",
        subtitle="Generator → Critic → Verifier → Refiner",
        border_style="cyan",
    ))
    console.print()
    console.print("[dim]Models: Generator=llama3.1:8b  Critic=llama3.1:8b  "
                  "Refiner=deepseek-coder-v2[/dim]\n")

    result = pipeline.run(policy_intent, on_iteration=_on_iteration)

    colour  = "green" if result.success else "red"
    icon    = "✅" if result.success else "❌"
    console.rule(f"[bold {colour}]{icon} Pipeline Complete[/bold {colour}]")

    console.print(f"\n[bold]Status:[/bold]  [{colour}]{result.message}[/{colour}]")
    console.print(f"[bold]Iterations used:[/bold]  {result.iterations} / 5")

    if result.success:
        console.print(f"\n[bold green]✔ Final verified policy:[/bold green]")
        console.print(Syntax(result.final_yaml, "yaml", theme="monokai", line_numbers=True))
        out_path = "verified_policy.yaml"
        with open(out_path, "w") as f:
            f.write(result.final_yaml)
        console.print(f"\n[dim]Saved to [bold]{out_path}[/bold][/dim]")
    else:
        console.print(f"\n[yellow]Best attempt (not fully verified):[/yellow]")
        console.print(Syntax(result.final_yaml, "yaml", theme="monokai", line_numbers=True))

    console.print("\n[bold]Iteration Summary:[/bold]")
    summary = Table(show_header=True, header_style="bold", box=None, padding=(0, 2))
    summary.add_column("#",       justify="right")
    summary.add_column("Critic",  justify="center")
    summary.add_column("Dry-run", justify="center")
    summary.add_column("Tests",   justify="center")
    summary.add_column("Passed",  justify="center")

    for ir in result.iteration_history:
        crit_ok  = "[green]✔[/green]" if not ir.critic_report.has_errors else "[red]✘[/red]"
        dry_ok   = "[green]✔[/green]" if ir.verifier_report.dry_run_passed else "[red]✘[/red]"
        n_tests  = len(ir.verifier_report.runtime_tests)
        n_pass   = sum(1 for t in ir.verifier_report.runtime_tests if t.passed)
        tests_s  = f"{n_pass}/{n_tests}" if n_tests else "—"
        passed_s = "[green]YES[/green]" if ir.verifier_report.all_tests_passed else "[red]NO[/red]"
        summary.add_row(str(ir.iteration), crit_ok, dry_ok, tests_s, passed_s)

    console.print(summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Multi-agent Kubernetes NetworkPolicy generator and verifier",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="For batch CSV processing: python3 run_batch.py kubernetes_policies.csv --limit 10",
    )
    parser.add_argument("intent", help="Natural language policy description")
    parser.add_argument("--namespace", "-n", default="", help="Override target namespace")
    args = parser.parse_args()
    _run_policy(args.intent, args.namespace)
