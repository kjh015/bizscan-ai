# 🔎 BizScan
**공공데이터 + AI로 완성하는 소상공인 맞춤형 비즈니스 컨설팅 웹 서비스, 비즈스캔**
<br><br>
  
2025.12.28 ~ 2026.02.20
<br><br>

[![Project Link](https://img.shields.io/badge/🌐%20Project%20Site-bizscan-000000?style=for-the-badge&logo=vercel&logoColor=white)](https://bizscan-web.vercel.app/)
<br><br>


### 💡 프로젝트 요약
**서비스 개요**
> BizScan은 공공 상권 데이터를 AI가 분석하여  
소상공인에게 **즉시 실행 가능한 전략(Action Plan)** 을 제공하는  
실행 중심 비즈니스 컨설팅 웹 서비스입니다.

> 기존 상권 분석 서비스가 “데이터 시각화”에 그쳤다면, BizScan은 **데이터 → 인사이트 → 실행 전략**까지 연결합니다.

**문제 정의**  
> 상권 데이터는 많지만,
소상공인이 실제로 무엇을 해야 하는지에 대한 구체적인 전략은 부족합니다.

**BizScan의 Solution**
> **데이터 → 인사이트 → 실행 전략(Action Plan)**  

> BizScan은 분석에서 그치지 않고
실행까지 이어지는 **AI 상권 컨설턴트**를 목표로 합니다.

<br><br>

### 🚀 Service Goals

#### [1] AI 상권 스캐너
> 공공데이터와 지역 정보를 자동 수집 및 분석하여 가게 현황을 한눈에 제공

#### [2] 실행형 AI 리포트 
> SWOT 기반 분석 + 구체적인 실행 전략 제시

#### [3] 소상공인의 성장 루트 설계
> 실행 → 기록 → 성과 확인 → 재분석  
지속 가능한 비즈니스 개선 구조

<br><br>

## Backend Overview
> BizScan Backend는 Spring Boot 기반 백엔드 서버와 FastAPI 기반 AI 서버로 구성됩니다.

### Backend Core Features
```
🔐 JWT 기반 인증
🏪 매장 정보 CRUD
📊 상권 데이터 수집 및 저장 (RDB + VectorDB)
🤖 AI SWOT 리포트 및 실행 전략 생성
📈 실행 관리 및 성과 추적
🚀 Docker 기반 CI/CD 자동 배포
```

### Infrastructure & DevOps
```
• CI/CD 파이프라인 최적화 (GitHub Actions + Self-hosted Runner)
• Prometheus + Grafana 기반 모니터링 시스템 구축
• Redis 캐시 도입 (JWT Refresh Token 관리 및 조회 성능 개선)
• Nginx 기반 HTTPS 도메인 연결 및 SSL 적용
• Docker 기반 컨테이너 환경 구성
```
<br><br>

## System Architecture
<img width="1010" height="795" alt="최최종 인프라 구성도" src="https://github.com/user-attachments/assets/60fe8559-561e-4c85-ad7b-4aa0c491d97c" />
<br><br>


## ERD
<img width="1000" alt="image" src="https://github.com/user-attachments/assets/dfc8b9bc-5618-41fa-866d-395519d2cfe2" />
<br><br>

## 🛠️ After Project: 비동기 분석 흐름 개선
> 팀 프로젝트 종료 후, 직접 구현한 분석 흐름을 다시 점검하며 정합성·보안·응답성 문제를 발견하고 개선했습니다.

AI 분석 요청부터 단계별 콜백, 상태 폴링으로 이어지는 비동기 처리 흐름을 개선 대상으로 삼았습니다.

이 저장소에는 LLM 호출 구조 개선과 서버 간 요청 보안 등 AI 서버 쪽 개선 내용을 정리했습니다. 트랜잭션과 외부 API 호출 분리, 콜백 멱등성 보장, 폴링 간격 재산정 등 백엔드 서버 쪽 개선은 [bizscan-be README](https://github.com/kjh015/bizscan-be)에 정리했습니다.

### 분석 흐름

<img width="1000" alt="분석 요청 흐름" src="https://raw.githubusercontent.com/kjh015/bizscan-be/main/docs/images/%EB%B6%84%EC%84%9D%EC%9A%94%EC%B2%AD%ED%9D%90%EB%A6%84_%EC%84%A4%EA%B3%84%EC%9D%98%EB%8F%84.png" />

- **분석 요청(①·②)**: 백엔드 서버가 분석 요청을 저장하고 AI 서버에 분석을 요청합니다.
- **단계별 콜백(③~⑤)**: AI 서버는 분석을 4단계로 진행하며 각 단계가 완료될 때마다 백엔드 서버에 콜백을 전송합니다. 응답을 받지 못하면 최대 3회까지 시도합니다. 분석이 끝날 때까지 HTTP 연결을 유지하지 않도록 접수 응답과 결과 전달을 분리했습니다.
- **상태 폴링(⑥)**: 프론트엔드는 분석 상태 API를 주기적으로 호출합니다. 백엔드 서버는 현재 상태에 따라 다음 폴링까지의 대기 시간(`pollingTime`)을 응답에 포함합니다.

---

### 1. LLM 호출 구조 개선

> **설계 문서**: [실행 전략 생성의 LLM 호출 구조 변경](docs/design/05-LLM호출구조개선.md)

**문제**

분석 결과를 받기까지 1분 30초 이상 걸렸습니다. 실행 전략 생성이 전체 분석 시간의 약 77%를 차지했는데, 전략이 중복되지 않도록 SWOT 조합(SO·ST·WO·WT)을 하나씩 처리하느라 LLM을 12번 순차적으로 호출하고 있었습니다.

**해결**

<img width="1000" alt="LLM 분석 파이프라인" src="docs/images/LLM파이프라인_개선.png" />

- **호출 구조 개선:** SWOT 요소를 공유하지 않는 SO·WT를 먼저 병렬로 처리하고, 선정한 전략을 다음 단계의 ST·WO에 전달합니다. 중복 방지 방식을 유지하면서 순차 호출을 12회에서 6회로 줄였습니다.
- **모델 교체:** 지원 종료가 예정된 `gpt-4o-mini`를 `gpt-6-luna`로 교체했습니다.
- **응답 검증:** 생성된 전략의 개수와 ID를 코드로 검증하고, 응답이 유효하지 않으면 한 번 더 호출합니다. 병렬 호출 중 하나가 최종 실패하면 나머지 호출도 취소합니다.

**결과**

전체 분석 시간 p50이 98.6초에서 44.3초로 55% 줄었습니다. 모델 교체로 68.6초까지, 호출 구조 개선으로 44.3초까지 단축했습니다.

---

### 2. 서버 간 요청 보안 강화

> **설계 문서**: [서버 간 요청 서명과 재전송 차단](https://github.com/kjh015/bizscan-be/blob/main/docs/design/03-%EC%84%9C%EB%B2%84%EA%B0%84%EC%9A%94%EC%B2%AD%EC%84%9C%EB%AA%85.md)

**문제**

- **인증 부재:** AI 서버의 분석 API와 벡터 API에 인증이 없어 외부에서 임의로 분석을 요청하거나 벡터 DB에 데이터를 적재할 수 있었습니다. 백엔드 서버의 콜백 API와 요약 API도 마찬가지여서 외부에서 분석 결과를 변경하거나 분석을 실패 상태로 전환할 수 있었습니다.
- **검증되지 않은 콜백 주소:** AI 서버는 분석 요청 본문에 포함된 콜백 URL로 직접 POST 요청을 전송합니다. URL을 검증하지 않아 임의의 외부 주소로 요청을 보내게 만드는 SSRF 취약점이 있었습니다.
- **제한 없는 본문 크기:** FastAPI는 서명 검증 의존성을 실행하기 전에 요청 본문을 먼저 읽습니다. 서명이 없는 요청이라도 대용량 본문을 보내면 전체 본문이 메모리에 적재됐습니다.

**해결**

- **요청 서명과 재전송 방지:** 백엔드 서버와 AI 서버 사이의 요청에 HMAC-SHA256 기반 서명을 적용했습니다. 요청을 수신한 서버는 서명과 재전송 여부를 검증하고 검증에 성공한 요청만 처리합니다.
- **콜백 주소 제한:** 콜백 요청을 허용할 백엔드 서버의 Origin을 `ALLOWED_CALLBACK_ORIGINS` 환경 변수로 관리합니다. 콜백 URL 4개 중 하나라도 허용 목록에 없는 Origin을 가리키면, 서명이 유효하더라도 HTTP 422(`INTERNAL422_1`)를 반환합니다. Origin은 호스트와 스킴을 소문자로 통일하고 기본 포트를 정규화한 뒤 비교합니다.
- **본문 크기 제한:** 서명 검증보다 먼저 실행되는 미들웨어에서 본문 크기를 제한하고, 초과하면 HTTP 413을 반환합니다. `Content-Length`가 있으면 본문을 읽지 않고 거부하고, 없으면 읽으면서 누적 크기를 확인해 초과하는 즉시 거부합니다. 최대 크기는 `INTERNAL_API_MAX_BODY_BYTES` 환경 변수로 설정하며 기본값은 1MB입니다.
- **Nonce 기록 비용 개선:** 부하 테스트에서 Nonce 기록 비용이 누적 기록 수에 비례해 증가하는 현상을 발견했습니다. 요청마다 전체 기록을 순회하며 만료된 항목을 정리한 것이 원인이었습니다. 보관 시간이 모두 같아 먼저 기록된 Nonce가 먼저 만료되므로, `OrderedDict`로 기록 순서를 유지하고 가장 오래된 항목부터 만료된 것만 제거하도록 변경했습니다. 누적 기록 6만 건 기준 기록 1회 비용이 약 4.8ms에서 0.3µs로 줄었습니다.

#### 서명 적용 범위

| 요청 방향 | 서명 주체 | 서명 검증 대상 API |
| --- | --- | --- |
| AI 서버 → 백엔드 서버 | 콜백 전송·요약 조회 요청, Mock AI(Secret 설정 시) | `/api/analysis/callback/**`, `GET /api/swot/summary` |
| 백엔드 서버 → AI 서버 | AI 분석·벡터 API 호출 클라이언트(공통 인터셉터에서 서명) | `POST /api/analysis`, `/api/vector/**`(`/health` 제외) |

#### 서명 규격

서명 규격은 백엔드 서버와 AI 서버에서 동일하게 구현하고 두 저장소의 README에 같은 내용으로 명시했습니다.

```text
X-Bizscan-Timestamp: <epoch seconds>
X-Bizscan-Nonce: <16바이트 난수, 소문자 16진수 32자>
X-Bizscan-Signature: v1=<hex(HMAC-SHA256(secret, canonical))>

canonical = "<timestamp>\n<nonce>\n<METHOD>\n<path>\n<정렬한 query>\n<hex(SHA-256(본문 바이트))>"
```

각 구성 요소는 다음과 같이 정규화합니다.

- **Path**: Query String을 제외한 원본 경로를 URL 인코딩 변경 없이 사용합니다. HTTP 메서드와 경로를 서명에 포함해 다른 API에 기존 서명을 재사용할 수 없도록 했습니다.
- **Query String**: 이름과 값을 디코딩(`+`는 공백)한 뒤 UTF-8 기준 RFC 3986 규칙으로 다시 인코딩합니다. 영문 대소문자, 숫자, `-`, `.`, `_`, `~`만 유지하고 나머지는 대문자 `%XX`로 인코딩합니다. 이후 `(이름, 값)` 순으로 정렬해 `이름=값` 형태로 연결합니다. Query String이 없으면 빈 문자열을 사용합니다.
- **Body**: 실제 전송되는 본문 바이트의 SHA-256 해시를 사용합니다. 본문이 없는 경우 빈 바이트 배열의 해시를 사용합니다.
- **Nonce**: 요청마다 새로운 난수를 생성합니다. 재시도 요청에서도 Nonce를 새로 발급하며, 서명에 포함해 요청의 재전송 여부를 식별합니다.

백엔드 서버와 AI 서버의 서명 테스트에 동일한 테스트 벡터를 적용해 두 구현의 서명 결과가 일치하는지 검증했습니다.

#### 서명 검증 절차

요청을 수신한 서버는 다음 순서로 검증합니다.

1. 서명 관련 필수 헤더가 모두 존재하는지 확인합니다.
2. Timestamp가 현재 시각 기준 ±300초 이내인지 확인합니다.
3. Nonce가 소문자 16진수 32자 형식인지 확인합니다.
4. 수신한 서명과 직접 계산한 서명을 상수 시간 비교(Constant-time Comparison)로 검증합니다.
5. Nonce를 기록하면서 이미 처리한 Nonce인지 판정합니다.

모든 검증을 통과해야 요청을 처리하며, 하나라도 실패하면 HTTP 401을 반환합니다.

Nonce는 600초 동안 보관합니다.

- 백엔드 서버: Redis `SET NX EX 600`을 사용하며, 키 형식은 `internal:nonce:<nonce>`입니다.
- AI 서버: 프로세스 메모리에 저장합니다. 워커를 여러 개 실행하면 워커마다 Nonce 기록을 따로 관리합니다.

`/health`를 제외한 모든 API에 서명 검증을 적용했습니다. 새 API에 서명 검증이 빠지면 라우트 점검 테스트가 실패하도록 해 검증 누락을 방지했습니다.

#### 에러 응답

서명 검증 및 요청 본문 크기 제한과 관련된 에러는 백엔드 서버와 동일한 에러 코드 및 메시지를 사용하도록 통일했습니다.

| 에러 코드 | HTTP 상태 | 발생 조건 |
| --- | --- | --- |
| `INTERNAL401_1` | 401 | 필수 헤더 누락 |
| `INTERNAL401_2` | 401 | Timestamp 허용 범위 초과 |
| `INTERNAL401_3` | 401 | 서명 불일치 (Timestamp·Nonce 형식 오류, 잘못된 Query String 인코딩 포함) |
| `INTERNAL401_4` | 401 | 재전송 요청 (이미 처리한 Nonce 사용) |
| `INTERNAL413_1` | 413 | 요청 본문 크기 제한 초과 |
| `INTERNAL422_1` | 422 | 허용 목록에 없는 콜백 URL Origin (AI 서버 전용) |
| `COMMON422_1` | 422 | 그 밖의 요청 본문 검증 실패 |
| `COMMON500_1` | 500 | 처리되지 않은 예외 발생 |
- **422 응답:** `result`에는 오류가 발생한 필드의 위치(예: `["body.name"]`)만 포함하고, 요청에 담긴 실제 입력값은 반환하지 않습니다.
- **500 응답:** 고정된 에러 메시지만 반환하고 구체적인 예외 내용은 서버 로그에만 기록합니다.
- **기타 HTTP 예외:** 별도로 에러 코드를 지정하지 않은 `HTTPException`은 `COMMON{HTTP 상태 코드}` 형식의 에러 코드로 응답합니다.
- **로그:** 요청 거부 사유와 요청 경로만 기록하도록 해 불필요한 정보 노출을 방지했습니다.

---

### 📊 개선 결과

| 측정 지표 | 개선 전 | 개선 후 |
| --- | --- | --- |
| 전체 분석 시간 p50 | 98.6초 | 44.3초 |
| 실행 전략 생성 시간 p50 | 76.1초 | 25.5초 |
| Nonce 기록 1회 비용 (누적 6만 건) | 4.8ms | 0.3µs |
| 서명 검증 비용 (요청당) | - | 약 0.05ms |

위조·변조·재전송 요청 차단, 콜백 처리 정합성, 폴링 효과 등 전체 테스트 결과와 측정 환경은 [bizscan-be README](https://github.com/kjh015/bizscan-be)에 정리했습니다.

---

### 로컬 실행 설정

로컬 환경에서는 저장소에 커밋하지 않는 `.env` 파일에 다음 환경 변수를 설정해야 합니다.

필수 환경 변수가 누락되거나 설정값의 형식이 올바르지 않으면 애플리케이션이 기동되지 않습니다.

```
# 백엔드 서버의 INTERNAL_API_SECRET과 동일한 값 (32바이트 이상)
INTERNAL_API_SECRET=

# 콜백 요청을 허용할 백엔드 서버의 Origin
# 여러 주소는 쉼표(,)로 구분
ALLOWED_CALLBACK_ORIGINS=http://localhost:8080
```

- **`INTERNAL_API_SECRET` (필수):** 서명 검증에 사용하는 비밀키입니다. 32바이트 이상의 임의 문자열을 설정하며 백엔드 서버와 동일한 값을 사용해야 합니다.
- **`ALLOWED_CALLBACK_ORIGINS` (필수):** 콜백 요청을 허용할 백엔드 서버의 Origin입니다. `scheme://host:port` 형식으로 설정하며 여러 Origin을 지정할 수 있습니다.
- **`INTERNAL_API_MAX_BODY_BYTES` (선택):** 요청 본문의 최대 허용 크기입니다. 기본값은 1MB이며 양의 정수만 설정할 수 있습니다.
- **`ACTION_PLAN_MODE` (선택):** 실행 전략을 만드는 순서입니다. 기본값 `paired`는 SWOT 조합을 둘씩 병렬로 처리하고, `sequential`은 하나씩 차례로 처리합니다. 다른 값을 설정하면 기동되지 않습니다.

설정이 완료되면 다음 명령어로 테스트를 실행할 수 있습니다.

```bash
uv run pytest
```

<br><br>



### Contributors

> 공공 상권 데이터를 기반으로 AI 분석 시스템을 설계하고,  
> 실행 가능한 비즈니스 전략을 제공하는 BizScan 팀입니다.



| PM | Design |
|:---:|:---:|
| [최근영](https://github.com/rmsdud7763) | [이연수](https://github.com/이연수) |
| <img src="https://avatars.githubusercontent.com/rmsdud7763" width="150" /> | <img src="https://github.githubassets.com/images/spinners/transparent.gif" width="150" /> |



| FE Developer | FE Developer | FE Developer |
|:---:|:---:|:---:|
| [김도형](https://github.com/dohyung001) | [박하은](https://github.com/prkhaeun) | [백수민](https://github.com/suminn01) |
| <img src="https://avatars.githubusercontent.com/dohyung001" width="150" /> | <img src="https://avatars.githubusercontent.com/prkhaeun" width="150" /> | <img src="https://avatars.githubusercontent.com/suminn01" width="150" /> |



| BE Developer | BE Developer | BE Developer | BE Developer | BE Developer |
|:---:|:---:|:---:|:---:|:---:|
| [김종혁](https://github.com/kjh015) | [신채린](https://github.com/shinchaerin79) | [김가빈](https://github.com/gcongK) | [편선아](https://github.com/Seona12) | [윤수정](https://github.com/Yoonssu) |
| <img src="https://avatars.githubusercontent.com/kjh015" width="150" /> | <img src="https://avatars.githubusercontent.com/shinchaerin79" width="150" /> | <img src="https://avatars.githubusercontent.com/gcongK" width="150" /> | <img src="https://avatars.githubusercontent.com/Seona12" width="150" /> | <img src="https://avatars.githubusercontent.com/Yoonssu" width="150" /> |

<br><br>


## Stacks  

### Design (UI/UX)
![Figma](https://img.shields.io/badge/Figma-F24E1E?style=for-the-badge&logo=figma&logoColor=white)
![Styled Components](https://img.shields.io/badge/Styled%20Components-DB7093?style=for-the-badge&logo=styled-components&logoColor=white)
![Adobe Photoshop](https://img.shields.io/badge/adobe%20photoshop-%2331A8FF.svg?style=for-the-badge&logo=adobe%20photoshop&logoColor=white)

### Frontend
![JavaScript](https://img.shields.io/badge/JavaScript-F7DF1E?style=for-the-badge&logo=javascript&logoColor=black)
![React](https://img.shields.io/badge/React-61DAFB?style=for-the-badge&logo=react&logoColor=black)
![Vite](https://img.shields.io/badge/Vite-4B32C3?style=for-the-badge&logo=vite&logoColor=white)
![axios](https://img.shields.io/badge/axios-007ACC?style=for-the-badge&logo=axios&logoColor=white)
![Vercel](https://img.shields.io/badge/Vercel-000000?style=for-the-badge&logo=vercel&logoColor=white)

### Backend
![Spring Boot](https://img.shields.io/badge/Spring%20Boot-6DB33F?style=for-the-badge&logo=spring-boot&logoColor=white)
![Spring Security](https://img.shields.io/badge/Spring%20Security-4A5B6D?style=for-the-badge&logo=spring-security&logoColor=white)
![Spring Data JPA](https://img.shields.io/badge/Spring%20Data%20JPA-5D8AA8?style=for-the-badge&logo=spring-data&logoColor=white)
![JWT](https://img.shields.io/badge/JWT-000000?style=for-the-badge&logo=json-web-tokens&logoColor=white)
![MySQL](https://img.shields.io/badge/mysql-4479A1?style=for-the-badge&logo=mysql&logoColor=white)
![Redis](https://img.shields.io/badge/redis-FF4438?style=for-the-badge&logo=redis&logoColor=white)
![Nginx](https://img.shields.io/badge/nginx-%23009639.svg?style=for-the-badge&logo=nginx&logoColor=white)
![Docker](https://img.shields.io/badge/docker-%230db7ed.svg?style=for-the-badge&logo=docker&logoColor=white)
![AWS](https://img.shields.io/badge/AWS-%23FF9900.svg?style=for-the-badge&logo=amazon-aws&logoColor=white)
![Prometheus](https://img.shields.io/badge/Prometheus-E6522C?style=for-the-badge&logo=prometheus&logoColor=white)
![Grafana](https://img.shields.io/badge/Grafana-F46800?style=for-the-badge&logo=grafana&logoColor=white)
![Swagger](https://img.shields.io/badge/Swagger-85EA2D?style=for-the-badge&logo=swagger&logoColor=black)
![Python](https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![Uvicorn](https://img.shields.io/badge/Uvicorn-000000?style=for-the-badge)
![LangChain](https://img.shields.io/badge/LangChain-000000?style=for-the-badge)
![GitHub Actions](https://img.shields.io/badge/GitHub%20Actions-2088FF?style=for-the-badge&logo=github-actions&logoColor=white)
![Docker Compose](https://img.shields.io/badge/Docker%20Compose-2496ED?style=for-the-badge&logo=docker&logoColor=white)
![Qdrant](https://img.shields.io/badge/Qdrant-FF4F8B?style=for-the-badge)
![Dozzle](https://img.shields.io/badge/Dozzle-000000?style=for-the-badge)

### Communication
![Notion](https://img.shields.io/badge/Notion-000000?style=for-the-badge&logo=notion&logoColor=white)
![Discord](https://img.shields.io/badge/Discord-5865F2?style=for-the-badge&logo=discord&logoColor=white)

<br><br>
## 협업 규칙

### 1) Git 브랜치 전략
- `main` : 배포용(항상 안정 상태 유지)
- `develop` : 개발 통합 브랜치
- `feature/#이슈번호-기능명` : 기능 개발
- `fix/#이슈번호-버그명` : 버그 수정
- `refactor/#이슈번호-내용` : 리팩토링
- `deploy/#이슈번호-내용` : 배포
<br>

### 2) 프로젝트 구조 결정 (FastAPI 기준)
- 레이어 기반 구조로 구성 (routers / schemas / services 중심)
- 배포/실행 관련 파일은 docker/ 폴더로 분리 (Dockerfile, docker-compose.yml, .env.example)
<br>

### 3) 코드 컨벤션 (Python/FastAPI)
- 네이밍 규칙  
  - 파일/폴더: snake_case  
  - 함수/변수: snake_case  
  - 클래스/Pydantic 모델: PascalCase  
  - 상수/환경변수 키: UPPER_SNAKE_CASE  
- 레이어 책임 분리  
  - routers는 요청/응답 처리 중심 (파라미터 검증, 의존성 주입, 서비스 호출)  
  - 비즈니스 로직은 services에 위치 (AI 호출, 데이터 처리/정제 등)  
  - 데이터 스키마는 schemas로만 관리 (요청/응답 DTO 일원화)  

#### 🎯 Git Commit Convention
```
  🎉 Start: Start New Project [:tada]  
  ✨ Feat: 새로운 기능을 추가 [:sparkles]  
  🐛 Fix: 버그 수정 [:bug]  
  🎨 Design: CSS 등 사용자 UI 디자인 변경 [:art]  
  ♻️ Refactor: 코드 리팩토링 [:recycle]  
  🔧 Settings: Changing configuration files [:wrench]  
  🗃️ Comment: 필요한 주석 추가 및 변경 [:card_file_box]  
  ➕ Dependency/Plugin: Add a dependency/plugin [:heavy_plus_sign]  
  📝 Docs: 문서 수정 [:memo]  
  🔀 Merge: Merge branches [:twisted_rightwards_arrows:]  
  🚀 Deploy: Deploying stuff [:rocket]  
  🚚 Rename: 파일 혹은 폴더명을 수정하거나 옮기는 작업만인 경우 [:truck]  
  🔥 Remove: 파일을 삭제하는 작업만 수행한 경우 [:fire]  
  ⏪️ Revert: 전 버전으로 롤백 [:rewind]
```

<br>

### 4) PR 규칙
- PR은 **작게**(기능 단위) 올리기
- PR 템플릿 사용:
  - 관련 이슈 연결: `Close #이슈번호`
  - 변경 내용 요약 작성
  - 테스트/검증 내용 작성(가능하면 스크린샷/로그 포함)
- 최소 **1명 이상 리뷰 승인 후 머지**
- 머지는 원칙적으로 `Squash and merge` (커밋 히스토리 정리)