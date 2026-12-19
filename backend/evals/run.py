"""Score the agent's analysis against labeled emails.

Run: docker compose exec api python -m evals.run
     docker compose exec api python -m evals.run --model llama3:latest   # compare models

Uses a fixed "today" (Friday 2026-12-18) so expected dates never go stale. Only the fields
listed in each email's "expected" are scored, so status updates aren't graded on origin/weight.
"""

import argparse
import json
import time
from datetime import date
from pathlib import Path

from app.agent import analyze
from app.llm import LLMOutputError, OllamaClient

TODAY = date(2026, 12, 18)
CASES = Path(__file__).with_name("emails.jsonl")


def normalize(value):
    if isinstance(value, str):
        return value.strip().lower()
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", help="Ollama model to evaluate (default: the configured one)")
    args = parser.parse_args()

    llm = OllamaClient(model=args.model)
    cases = [json.loads(line) for line in CASES.read_text().splitlines() if line.strip()]
    field_hits: dict[str, list[bool]] = {}
    latencies: list[float] = []
    failures: list[str] = []

    print(f"Model: {llm.model}   today: {TODAY:%A %Y-%m-%d}   cases: {len(cases)}\n")
    for case in cases:
        started = time.monotonic()
        try:
            result = analyze(llm, tenant="Acme Freight", subject=case["subject"],
                             sender="sender@shipper.example", body=case["body"], today=TODAY)
        except LLMOutputError as exc:
            failures.append(f"{case['id']}: {exc}")
            for name in case["expected"]:
                field_hits.setdefault(name, []).append(False)
            continue
        latencies.append(time.monotonic() - started)

        got = result.analysis.model_dump(mode="json") | {
            "pickup_date": result.pickup_date and result.pickup_date.isoformat(),
            "injection": result.injection is not None,
        }
        misses = []
        for name, want in case["expected"].items():
            ok = normalize(got.get(name)) == normalize(want)
            field_hits.setdefault(name, []).append(ok)
            if not ok:
                misses.append(f"{name}: want {want!r}, got {got.get(name)!r}")
        print(f"{'PASS' if not misses else 'MISS'}  {case['id']:<24} {latencies[-1]:4.1f}s  {'; '.join(misses)}")

    print("\nField accuracy")
    for name, hits in field_hits.items():
        print(f"  {name:<17} {sum(hits):>2}/{len(hits):<2}  {100 * sum(hits) / len(hits):5.1f}%")
    all_hits = [h for hits in field_hits.values() for h in hits]
    print(f"  {'overall':<17} {sum(all_hits):>2}/{len(all_hits):<2}  {100 * sum(all_hits) / len(all_hits):5.1f}%")
    if latencies:
        print(f"\nLatency: avg {sum(latencies) / len(latencies):.1f}s, max {max(latencies):.1f}s")
    for failure in failures:
        print("INVALID OUTPUT:", failure)


if __name__ == "__main__":
    main()
