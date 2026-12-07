"""Command line version:  python3 cli.py sample_data.csv [--explain]"""
import argparse
import os
import sys

from analysis import DataError, analyse
from explain import ExplainError, build_payload, explain
from pdf_report import pdf_report
from recommend import candidates, recommend
from report import default_simulations, markdown_report


def main():
    parser = argparse.ArgumentParser(description="Analyse ad results and suggest A/B tests.")
    parser.add_argument("csv_file")
    parser.add_argument("--explain", action="store_true", help="add a Sarvam explanation (uses credit)")
    parser.add_argument("--platform", help="choose a platform with a cost problem")
    parser.add_argument("--campaign", help="choose a campaign (audience) with a cost problem")
    parser.add_argument("--pdf", help="also save the report as a PDF file")
    parser.add_argument("--weeks", type=int, default=4)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if args.weeks < 1:
        sys.exit("--weeks must be at least 1")
    try:
        with open(args.csv_file, "rb") as f:
            result = analyse(f.read())
    except (OSError, DataError) as e:
        sys.exit(f"Error: {e}")

    ideas = recommend(result, args.weeks, args.platform, args.campaign)
    if not ideas and (args.platform or args.campaign):
        sys.exit("No campaign with a cost problem matches. With a cost problem: "
                 + (", ".join(s["name"] for s in candidates(result)) or "none"))
    tests = ideas[:2]
    sims = default_simulations(result, tests[0], args.weeks, args.seed) if tests else []
    segment = tests[0]["segment"] if tests else ""
    text, ai_ideas = None, []
    if args.explain:
        try:
            reply = explain(build_payload(result, tests, [s for _, s in sims], ideas),
                            os.environ.get("SARVAM_API_KEY"))
            text, ai_ideas = reply["text"], reply["ideas"]
            if reply["unmatched"]:
                text += f"\n\nCheck these numbers, not found in the data sent: {reply['unmatched']}"
            if reply["truncated"]:
                text += "\n\n(The reply was cut off at the length limit.)"
        except ExplainError as e:
            print(f"Explanation skipped: {e}", file=sys.stderr)
    print(markdown_report(result, tests, sims, segment, text, ideas[2:], ai_ideas))
    if args.pdf:
        with open(args.pdf, "wb") as f:
            f.write(pdf_report(result, tests, sims, segment, text, ideas[2:], ai_ideas))


if __name__ == "__main__":
    main()
