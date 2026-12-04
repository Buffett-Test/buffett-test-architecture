"""
통합 입력 md 를 심층 익명화(D2)합니다. 숫자·날짜·표의 이름은 규칙으로, 서술은 LLM 이 읽고 고쳐 씁니다.

- 실행: python mask_sample.py [기업명 ...] [--date YYYYMMDD] [--dry]
        --dry 는 LLM 을 부르지 않고 규칙 변환 결과만 cache/mask/preview/ 에 씁니다.
- 필요(--dry 제외): .env 의 GMS_KEY, GMS_URL(OpenAI Responses API 주소), GMS_MODEL
- 입력: docs/data/samples/{기준일}/ 의 본문 + {기준일}_price/ 의 시세 (make_sample.py 가 생성)
- 결과: docs/data/samples/{기준일}_masked/Company-X##.md (본문·시세를 합친 파일, git 제외)
        저장소용 사본은 {기준일}_masked_public/ (원본과 같은 시장 수치를 뺌)
- 별칭 대응표와 변환 계수는 cache/mask/map.json (AI 입력에 넣지 않음, 커밋하지 않음)
- 매출 기준(=100)은 최근 사업연도 매출. 원본이 억원 단위 반올림이라 매출이 작은 회사는 오차가 큽니다.
"""
import argparse
import json
import random
import re
import sys
import time
import urllib.error
import urllib.request

from check_apis import BASE, CACHE, load_env
from make_sample import SAMPLES, norm

AI_SECTIONS = "②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭"
PROMPT = """너는 과거 시점 평가 실험용 문서의 익명화 담당자다. 입력은 한 기업의 공시 발췌다.
어느 기업인지, 어느 시점인지 알아볼 수 없게 문장을 고쳐 쓰되 경제적 특징(공급망 위치, 매출 구조, 계약의 상대적 크기,
성장·악화 방향, 위험의 종류)은 남긴다.
- 회사·자회사·거래처·경쟁사·인물·제품·브랜드·기술 고유명·공장·지명·임상 코드·특허/사건 번호는 일반적인 설명으로 바꾼다
  (예: "해외 대형 고객사", "주력 메모리 제품", "국내 생산 거점"). 그 기업만의 것으로 알려진 수식어도 일반화한다.
- 사회적 사건 이름은 경제적 충격의 성격으로 바꾼다. URL 과 접수번호는 지운다.
- 입력에 없는 사실, 숫자, 평가를 더하지 않는다. 입력의 숫자(상대값, T-nM, FY-n)는 바꾸거나 계산하지 않는다.
  상장 시장 구분(코스피·코스닥)은 지운다. 특정에 쓰일 수 있는 숫자(면적, 인원, 가동시간, 설립 연차, 합병비율, 외화 약정액, 생산 대수 등)는 지운다.
- "## " 제목 줄은 글자 그대로 두고, 같은 순서로 모두 출력한다. 마크다운 본문만 출력한다."""


def months_ago(y, m, base):
    n = (int(base[:4]) - y) * 12 + int(base[4:6]) - m
    return "T0월" if n == 0 else f"T-{n}M" if n > 0 else f"T+{-n}M"


def fiscal(y, base):
    n = y - int(base[:4])
    return f"FY{n:+d}" if n else "FY0"


def mask_dates(text, base):
    month = lambda m: months_ago(int(m[1]), int(m[2]), base)
    short = lambda m: months_ago(2000 + int(m[1]), int(m[2]), base)
    day = r"(?:3[01]|[12]\d|0?[1-9])(?!\d)\s?일?\.?"
    text = re.sub(rf"(?<![\d,])(20[0-3]\d)\s?년\s?(1[0-2]|0?[1-9])\s?월(?:\s?{day})?", month, text)
    text = re.sub(rf"(?<![\d,])(20[0-3]\d)\s?[.\-/]\s?(1[0-2]|0?[1-9])(?:\s?[.\-/]\s?{day}|\.|(?!\d|,\d))", month, text)
    text = re.sub(r"(?<![\d,])(20[0-3]\d)(0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?!\d|,\d)", month, text)
    text = re.sub(rf"['’](\d{{2}})[.년]\s?(1[0-2]|0?[1-9])(?!\d)(?:월(?:\s?{day})?|\.\s?{day})?", short, text)
    text = re.sub(r"(?<![\d,])(20[0-3]\d)(?!\d|,\d)년?", lambda m: fiscal(int(m[1]), base), text)
    return re.sub(r"['’](\d{2})년", lambda m: fiscal(2000 + int(m[1]), base), text)


def mask_terms(text, current):
    """'제55기' 같은 기수는 업력을 드러내므로 상대 표기로"""
    def rel(m):
        n = int(m[1]) - current
        return f"FY{n:+d}기" if n else "당기"
    return re.sub(r"제\s?(\d{1,3})\s?기", rel, text) if current else text


def rel_value(eok, factor):
    v = eok * factor
    if 0 < abs(v) < 0.001:  # 주당 가격 같은 아주 작은 값은 원래 금액을 짐작할 단서가 됨
        return "0.001 미만"
    return f"{v:,.1f}" if abs(v) >= 1 else f"{v:.3g}"


UNIT = {"조": 1e4, "억": 1, "백만": 1e-2, "만": 1e-4, "천": 1e-5, "": 1e-8}
NUM = r"\d[\d,]*(?:\.\d+)?"


def mask_amounts(text, factor):
    """원화 금액 -> 매출=100 상대값. 표는 직전의 '단위' 줄을 따른다."""
    f = lambda s: float(s.replace(",", ""))
    out, unit, foreign = [], None, False
    for line in text.split("\n"):
        declared = re.search(r"단위\s?:[^)\]|]*?(조|억|백만|천)?\s?원", line)
        if declared:
            unit = UNIT[declared[1] or ""]
            foreign = bool(re.search(r"USD|EUR|JPY|CNY|외화|천불|달러", line))
            line = line[:declared.start()] + "단위: 상대값(매출=100)" + line[declared.end():]
        elif line.startswith("## ") or re.search(r"단위\s?:", line):
            unit = None
        elif unit and "|" in line:
            # ponytail: 외화가 섞인 표는 열을 구분하지 않고 모두 가린다
            line = re.sub(r"(?<![\d.])-?\d{1,3}(?:,\d{3})+(?![\d,.%])",
                          lambda m: "[금액]" if foreign else rel_value(f(m[0]) * unit, factor), line)
        line = re.sub(r"(?:USD|US\$|\$|EUR|CNY|JPY)\s?" + NUM + r"(?:\s?(?:billion|million|조|억|만|천|백만))*", "[외화 금액]", line)
        line = re.sub(NUM + r"\s?(?:조|억|만|천|백만)?\s?(?:" + NUM + r"\s?(?:억|만)\s?)?(?:달러|불|유로|위안|엔(?![가-힣]))", "[외화 금액]", line)
        line = re.sub(r"(1주당[^\d\n]{0,10})" + NUM + r"\s?원", r"\1[금액]", line)
        line = re.sub(NUM + r"\s?억\s?(?:" + NUM + r"\s?만\s?)?주(?![가-힣])", "[주식 수]", line)
        line = re.sub(rf"({NUM})\s?조(?![가-힣])\s?(?:({NUM})\s?억)?(?:\s?원)?",
                      lambda m: "상대 " + rel_value(f(m[1]) * 1e4 + (f(m[2]) if m[2] else 0), factor), line)
        line = re.sub(rf"({NUM})\s?억(?:\s?원)?", lambda m: "상대 " + rel_value(f(m[1]), factor), line)
        line = re.sub(rf"({NUM})\s?(백만|만|천)?\s?원", lambda m: "상대 " + rel_value(f(m[1]) * UNIT[m[2] or ""], factor), line)
        line = re.sub(NUM + r"\s?(?:만|천|백만)?\s?주(?![가-힣])", "[주식 수]", line)
        # 단위를 알 수 없는 큰 수(백만 이상)는 가린다
        line = re.sub(r"(?<![\d.])-?\d{1,3}(?:,\d{3}){2,}(?![\d,])", "[수치]", line)
        out.append(line)
    return "\n".join(out)


def cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def join(row):
    return "| " + " | ".join(row) + " |"


class Aliases(dict):
    def __init__(self, kind):
        super().__init__()
        self.kind = kind

    def of(self, name):
        if name in ("계", "-", ""):
            return name
        return self.setdefault(norm(name), f"{self.kind} {chr(65 + len(self) % 26)}{len(self) // 26 or ''}")


def split(md):
    """머리말과 [(제목 줄, 본문)]"""
    head, *rest = re.split(r"^## ", md, flags=re.M)
    return head, [tuple((s.rstrip("\n") + "\n").split("\n", 1)) for s in rest]


def transform(md, base, alias, sector, rank):
    """규칙 변환. (마스킹 md, 변환 계수, 가려야 하는 이름 목록)"""
    head, sections = split(md)
    body = {t[0]: b for t, b in sections if not t.startswith("시세 추이")}
    one = [cells(l) for l in body["①"].split("\n") if l.startswith("|")]
    annual = re.search(r"사업보고서 (\d{4})\.12", head)[1]
    revenue = float(next(r for r in one if r[0] == "매출")[one[0].index(annual)].replace(",", "").replace("—", "0"))
    if revenue <= 0:
        raise ValueError("기준 매출이 없어 상대값을 만들 수 없음")
    factor = 100 / revenue
    scale = lambda s: rel_value(float(s.replace(",", "")), factor) if re.fullmatch(r"-?[\d,]+", s) and s != "-" else s
    value = body["시"]
    close = int(re.search(r"종가 ([\d,]+)원", value)[1].replace(",", ""))
    volume, shares = (int(re.search(p + r" ([\d,]+)주", value)[1].replace(",", "")) for p in ("거래량", "상장주식"))
    terms = [int(x) for x in re.findall(r"제\s?(\d{1,3})\s?기", body["⑨"])]
    current = max(terms, default=0)
    holders, auditors, stakes = Aliases("주주"), Aliases("감사인"), Aliases("상장법인")
    names = []

    def table_rows(text, fn):
        lines, header = text.split("\n"), None
        for i, line in enumerate(lines):
            if not line.startswith("|"):
                header = None
            elif header is None:
                header = cells(line)
                lines[i] = join(fn(header, header, True))
            elif not line.startswith("|---"):
                lines[i] = join(fn(header, cells(line), False))
            else:
                lines[i] = "|" + "---|" * len(fn(header, header, True))
        return "\n".join(lines)

    def drop(row, header, *gone):
        return [c for h, c in zip(header, row) if h not in gone]

    def sec1(t):
        t = table_rows(t, lambda h, r, is_head: r if is_head else [r[0]] + [scale(c) for c in r[1:]])
        extra = lambda m: m[1] + rel_value(float(m[2].replace(",", "")), factor)
        return re.sub(r"( |전년 동기 )(-?\d[\d,]*)(?= /|, 전년|\n|$)", extra, t)

    def sec3(t):
        def row(h, r, is_head):
            if h[0] == "배당 항목" and not is_head:
                if "백만원" in r[0]:
                    return [r[0].replace("(백만원)", "(상대값)"), r[1]] + \
                           [rel_value(float(c.replace(",", "")) / 100, factor) if re.fullmatch(r"-?[\d,]+", c) else c for c in r[2:]]
                if "(원)" in r[0]:
                    return [r[0], r[1]] + ["비공개"] * (len(r) - 2)
            return drop(r, h, "수량", "주당가액") if h[0] == "일자" else r
        t = table_rows(t, row)
        return re.sub(r"(미상환 잔액|1년 이내) (-?[\d,]+)억", lambda m: f"{m[1]} {scale(m[2])}", t)

    def named(book, columns, *gone):
        def row(h, r, is_head):
            if not is_head:
                for i, col in enumerate(h):
                    if col in columns and r[i] not in ("계", "-"):
                        names.append(r[i])
                        r[i] = book.of(r[i])
                    elif col == "장부가(억원)":
                        r[i] = scale(r[i])
            return drop([c.replace("장부가(억원)", "장부가(상대값)") for c in r], h, *gone)
        return lambda t: table_rows(t, row)

    def metrics(t):
        formula = next(l for l in t.split("\n") if l.startswith("- PER ="))
        ratios = next(l for l in t.split("\n") if l.startswith("- PER ") and "=" not in l)
        cap = re.search(r"시가총액 (-?[\d,]+)억", t.split("\n", 1)[1])[1]
        ni = re.search(r"- (최근 4분기 \S*순이익) (-?[\d,]+|—)억", t)
        return "\n".join([formula, f"- 업종: {sector}, 표본 업종 안 시가총액 순위 {rank}",
                          f"- 종가 100 (T0) / 기준일 회전율 {volume / shares * 100:.2f}%",
                          f"- 시가총액 {scale(cap)}", f"- {ni[1]} {scale(ni[2])}", ratios]) + "\n\n"

    def price(t):
        rows = [l for l in t.split("\n") if re.match(r"\| 20\d\d-\d\d \|", l)]
        weeks = [l for l in t.split("\n") if re.match(r"\| 20\d\d-\d\d-\d\d \|", l)]
        label = {l: months_ago(int(l[2:6]), int(l[7:9]), base) for l in rows}
        label.update({l: f"T-{len(weeks) - 1 - i}W" if i < len(weeks) - 1 else "T0" for i, l in enumerate(weeks)})
        out = []
        for line in t.split("\n"):
            if line in label:
                r = cells(line)
                line = join([label[line]] + [f"{float(c.replace(',', '')) / close * 100:.1f}" if c != "—" else c
                                             for c in r[1:5]] + r[5:])
            out.append(line.replace("수정종가(원)", "수정주가(T0=100)").replace("주 마지막 거래일", "주"))
        return "\n".join(out)

    rules = {"①": sec1, "③": sec3, "⑨": named(auditors, ("감사인",)),
             "⑫": named(holders, ("성명", "최대주주")),
             "⑮": named(stakes, ("법인",), "보유 주식 수"), "시": metrics}
    out = []
    for i, (title, text) in enumerate(sections, 1):
        title = re.sub(r"\[[^\]]+\]", f"[E{i:02d}]", title)
        if title.startswith("시세 추이"):
            text = price(text)
        elif title[0] in rules:
            text = rules[title[0]](text)
        if title[0] != "시":
            text = mask_amounts(text, factor)
        out.append("## " + mask_terms(mask_dates(f"{title}\n{text}", base), current))
    basis = "연결" if "재무: 연결" in head else "별도"
    new_head = (f"# {alias} | 통합 평가 입력\n- 평가 기준일: T0\n- 재무: {basis} 기준, 최신 정기보고서 FY0 분·반기 또는 사업보고서\n"
                "- 단위: 최근 사업연도 매출 = 100 인 상대값, —는 값 없음. ②~⑭의 서술은 익명화해 고쳐 쓴 보고서 발췌\n\n")
    return new_head + "".join(out), factor, names


def reply_text(res):
    """Responses API 응답에서 본문"""
    if res.get("status") == "incomplete":
        raise ValueError(f"LLM 응답이 중간에 끊김: {res.get('incomplete_details')}")
    text = "".join(c["text"] for o in res.get("output", []) if o.get("type") == "message"
                   for c in o["content"] if c.get("type") == "output_text")
    if not text.strip():
        raise ValueError(f"LLM 응답에 본문이 없음: {json.dumps(res, ensure_ascii=False)[:300]}")
    return text.strip()


def ask_llm(env, text):
    body = {"model": env["GMS_MODEL"], "instructions": PROMPT, "input": text}
    req = urllib.request.Request(env["GMS_URL"], json.dumps(body).encode(),
                                 {"Authorization": f"Bearer {env['GMS_KEY']}", "Content-Type": "application/json"})
    try:
        res = json.load(urllib.request.urlopen(req, timeout=600))
    except urllib.error.HTTPError as e:
        sys.exit(f"[중단] LLM 호출 실패: HTTP {e.code} {e.read()[:300].decode('utf-8', 'replace')}")
    time.sleep(0.5)
    u = res.get("usage") or {}
    print(f"  토큰({env['GMS_MODEL']}): 입력 {u.get('input_tokens')}, 출력 {u.get('output_tokens')}"
          f" (추론 {(u.get('output_tokens_details') or {}).get('reasoning_tokens')})", flush=True)
    return reply_text(res)


CUT = "전환사채·신주인수권부사채·교환사채 관련 원문\n"  # ③ 은 이 줄 뒤의 원문만 보낸다 (앞의 표는 스크립트 값 유지)


def rewrite(env, doc):
    head, sections = split(doc)
    chosen = [i for i, (t, _) in enumerate(sections) if t[0] in AI_SECTIONS]
    parts = [sections[i][1].partition(CUT) if sections[i][0][0] == "③" else ("", "", sections[i][1]) for i in chosen]
    sent = "".join(f"## {sections[i][0]}\n{p[2]}" for i, p in zip(chosen, parts))
    got = split("\n" + ask_llm(env, sent))[1]
    if [t for t, _ in got] != [sections[i][0] for i in chosen]:
        raise ValueError("LLM 응답의 제목이 입력과 다름")
    for i, p, (t, b) in zip(chosen, parts, got):
        sections[i] = (t, p[0] + p[1] + b.strip("\n") + "\n\n")
    digits = lambda s: set(re.findall(r"\d[\d,.]*\d|\d", s))
    added = digits("".join(b for _, b in got)) - digits(sent)
    return head + "".join(f"## {t}\n{b}" for t, b in sections), [f"입력에 없는 숫자: {', '.join(sorted(added))}"] if added else []


def leaks(doc, forbidden):
    flat = norm(doc)
    found = [f"이름 '{n}'" for n in sorted(forbidden) if len(norm(n)) > 1 and norm(n) in flat]
    for label, pattern in (("연도", r"(?<![\d,.])20[12]\d(?!\d|,\d)"), ("URL", r"https?://|www\."),
                           ("원 단위 금액", r"\d\s?(?:(?:백만|천|만)?원|억|조(?![가-힣]))"),
                           ("큰 수", r"\d{1,3}(?:,\d{3}){2,}")):
        hit = re.findall(pattern, doc)
        if hit:
            found.append(f"{label} {len(hit)}건")
    return found


def public(doc):
    """저장소에 올리는 사본: 마스킹해도 원본과 같은 시장 수치(회전율, 수익률, 변동성, 고저 대비, PER·PBR)는 뺀다"""
    head, mark, price = doc.partition("## 시세·가치지표")
    price = re.sub(r"^- (?:수익률|변동성|5년 최고|상대 거래량)[^\n]*\n", "", price, flags=re.M)
    price = re.sub(r" / 기준일 회전율 [\d.]+%|\. 회전율 = [^\n]*?상장주식수", "", price)
    price = re.sub(r"^- PER (?![=])[^\n]*?(?=ROE )", "- ", price, flags=re.M)
    price = re.sub(r"^(\|(?:[^|\n]*\|){5})[^|\n]*\|$", r"\1", price, flags=re.M)  # 봉 표의 회전율 열
    return head + mark + price


def demo():
    got = public("## 시세·가치지표 [E1]\n- 종가 100 (T0) / 기준일 회전율 0.46%\n- PER 3.1 / PBR 1.86 / ROE -1.6%\n"
                 "- 수익률: 1년 +1%\n| 월 | 시 | 고 | 저 | 종 | 회전율(%) |\n|---|---|---|---|---|---|\n| T0월 | 1 | 2 | 3 | 100.0 | 7.7 |\n")
    assert got == "## 시세·가치지표 [E1]\n- 종가 100 (T0)\n- ROE -1.6%\n| 월 | 시 | 고 | 저 | 종 |\n|---|---|---|---|---|\n| T0월 | 1 | 2 | 3 | 100.0 |\n"
    assert reply_text({"output": [{"type": "reasoning"}, {"type": "message", "content": [{"type": "output_text", "text": "가"}]}]}) == "가"
    base = "20231205"
    assert mask_dates("2023년 9월 30일, 2022.12, 2021년, '23.03, 20230814", base) == "T-3M, T-12M, FY-2, T-9M, T-4M"
    assert mask_dates("매출 12,023,000", base) == "매출 12,023,000"
    assert mask_amounts("계약 1조 2,000억 원", 100 / 24000) == "계약 상대 50.0"
    assert mask_amounts("(단위 : 백만원)\n| 가 | 200,000 | 100% |", 0.1) == "(단위: 상대값(매출=100))\n| 가 | 200.0 | 100% |"
    assert mask_amounts("벌금 300만원", 100 / 3) == "벌금 상대 1.0"
    assert mask_dates("2023년 3분기, \x2723.04.26", base) == "FY0 3분기, T-8M"
    assert "억" not in mask_amounts("2,208억 감소한 1조 115억, 3억 주", 0.01)
    assert mask_amounts("연구개발비 123,754,388 / 1주당 200원", 1) == "연구개발비 [수치] / 1주당 [금액]"
    assert mask_amounts("합병가액 2원", 1) == "합병가액 상대 0.001 미만"
    assert mask_terms("제55기 제53기", 55) == "당기 FY-2기"


def main():
    ap = argparse.ArgumentParser(description="평가 입력 마스킹")
    ap.add_argument("stocks", nargs="*", help="원본 파일의 기업명 (생략하면 전체)")
    ap.add_argument("--date", default="20231205")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--model", help="GMS_MODEL 대신 쓸 모델")
    args = ap.parse_args()
    env = load_env(BASE / ".env")
    if args.model:
        env["GMS_MODEL"] = args.model
    if not args.dry and not all(env.get(k) for k in ("GMS_KEY", "GMS_URL", "GMS_MODEL")):
        sys.exit("[중단] .env 에 GMS_KEY, GMS_URL, GMS_MODEL 을 넣거나 --dry 로 실행하세요.")
    day = f"{args.date[:4]}-{args.date[4:6]}-{args.date[6:]}"
    files = {f.name.removesuffix("_통합_입력.md"): f for f in sorted((SAMPLES / day).glob("**/*_통합_입력.md"))}
    prices = {n: SAMPLES / f"{day}_price" / f"{n}_시세.md" for n in files}
    if missing := [n for n, p in prices.items() if not p.exists()]:
        sys.exit(f"[중단] 시세 파일이 없음 (make_sample.py 로 생성): {', '.join(missing)}")
    texts = {n: f.read_text(encoding="utf-8") + prices[n].read_text(encoding="utf-8") for n, f in files.items()}
    wanted = args.stocks or list(files)
    if missing := [w for w in wanted if w not in files]:
        sys.exit(f"[중단] 원본이 없음: {', '.join(missing)}")

    map_file = CACHE / "mask" / "map.json"
    book = json.loads(map_file.read_text(encoding="utf-8")) if map_file.exists() else {}
    saved = book.setdefault(day, {})
    free = [i for i in range(1, 100) if f"Company-X{i:02d}" not in {v["alias"] for v in saved.values()}]
    for name in files:
        if name not in saved:
            saved[name] = {"alias": f"Company-X{free.pop(random.SystemRandom().randrange(min(len(free), 60))):02d}"}

    cap = {n: float(re.search(r"- 시가총액 ([\d,]+)억", t)[1].replace(",", "")) for n, t in texts.items()}
    out = CACHE / "mask" / "preview" if args.dry else SAMPLES / f"{day}_masked"
    out.mkdir(parents=True, exist_ok=True)
    failed = []
    for name in wanted:
        sector = files[name].parent.name
        peers = sorted((cap[n] for n, f in files.items() if f.parent.name == sector), reverse=True)
        code = re.search(r"\[(\w{6})-", texts[name])[1]
        try:
            doc, factor, hidden = transform(texts[name], args.date, saved[name]["alias"], sector,
                                            f"{peers.index(cap[name]) + 1}/{len(peers)}")
            issues = []
            if not args.dry:
                doc, issues = rewrite(env, doc)
        except (ValueError, KeyError, StopIteration, TypeError, OSError) as e:
            failed.append(f"{name}: {type(e).__name__} {e}")
            continue
        saved[name].update(code=code, factor=factor)
        issues += leaks(doc, set(files) | set(hidden) | {code})
        (out / f"{saved[name]['alias']}.md").write_text(doc, encoding="utf-8")
        if not args.dry:
            shared = SAMPLES / f"{day}_masked_public"
            shared.mkdir(exist_ok=True)
            (shared / f"{saved[name]['alias']}.md").write_text(public(doc), encoding="utf-8")
        print(f"{name} → {saved[name]['alias']}" + (f"  [확인] {'; '.join(issues)}" if issues else ""), flush=True)
    map_file.parent.mkdir(parents=True, exist_ok=True)
    map_file.write_text(json.dumps(book, ensure_ascii=False, indent=2), encoding="utf-8")
    if failed:
        sys.exit("[실패]\n" + "\n".join(failed))


if __name__ == "__main__":
    demo()
    main()
