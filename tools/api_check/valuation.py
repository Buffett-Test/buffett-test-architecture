"""
샘플 기업의 시세와 PER·PBR·ROE (최근 4분기 합, 연결, 지배주주 기준)

- 필요: .env 의 DART_API_KEY, DATA_GO_KR_KEY
- 실행: python valuation.py [기준일 YYYYMMDD]   (생략하면 가장 최근 영업일)
- 재무는 기준일까지 제출된 정기보고서만 씁니다.
- PER = 시가총액(보통주+우선주) ÷ 최근 4분기 지배주주 순이익
- PBR = 시가총액 ÷ 최근 분기말 지배주주 자본
- ROE = 최근 4분기 지배주주 순이익 ÷ 최근 분기말 지배주주 자본
"""
import json
import re
import sys
import time
from datetime import datetime, timedelta
from urllib.parse import unquote

from check_apis import BASE, DART, http_get, load_corp_codes, load_env
from industry_count import latest_prices

STOCKS = {"005930": "삼성전자", "028300": "HLB"}
REPRT = {3: "11013", 6: "11012", 9: "11014", 12: "11011"}  # ponytail: 12월 결산 기업만
NI = "ifrs-full_ProfitLossAttributableToOwnersOfParent"
EQUITY = "ifrs-full_EquityAttributableToOwnersOfParent"


def pick_period(reports, base):
    """기준일까지 제출된 정기보고서 중 가장 최근 결산기간 (연, 월, 접수일)."""
    found = []
    for r in reports:
        m = re.search(r"(?:사업|반기|분기)보고서 \((\d{4})\.(\d{2})\)", r["report_nm"])
        if m and r["rcept_dt"] <= base:
            found.append((int(m[1]), int(m[2]), r["rcept_dt"]))
    if not found:
        sys.exit(f"[중단] {base} 까지 제출된 정기보고서가 없습니다.")
    year, month = max(found)[:2]
    return year, month, min(d for y, mo, d in found if (y, mo) == (year, month))


def periodic_reports(key, corp_code, base):
    begin = (datetime.strptime(base, "%Y%m%d") - timedelta(460)).strftime("%Y%m%d")
    _, body = http_get(f"{DART}/list.json", {
        "crtfc_key": key, "corp_code": corp_code, "bgn_de": begin, "end_de": base,
        "pblntf_ty": "A", "page_count": 100})
    d = json.loads(body)
    if d.get("status") != "000":
        sys.exit(f"[중단] 공시 목록 조회 실패: {d.get('status')} {d.get('message')}")
    time.sleep(0.2)
    return d["list"]


def statements(key, corp_code, year, reprt, base):
    _, body = http_get(f"{DART}/fnlttSinglAcntAll.json", {
        "crtfc_key": key, "corp_code": corp_code, "bsns_year": year, "reprt_code": reprt, "fs_div": "CFS"})
    d = json.loads(body)
    if d.get("status") != "000":
        sys.exit(f"[중단] 재무 조회 실패 {year}/{reprt}: {d.get('status')} {d.get('message')}")
    time.sleep(0.2)
    # API 는 최신 정정본의 값을 돌려주므로, 기준일 뒤에 정정됐으면 알린다
    filed = d["list"][0]["rcept_no"][:8]
    if filed > base:
        print(f"[주의] {year}/{reprt} 값은 기준일 뒤({filed}) 정정본입니다.")
    return d["list"]


def amount(rows, account_id, divs, field):
    ids = (account_id, account_id.replace("ifrs-full_", "ifrs_"))  # 2019년 보고서는 옛 접두어
    for r in rows:
        if r["account_id"] in ids and r["sj_div"] in divs and r.get(field):
            return int(r[field].replace(",", ""))
    sys.exit(f"[중단] 계정 없음: {account_id} {field}")


def main():
    env = load_env(BASE / ".env")
    dart_key, data_key = env.get("DART_API_KEY"), env.get("DATA_GO_KR_KEY")
    if not dart_key or not data_key:
        sys.exit("[중단] .env 에 DART_API_KEY 와 DATA_GO_KR_KEY 를 넣어 주세요.")
    base, rows = latest_prices(unquote(data_key), sys.argv[1] if len(sys.argv) > 1 else None)
    corp = load_corp_codes(dart_key, set(STOCKS), env)
    for code, name in STOCKS.items():
        # 같은 앞 5자리 = 보통주와 우선주
        shares = [x for x in rows if x["srtnCd"][:5] == code[:5]]
        common = next(x for x in shares if x["srtnCd"] == code)
        cap = sum(int(x["mrktTotAmt"]) for x in shares)
        year, month, filed = pick_period(periodic_reports(dart_key, corp[code], base), base)
        latest = statements(dart_key, corp[code], year, REPRT[month], base)
        inc = ("IS", "CIS")
        eq = amount(latest, EQUITY, ("BS",), "thstrm_amount")
        if month == 12:
            ni = amount(latest, NI, inc, "thstrm_amount")
            detail = f"{year} 연간 {ni/1e8:,.0f}억"
        else:
            annual = statements(dart_key, corp[code], year - 1, "11011", base)
            ni_annual = amount(annual, NI, inc, "thstrm_amount")
            ni_now = amount(latest, NI, inc, "thstrm_add_amount")
            ni_prev = amount(latest, NI, inc, "frmtrm_add_amount")
            ni = ni_annual + ni_now - ni_prev
            detail = f"{year-1} 연간 {ni_annual/1e8:,.0f}억, {year}.{month:02d} 누적 {ni_now/1e8:,.0f}억, 전년 동기 누적 {ni_prev/1e8:,.0f}억"
        print(f"\n## {name} ({code}) 시세 기준일 {base}")
        print(f"재무: {year}.{month:02d} 보고서까지 (제출 {filed})")
        print(f"종가 {int(common['clpr']):,}원 / 거래량 {int(common['trqu']):,}주 / 상장주식 {int(common['lstgStCnt']):,}주")
        for x in shares:
            print(f"  {x['itmsNm']} 시가총액 {int(x['mrktTotAmt'])/1e12:.2f}조")
        print(f"시가총액 합계 {cap/1e12:.2f}조")
        print(f"지배순이익: {detail}, 최근4분기 {ni/1e8:,.0f}억")
        print(f"지배자본({year}.{month:02d}말) {eq/1e8:,.0f}억")
        print(f"PER {f'{cap/ni:.1f}' if ni > 0 else '해당 없음(적자)'} / PBR {cap/eq:.2f} / ROE {ni/eq*100:.1f}%")


def demo():
    reports = [{"report_nm": "분기보고서 (2025.09)", "rcept_dt": "20251114"},
               {"report_nm": "사업보고서 (2025.12)", "rcept_dt": "20260310"},
               {"report_nm": "[기재정정]사업보고서 (2025.12)", "rcept_dt": "20260401"}]
    assert pick_period(reports, "20260309") == (2025, 9, "20251114")
    assert pick_period(reports, "20260310") == (2025, 12, "20260310")
    assert pick_period(reports, "20260501") == (2025, 12, "20260310")


if __name__ == "__main__":
    demo()
    main()
