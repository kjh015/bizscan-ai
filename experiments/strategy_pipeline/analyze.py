"""저장된 실행 결과를 구조별로 집계한다. `uv run python -m experiments.strategy_pipeline.analyze phase1`로 실행한다."""

import json
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean, median

from experiments.strategy_pipeline.run import RESULTS

STAGES = ("direction", "candidate", "evaluate", "select")


def load_runs(folder: Path) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))]


def variant(run: dict) -> str:
    return f"D({run['direction_model']})" if run["structure"] == "D" else run["structure"]


def summarize(runs: list[dict]) -> list[dict]:
    """오류가 난 실행도 건수와 비용에 넣는다. 시간은 오류 없이 끝난 실행으로만 계산하고 제외한 건수를 함께 적는다."""
    groups = defaultdict(list)
    for run in runs:
        groups[variant(run)].append(run)
    rows = []
    for name, items in sorted(groups.items()):
        ok = [r for r in items if not r["errors"]]
        times = [r["duration_s"] for r in ok]
        calls = [c for r in items for c in r["calls"]]
        stage_p50 = {}
        for stage in STAGES:
            values = [c["duration_s"] for c in calls if c["stage"] == stage and not c["error"]]
            stage_p50[stage] = median(values) if values else None
        rows.append({
            "variant": name, "runs": len(items), "complete": sum(r["complete"] for r in items),
            "errored": len(items) - len(ok), "fallbacks": sum(r["fell_back_to_a"] for r in items),
            "issues": sum(len(r["issues"]) for r in items), "http_retries": sum(r["http_retries"] for r in items),
            "p50_s": median(times) if times else None, "min_s": min(times, default=None),
            "max_s": max(times, default=None), "stage_p50_s": stage_p50,
            "input_tokens": mean(sum(c["usage"]["input_tokens"] for c in r["calls"]) for r in items),
            "output_tokens": mean(sum(c["usage"]["output_tokens"] for c in r["calls"]) for r in items),
            "cost_usd": mean(r["cost_usd"] for r in items),
        })
    return rows


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    phase = sys.argv[1] if len(sys.argv) > 1 else "phase2"

    def f(value):
        return "-" if value is None else f"{value:.1f}"

    print("| 구조 | 실행 | 완성 | 오류 | A로 처리 | 문제 | 재시도 | p50(초) | 최소 | 최대 | 방향 | 후보 | 평가 | 선정 | 입력 | 출력 | 비용($) |")
    print("|" + " --- |" * 17)
    for r in summarize(load_runs(RESULTS / "runs" / phase)):
        stages = " | ".join(f(r["stage_p50_s"][s]) for s in STAGES)
        print(f"| {r['variant']} | {r['runs']} | {r['complete']} | {r['errored']} | {r['fallbacks']} | {r['issues']} "
              f"| {r['http_retries']} | {f(r['p50_s'])} | {f(r['min_s'])} | {f(r['max_s'])} | {stages} "
              f"| {r['input_tokens']:.0f} | {r['output_tokens']:.0f} | {r['cost_usd']:.5f} |")


if __name__ == "__main__":
    main()
