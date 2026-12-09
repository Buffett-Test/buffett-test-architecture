# 서비스 경계 예시 JSON

S01-01 "OpenAPI 경계와 예시 요청 합의"용. 계약 문서(`EvaluationEngine_API.md`, `스냅샷_스키마.md`)를 JSON 값으로 보여 주는 예시이고, 두 담당자가 같이 검토한다.

- **확정** 예시는 계약 문서를 그대로 따른다. AI 워커 예시는 `buffett-test-processor`의 가짜 엔진에 실제로 요청해 얻은 값이다(기업 코드 `005930` 외의 코드는 가짜).
- **제안** 예시는 아직 어느 문서에도 없는 경계라서 이번에 새로 제안한 것이다. 검토에서 바뀔 수 있다.

## 1. 스냅샷 (데이터 서비스 → 평가 서비스) — 확정

| 파일 | 설명 |
| --- | --- |
| `snapshot-response.json` | `GET /v1/snapshots/{snapshotId}` 정상 응답. 17개 절, 값 없음 4종(`PRESENT`·`NONE`·`NOT_FOUND`·`NOT_APPLICABLE`)을 모두 보여 줌. `snapshotId`는 `sections`+`sources`의 SHA-256 앞 16자리. `E16`(PER 등)은 시세와 재무를 함께 쓰므로 `S1`·`S2`를 모두 연결 |
| `snapshot-not-found.json` | 없는 ID. 현재 구현의 오류 본문(Spring 기본 형식) |

## 2. AI 워커 (평가 서비스 → AI 워커) — 확정

| 파일 | 설명 |
| --- | --- |
| `small-request.json` → `small-accepted.json` | `POST /v1/small-evaluations` 요청과 `202` 응답 |
| `small-job-running.json` | `GET /v1/jobs/{jobId}` 진행 중 |
| `small-job-completed.json` | 완료. `result`는 Small 응답. `C1`(차입금 ≤ 자기자본 10%)은 `E01`의 차입금 2조 ÷ 자기자본 400조 = 5%라 `MET` |
| `small-job-failed.json` | 실패(`OUTPUT_INVALID`). 자동 재시도 없음 |
| `large-request.json` → `large-accepted.json` | `POST /v1/batch-selections`. 완료 1·판단 보류 1·실패 1 |
| `large-job-completed.json` | 완료. 후보 1곳, `completion: PARTIAL`(실패 1건 때문) → `publishable: false`. **게시 차단 검증용**: 평가 서비스가 이 결과로 게시 요청을 보내면 안 된다 |
| `large-job-failed.json` | 실패(`INPUT_INVALID`) |

## 3. 게시 요청 (평가 서비스 → 알림 서비스) — 제안

`시스템구조.md` 3절 흐름의 "게시 요청 (결과 참조 + 토큰 링크)"을 JSON으로 옮긴 안이다.

| 파일 | 설명 |
| --- | --- |
| `notification-publish-request.json` | `POST /v1/publications`. 후보가 있고 `FULL`·`publishable: true`인 주(`SEL-2026W50`, 배치 본문 예시는 없음). W51 Large 예시와는 연결되지 않는다 |
| `notification-publish-no-candidates.json` | **선택지(Q07 미결정)**. 정상 후보 0개(`normalZeroCandidates: true`)인 주를 채널에 짧게 알리는 경우의 형태(`NO_CANDIDATES`, 링크 없음). 결정 기록 10절의 예전 결정을 따랐으나 이후 채널 공지 여부가 미결정으로 바뀌었다 |
| `notification-publish-accepted.json` | `202` 응답 |
| `notification-publish-status.json` | `GET /v1/publications/{selectionId}` 게시 완료 |
| `notification-publish-failed.json` | 게시 실패(텔레그램 오류) |

제안의 근거와 검토할 점:

- 중복 방지는 별도 키 없이 `selectionId`로 한다(결정 기록 14절 "ID 이름"). 같은 `selectionId`로 다시 요청하면 새로 게시하지 않고 기존 상태를 돌려준다.
- 요청에는 결과 본문을 넣지 않고 `selectionId`만 둔다. 알림 서비스가 짧은 요약을 쓸 때 필요한 내용은 평가 서비스에서 조회한다. 본문을 요청에 같이 넣을지는 팀원 B가 정한다.
- 평가 실패 주는 게시 요청을 보내지 않는다(관리자에게만 알림).
- 게시 요청은 `publishable: true`(유효한 `STRICT`·`FULL`·후보 1~3곳)일 때만 보낸다. `PARTIAL`·`FORMAT_ONLY`·`INVALID_INPUT`은 내부 검토용이다(평가 계약 v2 5절).
- 후보 0개는 두 경우를 구분한다. **정상 후보 0개**(`normalZeroCandidates: true`)만 `NO_CANDIDATES` 공지 대상 후보이고(Q07 결정 전까지 보류), 실패·비교 불가·`PARTIAL`로 후보가 0개인 주는 게시하지 않는다.
- 고지 문구는 알림 서비스가 메시지 맨 끝에 붙인다(결정 기록 14절 "텔레그램 고지"). 요청에는 넣지 않는다.
- 아래는 **정하지 않은 것**이다: 게시 시각(월요일 아침, 시각 미정), 알림 서비스가 결과를 읽는 경로, 오류 코드 목록, 정상 후보 0개 주의 채널 공지 여부(Q07).
