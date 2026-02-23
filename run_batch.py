#!/usr/bin/env python3
"""
Batch runner for the multi-agent Kubernetes NetworkPolicy pipeline.

Usage:
  python3 run_batch.py kubernetes_policies.csv
  python3 run_batch.py kubernetes_policies.csv --limit 10
  python3 run_batch.py kubernetes_policies.csv --limit 10 --output results.csv --yaml-dir verified_policies
  python3 run_batch.py kubernetes_policies.csv --max-iter 3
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
        default="small_model_batch_results.csv",
        help="Output results CSV file path",
    )
    parser.add_argument(
        "--yaml-dir", "-y",
        default="small_model_verified_policies",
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

    args = parser.parse_args()

    run_batch(
        csv_input  = args.csv_input,
        csv_output = args.output,
        yaml_dir   = args.yaml_dir,
        limit      = args.limit if args.limit > 0 else None,
        max_iter   = args.max_iter,
    )


if __name__ == "__main__":
    main()
