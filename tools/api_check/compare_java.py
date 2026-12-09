"""
make_sample.py 산출물(md)과 데이터 서비스 /v1/elements(Java 이식) 결과를 같은 기업·기준일로 대조합니다 (A01-05).

- 실행: python compare_java.py 삼성전자=005930 HLB=028300 --date 20261208 [--url http://localhost:8081]
        먼저 make_sample.py 로 docs/data/samples/{기준일}/{기업}_통합_입력.md 를 만들고,
        데이터 서비스에 /admin/dart/collect 로 같은 기업·기준일을 수집해 둡니다.
- 비교: ① 핵심 재무 값(억원 반올림), 요소별 출처 보고서 기간, 결측 표시(찾지 못함·해당 없음), 발췌 줄
- 운영 규칙 때문에 일부러 다른 것은 '규칙'으로 표시합니다: ⑪ 제재는 최신 정기보고서 기준, 마감 후 정정본 제외
"""
import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

SAMPLES = Path(__file__).resolve().parent.parent.parent / "docs" / "data" / "samples"
ELEMENTS = {"②": "segments", "④": "businessOverview", "⑤": "operatingTrends", "⑥": "rnd", "⑦": "industryChanges",
            "⑧": "mdna", "⑩": "contingencies", "⑪": "sanctions", "⑬": "disclosures", "⑭": "subsequentEvents"}
STRUCTURED = {"①": "coreFinancials", "③": "shareholderReturns", "⑨": "audit", "⑫": "governance", "⑮": "listedHoldings"}
# 출처가 일부러 다른 요소
INTENDED = {"⑪": "규칙(최신 정기보고서 기준)", "⑨": "의도(감사의견은 사업보고서 당기 행에서 읽음)"}
CORE = {"매출": "revenue", "영업이익": "operatingIncome", "지배순이익": "netIncomeControlling", "순이익": "netIncome",
        "자산": "totalAssets", "부채": "totalLiabilities", "자본총계": "totalEquity", "지배자본": "equityControlling",
        "자본": "totalEquity", "영업활동현금흐름": "cfo"}


def parts(md):
    """{요소 번호: (머리 태그 기간, 본문)}"""
    out = {}
    for m in re.finditer(r"^## ([①-⑮])([^\n]*)\n(.*?)(?=^## |\Z)", md, re.S | re.M):
        tag = re.search(r"\[[^\]]*-(\d{4}\.\d{2})-[^\]]*\]", m[2])
        out[m[1]] = (tag[1] if tag else None, m[3])
    return out


def table(text):
    """첫 md 표들: {행 이름: {열 이름: 억원 정수 또는 None}}"""
    got = {}
    for block in re.findall(r"((?:^\|.*\|\n)+)", text, re.M):
        lines = block.strip().splitlines()
        head = [c.strip() for c in lines[0].strip("|").split("|")]
        for line in lines[2:]:
            cells = [c.strip() for c in line.strip("|").split("|")]
            got[cells[0]] = {h: (None if v in ("—", "-") else int(v.replace(",", "")) if re.fullmatch(r"-?[\d,]+", v) else v)
                             for h, v in zip(head[1:], cells[1:])}
    return got


def column_period(col, latest):
    """md 열 이름 → Java 행 period"""
    if m := re.fullmatch(r"(\d{4})", col):
        return f"FY{m[1]}"
    if m := re.fullmatch(r"(\d{4}) 1~(\d+)월", col):
        return f"{m[1]}Q{int(m[2]) // 3}"
    if re.fullmatch(r"\d{4}\.\d{2}", col):
        return latest
    return None


def eok(v):
    return None if v is None else round(v / 1e8)


def compare(name, code, date, url):
    md = (SAMPLES / f"{date[:4]}-{date[4:6]}-{date[6:]}" / f"{name}_통합_입력.md").read_text()
    js = json.loads(urllib.request.urlopen(f"{url}/v1/elements?stockCode={code}&baseDate={date}").read())
    src = {s["sourceId"]: s["periodEnd"][:7].replace("-", ".") for s in js["sources"]}
    p = parts(md)
    rows = js["sections"]["coreFinancials"]["rows"]
    latest = next(r["period"] for r in rows if r["periodType"] == "CUMULATIVE" or r["periodType"] == "FY")
    by_period = {}
    for r in rows:
        by_period.setdefault(r["period"], r)  # 같은 기간이면 누계 행(먼저 나옴)

    print(f"\n===== {name} ({code}) 기준일 {date}")
    if js["issues"]:
        print("  마감 후 정정본으로 뺀 응답:", ", ".join(f"{i['data']}({i['rceptNo']})" for i in js["issues"]))

    # ① 값
    same = diff = 0
    for label, cols in table(p["①"][1]).items():
        key = CORE.get(label)
        for col, v in cols.items():
            per = column_period(col, latest)
            if key is None or per not in by_period or not isinstance(v, int):
                continue
            j = eok(by_period[per].get(key))
            if j == v:
                same += 1
            else:
                diff += 1
                print(f"  ① 값 다름 {label} {col}: python {v:,} / java {j}")
    print(f"  ① 값: 일치 {same}, 다름 {diff}")

    # 출처 기간
    for num, key in {**STRUCTURED, **ELEMENTS}.items():
        tag = p.get(num, (None,))[0]
        if num in ELEMENTS:
            ids = [i for e in js["excerpts"] if e["section"] == key and e["field"] is None for i in e["sourceIds"]][:1]
        else:
            ids = js["sections"][key]["sourceIds"][:1]
        java = src.get(ids[0]) if ids else None
        mark = "일치" if tag == java else INTENDED.get(num, "다름")
        if mark != "일치":
            print(f"  {num} 출처 {mark}: python {tag} / java {java}")

    # 결측 표시와 발췌 줄
    for num, key in ELEMENTS.items():
        body = p[num][1]
        py_lines = [l[2:] for l in body.splitlines() if l.startswith("> ") and l != "> …(이하 생략)"]
        py_missing = "찾지 못함" in body and not py_lines
        py_none = bool(re.search(r"해당\s*사항\s*없", body)) and len(py_lines) <= 1
        items = [e for e in js["excerpts"] if e["section"] == key]
        presence = items[0]["presence"] if items else None
        java_lines = [l for e in items for l in e["lines"]]
        py_not_here = bool(py_lines) and all(re.search(r"기재하지 않|기재 예정", l) for l in py_lines)
        expect = "NOT_FOUND" if py_missing else "NONE" if py_none else "NOT_APPLICABLE" if py_not_here else "PRESENT"
        common = len(set(py_lines) & set(java_lines))
        note = ""
        if presence != expect:
            note = " ← 규칙(⑪ 최신 보고서 기준)" if num == "⑪" else " ← 확인 필요"
        elif presence == "PRESENT" and (common != len(py_lines) or common != len(set(java_lines))):
            note = f" (발췌 python {len(py_lines)}줄 / java {len(java_lines)}줄, 공통 {common})"
        if note:
            print(f"  {num} {key}: python {expect} / java {presence}{note}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("companies", nargs="+", help="기업명=종목코드")
    ap.add_argument("--date", required=True)
    ap.add_argument("--url", default="http://localhost:8081")
    a = ap.parse_args()
    for c in a.companies:
        name, code = c.split("=")
        compare(name, code, a.date, a.url)


def demo():
    assert column_period("2025 1~9월", "2026Q3") == "2025Q3" and column_period("2026.09", "2026Q3") == "2026Q3"
    t = table("| 손익 | 2024 | 2025 |\n|---|---|---|\n| 매출 | 3,008,709 | — |\n")
    assert t == {"매출": {"2024": 3008709, "2025": None}}
    assert eok(300870900000000) == 3008709


if __name__ == "__main__":
    demo()
    sys.exit(main())
