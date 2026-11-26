"""
OpenDART / ECOS API 확인 스크립트

- 표준 라이브러리만 사용합니다 (pip 설치 불필요, Python 3.8+).
- 같은 폴더의 .env 에 키를 넣고 실행합니다:  python check_apis.py
- 결과: results/summary.md (요약 표), results/raw/*.json (원본 응답)
"""

import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent
RESULTS = BASE / "results"
RAW = RESULTS / "raw"
CACHE = BASE / "cache"
DART = "https://opendart.fss.or.kr/api"

# 기본 대상: 검토에 썼던 기업들 (종목코드)
DEFAULT_STOCKS = {
    "005930": "삼성전자",
    "028300": "HLB",
    "003550": "LG",
    "024110": "기업은행",
    "329180": "HD현대중공업",
    "005380": "현대차",
}

REPRT = {"11013": "1분기", "11012": "반기", "11014": "3분기", "11011": "사업"}

# ---------------------------------------------------------------------------
# 확인할 API 목록
#   kind = periodic : corp_code + bsns_year + reprt_code
#          event    : corp_code + bgn_de + end_de (주요사항보고서)
#          corp     : corp_code 만
#          finidx   : 주요 재무지표 (idx_cl_code 필요)
#          finall   : 전체 재무제표 (fs_div 필요)
# endpoint 이름 중 일부는 공식 가이드에서 직접 확인하지 못한 것입니다.
# 이 스크립트를 돌리는 목적이 바로 그 확인입니다.
# ---------------------------------------------------------------------------
APIS = [
    # DS002 정기보고서 주요정보
    ("DS002", "③", "주식의 총수 현황", "stockTotqySttus", "periodic"),
    ("DS002", "③", "자기주식 취득 및 처분 현황", "tesstkAcqsDspsSttus", "periodic"),
    ("DS002", "③", "배당에 관한 사항", "alotMatter", "periodic"),
    ("DS002", "③", "증자(감자) 현황", "irdsSttus", "periodic"),
    ("DS002", "③", "채무증권 발행실적", "detScritsIsuAcmslt", "periodic"),
    ("DS002", "③", "회사채 미상환 잔액", "cprndNrdmpBlce", "periodic"),
    ("DS002", "③", "신종자본증권 미상환 잔액", "newCaplScritsNrdmpBlce", "periodic"),
    ("DS002", "③", "조건부 자본증권 미상환 잔액", "cndlCaplScritsNrdmpBlce", "periodic"),
    ("DS002", "⑨", "회계감사인의 명칭 및 감사의견", "accnutAdtorNmNdAdtOpinion", "periodic"),
    ("DS002", "⑫", "최대주주 현황", "hyslrSttus", "periodic"),
    ("DS002", "⑫", "최대주주 변동현황", "hyslrChgSttus", "periodic"),
    ("DS002", "⑮", "타법인 출자현황", "otrCprInvstmntSttus", "periodic"),
    # DS003 정기보고서 재무정보
    ("DS003", "①", "단일회사 주요계정", "fnlttSinglAcnt", "periodic"),
    ("DS003", "①", "단일회사 전체 재무제표(연결)", "fnlttSinglAcntAll", "finall"),
    ("DS003", "①", "단일회사 주요 재무지표", "fnlttSinglIndx", "finidx"),
    # DS004 지분공시
    ("DS004", "⑫", "대량보유 상황보고", "majorstock", "corp"),
    ("DS004", "⑫", "임원ㆍ주요주주 소유보고", "elestock", "corp"),
    # DS005 주요사항보고서 (기간 조회)
    ("DS005", "③", "유상증자 결정", "piicDecsn", "event"),
    ("DS005", "③", "전환사채권 발행결정", "cvbdIsDecsn", "event"),
    ("DS005", "③", "신주인수권부사채권 발행결정", "bdwtIsDecsn", "event"),
    ("DS005", "③", "자기주식 취득 결정", "tsstkAqDecsn", "event"),
    ("DS005", "⑩", "소송 등의 제기", "lwstLg", "event"),
    ("DS005", "⑭", "회사합병 결정", "cmpMgDecsn", "event"),
    ("DS005", "⑭", "회사분할 결정", "cmpDvDecsn", "event"),
    ("DS005", "위험", "영업정지", "bsnSp", "event"),
    ("DS005", "위험", "회생절차 개시신청", "ctrcvsBgrq", "event"),
    # DS001 공시정보
    ("DS001", "기본", "기업개황", "company", "corp"),
]

FINIDX_CODES = {"M210000": "수익성", "M220000": "안정성", "M230000": "성장성", "M240000": "활동성"}

DART_STATUS = {
    "000": "정상",
    "010": "등록되지 않은 키",
    "011": "사용할 수 없는 키",
    "012": "접근할 수 없는 IP",
    "013": "조회된 데이터 없음",
    "014": "파일이 존재하지 않음",
    "020": "요청 제한 초과",
    "021": "조회 가능한 회사 개수 초과",
    "100": "필드의 부적절한 값",
    "101": "부적절한 접근",
    "800": "시스템 점검",
    "900": "정의되지 않은 오류",
    "901": "개인정보 보유기간 만료 키",
}


# ---------------------------------------------------------------------------
# 유틸
# ---------------------------------------------------------------------------
def load_env(path):
    env = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("DART_API_KEY", "ECOS_API_KEY", "TARGET_STOCKS", "CORP_CODES", "BSNS_YEAR", "QUARTER_YEAR", "SLEEP_SEC"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


def http_get(url, params=None, timeout=30):
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "api-check/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


def mask(text, key):
    return text.replace(key, "***") if key else text


def token_estimate(text):
    """한국어 글자당 0.7~1.2, 영숫자 0.3~0.5 토큰으로 대략 추정."""
    h = len(re.findall(r"[가-힣]", text))
    a = len(re.findall(r"[A-Za-z0-9]", text))
    ws = len(re.findall(r"\s", text))
    o = len(text) - h - a - ws
    lo = h * 0.7 + a * 0.3 + o * 0.5 + ws * 0.1
    hi = h * 1.2 + a * 0.5 + o * 1.0 + ws * 0.25
    return int(lo), int(hi)


# ---------------------------------------------------------------------------
# OpenDART
# ---------------------------------------------------------------------------
def _download_corp_xml(key, xml_path):
    print("  고유번호 목록(corpCode.xml) 다운로드 중...")
    status, body = http_get(f"{DART}/corpCode.xml", {"crtfc_key": key}, timeout=180)
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            info = z.infolist()[0]
            data = z.read(info)
    except zipfile.BadZipFile:
        msg = body.decode("utf-8", "replace")[:300]
        sys.exit(f"[중단] corpCode.xml 응답이 ZIP이 아닙니다. 키를 확인하세요.\n응답: {mask(msg, key)}")
    print(f"  ZIP {len(body):,} bytes, XML {len(data):,} bytes (ZIP 안 표기 크기 {info.file_size:,})")
    xml_path.write_bytes(data)


def _scan_corp_xml(xml_path, stocks):
    """스트리밍으로 읽어 필요한 종목만 찾는다. 파일이 중간에 끊겨도 그 앞까지 찾은 값은 돌려준다."""
    found, complete = {}, True
    try:
        for _, el in ET.iterparse(str(xml_path), events=("end",)):
            if el.tag == "list":
                sc = (el.findtext("stock_code") or "").strip()
                if sc in stocks:
                    found[sc] = (el.findtext("corp_code") or "").strip()
                el.clear()
    except ET.ParseError as e:
        complete = False
        print(f"  [경고] XML 파싱이 중간에 멈췄습니다: {e}")
    return found, complete


def load_corp_codes(key, stocks, env):
    """종목코드 -> 고유번호 매핑.
    1순위: .env 의 CORP_CODES (예: 005930:00126380,028300:00000000)
    2순위: corpCode.xml (한 번 받으면 cache/ 에 저장, 깨져 있으면 한 번 다시 받음)"""
    manual = {}
    for pair in (env.get("CORP_CODES") or "").split(","):
        if ":" in pair:
            sc, cc = pair.split(":", 1)
            manual[sc.strip()] = cc.strip()
    if all(s in manual for s in stocks):
        return {s: manual[s] for s in stocks}

    CACHE.mkdir(exist_ok=True)
    xml_path = CACHE / "CORPCODE.xml"
    for attempt in (1, 2):
        if not xml_path.exists():
            _download_corp_xml(key, xml_path)
        found, complete = _scan_corp_xml(xml_path, stocks)
        found.update(manual)
        if all(s in found for s in stocks):
            if not complete:
                print("  필요한 종목은 모두 찾았으므로 계속 진행합니다.")
            return found
        if not complete and attempt == 1:
            print("  캐시 파일이 깨진 것으로 보여 다시 받습니다.")
            xml_path.unlink()
            continue
        break
    missing = [s for s in stocks if s not in found]
    print(f"  [경고] 고유번호를 찾지 못한 종목: {', '.join(missing)}")
    print("  .env 의 CORP_CODES 에 '종목코드:고유번호' 형식으로 직접 넣을 수 있습니다.")
    return found


def dart_call(key, endpoint, params):
    p = {"crtfc_key": key, **params}
    try:
        status, body = http_get(f"{DART}/{endpoint}.json", p)
    except urllib.error.HTTPError as e:
        return {"_http": e.code, "_error": f"HTTP {e.code} (endpoint 이름이 틀렸을 가능성)"}
    except Exception as e:  # noqa: BLE001
        return {"_error": f"{type(e).__name__}: {e}"}
    text = body.decode("utf-8", "replace")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"_error": "JSON이 아닌 응답 (endpoint 이름이 틀렸을 가능성)", "_body": mask(text[:300], key)}


def summarize_rows(data):
    rows = data.get("list") or []
    if isinstance(rows, dict):
        rows = [rows]
    fields = list(rows[0].keys()) if rows else []
    return rows, fields


# ---------------------------------------------------------------------------
# 실행
# ---------------------------------------------------------------------------
def main():
    env = load_env(BASE / ".env")
    key = env.get("DART_API_KEY", "")
    if not key or key.startswith("여기에"):
        sys.exit("[중단] .env 에 DART_API_KEY 를 넣어 주세요. (.env.example 참고)")

    stocks = DEFAULT_STOCKS
    if env.get("TARGET_STOCKS"):
        stocks = {s.strip(): s.strip() for s in env["TARGET_STOCKS"].split(",") if s.strip()}
        for s in stocks:
            stocks[s] = DEFAULT_STOCKS.get(s, s)

    year = env.get("BSNS_YEAR", "2025")           # 사업보고서 기준 연도
    q_year = env.get("QUARTER_YEAR", "2026")      # 분기보고서 확인 연도
    sleep = float(env.get("SLEEP_SEC", "0.3"))
    periods = [(year, "11011"), (q_year, "11014")]  # 사업보고서 + 3분기보고서
    end = date.today()
    bgn = end - timedelta(days=365 * 2)

    RAW.mkdir(parents=True, exist_ok=True)
    print("1) 고유번호 매핑")
    corp = load_corp_codes(key, stocks, env)
    for sc, name in stocks.items():
        print(f"   {name}({sc}) -> {corp.get(sc, '못 찾음')}")
    corp = {sc: cc for sc, cc in corp.items() if cc}
    if not corp:
        sys.exit("[중단] 대상 종목의 고유번호를 찾지 못했습니다.")

    print("2) API 호출")
    results = []  # (api tuple, company, period, status, rows, fields, chars, tok)
    total = 0
    for grp, elem, name, ep, kind in APIS:
        for sc, cc in corp.items():
            calls = []
            if kind == "periodic":
                for y, rc in periods:
                    calls.append((f"{y} {REPRT[rc]}", {"corp_code": cc, "bsns_year": y, "reprt_code": rc}))
            elif kind == "finall":
                for y, rc in periods:
                    calls.append((f"{y} {REPRT[rc]}", {"corp_code": cc, "bsns_year": y, "reprt_code": rc, "fs_div": "CFS"}))
            elif kind == "finidx":
                for code, label in FINIDX_CODES.items():
                    calls.append((f"{year} 사업/{label}", {"corp_code": cc, "bsns_year": year, "reprt_code": "11011", "idx_cl_code": code}))
            elif kind == "event":
                calls.append((f"{bgn:%Y%m%d}~{end:%Y%m%d}", {"corp_code": cc, "bgn_de": f"{bgn:%Y%m%d}", "end_de": f"{end:%Y%m%d}"}))
            else:
                calls.append(("-", {"corp_code": cc}))

            for label, params in calls:
                data = dart_call(key, ep, params)
                total += 1
                if "_error" in data:
                    st = data["_error"]
                    rows, fields = [], []
                else:
                    code = data.get("status", "?")
                    st = f"{code} {DART_STATUS.get(code, data.get('message', ''))}"
                    rows, fields = summarize_rows(data)
                compact = json.dumps(rows, ensure_ascii=False, separators=(",", ":")) if rows else ""
                lo, hi = token_estimate(compact) if compact else (0, 0)
                safe = re.sub(r"[^0-9A-Za-z가-힣_]+", "_", f"{ep}_{sc}_{label}")
                (RAW / f"{safe}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
                results.append(((grp, elem, name, ep), stocks[sc], label, st, len(rows), fields, len(compact), (lo, hi)))
                print(f"   [{grp}] {name:<22} {stocks[sc]:<8} {label:<18} {st}  rows={len(rows)}")
                if st.startswith("020"):
                    sys.exit("[중단] 요청 제한 초과. 내일 다시 실행하거나 SLEEP_SEC 를 늘리세요.")
                time.sleep(sleep)

    # 공시검색: 대상 기업 중 첫 번째, 최근 30일
    print("3) 공시검색(list.json)")
    first_sc, first_cc = next(iter(corp.items()))
    lst = dart_call(key, "list", {"corp_code": first_cc, "bgn_de": f"{end - timedelta(days=30):%Y%m%d}", "end_de": f"{end:%Y%m%d}", "page_count": "100"})
    (RAW / "list_recent30d.json").write_text(json.dumps(lst, ensure_ascii=False, indent=1), encoding="utf-8")
    list_status = lst.get("_error") or f"{lst.get('status')} {DART_STATUS.get(lst.get('status', ''), '')}"
    list_titles = [f"{x.get('rcept_dt')} {x.get('report_nm', '').strip()}" for x in (lst.get("list") or [])][:15]
    total += 1

    # ECOS (선택)
    ecos_note = "ECOS_API_KEY 없음 - 건너뜀"
    ecos_rows = []
    if env.get("ECOS_API_KEY"):
        print("4) ECOS 100대 통계지표")
        try:
            _, body = http_get(f"https://ecos.bok.or.kr/api/KeyStatisticList/{env['ECOS_API_KEY']}/json/kr/1/100")
            ej = json.loads(body.decode("utf-8", "replace"))
            (RAW / "ecos_key_statistics.json").write_text(json.dumps(ej, ensure_ascii=False, indent=1), encoding="utf-8")
            rows = (ej.get("KeyStatisticList") or {}).get("row") or []
            want = ("기준금리", "국고채", "회사채", "원/달러", "CD", "소비자물가")
            ecos_rows = [r for r in rows if any(w in r.get("KEYSTAT_NAME", "") for w in want)]
            ecos_note = f"정상, 전체 {len(rows)}개 지표 중 관심 지표 {len(ecos_rows)}개"
        except Exception as e:  # noqa: BLE001
            ecos_note = mask(f"오류: {type(e).__name__}: {e}", env["ECOS_API_KEY"])

    write_summary(results, list_status, list_titles, ecos_note, ecos_rows, total, stocks)
    print(f"\n완료: 호출 {total}회 -> results/summary.md 를 열어 보세요.")


def write_summary(results, list_status, list_titles, ecos_note, ecos_rows, total, stocks):
    by_api = {}
    for api, comp, label, st, n, fields, chars, tok in results:
        by_api.setdefault(api, []).append((comp, label, st, n, fields, chars, tok))

    out = ["# API 확인 결과", "", f"- 실행일: {date.today()}", f"- 대상: {', '.join(stocks.values())}", f"- 총 호출: {total}회", ""]
    out += ["## 1. API별 요약", "",
            "판정 기준: 정상 = 한 건이라도 `000`, 데이터 없음 = 모두 `013`, 확인 필요 = HTTP 오류나 JSON 아님(endpoint 이름 오류 가능)", "",
            "| 그룹 | 요소 | API | endpoint | 판정 | 정상/전체 | 평균 행 수 | 응답 토큰(평균, 추정) |",
            "|---|---|---|---|---|---|---|---|"]
    for (grp, elem, name, ep), rs in by_api.items():
        ok = [r for r in rs if r[2].startswith("000")]
        if ok:
            verdict = "정상"
        elif all(r[2].startswith("013") for r in rs):
            verdict = "데이터 없음"
        else:
            verdict = "확인 필요"
        avg_rows = sum(r[3] for r in ok) / len(ok) if ok else 0
        avg_tok = (sum(r[6][0] for r in ok) / len(ok), sum(r[6][1] for r in ok) / len(ok)) if ok else (0, 0)
        out.append(f"| {grp} | {elem} | {name} | `{ep}` | {verdict} | {len(ok)}/{len(rs)} | {avg_rows:.1f} | {avg_tok[0]:.0f}~{avg_tok[1]:.0f} |")

    out += ["", "## 2. 응답 필드 (정상 응답 첫 행 기준)", ""]
    for (grp, elem, name, ep), rs in by_api.items():
        ok = [r for r in rs if r[2].startswith("000") and r[4]]
        if ok:
            out.append(f"- **{name}** (`{ep}`): {', '.join(ok[0][4])}")

    out += ["", "## 3. 분기보고서(3분기) 조회 결과", "",
            "타법인 출자현황 등이 분기보고서에서도 오는지 확인하는 표입니다.", "",
            "| API | 기업 | 3분기 상태 | 행 수 |", "|---|---|---|---|"]
    for (grp, elem, name, ep), rs in by_api.items():
        for comp, label, st, n, *_ in rs:
            if "3분기" in label:
                out.append(f"| {name} | {comp} | {st} | {n} |")

    out += ["", "## 4. 호출별 상세", "", "| API | 기업 | 조회 조건 | 상태 | 행 수 |", "|---|---|---|---|---|"]
    for (grp, elem, name, ep), rs in by_api.items():
        for comp, label, st, n, *_ in rs:
            out.append(f"| {name} | {comp} | {label} | {st} | {n} |")

    out += ["", "## 5. 공시검색 (첫 번째 기업, 최근 30일)", "", f"- 상태: {list_status}"]
    out += [f"  - {t}" for t in list_titles] or ["  - (없음)"]

    out += ["", "## 6. ECOS", "", f"- {ecos_note}"]
    for r in ecos_rows:
        out.append(f"  - {r.get('CLASS_NAME', '')} / {r.get('KEYSTAT_NAME', '')}: {r.get('DATA_VALUE', '')} {r.get('UNIT_NAME', '')} ({r.get('CYCLE', '')})")

    (RESULTS / "summary.md").write_text("\n".join(out) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
