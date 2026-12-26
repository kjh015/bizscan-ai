"""실험 실행 진입점이다. 저장소 루트에서 `uv run python -m experiments.strategy_pipeline.run <명령>`으로 실행한다."""

import argparse
import asyncio
import json
import os
import random
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).parent
STORES_FILE = ROOT / "inputs" / "stores.json"
SUMMARY_DIR = ROOT / "inputs" / "summaries"
SWOT_DIR = ROOT / "inputs" / "swots"
RESULTS = ROOT / "results"


def load_stores(keys: list[str] | None = None) -> list[dict]:
    stores = json.loads(STORES_FILE.read_text(encoding="utf-8"))
    unknown = set(keys or []) - {s["key"] for s in stores}
    if unknown:
        raise SystemExit(f"없는 매장이다: {sorted(unknown)}")
    return [s for s in stores if not keys or s["key"] in keys]


def write_json(path: Path, data) -> None:
    """쓰다가 멈춰도 반쪽 파일이 남지 않도록 임시 파일에 쓴 뒤 이름을 바꾼다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def flatten(error: BaseException) -> list[BaseException]:
    if isinstance(error, BaseExceptionGroup):
        return [leaf for e in error.exceptions for leaf in flatten(e)]
    return [error]


async def fetch_summaries(args) -> None:
    """로컬 백엔드의 상권 요약 API를 호출해 응답을 그대로 저장한다."""
    # 저장소의 .env보다 먼저 적용해 로컬 백엔드만 호출한다
    os.environ["BASE_URL"] = args.base_url
    from app.schemas.analysis_schema import SummaryRequest
    from app.services.analysis_service import generate_keyword
    from app.utils.client_manager import HttpClientManager
    from app.utils.http_utils import get_summary_data

    await HttpClientManager.start()
    try:
        for item in load_stores(args.stores):
            path, store = SUMMARY_DIR / f"{item['key']}.json", item["store"]
            if path.exists():
                print(f"건너뜀(이미 있음): {path.name}")
                continue
            request = SummaryRequest(
                address=store["address"], category=store["category"], storeName=store["name"],
                keyword=generate_keyword(store["address"], store["signature"]),
            )
            summary = await get_summary_data(request)
            write_json(path, {
                "fetched_at": datetime.now().astimezone().isoformat(),
                "request": request.model_dump(), "summary": summary.model_dump(),
            })
            print(f"저장: {path.name} {summary.model_dump()}")
    finally:
        await HttpClientManager.stop()


def make_client(args, run_id: str):
    from experiments.strategy_pipeline.budget import Budget
    from experiments.strategy_pipeline.fake import FakeLlmClient
    from experiments.strategy_pipeline.llm import LlmClient

    base = RESULTS / "dry-run" if args.dry_run else RESULTS
    budget = Budget(base / "cost-ledger.jsonl", args.phase)
    return (FakeLlmClient if args.dry_run else LlmClient)(budget, run_id)


async def make_swots(args) -> None:
    """저장한 요약으로 매장마다 SWOT 체인을 1회 호출한다. 앱과 같은 프롬프트와 입력 형식을 쓴다."""
    from app.core.prompt_templates.swot_templates import get_swot_prompt
    from app.schemas.analysis_schema import StoreInfo, SummaryResponse
    from app.schemas.swot_schema import SWOTResponse

    out_dir = RESULTS / "dry-run" / "swots" if args.dry_run else SWOT_DIR
    for item in load_stores(args.stores):
        path = out_dir / f"{item['key']}.json"
        if path.exists():
            print(f"건너뜀(이미 있음): {path.name}")
            continue
        saved = json.loads((SUMMARY_DIR / f"{item['key']}.json").read_text(encoding="utf-8"))
        variables = {
            "store_info": StoreInfo(**item["store"]).model_dump(mode="json"),
            "market_data": SummaryResponse(**saved["summary"]).model_dump(mode="json"),
        }
        client = make_client(args, f"swot__{item['key']}")
        try:
            swot = await client.call("swot", None, get_swot_prompt(), SWOTResponse, variables)
        finally:
            await client.aclose()
        call = client.recorder.calls[0]
        write_json(path, {
            "created_at": datetime.now().astimezone().isoformat(), "model": call["model"],
            "response_model": call["response_model"], "swot": swot.model_dump(),
        })
        print(f"저장: {path.name} {call['duration_s']}초 {call['cost_usd']:.6f}달러")


async def execute(client, swot, structure: str, model, meta: dict) -> dict:
    """실행 1회의 결과를 만든다. 실패도 결과로 남기고, 예산 초과만 밖으로 던진다."""
    from experiments.strategy_pipeline.budget import BudgetExceeded
    from experiments.strategy_pipeline.structures import run_structure

    started_at, started = datetime.now().astimezone().isoformat(), time.perf_counter()
    final, errors = [], []
    try:
        final = await run_structure(client, swot, structure, model)
    except Exception as e:
        errors = flatten(e)
        for leaf in errors:
            if isinstance(leaf, BudgetExceeded):
                raise leaf
    duration = time.perf_counter() - started
    rec = client.recorder
    calls = [{**c, "started_offset": round(c["started_offset"] - started, 3)} for c in rec.calls]
    per_quadrant = {q: sum(f["quadrant"] == q for f in final) for q in ("SO", "ST", "WO", "WT")}
    return {
        **meta, "started_at": started_at, "duration_s": round(duration, 3),
        "complete": all(n == 2 for n in per_quadrant.values()) and not rec.fell_back_to_a,
        "errors": [f"{type(e).__name__}: {e}" for e in errors],
        "issues": rec.issues, "direction_retries": rec.direction_retries, "fell_back_to_a": rec.fell_back_to_a,
        "http_retries": sum(max(0, c["http_attempts"] - 1) for c in calls),
        "cost_usd": sum(c["cost_usd"] for c in calls),
        "calls": calls, "directions": rec.directions, "candidates": rec.candidates,
        "evaluations": rec.evaluations, "final": final,
    }


async def run_experiment(args) -> None:
    from app.schemas.swot_schema import SWOTResponse
    from experiments.strategy_pipeline.budget import BudgetExceeded
    from experiments.strategy_pipeline.fake import fake_swot
    from experiments.strategy_pipeline.llm import BASE_MODEL, ModelSpec

    variants = []
    for s in args.structures:
        if s == "D":
            for text in args.d_models:
                name, _, effort = text.partition("@")
                variants.append(("D", ModelSpec(name, effort or "none")))
        else:
            variants.append((s, BASE_MODEL))
    # 매장과 반복마다 구조의 순서를 섞는다. 시드에 매장과 반복 번호를 넣어 이어서 실행해도 순서가 같다
    plan = []
    for rep in range(1, args.reps + 1):
        for item in load_stores(args.stores):
            order = list(variants)
            random.Random(f"{args.seed}:{item['key']}:{rep}").shuffle(order)
            plan += [(item["key"], rep, s, m) for s, m in order]

    base = RESULTS / "dry-run" if args.dry_run else RESULTS
    for store, rep, structure, model in plan:
        run_id = f"{structure}-{model.label}__{store}__r{rep}"
        path = base / "runs" / args.phase / f"{run_id}.json"
        if path.exists():
            print(f"건너뜀(이미 있음): {run_id}")
            continue
        if args.dry_run:
            swot = fake_swot()
        else:
            saved = json.loads((SWOT_DIR / f"{store}.json").read_text(encoding="utf-8"))
            swot = SWOTResponse(**saved["swot"])
        client = make_client(args, run_id)
        meta = {"run_id": run_id, "structure": structure, "direction_model": model.label if structure in "CD" else None,
                "base_model": BASE_MODEL.label, "store": store, "rep": rep, "seed": args.seed}
        try:
            result = await execute(client, swot, structure, model, meta)
        except BudgetExceeded as e:
            raise SystemExit(f"중단: {run_id}을 끝내지 못했다. {e}")
        finally:
            await client.aclose()
        write_json(path, result)
        state = "완료" if result["complete"] else "미완성"
        print(f"{state}: {run_id} {result['duration_s']:.1f}초 {result['cost_usd']:.5f}달러 "
              f"호출 {len(result['calls'])}회 기록할 문제 {len(result['issues'])}건 오류 {result['errors']}", flush=True)
        print(f"  누적 {client.budget.total:.5f}달러 / {args.phase} {client.budget.phase_total:.5f}달러", flush=True)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)

    fetch = commands.add_parser("fetch-summary", help="상권 요약을 저장한다")
    fetch.add_argument("--base-url", default="http://localhost:8080")
    fetch.add_argument("--stores", nargs="*")

    for name in ("make-swot", "run"):
        sub = commands.add_parser(name)
        sub.add_argument("--phase", choices=["phase1", "phase2"], required=True)
        sub.add_argument("--stores", nargs="*")
        sub.add_argument("--dry-run", action="store_true", help="OpenAI를 호출하지 않는다")
        if name == "run":
            sub.add_argument("--structures", nargs="+", choices=list("ABCD"), default=list("ABCD"))
            sub.add_argument("--d-models", nargs="+", default=["gpt-6.1-terra@low"], help="모델@추론강도")
            sub.add_argument("--reps", type=int, default=1)
            sub.add_argument("--seed", type=int, default=20261224)

    args = parser.parse_args()
    if args.command != "fetch-summary" and not args.dry_run:
        from dotenv import load_dotenv
        load_dotenv()
        if not os.getenv("OPENAI_API_KEY"):
            raise SystemExit("OPENAI_API_KEY가 없다")
    asyncio.run({"fetch-summary": fetch_summaries, "make-swot": make_swots, "run": run_experiment}[args.command](args))


if __name__ == "__main__":
    main()
