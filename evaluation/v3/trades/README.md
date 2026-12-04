# 공종 공용 평가

실제 웹에서 질문 분석 화면 없이 수집할 때는 [기존 웹 평가 도구와 사용법](../web/README.md)을 따른다. 아래 ASGI 평가와 웹 브라우저 평가는 실행 경로·시간 분모가 다르므로 구분한다.

백엔드·프런트엔드 공통 코드를 변경하지 않는다. 공종별 질문·채점표를 같은 형식으로 작성하고 `evaluation/v3/run_evaluation.py`를 재사용한다.

## 준비

공종 코드와 같은 이름의 폴더에 `stage2-baseline.jsonl`, `stage2-baseline-rubric.jsonl`을 둔다. 도배 파일의 형식을 참고한다. 최종 검증 문항은 개선 과정에서 열거나 평가하지 않는다. 다른 파일을 쓰려면 명시적으로 `--questions`, `--rubric`을 지정한다.

저장소 루트에서 실행한다. `python`은 Python 3.10 이상이다. DB 확인과 검색 평가는 로컬 Compose API·DB가 실행 중이어야 한다.

```bash
python evaluation/v3/run_evaluation.py --trade dobae check --db
python evaluation/v3/run_evaluation.py --trade dobae --out evaluation/v3/.cache/dobae-judgments.jsonl template
```

`mokgong`, `floor` 등은 공종 코드만 변경한다. 첫 명령은 문항 ID·턴·채점표·활성 DB 근거를 확인한다. 두 번째 명령은 판정 결과를 채울 빈 양식이다. 유료 호출은 없다.

## 평가 (별도 승인 후)

```bash
python evaluation/v3/run_evaluation.py --trade dobae --out evaluation/v3/.cache/dobae-search-before.json search
python evaluation/v3/run_evaluation.py --trade dobae --out evaluation/v3/.cache/dobae-score-before.json score --judgments evaluation/v3/.cache/dobae-judgments.jsonl
```

- 검색: 활성 DB를 읽기 전용으로 조회하고 공통 검색 함수 `search3.search(k=10)`를 직접 호출한다. 기존 `evaluation/rag/metrics.py`로 5개 검색 지표와 검색 시간을 계산한다. 공종을 고정한 원문 질문의 독립 검색 평가이며, 실제 상담에서 LLM이 바꾼 검색어나 전문 공종의 후처리까지 재현한 결과는 아니다.
- 상담: 실제 로컬 시험 프로젝트, FastAPI 미들웨어·라우터·상담 서비스·에이전트·SSE를 평가 전용 프로세스에서 실행한다. 검증한 시험 고객을 사용하고 DB 대화 저장은 외부 트랜잭션에서 롤백하며 대화 캐시는 프로세스 내부에 격리한다. 문항마다 새 채팅, 다중 턴만 같은 채팅을 사용한다. 응답 시간은 ASGI 요청 시작부터 SSE done까지이며 브라우저·네트워크·Redis I/O·내구성 커밋 지연은 제외한다.
- 실제 검색 관측: 원래 검색어·공종·필터·k를 그대로 실행하고 원래 검색 시간만 잰다. 응답 이후 동일 검색 인자의 k만 10으로 확장하여 상위 순위를 얻고 원래 순위와 일치하는지 확인한다. 순위 평가 대상 턴의 첫 해당 공종 검색을 채점하며 검색 미호출은 빈 순위, 미실행·관측 실패는 미측정으로 구분한다. 실제 검색 결과·후처리·채택 인용은 순위 확장 결과와 구분한다.
- 개선 전후에는 동일한 문항·채점표·활성 데이터·프로젝트·모델 설정·판정 기준을 사용한다. 스크립트가 출력하는 파일 해시와 데이터 지문을 함께 기록한다.

## 판정 기록

양식의 `answer`, `analysis`에는 실제 답변과 진단 정보를 넣는다. 판정하지 않았거나 수집하지 못한 값은 null로 둔다.

| 필드 | 기준 |
| --- | --- |
| actual_trades | 실제 담당 공종 코드 목록. 담당 공종 없음은 빈 목록, 미확인은 null |
| supported_claims / groundable_claims | 근거가 확인된 주장 수 / 근거 확인 대상 주장 수 |
| relevant / correct / passed | 질문 적합성 / 사실·조건 정확성 / 해당 턴 채점표 충족 여부 |
| hallucinated | 근거 없는 사실·숫자 생성 여부 |
| ask_back_error | 필수 되물음 누락 또는 불필요·반복 되물음 여부 (optional 제외) |
| citation_errors / citations_checked | 오류 인용 수 / 확인한 인용 수 |
| response_ms | 요청 시작부터 응답 완료까지의 밀리초 |
| search_ms / searches | 실제 검색 호출 시간 합계 / 원래 검색 인자·반환 순위·평가용 상위 10개·채택 근거 |
| usage_complete / usage | 모든 해당 턴 호출의 사용량을 확인했을 때만 true 및 input_tokens, cached_tokens, output_tokens, cost_usd 기록 |
| notes | 실패 이유와 판정 근거 |

불리언 판정은 true/false/null을 사용한다. 문항 성공은 모든 턴의 통과를 요구한다. 각 지표의 분모와 미측정 범위를 함께 표시하며 미수집 사용량을 0으로 대체하지 않는다.

## 유료 실행과 비용 제한

`live`는 기본적으로 준비 확인만 수행한다. 로컬 시험 프로젝트의 ID, 해당 고객 ID, 화면 문맥을 명시한다. 실제 실행은 별도 승인 후에만 새 `--out` JSONL 경로와 `--execute`를 붙인다. 생성 결과는 `score --judgments`의 입력 형식과 호환되며, 사람이 판정할 필드는 실제 답변을 확인한 뒤 채운다. 집계 시 평가 당시 활성 자료 지문과 현재 지문이 일치해야 실제 검색 지표를 계산한다.

```bash
python evaluation/v3/run_evaluation.py --trade dobae live --project-id PROJECT_UUID --user-id CUSTOMER_UUID --view quotes --budget 2
```

평가 전용 프로세스에서 기존 LLM 호출의 HTTP 요청·응답을 관측한다. OpenAI 생성·임베딩과 OpenRouter Jev를 합산하고 호출 전 비용을 예약한다. 알 수 없는 모델·요청, HTTP 오류, 사용량 누락, 예약 부족은 다음 호출 전에 중단한다. 실패 요청의 예약 비용을 남기고 추가 재시도를 막는다. 키·요청 헤더는 기록하지 않는다.

- 기본 모드: Responses API는 지원되는 요청에 무료 입력 토큰 사전계수를 사용하고, Chat Completions 등은 공개 최대 컨텍스트·최대 출력 및 보수적 단가로 예약한다. 현재 LangChain 구조화 호출은 Chat Completions로 전송됨을 모의 전송에서 확인했다. Terra 최대 예약이 2달러를 초과해 이 경로는 실제 호출 전에 차단된다. 모델별 공개 단가에 기반한 애플리케이션 한도이며 공급자 청구액의 절대 보장은 아니다.
- `--estimated-budget`: 요청 바이트 기반 입력 토큰 추정으로 예약을 낮춘다. 모델 요청 내용을 변경하지 않지만 엄격한 2달러 상한은 보장하지 못한다. 엄격한 상한이 승인 조건인 평가에는 사용하지 않는다.
- `--target-budget`: 모델·프롬프트·출력 제한을 변경하지 않고, 응답 사용량 기반 보수적 누적 비용이 목표 예산의 90%(2달러 기준 1.8달러)에 도달하면 추가 호출을 차단한다. 첫 문항 완료 후 턴당 비용으로 전체 예상 비용을 기록하고 같은 실행에서 나머지 문항을 순차 평가한다. 단일 표본 추정이며 진행 중인 마지막 호출로 2달러를 초과할 수 있다. 중단 시 완료 턴은 보존하고 전체 문항 완료를 보장하지 않는다.
- OpenAI 비용은 응답 토큰 수와 캐시 읽기·쓰기, 서비스 등급에 공개 단가를 적용한 계산값이며 OpenRouter는 응답 cost를 기록한다. 가격 계산에 필요한 필드가 없으면 보수적 추정으로 구분하고 `cost_complete`와 `cost_basis`를 남긴다. 실제 청구서와 차이가 있을 수 있다. 공급자 요금 변경 시 `api_usage.py`의 단가·모델 한도를 다시 확인한다. [OpenAI 가격](https://developers.openai.com/api/docs/pricing), [Jev 1.14](https://openrouter.ai/typesafe/jev-1.14).
- 이 프로세스의 호출만 제한한다. 다른 서비스의 동시 사용과 공급자 측 청구 지연까지 제한하지 않는다. 중단된 실행을 무조건 재시작하지 않는다.

## 현재 한계

실제 챗봇의 검색 경로와 독립 검색 평가는 별개 지표다. 시험 프로젝트의 실제 ASGI 검색·SSE 경로는 외부 HTTP를 차단한 무과금 점검으로 확인했다. 사용량 수집·예산 제한은 모의 응답으로 검증했으며 실제 공급자 응답은 미검증이다. 도배 평가는 승인된 목표 예산 모드(`--target-budget --budget 2`)를 사용한다. 실제 평가 실행 시 별도로 `--execute`를 지정한다.
