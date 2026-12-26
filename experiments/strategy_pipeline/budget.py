"""호출 비용을 계산하고, 상한을 넘기 전에 호출을 막는다.

누적 비용은 원장 파일(cost-ledger.jsonl)에 호출마다 한 줄씩 추가하므로 스크립트를 다시 실행해도 이어진다.
"""

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

TOTAL_LIMIT_USD = 3.0
PHASE_LIMITS_USD = {"phase1": 0.1, "phase2": 1.5}


@dataclass(frozen=True)
class Price:
    """100만 토큰당 달러 요금이다."""

    input: float
    cached_input: float
    cache_write: float
    output: float


# https://developers.openai.com/api/docs/pricing 의 Standard 요금이다(2026-12-24 확인)
PRICES = {
    "gpt-6-luna": Price(0.10, 0.01, 0.125, 0.50),
    "gpt-6.1-terra": Price(1.00, 0.05, 1.25, 5.00),
    "gpt-6.2-sol": Price(2.00, 0.10, 2.50, 10.00),
}


class BudgetExceeded(RuntimeError):
    """다음 호출의 예상 비용을 더하면 상한을 넘는다."""


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0


def usage_from_response(token_usage: dict) -> Usage:
    """Chat Completions 응답의 usage를 읽는다. reasoning_tokens는 output_tokens에 이미 포함된 값이다."""
    prompt = token_usage.get("prompt_tokens_details") or {}
    completion = token_usage.get("completion_tokens_details") or {}
    return Usage(
        input_tokens=token_usage["prompt_tokens"],
        cached_input_tokens=prompt.get("cached_tokens") or 0,
        cache_write_tokens=prompt.get("cache_write_tokens") or 0,
        output_tokens=token_usage["completion_tokens"],
        reasoning_tokens=completion.get("reasoning_tokens") or 0,
    )


def cost_usd(model: str, usage: Usage) -> float:
    price = PRICES[model]
    plain = usage.input_tokens - usage.cached_input_tokens - usage.cache_write_tokens
    return (
        plain * price.input
        + usage.cached_input_tokens * price.cached_input
        + usage.cache_write_tokens * price.cache_write
        + usage.output_tokens * price.output
    ) / 1_000_000


def worst_case_usd(model: str, input_chars: int, max_output_tokens: int) -> float:
    """호출 전 예상 비용이다. 글자마다 토큰 1개로 세고 캐시 할인을 빼서 실제보다 크게 잡는다."""
    price = PRICES[model]
    return (input_chars * price.cache_write + max_output_tokens * price.output) / 1_000_000


class Budget:
    def __init__(self, ledger: Path, phase: str, phase_limits=None, total_limit: float = TOTAL_LIMIT_USD):
        self.ledger = ledger
        self.phase = phase
        self.phase_limit = (phase_limits or PHASE_LIMITS_USD)[phase]
        self.total_limit = total_limit
        self.reserved = 0.0
        self.total = 0.0
        self.phase_total = 0.0
        if ledger.exists():
            for line in ledger.read_text(encoding="utf-8").splitlines():
                entry = json.loads(line)
                self.total += entry["cost_usd"]
                if entry["phase"] == phase:
                    self.phase_total += entry["cost_usd"]

    def check(self, expected: float) -> None:
        """expected를 더해 상한을 넘으면 BudgetExceeded를 던진다. 진행 중인 병렬 호출의 예약분도 더한다."""
        pending = self.reserved + expected
        if self.total + pending > self.total_limit:
            raise BudgetExceeded(f"전체 상한 {self.total_limit}달러를 넘는다(누적 {self.total:.4f}, 예정 {pending:.4f})")
        if self.phase_total + pending > self.phase_limit:
            raise BudgetExceeded(
                f"{self.phase} 상한 {self.phase_limit}달러를 넘는다(누적 {self.phase_total:.4f}, 예정 {pending:.4f})"
            )

    def reserve(self, expected: float) -> None:
        self.check(expected)
        self.reserved += expected

    def settle(self, expected: float, actual: float, entry: dict) -> None:
        """예약을 풀고 실제 비용을 원장에 남긴다."""
        self.reserved -= expected
        self.total += actual
        self.phase_total += actual
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        line = {"at": datetime.now().astimezone().isoformat(), "phase": self.phase, **entry, "cost_usd": actual}
        with self.ledger.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
