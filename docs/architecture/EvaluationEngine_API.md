# EvaluationEngine API 스펙

평가 서비스(Spring)가 AI 워커(Python)를 부르는 운영 REST 경계다. 요청·응답과 LLM 출력은 JSON을 사용한다. 판정과 상태의 의미는 [평가 계약 v2](../../test/평가_입출력_계약.md)를 따르고, 운영 JSON의 필드와 서비스 책임은 이 문서에서 정의한다.

상태: 2026-12-09 운영 합의 반영. 스냅샷 내부 구조는 `스냅샷_스키마.md`를 따른다.

## 1. 공통

- JSON 필드 이름은 camelCase 영문, 상태 값은 계약 v2의 영문 enum 그대로.
- 긴 작업이므로 접수 `202` + 상태 조회.
- 공통 메타데이터 `meta`는 Small·Large 요청과 응답에 똑같이 들어간다.
- `meta.asOf`는 배치의 자료 마감 시각이다. 가격 거래일과 스냅샷 생성 시각은 스냅샷의 `priceDate`, `createdAt`에 둔다.

```json
"meta": {
  "contractVersion": 2,
  "batchId": "2026-W51",
  "asOf": "2026-12-19T09:00:00+09:00",
  "variant": "D0",
  "timeMode": "STRICT"
}
```

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| POST | `/v1/small-evaluations` | 기업 한 곳 평가 접수 → `202 {"jobId"}` |
| POST | `/v1/batch-selections` | 배치 최종 선정 접수 → `202 {"jobId"}` |
| GET | `/v1/jobs/{jobId}` | `{"jobId", "status": "QUEUED|RUNNING|COMPLETED|FAILED", "result", "error"}` |

- 중복 방지: Small은 `evaluationId`, Large는 `selectionId`가 같으면 새 작업을 만들지 않고 기존 `jobId`를 돌려준다.
- 워커는 접수 ID·`jobId` 매핑과 작업 상태를 DB에 저장한다. 재시작 시 모델 호출을 시작하지 않은 작업을 이어서 처리한다. 호출 시작 후 결과를 잃은 작업은 `FAILED`로 기록하고 자동 재호출하지 않는다. 관리자가 새 평가 ID로 다시 실행할 때도 해당 배치 기업의 `snapshotId`를 유지한다.
- 관리자가 Small을 복구한 뒤 결과를 다시 선정할 때는 같은 `batchId`에서 새 `selectionId`로 Large를 요청한다. 기대 평가 ID를 다시 실행한 Small의 ID로 바꾸고 승인 조건·기준 시점·스냅샷은 고정한다. 평가 서비스는 배치별 현재 선정 시도와 이력을 저장하고, 완료한 이전 시도가 현재 시도를 덮어쓰지 않게 한다.
- 월요일 09:00 KST 게시 작업은 그 시각까지 검증·저장된 현재 선정 결과만 사용한다. 배치당 한 번 게시 요청을 확정하고 같은 요청을 다시 전송할 때는 확정한 `selectionId`를 재사용한다. 정시 이후 완료한 결과는 내부 이력에만 저장한다.
- `error`: `{"code": "LLM_UNAVAILABLE|OUTPUT_INVALID|VERIFICATION_FAILED|INPUT_INVALID|LLM_RESULT_LOST", "message"}`. `LLM_RESULT_LOST`는 호출 시작 후 결과를 복구할 수 없는 경우다.

## 2. Small 평가

### 요청

```json
{
  "meta": { ... },
  "companyId": "005930",
  "evaluationId": "EV-...",
  "snapshotId": "SN-...",
  "snapshot": { },
  "conditions": []
}
```

- `snapshot`: 데이터 서비스의 평가 입력 스냅샷 JSON을 평가 서비스가 그대로 넣는다. 내부 구조는 `스냅샷_스키마.md`를 따른다.
- 첫 Small 접수에 사용한 스냅샷을 배치 대상 기록에 고정하고, `meta.asOf`와 `snapshot.asOf`가 일치하는지 검증한다.
- `screeningContext`(선택, A09-01 합의, 구현 전): 사전 선별이 실제로 쓴 기업 유형과 경고. 예: `{"companyType": "CYCLICAL", "flags": ["CYCLICAL"]}`.
  - `companyType`은 `GENERAL`·`CYCLICAL`·`BANK_INSURANCE`·`CAPITAL_MARKETS`·`HOLDING` 중 하나다.
  - `flags`는 `CYCLICAL`·`TURNAROUND`·`ONE_OFF_INCOME_SUSPECTED`·`NO_HEALTH_METRIC`·`NO_CASH_QUALITY_METRIC` 중 해당하는 것이다. **빈 배열은 경고가 없다고 확인됐다는 뜻이 아니다.**
  - 점수·순위·전주 후보 여부는 보내지 않는다. 필드가 없으면 "확인 불가"로 읽는다.
- `conditions`는 이 기업에 적용되는 배치 승인 목록이다. 항목은 문자열 `conditionId`, `target`(`ALL` 또는 기업 ID), `criterion`, `requiredEvidence`로 구성한다. 적용 조건이 없으면 빈 배열이다.

### 응답 (`result`)

```json
{
  "meta": { ... },
  "companyId": "005930",
  "evaluationId": "EV-...",
  "snapshotId": "SN-...",
  "valuation": {
    "priceAttractiveness": "ATTRACTIVE|MIXED|UNATTRACTIVE|UNASSESSABLE",
    "method": "...",
    "priceRationale": "... [E01]",
    "assumptionImpact": "...",
    "valueRange": null
  },
  "metrics": [
    {
      "name": "PER|PBR|ROE|FCF_YIELD",
      "value": 12.34,
      "period": "FY2025",
      "unit": "배|%",
      "scope": "연결 지배주주",
      "valueType": "PROVIDED|CALCULATED|NOT_AVAILABLE",
      "method": "산식 또는 산출 불가 사유",
      "evidenceIds": ["E01", "E02"]
    }
  ],
  "thesis": {
    "businessAndEarnings": "...",
    "financesAndCashFlow": "...",
    "hypothesis": "...",
    "counterEvidence": "...",
    "nextChecks": "...",
    "withdrawalConditions": "...",
    "conditionalOutlook": null
  },
  "comparability": {
    "status": "COMPARABLE|DATA_INSUFFICIENT|JUDGMENT_DEFERRED|MINIMUM_CONDITION_FAILED",
    "timeStatus": "VERIFIED|UNVERIFIED|CONTAMINATED",
    "reason": "...",
    "keyUncertainty": "...",
    "conditionChecks": [{"conditionId": "C1", "result": "MET|VIOLATED|INSUFFICIENT|CONFLICT", "evidenceIds": ["E01"]}]
  },
  "evidence": [
    {"id": "E01", "source": "스냅샷 내 위치", "availability": "가용 시점 근거", "periodUnit": "FY2025 · 억원", "excerpt": "원문 발췌",
     "references": [{"sourceId": "S1", "path": "/sections/coreFinancials/rows/0/borrowings"}]}
  ],
  "run": {"model": "gpt-6-luna", "promptVersion": "...", "usage": {"inputTokens": 0, "outputTokens": 0}}
}
```

- `metrics`는 공통 지표 네 개를 각각 한 번 반환한다. 단위가 `%`이면 백분율 값(예를 들어 8.2%는 `8.2`), `배`이면 배수를 쓴다. 스냅샷의 소수 비율을 그대로 복사하지 않는다. 산출 불가는 `value: null`, `valueType: NOT_AVAILABLE`과 사유로 나타낸다.
- 본문 서술 안의 근거 인용은 `[E01]` 형식 유지.
- 게시 판단에 쓰이는 근거의 `references`는 해당 `sourceId`와 스냅샷 본문 내 JSON Pointer를 지정한다. 평가 서비스가 스냅샷의 `fieldSources` 연결과 사용 버전·가용 기록을 대조한다. 여러 값으로 계산한 근거는 계산에 쓰인 필드를 모두 지정한다.

## 3. Large 선정

### 요청

```json
{
  "meta": { ... },
  "selectionId": "SEL-...",
  "conditions": [],
  "entries": [
    {"companyId": "005930", "expectedEvaluationId": "EV-...", "expectedSnapshotId": "SN-...",
     "runStatus": "COMPLETED|FAILED|NOT_EVALUATED", "evaluation": { Small 응답 result 또는 null }}
  ]
}
```

- `conditions`는 Small에 전달한 조건을 포함하는 배치 승인 목록이다. Small과 동일한 필드·대상 표현을 사용하며 배치 안에서 `conditionId`는 유일하다. Large는 기업 ID로 적용 조건을 찾고, Small의 `conditionChecks`와 해당 문서의 근거를 대조한다.
- `COMPLETED`는 Small 작업이 응답을 반환했다는 뜻이다. 평가 서비스가 해당 기업의 연결·시점·핵심 근거를 검증하지 못한 경우에는 `evaluation: null`과 `reviewReason`을 전달하고 Large가 `REVIEW_REQUIRED`로 집계한다. 유효한 배치에서 한 기업의 조건 점검과 승인 목록이 어긋나면 해당 기업을 재검토로 처리한다. 승인 목록의 ID 중복 등 배치 전체에 영향을 주는 결함은 `INVALID_INPUT`이다. `FAILED`·`NOT_EVALUATED`의 `evaluation`은 `null`이다.

### 응답 (`result`)

```json
{
  "meta": { ... },
  "selectionId": "SEL-...",
  "completion": "FULL",
  "batchResult": "NO_CANDIDATES_AMONG_COMPARED",
  "normalZeroCandidates": true,
  "publishable": false,
  "counts": {"total": 1, "compared": 1, "selected": 0, "dataInsufficient": 0, "judgmentDeferred": 0,
             "minimumConditionFailed": 0, "failed": 0, "notEvaluated": 0, "reviewRequired": 0},
  "summaryReason": "한 기업을 비교했고 관찰 적격 요건을 충족한 기업은 없다.",
  "candidates": [],
  "verdicts": [
    {"companyId": "005930", "evaluationId": "EV-...", "verdict": "NOT_APPLICABLE", "reason": "... [005930/E01]"}
  ],
  "notCompared": [],
  "boundary": "...",
  "run": { ... }
}
```

- `completion`은 `FULL|PARTIAL|INVALID`, `batchResult`는 `SELECTED|NO_CANDIDATES_AMONG_COMPARED|NO_COMPARABLE|INVALID_INPUT`이다. 집계에는 배치의 모든 기업을 한 번씩 포함한다.
- 각 후보에 `companyId`, `evaluationId`, `selectionReason`, `priceBasis`, `businessBasis`, `keyRisks`, `nextChecks`, `shareSummary`를 반환한다. `verdicts`는 비교한 기업의 `CANDIDATE|NOT_APPLICABLE` 판정과 사유이며, `notCompared`는 기업 ID·평가 ID(연결할 평가가 없으면 `null`)·상태·사유다. 비교 제외 상태는 `DATA_INSUFFICIENT|JUDGMENT_DEFERRED|MINIMUM_CONDITION_FAILED|FAILED|NOT_EVALUATED|REVIEW_REQUIRED`다.
- `candidates`는 0~3개다. 비공개 리포트는 후보별 Large 설명과 해당 선정 판단에 연결된 검증 완료 Small 근거·당시 지표·출처를 제공한다. 예상 수익률·내부 가치 범위·내부 상태·기업별 내부 뉴스는 리포트와 알림에 넣지 않는다.
- 근거 인용은 `[기업ID/E01]`.
- 기업 표시명은 AI가 내지 않고 서비스가 `companyId`로 붙인다.

## 4. 검증 분담

| 위치 | 검사 |
| --- | --- |
| AI 워커 | JSON 스키마 일치(필수 필드, enum, 지표 4개). 어긋나면 내부 재검증 1회 후 `OUTPUT_INVALID` |
| 평가 서비스 | 요청과 응답의 ID·`meta` 일치. 인용 ID를 스냅샷 출처와 행·필드까지 연결하고, 게시 판단에 쓰이는 핵심 수치와 발췌를 대조한다. 값·기간·단위와 확인 가능한 산식을 검사하고 가용 시점과 버전을 확인한다. Large 집계와 후보 0~3개를 확인하고 `publishable`·`normalZeroCandidates`를 재계산한다. |

핵심 자료가 부족하면 `DATA_INSUFFICIENT`, 유효한 배치에서 기업별 문서의 핵심 근거나 연결을 확인할 수 없으면 `REVIEW_REQUIRED`로 처리한다. 게시 조건은 평가 계약 v2 5절을 따른다.

- 워커가 반환하는 `publishable`은 유효한 `STRICT`·`FULL` 배치에서 검증된 후보가 1~3곳일 때 참이다.
- 평가 서비스는 `FULL`이 아니어도 **평가를 마친 기업이 전체의 90% 이상**(30곳 중 27곳)이고 검산 문제 없이 후보가 1~3곳이면 게시한다(결정 기록 47절). 평가를 마친 기업은 전체에서 `FAILED`·`NOT_EVALUATED`·`REVIEW_REQUIRED`를 뺀 수다. 평가한 기업 수는 관리자에게만 알리고 리포트와 채널 글에는 넣지 않는다.
- `normalZeroCandidates`는 유효한 `STRICT`·`FULL` 배치에서 한 곳 이상 비교했고 후보·자료 부족·판단 보류가 모두 0건일 때 참이다. 이때 링크 없는 채널 공지를 게시한다.

## 5. 가짜 구현 (M1)

같은 엔드포인트가 합성 데이터에 대한 고정 JSON을 돌려준다. [경계 예시](examples/README.md)는 핵심 근거가 확인된 후보의 전체 게시, 정상 후보 0개 공지, 부분 완료의 게시 차단을 각각 다룬다. 가짜 결과에도 운영과 동일한 연결·집계·게시 검증을 적용한다.
