"""중복과 품질을 구조 이름을 가린 채 평가하도록 자료를 만들고, 평가가 끝난 뒤 정답표와 합친다.

`uv run python -m experiments.strategy_pipeline.evaluate <embed|make-blind|score>`로 실행한다.
정답표(answer-key.json)는 score만 읽는다. 평가가 끝나기 전에는 열어 보지 않는다.
"""

import json
import math
import random
import sys
from collections import defaultdict
from itertools import combinations
from statistics import mean

from experiments.strategy_pipeline.analyze import load_runs, variant
from experiments.strategy_pipeline.budget import Budget
from experiments.strategy_pipeline.run import RESULTS, SWOT_DIR, load_stores, write_json

RUNS = RESULTS / "runs" / "phase2"
BLIND = RESULTS / "blind"
EMBEDDING_FILE = RESULTS / "embeddings.json"
EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_PRICE_PER_TOKEN = 0.02 / 1_000_000
SEED = 20261224
MAX_PAIRS = 60
CRITERIA = ("구체성", "매장 상황 반영", "실행 가능성", "전략 간 다양성", "사실성")


def main_runs() -> dict[str, list[dict]]:
    """본 측정을 채운 구조만 고른다. 예비 측정에서 탈락한 구조는 실행 수가 모자라므로 빠진다."""
    groups = defaultdict(list)
    for run in load_runs(RUNS):
        groups[variant(run)].append(run)
    most = max(len(items) for items in groups.values())
    return {name: items for name, items in sorted(groups.items()) if len(items) == most}


def text_of(strategy: dict) -> str:
    return f"{strategy['title']}\n{strategy['final_reason']}"


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b)) / (math.hypot(*a) * math.hypot(*b))


def embed() -> None:
    from dotenv import load_dotenv
    from openai import OpenAI

    load_dotenv()
    client = OpenAI(timeout=60)
    budget = Budget(RESULTS / "cost-ledger.jsonl", "phase2")
    saved = json.loads(EMBEDDING_FILE.read_text(encoding="utf-8")) if EMBEDDING_FILE.exists() else {}
    for items in main_runs().values():
        for run in items:
            if run["run_id"] in saved or not run["final"]:
                continue
            texts = [text_of(s) for s in run["final"]]
            expected = sum(map(len, texts)) * 2 * EMBEDDING_PRICE_PER_TOKEN
            budget.reserve(expected)
            response = client.embeddings.create(model=EMBEDDING_MODEL, input=texts)
            tokens = response.usage.prompt_tokens
            budget.settle(expected, tokens * EMBEDDING_PRICE_PER_TOKEN,
                          {"run_id": run["run_id"], "stage": "embedding", "model": EMBEDDING_MODEL, "tokens": tokens})
            saved[run["run_id"]] = [d.embedding for d in response.data]
    write_json(EMBEDDING_FILE, saved)
    print(f"임베딩 {len(saved)}건, 누적 {budget.total:.5f}달러")


def similarities(run: dict, vectors: list) -> list[tuple[float, int, int]]:
    return [(cosine(vectors[i], vectors[j]), i, j) for i, j in combinations(range(len(run["final"])), 2)]


def make_blind() -> None:
    groups = main_runs()
    embeddings = json.loads(EMBEDDING_FILE.read_text(encoding="utf-8"))
    rng = random.Random(SEED)

    per_structure = MAX_PAIRS // len(groups)
    pairs = []
    for name, items in groups.items():
        scored = [(s, run, i, j) for run in items if run["final"]
                  for s, i, j in similarities(run, embeddings[run["run_id"]])]
        scored.sort(key=lambda x: -x[0])
        for s, run, i, j in scored[:per_structure]:
            pairs.append(({"structure": name, "run_id": run["run_id"], "similarity": s}, run["store"],
                          [{"title": run["final"][k]["title"], "reason": run["final"][k]["final_reason"]} for k in (i, j)]))
    rng.shuffle(pairs)

    bundles = []
    stores = {s["key"]: s["store"] for s in load_stores()}
    for key, store in stores.items():
        swot = json.loads((SWOT_DIR / f"{key}.json").read_text(encoding="utf-8"))["swot"]
        for name, items in groups.items():
            run = rng.choice([r for r in items if r["store"] == key])
            bundles.append(({"structure": name, "run_id": run["run_id"]}, key, store, swot,
                            [{k: s[k] for k in ("quadrant", "title", "tags", "final_reason")} for s in run["final"]]))
    # 매장 순서는 유지하고 매장 안에서만 순서를 섞는다. 같은 매장의 결과를 이어서 비교할 수 있다
    order = {key: i for i, key in enumerate(stores)}
    rng.shuffle(bundles)
    bundles.sort(key=lambda b: order[b[1]])

    key = {"pairs": {}, "bundles": {}}
    blind_pairs, blind_bundles = [], []
    for n, (answer, store, items) in enumerate(pairs, start=1):
        key["pairs"][f"P{n:02}"] = answer
        blind_pairs.append({"id": f"P{n:02}", "store": store, "a": items[0], "b": items[1]})
    for n, (answer, store_key, store, swot, strategies) in enumerate(bundles, start=1):
        key["bundles"][f"Q{n:02}"] = answer
        blind_bundles.append({"id": f"Q{n:02}", "store_key": store_key, "store": store, "swot": swot,
                              "strategies": strategies})
    write_json(BLIND / "pairs.json", blind_pairs)
    write_json(BLIND / "bundles.json", blind_bundles)
    write_json(BLIND / "answer-key.json", key)
    print(f"쌍 {len(blind_pairs)}개(구조마다 {per_structure}개), 묶음 {len(blind_bundles)}개")


def score() -> None:
    """judgments.json 형식: {"pairs": {"P01": {"duplicate": true, "note": ""}}, "bundles": {"Q01": {"scores": [5개], "note": ""}}}"""
    key = json.loads((BLIND / "answer-key.json").read_text(encoding="utf-8"))
    judged = json.loads((BLIND / "judgments.json").read_text(encoding="utf-8"))
    for kind in ("pairs", "bundles"):
        if missing := sorted(set(key[kind]) - set(judged[kind])):
            raise SystemExit(f"평가하지 않은 항목이 있다: {missing}")
    embeddings = json.loads(EMBEDDING_FILE.read_text(encoding="utf-8"))

    duplicates, quality, nearest = defaultdict(list), defaultdict(list), {}
    for pid, answer in key["pairs"].items():
        duplicates[answer["structure"]].append((answer["similarity"], judged["pairs"][pid]["duplicate"]))
    for qid, answer in key["bundles"].items():
        quality[answer["structure"]].append(judged["bundles"][qid]["scores"])
    for name, items in main_runs().items():
        values = []
        for run in items:
            sims = similarities(run, embeddings[run["run_id"]]) if run["final"] else []
            values += [max(s for s, i, j in sims if n in (i, j)) for n in range(len(run["final"]))]
        nearest[name] = mean(values)

    print("| 구조 | 중복 쌍 | 판정한 쌍 | 판정한 쌍의 최저 유사도 | 최근접 유사도 평균 | " + " | ".join(CRITERIA) + " | 품질 평균 |")
    print("|" + " --- |" * (6 + len(CRITERIA)))
    for name in sorted(quality):
        rows = quality[name]
        by_criterion = [mean(r[i] for r in rows) for i in range(len(CRITERIA))]
        flags = duplicates[name]
        print(f"| {name} | {sum(d for _, d in flags)} | {len(flags)} | {min(s for s, _ in flags):.3f} | {nearest[name]:.3f} | "
              + " | ".join(f"{v:.2f}" for v in by_criterion) + f" | {mean(by_criterion):.2f} |")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    {"embed": embed, "make-blind": make_blind, "score": score}[sys.argv[1]]()
