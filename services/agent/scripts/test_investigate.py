"""CLI: run the full investigation pipeline on a specific pod."""
import argparse
import json
import sys
from pathlib import Path

# Make `app` importable when running this script from anywhere
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import ai, config, investigator


def main() -> None:
    parser = argparse.ArgumentParser(description="Run KubeSage investigation on a pod.")
    parser.add_argument("--pod", required=True, help="Target pod name")
    parser.add_argument("--namespace", default=config.APP_NAMESPACE)
    parser.add_argument(
        "--skip-ai",
        action="store_true",
        help="Print evidence only; skip the Gemini call",
    )
    args = parser.parse_args()

    print(f"\n[1/2] Collecting evidence for {args.namespace}/{args.pod}...")
    evidence = investigator.collect_evidence(args.namespace, args.pod)

    print("\n=== EVIDENCE BUNDLE ===")
    print(json.dumps(evidence, indent=2, default=str))

    if args.skip_ai:
        print("\n(--skip-ai set; not calling Gemini)")
        return

    print("\n[2/2] Sending evidence to Gemini...")
    report = ai.analyze_incident(evidence)

    print("\n=== GEMINI INCIDENT REPORT ===")
    print(json.dumps(report.model_dump(), indent=2))


if __name__ == "__main__":
    main()