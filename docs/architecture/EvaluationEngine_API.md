# EvaluationEngine API 스펙

평가 서비스(Spring)가 AI 워커(Python)를 부르는 REST 경계. 요청·응답과 LLM 출력은 모두 JSON이다 (결정 기록 14절). 필드의 뜻과 판정 규칙은 팀원 계약 v2(`test/평가_입출력_계약.md`)를 그대로 따르고, 이 문서는 그것을 JSON으로 옮긴 형태만 정한다.

상태: 2026-12-08 확정. 스냅샷 내부 구조도 `스냅샷_스키마.md`에서 확정.

## 1. 공통

- JSON 필드 이름은 camelCase 영문, 상태 값은 계약 v2의 영문 enum 그대로.
- 긴 작업이므로 접수 `202` + 상태 조회.
- 공통 메타데이터 `meta`는 Small·Large 요청과 응답에 똑같이 들어간다.

```json
"meta": {
  "contractVersion": 2,
  "batchId": "2026-W50",
  "asOf": "2026-12-10T18:00:00+09:00",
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
- 실패한 작업은 자동 재시도하지 않는다(크레딧). 서비스가 `FAILED`로 기록하고 관리자가 새 ID로 다시 실행한다.
- `error`: `{"code": "LLM_UNAVAILABLE|OUTPUT_INVALID|VERIFICATION_FAILED|INPUT_INVALID", "message"}`.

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
- `conditions`: 승인된 필수조건 `[{"conditionId", "target", "criterion", "requiredEvidence"}]`. 없으면 빈 배열.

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
      "name": "PER|PBR|ROE|FCF_YIELD|NET_DEBT_TO_EBITDA",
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
    "conditionChecks": [{"conditionId", "result": "MET|VIOLATED|INSUFFICIENT|CONFLICT", "evidenceIds"}]
  },
  "evidence": [
    {"id": "E01", "source": "스냅샷 내 위치", "availability": "가용 시점 근거", "periodUnit": "FY2025 · 억원", "excerpt": "원문 발췌"}
  ],
  "run": {"model": "gpt-6-luna", "promptVersion": "...", "usage": {"inputTokens": 0, "outputTokens": 0}}
}
```

- `metrics`는 다섯 개가 각각 한 번. 산출 불가는 `value: null`, `valueType: NOT_AVAILABLE`.
- 본문 서술 안의 근거 인용은 `[E01]` 형식 유지.

## 3. Large 선정

### 요청

```json
{
  "meta": { ... },
  "selectionId": "SEL-...",
  "entries": [
    {"companyId": "005930", "expectedEvaluationId": "EV-...", "expectedSnapshotId": "SN-...",
     "runStatus": "COMPLETED|FAILED|NOT_EVALUATED", "evaluation": { Small 응답 result 또는 null }}
  ]
}
```

### 응답 (`result`)

```json
{
  "meta": { ... },
  "selectionId": "SEL-...",
  "completion": "FULL|PARTIAL|INVALID",
  "batchResult": "SELECTED|NO_CANDIDATES_AMONG_COMPARED|NO_COMPARABLE|INVALID_INPUT",
  "normalZeroCandidates": false,
  "publishable": true,
  "counts": {"total": 30, "compared": 0, "selected": 0, "dataInsufficient": 0, "judgmentDeferred": 0,
             "minimumConditionFailed": 0, "failed": 0, "notEvaluated": 0, "reviewRequired": 0},
  "summaryReason": "...",
  "candidates": [
    {"companyId": "005930", "evaluationId": "EV-...",
     "selectionReason": "... [005930/E01]", "priceBasis": "...", "businessBasis": "...",
     "keyRisks": "...", "nextChecks": "...", "shareSummary": "..."}
  ],
  "verdicts": [{"companyId", "evaluationId", "verdict": "CANDIDATE|NOT_APPLICABLE", "reason"}],
  "notCompared": [{"companyId", "evaluationId": null, "status": "DATA_INSUFFICIENT|JUDGMENT_DEFERRED|MINIMUM_CONDITION_FAILED|FAILED|NOT_EVALUATED|REVIEW_REQUIRED", "reason"}],
  "boundary": "...",
  "run": { ... }
}
```

- `candidates`는 0~3개. 사용자에게 보이는 필드는 `candidates`의 서술 필드뿐이고, 예상 수익률·내부 가치 범위·내부 상태는 넣지 않는다.
- 근거 인용은 `[기업ID/E01]`.
- 기업 표시명은 AI가 내지 않고 서비스가 `companyId`로 붙인다.

## 4. 검증 분담

| 위치 | 검사 |
| --- | --- |
| AI 워커 | JSON 스키마 일치(필수 필드, enum, 지표 5개). 어긋나면 내부 재검증 1회 후 `OUTPUT_INVALID` |
| 평가 서비스 | 요청과 응답의 ID·`meta` 일치, 근거 ID 연결(본문 인용이 `evidence`에 있는지), Large 집계 합계와 후보 0~3개, `publishable` 재계산 |

## 5. 가짜 구현 (M1)

같은 엔드포인트가 고정 JSON을 돌려준다. Small은 `comparability.status`를 기업 ID에 따라 돌려가며, Large는 `COMPLETED`이고 `COMPARABLE`인 앞의 최대 3곳을 후보로 돌려준다.
