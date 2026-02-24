"""
Batch runner: reads kubernetes_policies.csv, converts each row to a natural
language intent, runs the multi-agent pipeline, and writes results to a CSV.

Columns in output CSV:
  row_id, policy_type, namespace, destination_cidr, allowed,
  nl_intent, status, error_type, error_detail, iterations_used, yaml_file
"""

from __future__ import annotations

import csv
import os
import re
import time
from pathlib import Path
from typing import Iterator

from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeElapsedColumn,
)
from rich.table import Table

from policy_agent import pipeline
from policy_agent.models import PipelineResult, PolicyIntent

console = Console()

# ── NL intent generation ──────────────────────────────────────────────────────

def _to_nl_intent(row: dict) -> str:
    """Convert a CSV row to a natural language policy intent string.

    Reachability=true  → pods in namespace CAN reach that CIDR
                         → allow egress to that CIDR only (deny all other egress)
    Reachability=false → pods in namespace CANNOT reach that CIDR
                         → allow all egress EXCEPT that CIDR (using ipBlock.except)
    Isolation=false    → namespace is isolated, deny all ingress
    Isolation=true     → allow ingress from that CIDR
    """
    ptype   = row["policy_type"]      # Reachability | Isolation
    ns      = row["namespace"]
    cidr    = row["destination_cidr"]
    allowed = row["allowed"].strip().lower() == "true"

    if ptype == "Reachability":
        if allowed:
            # Kubernetes: allow egress to that CIDR only, deny all other egress
            return (
                f"Allow egress from ALL pods in namespace '{ns}' to the external "
                f"CIDR {cidr} on TCP port 80. "
                f"Apply to all pods using podSelector: {{}}. "
                f"Deny all other egress by default."
            )
        else:
            # Kubernetes: allow all egress EXCEPT that CIDR (using ipBlock.except)
            # Kubernetes is whitelist-based — to block a specific CIDR,
            # allow 0.0.0.0/0 with that CIDR in the except list.
            return (
                f"Block egress from ALL pods in namespace '{ns}' to CIDR {cidr}. "
                f"Allow egress to all other destinations. "
                f"Use podSelector: {{}} to apply to all pods. "
                f"Implement with ipBlock cidr: 0.0.0.0/0 and except: [{cidr}]."
            )

    elif ptype == "Isolation":
        if not allowed:
            return (
                f"Deny ALL ingress to pods in namespace '{ns}' from CIDR {cidr}. "
                f"Fully isolate the namespace — block all inbound traffic. "
                f"Use podSelector: {{}} to apply to all pods. "
                f"policyTypes: [Ingress] with no ingress rules."
            )
        else:
            return (
                f"Allow ingress to ALL pods in namespace '{ns}' from CIDR {cidr} "
                f"on TCP port 80. Use podSelector: {{}}."
            )

    # Fallback
    action = "Allow" if allowed else "Deny"
    return f"{action} {ptype} traffic for namespace '{ns}' to/from CIDR {cidr}."


# ── result classification ─────────────────────────────────────────────────────

def _classify_failure(result: PipelineResult) -> tuple[str, str]:
    """Return (error_type, error_detail) from a failed pipeline result."""
    last = result.iteration_history[-1] if result.iteration_history else None
    if not last:
        return "unknown", "No iteration history"

    # Check dry-run failure
    if not last.verifier_report.dry_run_passed:
        err = last.verifier_report.dry_run_error
        # Classify API errors
        if "Invalid value" in err or "Unsupported value" in err or "required" in err.lower():
            return "syntax", err
        return "api_error", err

    # Check runtime test failures
    if last.verifier_report.failed_tests:
        details = "; ".join(
            f"{t.description} expected={'ALLOW' if t.expected_allowed else 'BLOCK'} "
            f"got={'ALLOW' if t.actual_allowed else 'BLOCK'}"
            for t in last.verifier_report.failed_tests
        )
        return "runtime", details

    # Critic-only failure (static analysis)
    if last.critic_report.has_errors:
        kinds = list({e.kind for e in last.critic_report.errors})
        msgs  = "; ".join(e.message for e in last.critic_report.errors)
        return "/".join(kinds), msgs

    return "unknown", "Max iterations reached"


# ── YAML persistence ──────────────────────────────────────────────────────────

def _safe_name(text: str) -> str:
    """Convert text to a safe filename component."""
    return re.sub(r"[^a-z0-9_-]", "_", text.lower())[:40]


def _save_yaml(result: PipelineResult, row_id: int, out_dir: Path) -> str:
    """Save the verified YAML and return the file path."""
    ns    = _safe_name(result.intent.description.split("'")[1]
                       if "'" in result.intent.description else f"row{row_id}")
    fname = out_dir / f"policy_{row_id:04d}_{ns}.yaml"
    fname.write_text(result.final_yaml)
    return str(fname)


# ── CSV row iterator ──────────────────────────────────────────────────────────

def _read_csv(csv_path: str, limit: int | None = None) -> Iterator[dict]:
    with open(csv_path, newline="") as f:
        reader = csv.DictReader(f)
        for i, row in enumerate(reader):
            if limit is not None and i >= limit:
                break
            yield row


# ── main batch entry ──────────────────────────────────────────────────────────

OUTPUT_FIELDNAMES = [
    "row_id", "policy_type", "namespace", "destination_cidr", "allowed",
    "nl_intent", "status", "error_type", "error_detail",
    "iterations_used", "yaml_file",
]


def run_batch(
    csv_input:   str,
    csv_output:  str,
    yaml_dir:    str  = "verified_policies",
    limit:       int | None = None,
    max_iter:    int  = 3,            # reduced for batch speed
    mode:        str  = "full",       # full | generator_only | no_refine
) -> None:
    """
    Read csv_input, run the pipeline for each row, write results to csv_output.
    Passing policies have their YAML saved under yaml_dir/.
    """
    out_path  = Path(csv_output)
    yaml_path = Path(yaml_dir)
    yaml_path.mkdir(parents=True, exist_ok=True)

    # Count total rows for progress bar
    rows = list(_read_csv(csv_input, limit=limit))
    total = len(rows)

    console.print(f"\n[bold cyan]Batch run:[/bold cyan] {total} policies from [bold]{csv_input}[/bold]")
    console.print(f"Output → [bold]{csv_output}[/bold]   YAMLs → [bold]{yaml_dir}/[/bold]\n")

    passed = failed = 0
    start_time = time.time()

    with open(out_path, "w", newline="") as out_f:
        writer = csv.DictWriter(out_f, fieldnames=OUTPUT_FIELDNAMES)
        writer.writeheader()

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TaskProgressColumn(),
            TimeElapsedColumn(),
            console=console,
            refresh_per_second=4,
        ) as progress:
            task = progress.add_task("Processing policies…", total=total)

            for idx, row in enumerate(rows, start=1):
                nl = _to_nl_intent(row)
                progress.update(
                    task,
                    description=f"[{idx:3d}/{total}] {row['namespace']:12s} {row['policy_type']:13s} "
                                f"{'ALLOW' if row['allowed']=='true' else 'DENY '}",
                )

                intent = PolicyIntent(
                    description=nl,
                    target_namespace=row["namespace"],
                )

                # Override max iterations for batch speed
                import policy_agent.config as cfg
                original_max = cfg.MAX_ITERATIONS
                cfg.MAX_ITERATIONS = max_iter

                try:
                    result = pipeline.run(intent, mode=mode)
                finally:
                    cfg.MAX_ITERATIONS = original_max

                # Classify result
                if result.success:
                    status     = "PASS"
                    error_type = ""
                    error_det  = ""
                    yaml_file  = _save_yaml(result, idx, yaml_path)
                    passed += 1
                else:
                    status              = "FAIL"
                    error_type, error_det = _classify_failure(result)
                    yaml_file           = ""
                    failed += 1

                writer.writerow({
                    "row_id":          idx,
                    "policy_type":     row["policy_type"],
                    "namespace":       row["namespace"],
                    "destination_cidr": row["destination_cidr"],
                    "allowed":         row["allowed"],
                    "nl_intent":       nl,
                    "status":          status,
                    "error_type":      error_type,
                    "error_detail":    error_det,
                    "iterations_used": result.iterations,
                    "yaml_file":       yaml_file,
                })
                out_f.flush()  # write after each row so progress is saved

                progress.advance(task)

    elapsed = time.time() - start_time

    # Summary table
    console.print()
    summary = Table(title="Batch Summary", show_header=True, header_style="bold cyan")
    summary.add_column("Metric",   style="bold")
    summary.add_column("Value",    justify="right")
    summary.add_row("Total policies",  str(total))
    summary.add_row("[green]PASSED[/green]",       f"[green]{passed}[/green]")
    summary.add_row("[red]FAILED[/red]",           f"[red]{failed}[/red]")
    summary.add_row("Pass rate",       f"{passed/total*100:.1f}%")
    summary.add_row("Elapsed",         f"{elapsed:.0f}s  ({elapsed/total:.1f}s/policy)")
    summary.add_row("Results CSV",     csv_output)
    summary.add_row("YAML directory",  yaml_dir)
    console.print(summary)
