"""
기업명(또는 종목코드)과 기준일을 받아 평가 입력 md(15개 요소 + 시세·가치지표 + 5년 시세 추이)를 만듭니다. AI 요약은 하지 않습니다.

- 시세·가치지표와 시세 추이는 {기준일}_price/{기업}_시세.md 에 따로 저장 (git 제외, 재배포 금지)
- 필요: .env 의 DART_API_KEY, DATA_GO_KR_KEY, KRX_API_KEY (선택: TARGET_STOCKS, CORP_CODES)
- 실행: python make_sample.py [기업명|종목코드 ...] [--date YYYYMMDD]
        기업을 생략하면 TARGET_STOCKS, 날짜를 생략하면 가장 최근 영업일
- 결과: docs/data/samples/{기준일}/{기업}_통합_입력.md (하위 폴더에 같은 파일이 있으면 그 자리에 덮어씀)
- ①③⑨⑫⑮는 OpenDART 구조화 API, 나머지는 보고서 원문의 해당 절을 규칙으로 잘라 넣습니다.
- 기준일까지 제출된 정기보고서만 씁니다. 응답과 원문은 cache/ 에 저장합니다.
"""
import argparse
import hashlib
import html
import io
import json
import re
import sys
import time
import zipfile
from urllib.parse import unquote

import prices
import valuation
from check_apis import BASE, CACHE, DART, _scan_corp_xml, http_get, load_corp_codes, load_env
from industry_count import latest_prices
from valuation import REPRT, periodic_reports, pick_period

SAMPLES = BASE.parent.parent / "docs" / "data" / "samples"
IS, BS, CF = ("IS", "CIS"), ("BS",), ("CF",)
REVENUE = (["ifrs-full_Revenue"], ["매출액", "수익(매출액)", "영업수익", "매출"])
OP = (["dart_OperatingIncomeLoss"], ["영업이익", "영업이익(손실)", "영업손실"])
NI_OWN = (["ifrs-full_ProfitLossAttributableToOwnersOfParent"], ["지배기업소유주지분"])  # 이름은 첫 행(순이익)
NI_ALL = (["ifrs-full_ProfitLoss"], ["당기순이익", "당기순이익(손실)", "분기순이익", "반기순이익"])
EQ_OWN = (["ifrs-full_EquityAttributableToOwnersOfParent"], [])
EQ_ALL = (["ifrs-full_Equity"], ["자본총계"])
ASSETS = (["ifrs-full_Assets"], ["자산총계"])
DEBT = (["ifrs-full_Liabilities"], ["부채총계"])
CFO = (["ifrs-full_CashFlowsFromUsedInOperatingActivities"], ["영업활동현금흐름", "영업활동으로 인한 현금흐름", "영업활동으로부터의 순현금유입"])


def cached_get(url, params=None, timeout=30):
    shown = {k: v for k, v in (params or {}).items() if k != "crtfc_key"}
    f = CACHE / "dart" / (hashlib.sha1(json.dumps([url, shown], sort_keys=True).encode()).hexdigest() + ".json")
    if f.exists():
        return 200, f.read_bytes()
    status, body = http_get(url, params, timeout)
    if json.loads(body).get("status") in ("000", "013"):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(body)
    time.sleep(0.2)
    return status, body


valuation.http_get = cached_get  # 공시 목록도 캐시


def api(key, endpoint, corp_code, year, reprt, **extra):
    _, body = cached_get(f"{DART}/{endpoint}.json",
                         {"crtfc_key": key, "corp_code": corp_code, "bsns_year": year, "reprt_code": reprt, **extra})
    d = json.loads(body)
    if d.get("status") not in ("000", "013"):
        sys.exit(f"[중단] {endpoint} 조회 실패 {year}/{reprt}: {d.get('status')} {d.get('message')}")
    return d.get("list", [])


def pick(rows, divs, field, ids, names=()):
    """계정 ID(옛 접두어 포함) 우선, 없으면 계정명. 값이 없으면 None."""
    ids = [i for a in ids for i in (a, a.replace("ifrs-full_", "ifrs_"))]
    for key, wanted in (("account_id", ids), ("account_nm", names)):
        for w in wanted:
            for r in rows:
                v = (r.get(field) or "").replace(",", "")
                if r["sj_div"] in divs and r.get(key, "").replace(" ", "") == w.replace(" ", "") and v not in ("", "-"):
                    return int(v)
    return None


def eok(v):
    return "—" if v is None else f"{v/1e8:,.0f}"


def num(s):
    s = (s or "").replace(",", "")
    return int(s) if re.fullmatch(r"-?\d+", s) else None


def one(s):
    return re.sub(r"\s+", " ", s or "-").strip()


def norm(name):
    return re.sub(r"\(\*\d*\)|\(주\d*\)|\*\d*\)?|\([^()]*상장\)|㈜|주식회사|\s", "", name).lower()


def table(head, rows):
    if not rows:
        return "- 값 없음"
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] +
                     ["| " + " | ".join(str(c) for c in r) + " |" for r in rows])


# ── 원문 발췌 ─────────────────────────────────────────────
def to_sections(xml):
    """<TITLE> 기준으로 [(제목, 본문)]"""
    x = re.sub(r"<TITLE[^>]*>(.*?)</TITLE>", lambda m: "\n§" + re.sub(r"\s+", " ", m[1]) + "\n", xml, flags=re.S)
    x = re.sub(r"</(TD|TH|TE|TU)>", " | ", x)
    x = re.sub(r"</(TR|P)>", "\n", x)
    x = html.unescape(re.sub(r"<[^>]+>", "", x))
    x = re.sub(r"[ \t\xa0]+", " ", x)
    x = re.sub(r"\| ?\n(?=[^§\n]{0,40}\|)", "| ", x)  # 표 칸마다 끊긴 줄 잇기
    x = re.sub(r"\n\s*\n+", "\n", x)
    out = []
    for part in x.split("\n§")[1:]:
        title, _, body = part.partition("\n")
        out.append((title.strip(), body.strip()))
    return out


def get(sections, parent, name=None):
    """대목차(로마숫자) 아래의 소목차 본문. name 이 없으면 대목차 전체."""
    inside, got = False, []
    for title, body in sections:
        if re.match(r"[IVX]+\. ", title):
            inside = title.startswith(parent + ". ")
            if inside and name is None:
                got.append(body)
            continue
        if inside and (name is None or name in title):
            got.append(body)
    return "\n".join(got)


def lines_of(text):
    return [p.strip() for p in re.split(r"\n|(?<=다\.)", text) if p.strip(" |")]


def cut(lines, cap, width=300):
    """중복과 고정 문구를 빼고 분량 상한까지"""
    seen, got, size = set(), [], 0
    for p in lines:
        p = re.sub(r"(\| ){2,}", "| ", p)[:width]
        if p in seen or re.search(r"예측정보|조직도|\.jpg", p):
            continue
        seen.add(p)
        if size + len(p) > cap:
            got.append("…(이하 생략)")
            break
        got.append(p)
        size += len(p)
    return "\n".join(f"> {p}" for p in got) if got else "- 이 절에서 찾지 못함(없다는 뜻은 아님)"


def hits(text, pattern, cap):
    return cut([p for p in lines_of(text) if re.search(pattern, p)], cap)


def blocks(text, pattern, before, after, need=None, limit=1):
    """pattern 에 맞는 줄과 앞뒤 줄. need 가 있으면 앞쪽 줄에 그 말이 있을 때만."""
    lines, got, end = lines_of(text), [], 0
    for i, p in enumerate(lines):
        if i < end or not re.search(pattern, p):
            continue
        if need and not any(re.search(need, x) for x in lines[max(0, i - before):i]):
            continue
        end = i + after + 1
        got += lines[max(0, i - before):end]
        limit -= 1
        if not limit:
            break
    return got


def holder_rows(rows):
    """합계, 본인·최대주주로 적힌 행, 지분율이 가장 큰 행"""
    ratio = lambda r: float(r.get("trmend_posesn_stock_qota_rt") or 0) \
        if re.fullmatch(r"\d+(\.\d+)?", r.get("trmend_posesn_stock_qota_rt") or "") else 0.0
    people = [r for r in rows if one(r.get("nm")) not in ("계", "-")]
    top = max(people, key=ratio, default=None)
    return [r for r in rows if one(r.get("nm")) == "계" or r is top
            or (r in people and re.search(r"최대주주$|^최대주주|본인|本人", one(r.get("relate"))))]


def document(key, rcept_no):
    f = CACHE / "doc" / f"{rcept_no}.zip"
    if not f.exists():
        _, body = http_get(f"{DART}/document.xml", {"crtfc_key": key, "rcept_no": rcept_no}, timeout=180)
        zipfile.ZipFile(io.BytesIO(body))  # ZIP 이 아니면 여기서 실패
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(body)
        time.sleep(0.5)
    raw = zipfile.ZipFile(f).read(f"{rcept_no}.xml")
    try:
        return to_sections(raw.decode("utf-8"))
    except UnicodeDecodeError:
        return to_sections(raw.decode("cp949", "replace"))


# ── 만들기 ────────────────────────────────────────────────
def periods(reports, date):
    """기준일까지 제출된 정기보고서: {(연, 월): 접수번호(최신 정정본)}"""
    got = {}
    for r in reports:
        m = re.search(r"(?:사업|반기|분기)보고서 \((\d{4})\.(\d{2})\)", r["report_nm"])
        if m and r["rcept_dt"] <= date:
            k = (int(m[1]), int(m[2]))
            got[k] = max(got.get(k, ""), r["rcept_no"])
    return got


def listed_names(key, rows):
    """상장 종목명과, 종목명에 영문이 있는 회사의 법정 명칭(예: HPSP -> 에이치피에스피)"""
    names = {norm(x["itmsNm"]) for x in rows}
    latin = {x["srtnCd"] for x in rows if re.search("[A-Za-z]", x["itmsNm"])}
    found, _ = _scan_corp_xml(CACHE / "CORPCODE.xml", latin)
    for corp_code in sorted(found.values()):
        d = json.loads(cached_get(f"{DART}/company.json", {"crtfc_key": key, "corp_code": corp_code})[1])
        if d.get("status") == "000":
            names.add(norm(d["corp_name"]))
    return names


def build(key, corp_code, code, date, rows, history, listed):
    reports = periodic_reports(key, corp_code, date)
    year, month, filed = pick_period(reports, date)  # ponytail: 12월 결산 기업만
    got = periods(reports, date)
    annual = max((k for k in got if k[1] == 12), default=None)
    holding = max((k for k in got if k[1] in (6, 12)), default=None)  # ⑪⑮: 반기·사업보고서
    previous = max((k for k in got if k < (year, month)), default=None)
    if annual is None:
        raise ValueError("기준일까지 제출된 사업보고서가 없음")
    issues = []

    def fin(y, m, fs):
        r = api(key, "fnlttSinglAcntAll", corp_code, y, REPRT[m], fs_div=fs)
        if r and r[0]["rcept_no"][:8] > date:
            issues.append(f"{y}.{m:02d} 재무 값은 기준일 뒤({r[0]['rcept_no'][:8]}) 정정본")
        return r

    fs = "CFS" if fin(year, month, "CFS") else "OFS"
    q = fin(year, month, fs)
    a = q if month == 12 else fin(year - 1, 12, fs)
    if not q or not a:
        raise ValueError("재무제표 API 값 없음")
    own = fs == "CFS" and pick(q, BS, "thstrm_amount", *EQ_OWN) is not None
    label = "지배" if own else ""

    # ① 열 구성
    if month == 12:
        flow_cols = [(f"{year-2}", a, "bfefrmtrm_amount"), (f"{year-1}", a, "frmtrm_amount"), (f"{year}", a, "thstrm_amount")]
        bs_cols = cf_cols = flow_cols
    else:
        base = [(f"{year-2}", a, "frmtrm_amount"), (f"{year-1}", a, "thstrm_amount")]
        flow_cols = base + [(f"{year-1} 1~{month}월", q, "frmtrm_add_amount"), (f"{year} 1~{month}월", q, "thstrm_add_amount")]
        bs_cols = cf_cols = base + [(f"{year}.{month:02d}", q, "thstrm_amount")]

    def values(cols, acc, divs):
        return [pick(r, divs, f, *acc) for _, r, f in cols]

    revenue, op = values(flow_cols, REVENUE, IS), values(flow_cols, OP, IS)
    ni = values(flow_cols, NI_OWN if own else NI_ALL, IS)
    note = ""
    if own:  # 지배순이익 구분이 없는 기간은 전체 순이익
        total = values(flow_cols, NI_ALL, IS)
        filled = [flow_cols[i][0] for i in range(len(ni)) if ni[i] is None and total[i] is not None]
        ni = [t if v is None else v for v, t in zip(ni, total)]
        if filled:
            note = f"\n- 지배순이익이 따로 표시되지 않은 기간({', '.join(filled)})은 전체 순이익"
            issues.append("일부 기간 전체 순이익으로 대체")
    ttm = ni[-1] if month == 12 else None if None in ni[1:] else ni[1] - ni[2] + ni[3]
    assets, debt = values(bs_cols, ASSETS, BS), values(bs_cols, DEBT, BS)
    total_eq, eq = values(bs_cols, EQ_ALL, BS), values(bs_cols, EQ_OWN if own else EQ_ALL, BS)
    cfo = values(cf_cols, CFO, CF)
    ratio = ["—" if None in (d, e) or e <= 0 else f"{d/e*100:.1f}%" for d, e in zip(debt, total_eq)]
    row = lambda n, v: [n] + [eok(x) for x in v]
    one_rows = [row("매출", revenue), row("영업이익", op), row(label + "순이익", ni)]
    two_rows = [row("자산", assets), row("부채", debt), row("자본총계", total_eq), row(label + "자본", eq),
                ["부채비율"] + ratio, row("영업활동현금흐름", cfo)]
    extra = []
    for r in q:
        n, v = r["account_nm"].strip(), num(r.get("thstrm_amount"))
        if v is None:
            continue
        if n == "차입금":  # 같은 이름의 유동·비유동 구분
            n = "장기차입금" if re.search(r"Noncurrent|Longterm", r.get("account_id", "")) else "단기차입금"
        if r["sj_div"] == "CF" and re.search(r"^(투자활동|재무활동)|유형자산의 ?취득", n):
            extra.append(f"{n}(누적) {eok(v)}")
        elif r["sj_div"] == "BS" and re.search(r"현금및현금성|단기금융상품|^유동자산|^유동부채|차입금|^사채|재고자산", n):
            extra.append(f"{n} {eok(v)}")
        elif month != 12 and r["sj_div"] in IS and re.search(r"^(매출액|수익\(매출액\)|영업수익|영업이익|영업손실)", n):
            extra.append(f"{n}({month-2}~{month}월 석 달) {eok(v)}, 전년 동기 {eok(num(r.get('frmtrm_q_amount')))}")

    if month != 12:  # 순이익·영업활동현금흐름의 분기 단독 값
        single = pick(q, IS, "thstrm_amount", *NI_ALL)
        if single is not None:
            extra.append(f"전체 순이익({month-2}~{month}월 석 달) {eok(single)}, 전년 동기 {eok(pick(q, IS, 'frmtrm_q_amount', *NI_ALL))}")
        before = fin(year, month - 3, fs) if month > 3 else []
        cum, last = cfo[-1], pick(before, CF, "thstrm_amount", *CFO) if before else 0
        if None not in (cum, last):
            extra.append(f"영업활동현금흐름({month-2}~{month}월 석 달) {eok(cum - last)}")

    # 구조화 API: ③⑨⑫⑮
    rp = REPRT[month]
    div = [[r["se"], r.get("stock_knd") or "-", r.get("thstrm"), r.get("frmtrm"), r.get("lwfr")]
           for r in api(key, "alotMatter", corp_code, year, rp)
           if re.search(r"주당 ?현금배당금|현금배당금총액|현금배당성향|현금배당수익률", r["se"]) and r.get("stock_knd") != "우선주"]
    since = f"{int(date[:4])-3}{date[4:]}"
    capital = []
    for r in api(key, "irdsSttus", corp_code, year, rp):
        day = re.sub(r"\D", "", r.get("isu_dcrs_de") or "")
        if len(day) == 8 and day >= since:
            capital.append([day, one(r.get("isu_dcrs_stle")), one(r.get("isu_dcrs_stock_knd")),
                            r.get("isu_dcrs_qy"), r.get("isu_dcrs_mstvdv_amount")])
    capital.sort(reverse=True)
    bond = [r for r in api(key, "cprndNrdmpBlce", corp_code, year, rp) if one(r.get("remndr_exprtn2")) == "합계"]
    bond_line = f"회사채 미상환 잔액 {eok(num(bond[0].get('sm')))}억, 1년 이내 {eok(num(bond[0].get('yy1_below')))}억" \
        if bond and num(bond[0].get("sm")) else "회사채 미상환 잔액: 값 없음"
    audit, seen = [], set()
    for y, m in dict.fromkeys([(year, month), annual]):
        for r in api(key, "accnutAdtorNmNdAdtOpinion", corp_code, y, REPRT[m]):
            line = [one(r.get("bsns_year")), one(r.get("adtor")), one(r.get("adt_opinion")),
                    one(r.get("emphs_matter"))[:150], one(r.get("core_adt_matter"))[:250]]
            term = re.search(r"\d+ ?기", line[0])  # 두 보고서에 겹치는 기수는 한 번만
            if (term[0] if term else line[0]) not in seen:
                seen.add(term[0] if term else line[0])
                audit.append(line)
    holders = api(key, "hyslrSttus", corp_code, year, rp)
    major = [[one(r.get("nm")), one(r.get("relate")), one(r.get("stock_knd")), r.get("bsis_posesn_stock_qota_rt"),
              r.get("trmend_posesn_stock_qota_rt")] for r in holder_rows(holders)]
    changes = [[r.get("change_on"), one(r.get("mxmm_shrholdr_nm")), r.get("qota_rt"), one(r.get("change_cause"))[:80]]
               for r in api(key, "hyslrChgSttus", corp_code, year, rp)
               if re.sub(r"\D", "", r.get("change_on") or "") >= since]
    stakes = [r for r in api(key, "otrCprInvstmntSttus", corp_code, holding[0], REPRT[holding[1]])
              if norm(r.get("inv_prm") or "") in listed]
    stakes.sort(key=lambda r: -(num(r.get("trmend_blce_acntbk_amount")) or 0))
    chosen = [r for i, r in enumerate(stakes) if i < 10 or "경영" in (r.get("invstmnt_purps") or "")]
    stake_rows = [[one(r["inv_prm"]), one(r.get("invstmnt_purps")), r.get("trmend_blce_qy"),
                   r.get("trmend_blce_qota_rt"), eok(num(r.get("trmend_blce_acntbk_amount")))] for r in chosen]

    # 원문 발췌
    docs = {k: document(key, got[k]) for k in {(year, month), annual, holding, previous} if k}
    now, ann, hold = docs[(year, month)], docs[annual], docs[holding]
    prev_lines = set(lines_of(get(docs[previous], "II", "기타 참고"))) if previous else set()
    new_lines = [p for p in lines_of(get(now, "II", "기타 참고")) if p not in prev_lines and "|" not in p and len(p) > 30
                 and re.search(r"전망|예상|점유|감소|증가|회복|둔화|경쟁|수요", p)]
    rnd = get(now, "II", "주요계약")

    notes = "연결재무제표 주석" if fs == "CFS" else "재무제표 주석"
    note_text = get(now, "III", notes)
    single_segment = hits(note_text, r"단일.{0,10}(보고)? ?부문", 300)
    segment = blocks(note_text, r"부문.{0,30}(손익|재무정보|재무현황).{0,20}다음", 0, 14) \
        or blocks(note_text, r"^\|? ?(부문 ?)?(별 ?)?영업(이익|손익|손실)", 7, 1, need=r"부문") \
        or blocks(note_text, r"^\d+\. ?영업부문", 0, 10)
    segment_text = cut(segment, 900, 300) if segment else "- 부문별 이익 표를 찾지 못함(없다는 뜻은 아님)"
    if not single_segment.startswith("- "):
        segment_text = single_segment + "\n" + segment_text

    ratio_lines = blocks(rnd, r"매출액 ?(대비)? ?비율|연구개발비 ?/", 0, 2)

    bond_notes = [p for p in lines_of(note_text + "\n" + get(now, "XI", "작성기준일"))
                  if re.search(r"(전환사채|교환사채|신주인수권부사채|전환우선주).*(발행|미상환|만기|전환가|교환가)|사채의 종류|권면총액|교환가액|전환가액", p)]

    audit_missing = all(r[1] == "-" for r in audit)
    audit_text = table(["사업연도", "감사인", "의견", "강조사항", "핵심감사사항"], [] if audit_missing else audit)
    if audit_missing:
        audit_text = "구조화 API 값이 없어 원문 발췌\n" + cut(blocks(get(now, "V", "외부감사"), r"사업연도.*감사인", 0, 12), 1200, 400)
    opinion = r"(내부회계|내부통제).{0,80}(효과적|취약점|적정|발견되지)|내부회계관리제도.{0,10}(감사|검토) ?의견"
    control, control_from = blocks(get(now, "V"), opinion, 0, 5), f"{year}.{month:02d}"
    if not control and annual in docs:
        control, control_from = blocks(get(docs[annual], "V"), opinion, 0, 5), f"{annual[0]}.12 사업보고서"
    concern = [p for p in lines_of(get(now, "V") + "\n" + note_text) if re.search(r"계속기업.*(불확실|의문)", p)]
    concern_text = cut(concern, 500) if concern else "- 감사의견 장과 주석에서 '계속기업 불확실성' 문장을 찾지 못함"

    holder_missing = all(r[0] in ("-", "계") for r in major)
    holder_text = table(["성명", "관계", "주식", "기초 지분율", "기말 지분율"], major)
    if holder_missing:
        holder_text += "\n\n구조화 API에 성명이 없어 원문 발췌\n" + cut(blocks(get(now, "VII"), r"최대주주", 0, 8), 700)

    shares = [x for x in rows if x["srtnCd"][:5] == code[:5]]
    common = next(x for x in shares if x["srtnCd"] == code)
    cap = sum(int(x["mrktTotAmt"]) for x in shares)
    per = "산출 불가(데이터 부족)" if ttm is None else f"{cap/ttm:.1f}" if ttm > 0 else "해당 없음(적자)"
    if eq[-1] is None:
        pbr = roe = "산출 불가(데이터 부족)"
    elif eq[-1] <= 0:
        pbr = roe = "해당 없음(자본잠식)"
    else:
        pbr = f"{cap/eq[-1]:.2f}"
        roe = "산출 불가(데이터 부족)" if ttm is None else f"{ttm/eq[-1]*100:.1f}%"
    cap_detail = "" if len(shares) == 1 else " (" + " + ".join(
        f"{x['itmsNm']} {eok(int(x['mrktTotAmt']))}억" for x in shares) + ")"

    nm = common["itmsNm"]
    tag = lambda k, ch: f"[{code}-{k[0]}.{k[1]:02d}-{ch}]"
    cur = (year, month)
    day = lambda d: f"{d[:4]}-{d[4:6]}-{d[6:]}"
    md = f"""# {nm} | 통합 평가 입력
- 평가 기준일: {day(date)}
- 재무: {"연결" if fs == "CFS" else "별도"} 기준, 최신 정기보고서 {year}.{month:02d}(제출 {day(filed)}), 사업보고서 {annual[0]}.12
- 단위: 억원, —는 값 없음. 인용(>) 부분은 보고서 원문 발췌(요약 아님){note}

## ① 핵심 재무 {tag(cur, "III1")}
{table(["손익"] + [c[0] for c in flow_cols], one_rows)}

{table(["재무상태·현금흐름"] + [c[0] for c in bs_cols], two_rows)}

- {" / ".join(dict.fromkeys(extra))}

## ② 부문별 실적 {tag(cur, "II2")}
{cut(lines_of(get(now, "II", "주요 제품")), 900, 600)}

부문별 이익 (재무제표 주석)
{segment_text}

## ③ 주주환원·자금조달 {tag(cur, "III6,III7")}
{table(["배당 항목", "주식", "당기", "전기", "전전기"], div)}

최근 3년 증자·감자 (최대 8건, 전체 {len(capital)}건)
{table(["일자", "형태", "주식", "수량", "주당가액"], capital[:8])}

- {bond_line}

전환사채·신주인수권부사채·교환사채 관련 원문
{hits(get(now, "III", "자금조달"), r"전환사채|신주인수권부|교환사채|전환우선", 600)}

주석·작성기준일 이후 사항의 관련 문장
{cut(bond_notes, 800)}

## ④ 사업 구성 {tag(cur, "II1")}
{cut(lines_of(get(now, "II", "사업의 개요")), 900, 600)}

## ⑤ 영업 동향 {tag(cur, "II3,II4")}
{hits(get(now, "II", "원재료"), r"가동률|평균가동|가격", 700)}

{cut(lines_of(get(now, "II", "매출 및 수주")), 900, 500)}

## ⑥ 연구개발 {tag(cur, "II6")}
{hits(rnd, r"연구개발비(용)? ?(합계|계|총)", 300)}
{cut(ratio_lines, 300)}

{hits(rnd, r"임상|기술이전|품목허가|승인|마일스톤|개발 완료|양산|라이선스", 1200)}

## ⑦ 산업·경쟁 변화 (직전 정기보고서와 다른 문장) {tag(cur, "II7")}
{cut(new_lines, 900)}

## ⑧ 경영진단 {tag(annual, "IV")} (사업보고서 시점)
{hits(get(ann, "IV"), r"(매출|영업이익|영업손실).*(증가|감소|기록)|전망|계획|예상", 1500)}

## ⑨ 감사의견 {tag(cur, "V")}
{audit_text}

내부회계관리제도 감사·검토 의견 ({control_from})
{cut(control, 700)}

계속기업 불확실성
{concern_text}

## ⑩ 우발부채·소송·채무보증 {tag(cur, "XI2")}
{cut(lines_of(get(now, "XI", "우발")), 1600, 600)}

## ⑪ 제재 {tag(holding, "XI3")}
{cut(lines_of(get(hold, "XI", "제재")), 800)}

## ⑫ 지배구조 신호 {tag(cur, "VII")}
{holder_text}

최근 3년 최대주주 변동 내역
{table(["변동일", "최대주주", "지분율", "원인"], changes[-5:])}

대주주 등과의 거래 원문 [X장]
{cut(lines_of(get(now, "X")), 800)}

## ⑬ 공시 진행 {tag(cur, "XI1")}
{cut(lines_of(get(now, "XI", "공시내용")), 600)}

## ⑭ 작성기준일 이후 사항 {tag(cur, "XI4")}
{cut(lines_of(get(now, "XI", "작성기준일")), 700)}

## ⑮ 상장 보유지분 {tag(holding, "XII3")}
- 타법인 출자 중 기준일 국내 상장 종목명과 일치하는 법인 (경영참여 전부 + 장부가 상위 10개)
{table(["법인", "출자목적", "보유 주식 수", "지분율(%)", "장부가(억원)"], stake_rows)}

## 시세·가치지표 [{code}-MKT-{date}]
- PER = 시가총액 ÷ 최근 4분기 {label}순이익, PBR = 시가총액 ÷ {year}.{month:02d}말 {label}자본, ROE = 최근 4분기 {label}순이익 ÷ {year}.{month:02d}말 {label}자본
- 종가 {int(common['clpr']):,}원 / 거래량 {int(common['trqu']):,}주 / 상장주식 {int(common['lstgStCnt']):,}주
- 시가총액 {eok(cap)}억{cap_detail}
- 최근 4분기 {label}순이익 {eok(ttm)}억
- PER {per} / PBR {pbr} / ROE {roe}

## 시세 추이 [{code}-PRICE-{date}]
{prices.section(history, date)}
"""
    return nm, md, issues


def resolve(arg, rows):
    """종목코드 또는 기준일의 종목명 -> 종목코드"""
    for x in rows:
        if arg == x["srtnCd"] or norm(arg) == norm(x["itmsNm"]):
            return x["srtnCd"]
    sys.exit(f"[중단] 기준일 시세에 없는 기업: {arg} (당시 종목명이나 6자리 종목코드로 입력)")


def demo():
    assert norm("(주)에이치피에스피(*3)") == "에이치피에스피"
    assert [r["nm"] for r in holder_rows([{"nm": "갑", "relate": "本人", "trmend_posesn_stock_qota_rt": "35.8"},
                                          {"nm": "을", "relate": "父", "trmend_posesn_stock_qota_rt": "9.3"},
                                          {"nm": "계", "relate": None}])] == ["갑", "계"]
    assert blocks("가 부문\n영업이익 1\n뒤", r"^영업이익", 1, 0, need="부문") == ["가 부문", "영업이익 1"]
    assert norm("(주) SK 스퀘어") == norm("SK스퀘어㈜") == "sk스퀘어"
    got = periods([{"report_nm": "사업보고서 (2022.12)", "rcept_dt": "20230317", "rcept_no": "1"},
                   {"report_nm": "[기재정정]사업보고서 (2022.12)", "rcept_dt": "20230814", "rcept_no": "2"},
                   {"report_nm": "분기보고서 (2023.09)", "rcept_dt": "20231214", "rcept_no": "3"}], "20231205")
    assert got == {(2022, 12): "2"}


def main():
    ap = argparse.ArgumentParser(description="평가 입력 샘플 생성")
    ap.add_argument("stocks", nargs="*", help="기업명 또는 종목코드")
    ap.add_argument("--date", help="기준일 YYYYMMDD")
    args = ap.parse_args()
    env = load_env(BASE / ".env")
    dart_key, data_key = env.get("DART_API_KEY"), env.get("DATA_GO_KR_KEY")
    krx_key = env.get("KRX_API_KEY")
    if not (dart_key and data_key and krx_key):
        sys.exit("[중단] .env 에 DART_API_KEY, DATA_GO_KR_KEY, KRX_API_KEY 를 넣어 주세요.")
    wanted = args.stocks or [s.strip() for s in (env.get("TARGET_STOCKS") or "").split(",") if s.strip()]
    if not wanted:
        sys.exit("[중단] 기업명을 인자로 주거나 .env 의 TARGET_STOCKS 를 채워 주세요.")
    date, rows = latest_prices(unquote(data_key), args.date)
    codes = [resolve(w, rows) for w in wanted]
    corp = load_corp_codes(dart_key, set(codes), env)
    out = SAMPLES / f"{date[:4]}-{date[4:6]}-{date[6:]}"
    out.mkdir(parents=True, exist_ok=True)
    listed = listed_names(dart_key, rows)
    history = prices.load(krx_key, codes, date)
    failed = []
    for code in codes:
        try:
            name, md, issues = build(dart_key, corp[code], code, date, rows, history[code], listed)
        except (ValueError, KeyError, OSError) as e:
            failed.append(f"{code}: {type(e).__name__} {e}")
            continue
        path = next(iter(out.glob(f"**/{name}_통합_입력.md")), out / f"{name}_통합_입력.md")
        # 시세는 재배포가 금지돼 있어 git 에서 제외하는 별도 파일에 둔다
        body, mark, price = md.partition("## 시세·가치지표")
        path.write_text(body, encoding="utf-8")
        price_dir = out.parent / f"{out.name}_price"
        price_dir.mkdir(exist_ok=True)
        (price_dir / f"{name}_시세.md").write_text(mark + price, encoding="utf-8")
        print(f"{name}: {len(md):,}자 → {path.relative_to(SAMPLES)}" + (f"  [확인] {'; '.join(issues)}" if issues else ""),
              flush=True)
    if failed:
        sys.exit("[실패]\n" + "\n".join(failed))


if __name__ == "__main__":
    demo()
    prices.demo()
    main()
