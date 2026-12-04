"""
샘플 기업의 시세와 PER·PBR·ROE (최근 4분기 합, 연결, 지배주주 기준)

- 필요: .env 의 DART_API_KEY, DATA_GO_KR_KEY
- 실행: python valuation.py [기준일 YYYYMMDD]
- PER = 시가총액(보통주+우선주) ÷ 최근 4분기 지배주주 순이익
- PBR = 시가총액 ÷ 최근 분기말 지배주주 자본
- ROE = 최근 4분기 지배주주 순이익 ÷ 최근 분기말 지배주주 자본
"""
import json
import sys
import time
from urllib.parse import unquote

from check_apis import BASE, DART, http_get, load_corp_codes, load_env
from industry_count import latest_prices

STOCKS = {"005930": "삼성전자", "028300": "HLB"}
YEAR = 2026  # 최근 분기보고서: 이 해 3분기
NI = "ifrs-full_ProfitLossAttributableToOwnersOfParent"
EQUITY = "ifrs-full_EquityAttributableToOwnersOfParent"


def statements(key, corp_code, year, reprt):
    _, body = http_get(f"{DART}/fnlttSinglAcntAll.json", {
        "crtfc_key": key, "corp_code": corp_code, "bsns_year": year, "reprt_code": reprt, "fs_div": "CFS"})
    d = json.loads(body)
    if d.get("status") != "000":
        sys.exit(f"[중단] 재무 조회 실패 {year}/{reprt}: {d.get('status')} {d.get('message')}")
    time.sleep(0.2)
    return d["list"]


def amount(rows, account_id, divs, field):
    for r in rows:
        if r["account_id"] == account_id and r["sj_div"] in divs and r.get(field):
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
        annual = statements(dart_key, corp[code], YEAR - 1, "11011")
        q3 = statements(dart_key, corp[code], YEAR, "11014")
        inc = ("IS", "CIS")
        ni_annual = amount(annual, NI, inc, "thstrm_amount")
        ni_now = amount(q3, NI, inc, "thstrm_add_amount")
        ni_prev = amount(q3, NI, inc, "frmtrm_add_amount")
        ni = ni_annual + ni_now - ni_prev
        eq = amount(q3, EQUITY, ("BS",), "thstrm_amount")
        print(f"\n## {name} ({code}) 시세 기준일 {base}")
        print(f"종가 {int(common['clpr']):,}원 / 거래량 {int(common['trqu']):,}주 / 상장주식 {int(common['lstgStCnt']):,}주")
        for x in shares:
            print(f"  {x['itmsNm']} 시가총액 {int(x['mrktTotAmt'])/1e12:.2f}조")
        print(f"시가총액 합계 {cap/1e12:.2f}조")
        print(f"지배순이익: {YEAR-1} 연간 {ni_annual/1e8:,.0f}억, {YEAR} 3Q누적 {ni_now/1e8:,.0f}억, 전년 3Q누적 {ni_prev/1e8:,.0f}억, 최근4분기 {ni/1e8:,.0f}억")
        print(f"지배자본({YEAR} 3Q말) {eq/1e8:,.0f}억")
        print(f"PER {f'{cap/ni:.1f}' if ni > 0 else '해당 없음(적자)'} / PBR {cap/eq:.2f} / ROE {ni/eq*100:.1f}%")


if __name__ == "__main__":
    main()
