"""
KRX Open API 일별매매정보로 기준일까지 5년치 시세(월간 5년, 주간 1년, 요약 지표)를 만듭니다.

- 필요: .env 의 KRX_API_KEY (유가증권·코스닥 일별매매정보 이용신청 승인)
- 수정주가: 그날의 기준가(종가 - 대비)를 이어 붙여 분할·증자 등을 보정합니다. 현금배당은 반영하지 않습니다.
- 응답은 cache/krx/ 에 날짜별로 저장하므로 다시 실행하면 받은 날짜는 부르지 않습니다.
"""
import gzip
import json
import math
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta

from check_apis import CACHE

URL = "https://data-dbg.krx.co.kr/svc/apis/sto/"
MARKETS = ("stk_bydd_trd", "ksq_bydd_trd")  # 이전 상장이 있어 두 시장을 모두 본다


def fetch(key, market, day):
    f = CACHE / "krx" / market / f"{day}.json.gz"
    if f.exists():
        return json.loads(gzip.decompress(f.read_bytes()))["OutBlock_1"]
    req = urllib.request.Request(f"{URL}{market}?basDd={day}", headers={"AUTH_KEY": key})
    for attempt in range(3):
        try:
            body = urllib.request.urlopen(req, timeout=60).read()
            break
        except urllib.error.HTTPError as e:
            sys.exit(f"[중단] KRX {market} {day}: HTTP {e.code} {e.read()[:200].decode('utf-8', 'replace')}")
        except OSError as e:
            if attempt == 2:
                sys.exit(f"[중단] KRX {market} {day}: {e}")
            time.sleep(3)
    rows = json.loads(body)["OutBlock_1"]
    # 빈 응답은 휴장일. 최근 날짜는 아직 안 올라온 것일 수 있어 저장하지 않는다
    if rows or day < (date.today() - timedelta(7)).strftime("%Y%m%d"):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(gzip.compress(body))
    time.sleep(0.15)
    return rows


def shift(day, months):
    """YYYYMMDD 에서 months 개월 전. 없는 날짜(31일 등)는 문자열 비교용이라 그대로 둔다."""
    y, m = divmod(int(day[:4]) * 12 + int(day[4:6]) - 1 - months, 12)
    return f"{y}{m+1:02d}{day[6:]}"


def load(key, codes, base):
    """{종목코드: [(일자, 종가, 대비, 거래량, 상장주식수, 시가, 고가, 저가)]} (과거 -> 기준일)"""
    d = datetime.strptime(shift(base, 60)[:6] + "01", "%Y%m%d") - timedelta(10)
    end = datetime.strptime(base, "%Y%m%d")
    got, n = {c: [] for c in codes}, 0
    while d <= end:
        if d.weekday() < 5:
            day = d.strftime("%Y%m%d")
            for market in MARKETS:
                for r in fetch(key, market, day):
                    if r["ISU_CD"] in got and r["TDD_CLSPRC"] not in ("", "0", "-"):
                        got[r["ISU_CD"]].append((day, int(r["TDD_CLSPRC"]), int(r["CMPPREVDD_PRC"] or 0),
                                                 int(r["ACC_TRDVOL"] or 0), int(r["LIST_SHRS"]),
                                                 *(int(r[k] or 0) for k in ("TDD_OPNPRC", "TDD_HGPRC", "TDD_LWPRC"))))
            n += 1
            if n % 100 == 0:
                print(f"  시세 {day}까지", flush=True)
        d += timedelta(1)
    return got


def adjust(history):
    """수정종가 목록과 기준가가 조정된 날 수. 기준일 값은 실제 종가와 같다."""
    adj, events = [float(history[-1][1])], 0
    for i in range(len(history) - 1, 0, -1):
        close, diff = history[i][1:3]
        adj.append(adj[-1] * (close - diff) / close)
        events += abs((close - diff) / history[i - 1][1] - 1) > 0.001
    return adj[::-1], events


def bars(history, adj, period):
    """period(일자)별 수정 봉: {기간: [마지막 거래일, 시, 고, 저, 종, 회전율 합]}. 거래가 없던 날(시가 0)은 가격에서 뺀다."""
    got = {}
    for (d, close, _, volume, shares, o, h, low), a in zip(history, adj):
        k, f = period(d), a / close
        b = got.setdefault(k, [d, None, None, None, a, 0.0])
        b[0], b[4], b[5] = d, a, b[5] + volume / shares * 100
        if o:
            b[1] = o * f if b[1] is None else b[1]
            b[2] = max(b[2] or 0, h * f)
            b[3] = min(b[3] or low * f, low * f)
    return got


def bar_table(head, rows):
    price = lambda v: "—" if v is None else f"{v:,.0f}"
    return "\n".join([f"| {head} | 시가 | 고가 | 저가 | 종가 | 회전율(%) |", "|" + "---|" * 6] +
                     [f"| {n} | " + " | ".join(map(price, b[1:5])) + f" | {b[5]:.2f} |" for n, b in rows])


def section(history, base):
    """md 본문"""
    if not history or history[-1][0] != base:
        raise ValueError("기준일의 KRX 시세가 없음")
    adj, events = adjust(history)
    days = [h[0] for h in history]
    turn = [h[3] / h[4] * 100 for h in history]
    start = shift(base, 60)

    def ret(months):
        past = [p for d, p in zip(days, adj) if d <= shift(base, months)]
        return f"{(adj[-1] / past[-1] - 1) * 100:+.1f}%" if past else "—"

    def vol(months):
        r = [math.log(h[1] / (h[1] - h[2])) for h in history if h[0] > shift(base, months)]
        return f"{statistics.stdev(r) * math.sqrt(252) * 100:.1f}%" if len(r) > 20 else "—"

    window = [p for d, p in zip(days, adj) if d > start]
    year = [t for d, t in zip(days, turn) if d > shift(base, 12)]
    dash = lambda d: f"{d[:4]}-{d[4:6]}-{d[6:]}"
    month = bars(history, adj, lambda d: d[:6])
    month = [(f"{k[:4]}-{k[4:]}", v) for k, v in month.items() if k >= start[:6]]
    week = bars(history, adj, lambda d: datetime.strptime(d, "%Y%m%d").isocalendar()[:2])
    week = [(dash(v[0]), v) for v in list(week.values())[-52:]]
    first = "" if days[0] <= start else f"\n- 시세가 {dash(days[0])}부터 있어 그 이전 값은 —"
    return f"""- 수정종가(원): 분할·증자 등 기준가 조정을 반영(조정 {events}회), 현금배당은 미반영. 회전율 = 거래량 ÷ 상장주식수{first}
- 수익률: 1개월 {ret(1)} / 3개월 {ret(3)} / 6개월 {ret(6)} / 1년 {ret(12)} / 3년 {ret(36)} / 5년 {ret(60)}
- 변동성(일간 수익률, 연환산): 1년 {vol(12)} / 5년 {vol(60)}
- 5년 최고 수정종가 대비 {(adj[-1] / max(window) - 1) * 100:+.1f}%, 최저 대비 {(adj[-1] / min(window) - 1) * 100:+.1f}%
- 상대 거래량: 최근 20거래일 평균 회전율 ÷ 최근 1년 평균 = {statistics.mean(turn[-20:]) / statistics.mean(year):.2f}

월봉 (수정주가, 기준월은 기준일까지)

{bar_table("월", month)}

주봉 (수정주가, 최근 52주)

{bar_table("주 마지막 거래일", week)}"""


def demo():
    assert shift("20231205", 1) == "20231105" and shift("20230115", 1) == "20221215"
    assert shift("20231205", 60) == "20181205"
    # 2:1 분할: 전날 100, 분할일 기준가 50 -> 종가 55 (대비 +5)
    h = [("1", 100, 0, 1, 100, 90, 110, 80), ("2", 55, 5, 2, 200, 50, 60, 48), ("3", 55, 0, 0, 200, 0, 0, 0)]
    adj, events = adjust(h)
    assert adj == [50.0, 55.0, 55.0] and events == 1
    assert bars(h, adj, lambda d: 0)[0] == ["3", 45.0, 60.0, 40.0, 55.0, 2.0]
