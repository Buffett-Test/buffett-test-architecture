# 서비스 경계 예시 JSON

S01-01 서비스 경계 검증용 합성 예시다. 숫자·공시·URL·가용 기록은 예시 데이터다. 스냅샷과 평가 입출력은 [스냅샷 스키마](../스냅샷_스키마.md)와 [EvaluationEngine API](../EvaluationEngine_API.md)를 따른다. 게시 API는 결정 기록 28·30절을 따르고, §3의 리포트 응답 필드만 제안이다.

## 1. 스냅샷 (데이터 서비스 → 평가 서비스) — 확정

| 파일 | 설명 |
| --- | --- |
| `snapshot-response.json` | `GET /v1/snapshots/{snapshotId}` 정상 응답. 기본 17개 절에 선택 거시 지표 `E18`을 담았다. 마감·거래일·생성 시각과 출처의 사용 버전·가용 기록을 구분한다. `fieldSources`는 재무 행과 시세·지표 필드를 실제 출처에 연결한다 |
| `source-availability-records.json` | 예시 스냅샷의 `recordRef`로 조회한다고 가정하는 합성 확인 기록. 각 기록에 해당 출처의 버전·가용 시각·범위를 담았다 |
| `snapshot-not-found.json` | 없는 ID. 현재 구현의 오류 본문(Spring 기본 형식) |

## 1-1. 실제 스냅샷 (A03-04 인계)

테스트 DB에서 `POST /v1/snapshots`로 만든 실제 응답이다. 요청은 `{"companyIds":["005930","105560"],"asOf":"2026-12-05T09:00:00+09:00","priceDate":"2026-12-03"}`. 결정 기록 36절(금요일 종가) 이전에 목요일 종가로 실측한 기록이라 날짜를 바꾸지 않았다.

| 파일 | 설명 |
| --- | --- |
| `snapshot-real-005930.json` | 삼성전자. 3분기보고서 기준이라 ⑪ 제재·⑭ 작성기준일 이후가 `NOT_APPLICABLE`(보고서가 "기재하지 않습니다"라고 적은 안내 문장을 `summary`에 그대로 둠) |
| `snapshot-real-105560.json` | KB금융. 금융업이라 ② 부문·⑤ 영업 동향·⑥ 연구개발이 `NOT_FOUND`(찾지 못함, 없다는 뜻은 아님), ⑮ 상장 보유지분이 `NONE` |

공개 저장소라 KRX 시세에서 나온 값은 `null`로 가렸다(재배포 금지, `.gitignore` 참고). `valuation`의 `close`·`marketCap`·`tradingVolume`·`listedShares`·`turnoverRate`, 산식에 시가총액이 들어간 지표(`reason`에 가림 표시), `priceHistory`의 수익률·변동성·고저 대비·거래량 값이다. 값을 바꿨으므로 **이 두 파일은 본문을 다시 해시해도 `snapshotId`와 맞지 않는다.** 해시 확인은 합성 예시 `snapshot-response.json`으로 한다.

결측 예시:

- 지표 값이 없으면 `value: null`과 `reason`. 예: KB금융 `INTEREST_COVERAGE`는 "이자 지급 없음 또는 값 없음"
- ② 부문·⑤ KPI·⑥ 비용·⑩⑪ 항목 같은 구조화 값은 실제 요약(이슈 Q05) 전까지 비어 있고, 서술 절은 원문 발췌가 `summary`에 들어 있다(결정 기록 18절)
- ECOS 출처의 `availableBy`가 `2026-12-10T10:28:25+09:00`으로 `asOf`보다 뒤다(지난 마감으로 만든 테스트라서). `STRICT`에서는 가용성을 확인할 수 없는 자료로 판정해야 하는 예다

근거 경로에서 출처 찾기(EvaluationEngine API 2절): `meta.asOf`가 `snapshot.asOf`와 같은지 확인하고, `evidence[].references[].path`와 같거나 그 상위인 `fieldSources` 키 중 가장 긴 것을 고른다. 그 `sourceId`로 `sources[]`의 `versionId`·`availability`를 본다. 아래는 `snapshot-real-005930.json`에서 실제로 찾은 결과다.

| 근거 경로 | 고른 `fieldSources` 키 | 출처 |
| --- | --- | --- |
| `/sections/coreFinancials/rows/0/revenue` | `/sections/coreFinancials/rows/0` | `S1` DART 3분기보고서 `20261116001482`, `availableBy` 2026-11-17T00:00+09:00, `SOURCE_RECORD` |
| `/sections/governance/largestHolder/name` | `/sections/governance` | `S1`·`S3`(최근 보고서 표가 비면 직전 보고서, 결정 기록 16절) |
| `/sections/mdna/summary` | `/sections/mdna` | `S2` 2025 사업보고서 `20260310002820` |
| `/sections/macroIndicators/items/0/value` | `/sections/macroIndicators/items/0` | `S8` ECOS, `ARCHIVED_RESPONSE`, `availableBy`가 `asOf` 뒤 |
| `/sections/valuation/annualMetrics/0/value` | `/sections/valuation/annualMetrics` | `S1`~`S7` 전체. 지표 목록은 항목별이 아니라 목록 단위로 연결되어 있어, 지표 하나의 출처는 `formula`·`period`로 좁혀야 한다 |

## 1-2. 사전 선별 배치 응답 (`GET /v1/screening-metrics`)

테스트 DB에서 받은 실제 응답을 줄인 것이다(구성종목 350곳 중 수집된 기업만 골라 넣고 `failed`는 앞의 몇 개만). 1-1과 같이 KRX 시세에서 나온 값은 `null`로 가렸다: `marketCap`, 산식에 시가총액이 들어간 `PER`·`PBR`·`PER_NORMALIZED_5Y`(`reason`에 가림 표시).

| 파일 | 요청 | 보여 주는 것 |
| --- | --- | --- |
| `screening-metrics-response.json` | `priceDate=20261203&asOf=2026-12-05T09:00:00+09:00` | 정상·지표 결측·수집 실패. 36절 이전 목요일 종가로 실측한 응답 |
| `screening-metrics-holiday.json` | `priceDate=20260925&asOf=2026-09-26T09:00:00+09:00` | 금요일 휴장(2026 추석 9/24~26): 응답 `priceDate`가 직전 거래일 `2026-09-23` |
| `screening-metrics-not-published.json` | `priceDate=20261218`(아직 공개 전) | HTTP 409. `message`에 사유. 앞날 종가로 넘어가지 않는다(결정 기록 16절) |

기업마다 `industryCode`·`industryDivision`·`companyType`이 있다. `companyType`은 5개 유형 `GENERAL`·`CYCLICAL`·`BANK_INSURANCE`·`CAPITAL_MARKETS`·`HOLDING`(결정 기록 26절). 예시의 세 기업:

| 기업 | 유형 | 볼 것 |
| --- | --- | --- |
| `000660` SK하이닉스 | `CYCLICAL`(2612 반도체) | 정상 |
| `105560` KB금융 | `BANK_INSURANCE`(64992 은행 중심 금융지주) | 금융업이라 매출·영업이익 기반 지표(`ROIC_5Y_AVG`, `OPERATING_MARGIN_*`, `REVENUE_GROWTH_YOY`, `INTEREST_COVERAGE`)가 `null`과 `reason`. 금융기업 기준에서는 이 지표를 쓰지 않는 쪽으로 처리 |
| `028300` HLB | `GENERAL` | 적자라 `PER`이 `null`(`reason`에 적자 금액), 5개 연도 평균 순이익 적자로 `PER_NORMALIZED_5Y`도 `null` |

- 결측은 항상 `value: null`과 `reason`이고 지표 목록에서 빠지지 않는다(27개 고정. 순부채/EBITDA는 결정 기록 27절로 제외)
- 수집 실패는 `failed[]`에 `{companyId, name, reason}`. 지금 예는 정기보고서를 아직 받지 않은 기업(`수집 전`). 토요일 주간 수집 뒤에는 줄어든다
- 요청 전체가 실패하는 경우는 `priceDate` 시세가 공개 전일 때(409)뿐이다. 기업 하나의 오류는 그 기업만 `failed`로 간다

## 2. AI 워커 (평가 서비스 → AI 워커) — 확정

| 파일 | 설명 |
| --- | --- |
| `small-request.json` → `small-accepted.json` | `POST /v1/small-evaluations` 요청과 `202` 응답 |
| `small-job-running.json` | `GET /v1/jobs/{jobId}` 진행 중 |
| `small-job-completed.json` | 완료. `result`는 Small 응답. `C1`(차입금 ≤ 자기자본 10%)은 `E01`의 차입금 20조 ÷ 자기자본 400조 = 5%라 `MET`. `references`가 두 값의 출처와 필드를 가리킨다 |
| `small-job-failed.json` | 실패(`OUTPUT_INVALID`). 자동 재시도 없음 |
| `large-request.json` → `large-accepted.json` → `large-job-completed.json` | `SEL-2026W51-PARTIAL`. 승인 조건 C1을 전달한다. 비교 1·재검토 1·실패 1로 후보 한 곳이 있어도 평가를 마친 기업이 3곳 중 1곳이라 90%에 못 미쳐 게시 요청을 만들지 않는다 |
| `large-request-full.json` → `large-job-completed-full.json` | `SEL-2026W51-FULL`. Small 완료 응답을 그대로 사용한다. Large가 검증된 가격·사업·하방 근거에 기대 한 곳을 선정하고 `publishable: true`를 반환한다 |
| `large-request-zero.json` → `large-job-completed-zero.json` | `SEL-2026W51-ZERO`. 한 곳을 정상 비교했으나 적격 기업이 없다. `FULL`·`normalZeroCandidates: true`·`publishable: false`다 |
| `large-job-failed.json` | 실패(`INPUT_INVALID`) |

세 선정 사례는 시연 기준일의 같은 스냅샷을 활용한 대안 시나리오다. 각 시나리오를 독립 실행하며, 실제 한 주에는 현재 선정 결과 한 건만 게시 기준으로 사용한다.

## 3. 게시 요청과 리포트 (평가 서비스 → 알림 서비스·웹)

[시스템 구조 §4-1](../시스템구조.md#4-1-매주-평가와-알림)의 게시 요청을 JSON으로 옮긴 것이다.

| 파일 | 설명 |
| --- | --- |
| `report-issued.json` | `SEL-2026W51-FULL`의 리포트 발급 기록. 평가 서비스 내부 상태를 보여 준다 |
| `report-response.json` | `GET /v1/reports/{token}`(위 링크의 토큰). 발급 당시 고정한 이용자용 본문이다. **제안**: 화면 필드는 웹 비공개 영역에서 확정한다 |
| `notification-publish-request.json` | `POST /v1/publications`. `SEL-2026W51-FULL`과 같은 리포트 URL로, 후보별 기업명·한 줄 요약·핵심 근거 1~2개를 담아 게시를 요청한다 |
| `notification-publish-no-candidates.json` | `SEL-2026W51-ZERO` 결과를 한 줄 공지(`NO_CANDIDATES`, 링크·후보 없음)로 요청한다 |
| `notification-publish-accepted.json` | `SEL-2026W51-FULL`의 `202` 응답 |
| `notification-publish-status.json` | `GET /v1/publications/{selectionId}`. `SEL-2026W51-FULL` 게시 성공 |
| `notification-publish-failed.json` | 같은 요청의 대안 응답. 텔레그램이 요청을 거절해 게시 실패가 확인된 경우 |
| `notification-publish-unknown.json` | 같은 요청의 대안 응답. 텔레그램 응답을 받지 못해 게시 여부를 모르는 경우(`UNKNOWN`). 관리자가 채널을 확인할 때까지 다시 게시하지 않는다 |
| `notification-admin-alert.json` | `POST /v1/admin-alerts`(평가 서비스 → 알림 서비스, `202` 응답 본문 없음). `SEL-2026W51-PARTIAL`을 09:00에 보류했다고 관리자에게 알린다 |

근거와 규칙:

- 중복 방지는 별도 키 없이 `selectionId`로 한다(결정 기록 14절 "ID 이름"). 같은 `selectionId`로 다시 요청하면 새로 게시하지 않고 기존 상태를 돌려준다.
- 게시 요청은 `selectionId`, 게시 종류 `kind`, 리포트 링크 `reportUrl`, 평가 기준 시점 `asOf`와 후보별 요약 `candidates`를 담는다(결정 기록 28절). 알림 서비스는 평가 서비스를 다시 읽지 않는다.
  - 후보별 `name`·`summary`(Large `shareSummary`)·`keyEvidence`(선정 사유, 다음 가격 근거가 먼저 인용한 그 기업 근거 최대 2개의 `id`·`excerpt`·`periodUnit`).
  - 모든 값은 발급 당시 고정한 리포트 본문(`report-response.json`)에서 가져온다. 채널 글과 링크의 리포트가 같은 결과를 보여 준다.
  - 같은 `selectionId`로 본문이 다른 요청이 오면 `409`로 거부하고 게시하지 않는다. 같은 본문이면 기존 상태를 돌려준다.
- `report-response.json`은 FULL 예시(`large-request-full.json`·`large-job-completed-full.json`·`snapshot-response.json`)로 평가 서비스 코드가 만든 값이다. 검산을 통과하고(`publishable: true`), 허용 필드만 담는다: Large 설명, 검증된 Small 설명, 당시 공통 지표, 근거 발췌, 인용 출처의 URL·가용 시점. 내부 가치 범위·조건부 전망·가격 등급·비교 상태·다른 기업 판정·실행 정보·스냅샷 경로는 없다. 잘못되거나 폐기된 토큰은 `404 {"error":"REPORT_NOT_FOUND"}`이며 만료는 없다.
- 평가 실패 주는 게시 요청을 보내지 않는다(관리자에게만 알림).
- 월요일 09:00 KST에 검증·저장된 현재 선정 결과로 배치당 한 번 게시 요청을 확정한다. `publishable: true`이면 후보 요약과 링크를, `normalZeroCandidates: true`이면 “이번 주 신규 관찰 후보 없음”을 링크 없이 게시한다. 평가를 마친 기업이 90% 이상인 `PARTIAL`에 검증된 후보가 있으면 같은 형식으로 게시하고, 평가한 기업 수는 관리자 알림 `PUBLISHED_PARTIAL`로만 보낸다(결정 기록 47절). 그 밖의 부분 완료와 미완료·실패·비교 불가인 배치는 게시를 보류하고, 정시 이후 복구분은 내부에 기록한다.
- 텔레그램 응답 유실 시 게시 상태는 `UNKNOWN`이다. 관리자가 채널을 확인할 때까지 재게시를 보류한다.
- 고지 문구는 알림 서비스가 메시지 맨 끝에 붙인다(결정 기록 14절 "텔레그램 고지"). 요청에는 넣지 않는다.
- M1에서 검증하는 연결은 `FULL` 선정 → 같은 `selectionId`의 리포트 발급·게시, 정상 후보 0개 → 링크 없는 공지, 평가를 마친 기업이 90% 미만인 `PARTIAL` → 게시 요청 없음이다.
- 전달·상태·오류(결정 기록 30절):
  - 평가 서비스는 전달 응답을 못 받으면 `GET /v1/publications/{selectionId}`로 먼저 확인하고, `404`일 때만 같은 본문으로 다시 보낸다. 월요일 10:00 KST까지 넘기지 못하면 관리자에게 알린다.
  - 상태는 `ACCEPTED`·`POSTED`·`FAILED`·`UNKNOWN`. 오류는 `400 INVALID_PUBLICATION`, `404 PUBLICATION_NOT_FOUND`, `409 PUBLICATION_CONFLICT`(본문 `{"error": 코드}`). 게시 실패 코드는 `TELEGRAM_REJECTED`(`FAILED`, 텔레그램 거절), `TELEGRAM_UNAVAILABLE`(`FAILED`, `429`·연결 실패 재시도 소진)과 `TELEGRAM_RESPONSE_LOST`(`UNKNOWN`).
  - 두 API는 내부망 전용이다. Gateway가 라우팅하지 않는다.
- 관리자 알림 `kind`는 `PUBLICATION_HELD`·`PUBLISHED_PARTIAL`(일부 기업의 평가가 빠진 채 게시)·`DELIVERY_FAILED`(평가 서비스가 요청), `TELEGRAM_FAILED`·`TELEGRAM_UNKNOWN`(알림 서비스가 직접 보냄). 보류 `reason`은 `NO_RESULT_BY_CUTOFF`·`NOT_PUBLISHABLE`·`NOT_VERIFIED`, `detail`은 관리자가 읽을 설명이다. 리포트 링크는 넣지 않는다. 형식이 맞지 않으면 `400 INVALID_ALERT`(본문 `{"error": 코드}`).
- 채널 글은 평문 한 건이고 링크 미리보기를 끈다. `notification-publish-request.json`은 아래처럼 게시된다(링크는 줄임).

  ```text
  이번 주 관찰 후보 (2026-12-19 기준)

  1. 삼성전자
  두 부문의 영업흑자가 관찰 근거이며, 최근 귀속 이익 둔화가 이어지는지 확인할 필요가 있다.
  · 시가총액 420조원, FY2025 귀속 순이익 35조원 (2026-12-18 시가총액·FY2025 귀속 순이익 / 원)
  · 부문 가 영업이익 20조원, 부문 나 영업이익 10조원 (2026Q3 누적 / 원)

  리포트: https://example.invalid/r/Zk3m…

  이 정보는 공개 자료를 바탕으로 한 참고용 분석이며, 투자 권유가 아닙니다. 투자 판단과 그 결과의 책임은 본인에게 있으며, 원금 손실이 발생할 수 있습니다.
  ```

  `notification-publish-no-candidates.json`은 "이번 주 신규 관찰 후보 없음 (2026-12-19 기준)"과 고지 문구만 게시한다.
- 미정: 리포트 화면 필드 확정(웹 비공개 영역). 글의 문구는 알림 서비스 구현(B04)에서 다듬을 수 있다.
