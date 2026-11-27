"""
코스피200 / 코스닥150 근사 업종별 기업 수 (시가총액 상위 기준)

- 정확한 구성종목이 아니라 시장별 시가총액 상위 200 / 150개를 쓴 근사치입니다.
- 필요: .env 의 DART_API_KEY, DATA_GO_KR_KEY (공공데이터포털 개인 인증키 하나. 인코딩/디코딩 어느 쪽이든 가능)
- 실행: python industry_count.py [기준일 YYYYMMDD]   (생략하면 가장 최근 영업일)
- 결과: results/industry_count.md, cache/company/*.json (재실행 시 재사용)
"""
import json
import sys
import time
from urllib.parse import unquote
from collections import Counter
from datetime import date, timedelta

from check_apis import BASE, CACHE, DART, RESULTS, http_get, load_corp_codes, load_env

PRICE_URL = "https://apis.data.go.kr/1160100/GetStockSecuritiesInfoService_V2/getStockPriceInfo_V2"
TOP = {"KOSPI": 200, "KOSDAQ": 150}

# 한국표준산업분류(10차) 중분류(2자리) 이름. 없는 코드는 코드만 표시.
DIV = {
    "01": "농업", "02": "임업", "03": "어업", "05": "석탄·원유·천연가스 광업", "06": "금속 광업",
    "07": "비금속광물 광업", "08": "광업 지원 서비스업",
    "10": "식료품 제조", "11": "음료 제조", "12": "담배 제조", "13": "섬유제품 제조",
    "14": "의복·모피 제조", "15": "가죽·가방·신발 제조", "16": "목재·나무제품 제조",
    "17": "펄프·종이 제조", "18": "인쇄·기록매체 복제", "19": "코크스·석유정제품 제조",
    "20": "화학물질·화학제품 제조", "21": "의료용 물질·의약품 제조", "22": "고무·플라스틱 제조",
    "23": "비금속 광물제품 제조", "24": "1차 금속 제조", "25": "금속가공제품 제조",
    "26": "전자부품·컴퓨터·영상·음향·통신장비 제조", "27": "의료·정밀·광학기기 제조",
    "28": "전기장비 제조", "29": "기타 기계·장비 제조", "30": "자동차·트레일러 제조",
    "31": "기타 운송장비 제조", "32": "가구 제조", "33": "기타 제품 제조",
    "35": "전기·가스·증기 공급업", "36": "수도업", "38": "폐기물 처리·원료 재생업",
    "41": "종합 건설업", "42": "전문직별 공사업",
    "45": "자동차·부품 판매업", "46": "도매·상품 중개업", "47": "소매업",
    "49": "육상 운송업", "50": "수상 운송업", "51": "항공 운송업", "52": "창고·운송 관련 서비스업",
    "55": "숙박업", "56": "음식점·주점업",
    "58": "출판업", "59": "영상·오디오 제작·배급업", "60": "방송업", "61": "우편·통신업",
    "62": "컴퓨터 프로그래밍·시스템 통합업", "63": "정보서비스업",
    "64": "금융업(지주회사 포함)", "65": "보험·연금업", "66": "금융·보험 관련 서비스업",
    "68": "부동산업", "70": "연구개발업", "71": "전문 서비스업", "72": "건축기술·엔지니어링 서비스업",
    "73": "기타 전문·과학기술 서비스업", "74": "사업시설 관리·조경 서비스업", "75": "사업지원 서비스업",
    "76": "임대업", "85": "교육서비스업", "86": "보건업", "90": "창작·예술·여가 서비스업",
    "91": "스포츠·오락 서비스업", "96": "개인 서비스업",
}


def is_common_stock(code, name):
    # ponytail: 보통주는 종목코드 끝자리가 0이라는 규칙 + 이름 필터. 지수 규정의 제외 조건 전부를 재현하지는 않음
    if not code or code[-1] != "0":
        return False
    return not any(w in name for w in ("스팩", "기업인수목적", "리츠"))


def latest_prices(key, base_date=None):
    """기준일의 전 종목 시세. 기준일이 없으면 오늘부터 거꾸로 영업일을 찾는다."""
    days = [base_date] if base_date else [(date.today() - timedelta(d)).strftime("%Y%m%d") for d in range(10)]
    for d in days:
        rows, page = [], 1
        while True:
            _, body = http_get(PRICE_URL, {"serviceKey": key, "numOfRows": 1000, "pageNo": page,
                                           "resultType": "json", "basDt": d})
            try:
                res = json.loads(body)["response"]["body"]
            except (ValueError, KeyError):
                sys.exit(f"[중단] 시세 API 응답을 읽지 못했습니다: {body[:200]!r}")
            items = res.get("items") or {}
            items = items.get("item", []) if isinstance(items, dict) else []
            rows += items
            if len(rows) >= int(res.get("totalCount", 0)) or not items:
                break
            page += 1
            time.sleep(0.3)
        if rows:
            return d, rows
    sys.exit("[중단] 최근 10일 안에 시세가 있는 날을 찾지 못했습니다.")


def pick_top(rows):
    picked = {}
    for mkt, n in TOP.items():
        r = [x for x in rows if x.get("mrktCtg") == mkt and is_common_stock(x.get("srtnCd", ""), x.get("itmsNm", ""))]
        r.sort(key=lambda x: int(x.get("mrktTotAmt") or 0), reverse=True)
        picked[mkt] = r[:n]
    return picked


def company(key, corp_code, sleep):
    f = CACHE / "company" / f"{corp_code}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    _, body = http_get(f"{DART}/company.json", {"crtfc_key": key, "corp_code": corp_code})
    d = json.loads(body)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    time.sleep(sleep)
    return d


def division(induty_code):
    return (induty_code or "").strip()[:2] or "미확인"


def main():
    env = load_env(BASE / ".env")
    dart_key, data_key = env.get("DART_API_KEY"), env.get("DATA_GO_KR_KEY")
    if not dart_key or not data_key:
        sys.exit("[중단] .env 에 DART_API_KEY 와 DATA_GO_KR_KEY 를 넣어 주세요.")
    data_key = unquote(data_key)  # 인코딩/디코딩 어느 쪽 키를 넣어도 동작
    sleep = float(env.get("SLEEP_SEC", "0.2"))

    base, rows = latest_prices(data_key, sys.argv[1] if len(sys.argv) > 1 else None)
    picked = pick_top(rows)
    stocks = {x["srtnCd"] for v in picked.values() for x in v}
    corp = load_corp_codes(dart_key, stocks, env)

    lines = [f"# 업종별 기업 수 (시가총액 상위 근사)\n", f"- 시세 기준일: {base}",
             "- 코스피 상위 200, 코스닥 상위 150 (보통주, 스팩·리츠 제외). **실제 지수 구성종목과 다를 수 있음**",
             "- 업종은 OpenDART 기업개황의 업종코드(한국표준산업분류) 앞 2자리(중분류)\n"]
    for mkt, items in picked.items():
        cnt, missing = Counter(), []
        for x in items:
            cc = corp.get(x["srtnCd"])
            if not cc:
                missing.append(x["itmsNm"])
                cnt["미확인"] += 1
                continue
            d = company(dart_key, cc, sleep)
            cnt[division(d.get("induty_code"))] += 1
        lines += [f"## {mkt} ({len(items)}개)\n", "| 중분류 | 업종 | 기업 수 |", "| --- | --- | ---: |"]
        for k, n in cnt.most_common():
            lines.append(f"| {k} | {DIV.get(k, '')} | {n} |")
        if missing:
            lines.append(f"\n고유번호 또는 업종을 찾지 못한 종목: {', '.join(missing)}")
        lines.append("")
    RESULTS.mkdir(exist_ok=True)
    out = RESULTS / "industry_count.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"\n저장: {out}")


if __name__ == "__main__":
    main()
