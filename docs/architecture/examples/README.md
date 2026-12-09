# 서비스 경계 예시 JSON

S01-01 "OpenAPI 경계와 예시 요청 합의"용. 계약 문서(`EvaluationEngine_API.md`, `스냅샷_스키마.md`)를 JSON 값으로 보여 주는 예시이고, 두 담당자가 같이 검토한다.

- **확정** 예시는 계약 문서를 따른다. AI 워커 예시는 `buffett-test-processor`의 가짜 엔진 응답을 바탕으로 자료 마감·스냅샷 변경을 반영했다(기업 코드 `005930` 외의 코드는 가짜).
- **제안** 예시는 아직 어느 문서에도 없는 경계라서 이번에 새로 제안한 것이다. 검토에서 바뀔 수 있다.

## 1. 스냅샷 (데이터 서비스 → 평가 서비스) — 확정

| 파일 | 설명 |
| --- | --- |
| `snapshot-response.json` | `GET /v1/snapshots/{snapshotId}` 정상 응답. 자료 마감(`asOf`), 주가 거래일(`priceDate`), 생성 시각(`createdAt`)을 따로 표시한다. 17개 절과 상태 4종을 보여 주며, `E16`은 시세와 재무 출처 `S1`·`S2`를 연결한다. ID 산식은 스냅샷 스키마 참조 |
| `snapshot-not-found.json` | 없는 ID. 현재 구현의 오류 본문(Spring 기본 형식) |

## 2. AI 워커 (평가 서비스 → AI 워커) — 확정

| 파일 | 설명 |
| --- | --- |
| `small-request.json` → `small-accepted.json` | `POST /v1/small-evaluations` 요청과 `202` 응답 |
| `small-job-running.json` | `GET /v1/jobs/{jobId}` 진행 중 |
| `small-job-completed.json` | 완료. `result`는 Small 응답. `C1`(차입금 ≤ 자기자본 10%)은 `E01`의 차입금 20조 ÷ 자기자본 400조 = 5%라 `MET`. `references`가 두 값의 출처와 필드를 가리킨다 |
| `small-job-failed.json` | 실패(`OUTPUT_INVALID`). 자동 재시도 없음 |
| `large-request.json` → `large-accepted.json` | `POST /v1/batch-selections`. 완료 1·판단 보류 1·실패 1 |
| `large-job-completed.json` | 완료. 후보 1곳, `completion: PARTIAL`(실패 1건 때문) → `publishable: false`. **게시 차단 검증용**: 평가 서비스가 이 결과로 게시 요청을 보내면 안 된다 |
| `large-job-failed.json` | 실패(`INPUT_INVALID`) |

## 3. 게시 요청 (평가 서비스 → 알림 서비스) — 제안

`시스템구조.md` 3절 흐름의 "게시 요청 (결과 참조 + 토큰 링크)"을 JSON으로 옮긴 안이다.

| 파일 | 설명 |
| --- | --- |
| `notification-publish-request.json` | `POST /v1/publications`. 후보가 있고 `FULL`·`publishable: true`인 주(`SEL-2026W50`, 배치 본문 예시는 없음). W51 Large 예시와는 연결되지 않는다 |
| `notification-publish-no-candidates.json` | 정상 후보 0개(`normalZeroCandidates: true`)인 주의 한 줄 공지(`NO_CANDIDATES`, 링크 없음) |
| `notification-publish-accepted.json` | `202` 응답 |
| `notification-publish-status.json` | `GET /v1/publications/{selectionId}` 게시 완료 |
| `notification-publish-failed.json` | 텔레그램이 요청을 거절해 게시 실패가 확인된 경우 |

제안의 근거와 검토할 점:

- 중복 방지는 별도 키 없이 `selectionId`로 한다(결정 기록 14절 "ID 이름"). 같은 `selectionId`로 다시 요청하면 새로 게시하지 않고 기존 상태를 돌려준다.
- 예시는 결과 참조 `selectionId`, 게시 종류 `kind`, 리포트 링크 `reportUrl`을 전달한다. 알림 서비스가 요약에 필요한 결과를 평가 서비스에서 읽는 경로는 미정이다.
- 평가 실패 주는 게시 요청을 보내지 않는다(관리자에게만 알림).
- 월요일 09:00 KST에 `publishable: true`이면 후보 요약과 링크를, `normalZeroCandidates: true`이면 “이번 주 신규 관찰 후보 없음”을 링크 없이 게시한다. 미완료·부분 완료·실패·비교 불가인 배치는 게시하지 않는다.
- 텔레그램 응답 유실 시 게시 상태는 `UNKNOWN`이다. 관리자가 채널을 확인할 때까지 재게시를 보류한다.
- 고지 문구는 알림 서비스가 메시지 맨 끝에 붙인다(결정 기록 14절 "텔레그램 고지"). 요청에는 넣지 않는다.
- M1 통합 검증은 같은 `selectionId`로 `FULL` 선정 결과부터 리포트 발급과 게시까지 잇는 사례, 정상 후보 0개 공지, `PARTIAL` 게시 차단을 포함한다. 위 W50 게시 예시는 단일 경계 예시다.
- 미정: 알림 서비스의 결과 조회 경로와 오류 코드 전체 목록.
