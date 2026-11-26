# 조사 결과 (실행일 2026-11-25)

대상: 삼성전자·HLB·LG·기업은행·HD현대중공업·현대차. 호출 265회 + 검산 1회(HLB생명과학 주식총수) = 266회, 일일 한도(약 2만) 대비 1.3%.
전체 표는 `summary.md`, raw 파일은 `results/raw/`.

## 1. API별 정상 응답 / endpoint
`summary.md` 1절 기준. HTTP 오류·JSON 아님("확인 필요")은 **0건**이라 APIS 목록은 고치지 않았고, 가이드에서 빼야 할 API도 없었다.
(가이드 페이지는 따로 열지 않았다. 실제 응답이 `000`으로 온 것을 endpoint 검증으로 삼았다.)

- 정상(`000` 수신), endpoint는 코드의 값 그대로:
  stockTotqySttus, tesstkAcqsDspsSttus, alotMatter, irdsSttus, detScritsIsuAcmslt, cprndNrdmpBlce, newCaplScritsNrdmpBlce,
  cndlCaplScritsNrdmpBlce, accnutAdtorNmNdAdtOpinion, hyslrSttus, hyslrChgSttus, otrCprInvstmntSttus, fnlttSinglAcnt,
  fnlttSinglAcntAll, fnlttSinglIndx, majorstock, elestock(LG만 013), cvbdIsDecsn, bdwtIsDecsn, tsstkAqDecsn, cmpMgDecsn, company
- 기간 내 해당 공시가 없어 6개사 전부 `013`(endpoint 자체는 `013`이 왔으므로 유효): piicDecsn, lwstLg, cmpDvDecsn, bsnSp, ctrcvsBgrq
  - 근거: `piicDecsn_*`, `lwstLg_*`, `cmpDvDecsn_*`, `bsnSp_*`, `ctrcvsBgrq_*` 의 `_20241125_20261125.json`
  - 주의: `013`은 endpoint가 맞아도 오고, 데이터가 없어도 온다. "이름이 맞다"는 증거로는 약하다. 이 5개는 가이드 대조가 남아 있다.
- `company`는 단일 객체 응답이라 `list`가 없어 summary에서 행 수 0으로 나온다. 정상이다 (`company_028300_-.json`).

## 2. 타법인 출자현황이 3분기보고서(11014)에서도 값을 주나
**상태는 `000`이지만 값은 없다.** 6개사 모두 2행(`inv_prm`이 `-`인 행과 `합계` 행)이고 수치 필드가 전부 `-`다.
- 근거: `otrCprInvstmntSttus_028300_2026_3분기.json`, `..._005930_2026_3분기.json`, `..._024110_2026_3분기.json` 외 3개
- 같은 회사 사업보고서는 값이 있다: HLB 23행, 삼성전자 134행, 현대차 223행 (`otrCprInvstmntSttus_*_2025_사업.json`).
- 결론: 출자현황은 사업보고서에서만 쓸 수 있다. `000`만 보고 정상으로 판정하면 안 된다.

## 3. 감사의견 API의 계속기업 불확실성 필드
**전용 필드는 없다.** 필드: rcept_no, corp_cls, corp_code, corp_name, bsns_year, adtor, adt_opinion, adt_reprt_spcmnt_matter, emphs_matter(강조사항), core_adt_matter(핵심감사사항), stlm_dt.
- 계속기업 불확실성이 있다면 `emphs_matter`·`adt_reprt_spcmnt_matter`의 자유 텍스트에 나올 것으로 보이나, 이 문장을 보여 주는 예는 이번 표본에 없다 (HLB 2025는 `emphs_matter` = "해당사항 없음", 핵심감사사항은 종속기업투자주식·영업권 손상평가).
- 3분기 응답(검토)은 `adt_opinion`·`emphs_matter`·`core_adt_matter`가 아예 빠져 있다.
- 근거: `accnutAdtorNmNdAdtOpinion_028300_2025_사업.json`, `accnutAdtorNmNdAdtOpinion_028300_2026_3분기.json`
- 계속기업 불확실성이 있는 기업이 표본에 없어 해당 텍스트가 어떻게 오는지는 확인하지 못했다.

## 4. 주요 재무지표(fnlttSinglIndx)가 주는 지표 (HLB 사업 2025, 총 66개 지표)
응답 필드: reprt_code, bsns_year, corp_code, stock_code, stlm_dt, idx_cl_code, idx_cl_nm, idx_code, idx_nm, idx_val. 분류 코드 M210000~M240000 네 번을 각각 호출해야 한다.
- 수익성(M210000, 15): 세전계속사업이익률, 순이익률, 총포괄이익률, 매출총이익률, 매출원가율, ROE, 판관비율, 총자산영업이익률, 총자산세전계속사업이익률, 자기자본영업이익률, 자기자본세전계속사업이익률, 자본금영업이익률, 자본금세전계속사업이익률, 납입자본이익률, 영업수익경비율
- 안정성(M220000, 22): 자기자본비율, 부채비율, 유동비율, 당좌비율, 유동부채비율, 비유동부채비율, 이자보상배율, 순이자보상배율, 비유동비율, 금융비용부담률, 자본유보율, 유보액대비율, 재무레버리지, 비유동적합률, 비유동자산구성비율, 유형자산구성비율, 유동자산구성비율, 재고자산구성비율, 유동자산/비유동자산비율, 재고자산/유동자산비율, 매출채권/매입채무비율, 매입채무/재고자산비율
- 성장성(M230000, 18): 매출액증가율(YoY), 매출총이익증가율(YoY), 영업이익증가율(YoY), 세전계속사업이익증가율(YoY), 순이익증가율(YoY), 총포괄이익증가율(YoY), 총자산증가율, 비유동자산증가율, 유형자산증가율, 부채총계증가율, 총차입금증가율, 자기자본증가율, 유동자산증가율, 매출채권증가율, 재고자산증가율, 유동부채증가율, 매입채무증가율, 비유동부채증가율
- 활동성(M240000, 11): 총자산회전율, 매출채권회전율, 재고자산회전율, 매출원가/재고자산, 매입채무회전율, 비유동자산회전율, 유형자산회전율, 타인자본회전율, 자기자본회전율, 자본금회전율, 배당성향(%)
- 근거: `fnlttSinglIndx_028300_2025_사업_수익성.json`, `_안정성.json`, `_성장성.json`, `_활동성.json`. 6개사 합집합도 같은 66개였다.
- 이번엔 사업보고서 기준만 호출했고 분기 기준 응답은 보지 않았다.

## 5. 미상환 전환사채·신주인수권부사채 잔액 API (HLB 기준)
**CB·BW만 따로 주는 미상환 잔액 API는 확인되지 않았다.** 후보 두 가지:
- 발행결정(`cvbdIsDecsn`, `bdwtIsDecsn`)은 발행 시점의 금액·조건이다 (HLB: CB 4건 `bd_fta` 30·30·25·20십억 등, BW 1건 `bd_fta` 199,836,000,000). 상환·전환 후 잔액은 반영되지 않는다.
  - 근거: `cvbdIsDecsn_028300_20241125_20261125.json`, `bdwtIsDecsn_028300_20241125_20261125.json`
- `cprndNrdmpBlce`(회사채 미상환 잔액)는 만기 구간별 잔액을 준다. 공모/사모/합계 행이 있고, HLB 2025 사업 합계 273,536,000,000, 2026 3분기 합계 312,106,000,000.
  - 2025 사업의 4~5년 구간 199,836,000,000은 BW 발행액과 일치하고, 2~3년 구간 50,000,000,000은 2025-08·09 CB(30+20십억)와 맞는다. 즉 **CB·BW가 일반 회사채에 섞여 있는 것으로 보이며, 종류별 분리는 안 된다** (필드에 종류 구분이 없음, 일치는 내 추정).
  - 2026 3분기 구간별 값은 같은 방식으로 맞춰 보면 일부만 맞는다 (2026-08 CB 30십억의 구간 등). 추정이므로 확정하지 말 것.
  - 근거: `cprndNrdmpBlce_028300_2025_사업.json`, `cprndNrdmpBlce_028300_2026_3분기.json`
- `newCaplScritsNrdmpBlce`, `cndlCaplScritsNrdmpBlce`는 HLB에 전부 `-` (해당 없음).
- 정확한 CB·BW 잔액이 필요하면 사업보고서 본문(주석)을 읽어야 한다. API 범위 밖.

## 6. 타법인 출자현황 수량 단위 검산 (HLB 028300 → HLB생명과학)
**수량 단위는 천주다.** 지분율과 맞는다.
- 출자현황: 기말 수량 `trmend_blce_qy` = 20,696, 지분율 `trmend_blce_qota_rt` = 16.98% (`otrCprInvstmntSttus_028300_2025_사업.json`).
- HLB생명과학(067630) 발행주식총수 121,917,058주 (`stockTotqySttus_067630_2025_사업_HLB생명과학검산.json`).
- 20,696,000 / 121,917,058 = 16.98%. 수량을 주로 읽으면 0.017%로 지분율과 안 맞는다.
- 장부가 80,196,000,000원 / 20,696,000주 ≈ 3,875원/주로 단위 해석이 극단적이지 않다. 금액 필드는 원 단위 값이다.

## 7. 응답 토큰 규모 상위 5 (summary.md 1절의 추정, 정상 응답 평균)
| 순위 | API | endpoint | 토큰(추정) |
|---|---|---|---|
| 1 | 임원ㆍ주요주주 소유보고 | elestock | 93,433~169,982 (삼성전자 3,370행·현대차 550행이 평균을 끌어올림) |
| 2 | 단일회사 전체 재무제표 | fnlttSinglAcntAll | 43,278~78,022 |
| 3 | 채무증권 발행실적 | detScritsIsuAcmslt | 31,935~58,401 |
| 4 | 타법인 출자현황 | otrCprInvstmntSttus | 8,591~15,574 |
| 5 | 단일회사 주요계정 | fnlttSinglAcnt | 5,696~10,375 |

토큰은 글자 수 기반 추정치다. `elestock`은 기업별 편차가 매우 커서 평균이 의미가 약하다.

## 기타 메모
- 3분기 연도 기본값 `QUARTER_YEAR=2026`은 오늘(2026-11-25) 기준으로 3분기보고서가 이미 공시된 시점이라 유효하다.
- 같은 호출을 반복하지 않았다. 스크립트는 한 번만 실행했다.
