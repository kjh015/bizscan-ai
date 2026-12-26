# 실행 전략 구조 비교 실험

실행 전략 단계의 순차 LLM 호출을 다른 구조로 바꿨을 때 시간, 중복, 품질, 비용이 어떻게 달라지는지 측정한다. 이 결과로 앱에는 B를 적용했다(`ACTION_PLAN_MODE=paired`). 콜백과 벡터 적재는 하지 않고, `app/`의 코드는 고치지 않는다.

## 구조

| 구조 | 방식 | 연속 호출 | 전체 호출 |
| --- | --- | --- | --- |
| A | 실험 당시의 앱과 같다. SO → ST → WO → WT를 순차로 처리하고 앞에서 선정한 제목을 전달한다 | 12 | 12 |
| B | SO·WT를 병렬로 처리한 뒤, 선정한 제목 4개를 전달해 ST·WO를 병렬로 처리한다 | 6 | 12 |
| C | 방향 24개를 먼저 나누고 조합 4개를 병렬로 처리한다 | 4 | 13 |
| D | C와 같고, 방향을 나누는 호출만 상위 모델을 쓴다 | 4 | 13 |

- C와 D는 방향의 개수와 제목이 겹치는지를 검사한다. 실패하면 한 번 더 호출하고, 다시 실패하면 A로 처리한 뒤 미완성으로 기록한다.
- 제목 검사는 글자 2개 묶음이 70% 이상 같은 제목만 잡는다. 표현이 다르고 뜻만 같은 중복은 잡지 못한다.
- 개수, ID, 제목이 어긋나면 `issues`에 기록한다. A와 B는 실험 당시의 앱처럼 그대로 진행한다. C와 D는 후보의 ID와 제목을 방향의 값으로 되돌린다.

## 조건

- 기본 모델은 `gpt-6-luna`(추론 끔, temperature 0.3)다. 실험 당시 앱이 쓰던 `gpt-4o-mini`는 2027-01-14에 종료되어, 앱도 같은 모델로 바꿨다.
- 타임아웃은 HTTP 시도마다 60초, 재시도는 라이브러리 기본값이다. 재시도 횟수는 `http_attempts`로 기록한다.
- 매장마다 구조의 실행 순서를 시드로 섞고, 한 번에 한 실행만 한다.

## 고정 입력

`inputs/stores.json`의 매장은 성동구에 실제로 있는 매장이다. **공개 저장소이므로 상호, 상세 주소, 출처 링크는 가렸다. 요약과 SWOT은 실제 상호와 주소로 만들었다.** 실행 전략 실험(`run`)은 저장된 SWOT만 입력으로 쓰므로 영향을 받지 않는다. 다만 가린 값으로 `fetch-summary`나 `make-swot`을 다시 실행하면 같은 입력이 나오지 않는다. 상호와 주소는 공공데이터와 대조했고, 메뉴와 가격대는 공개 페이지에서 확인했다. **타깃 고객, 고민, 태그는 매장이 밝힌 내용이 아니라 실험을 위해 정한 값이다**(`assumed`).

## 실행

저장소 루트에서 실행한다.

```powershell
uv run python -m experiments.strategy_pipeline.run fetch-summary
uv run python -m experiments.strategy_pipeline.run make-swot --phase phase1
uv run python -m experiments.strategy_pipeline.run run --phase phase1 --stores cafe --dry-run
uv run python -m experiments.strategy_pipeline.run run --phase phase1 --stores cafe
uv run python -m experiments.strategy_pipeline.analyze phase1
```

- `fetch-summary`는 로컬 백엔드가 필요하다. 이미 저장한 입력은 다시 만들지 않는다.
- `--dry-run`은 OpenAI를 호출하지 않고 `results/dry-run/`에 저장한다.
- 이미 끝난 실행은 건너뛴다. 오류로 끝난 실행도 결과이므로 다시 호출하지 않는다.
- D의 모델은 `--d-models gpt-6.1-terra@low gpt-6.2-sol@low`처럼 `모델@추론강도`로 정한다.

## 중복·품질 평가

구조 이름을 가린 채 평가하고, 평가를 모두 마친 뒤 정답표와 합친다. 2단계 실행 결과가 있어야 한다.

```powershell
uv run python -m experiments.strategy_pipeline.evaluate embed
uv run python -m experiments.strategy_pipeline.evaluate make-blind
uv run python -m experiments.strategy_pipeline.evaluate score
```

- `embed`는 OpenAI 임베딩을 호출하고 비용을 원장에 적는다. 이미 저장한 실행은 건너뛴다.
- `make-blind`는 `results/blind/`에 쌍 60개(`pairs.json`), 묶음 20개(`bundles.json`), 정답표(`answer-key.json`)를 만든다. 쌍은 구조마다 유사도가 높은 순서로 15개씩 고른다. 정답표는 평가를 마칠 때까지 열지 않는다.
- 평가 결과는 `results/blind/judgments.json`에 적는다. 형식은 `evaluate.py`의 `score` 설명에 있다. 빠진 항목이 있으면 `score`가 실패한다.

## 비용 차단

호출마다 실제 토큰으로 계산한 비용을 `results/cost-ledger.jsonl`에 추가한다. 호출 전에 예상 비용을 예약하고, 전체 3.0달러, 1단계 0.1달러, 2단계 1.5달러를 넘으면 호출하지 않는다. 보낸 뒤 응답을 받지 못한 호출은 예약한 금액을 모두 쓴 것으로 적는다.
