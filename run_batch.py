#!/usr/bin/env python3
"""
Batch runner for the multi-agent Kubernetes NetworkPolicy pipeline.

Usage:
  python3 run_batch.py kubernetes_policies.csv
  python3 run_batch.py kubernetes_policies.csv --limit 10
  python3 run_batch.py kubernetes_policies.csv --mode generator_only  # ablation: no validation
  python3 run_batch.py kubernetes_policies.csv --mode no_refine        # ablation: 1-shot verify
  python3 run_batch.py kubernetes_policies.csv --mode full             # full pipeline (default)
"""

import argparse
from policy_agent.batch import run_batch


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Batch-process kubernetes_policies.csv through the multi-agent pipeline",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "csv_input",
        nargs="?",
        default="kubernetes_policies.csv",
        help="Input CSV file (policy_type,namespace,destination_cidr,allowed)",
    )
    parser.add_argument(
        "--output", "-o",
        default="granite3-moe:latest_batch_results.csv",
        help="Output results CSV file path",
    )
    parser.add_argument(
        "--yaml-dir", "-y",
        default="granite3-moe:latest_verified_policies",
        help="Directory to save verified YAML files",
    )
    parser.add_argument(
        "--limit", "-l",
        type=int,
        default=0,
        help="Process only first N rows (0 = all rows)",
    )
    parser.add_argument(
        "--max-iter",
        type=int,
        default=3,
        help="Max pipeline iterations per policy",
    )
    parser.add_argument(
        "--mode",
        choices=["full", "generator_only", "no_refine"],
        default="full",
        help="Pipeline mode: full (default), generator_only (no validation), no_refine (1-shot verify)",
    )

    args = parser.parse_args()

    run_batch(
        csv_input  = args.csv_input,
        csv_output = args.output,
        yaml_dir   = args.yaml_dir,
        limit      = args.limit if args.limit > 0 else None,
        max_iter   = args.max_iter,
        mode       = args.mode,
    )


if __name__ == "__main__":
    main()
