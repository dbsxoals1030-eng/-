"""KRX 전 종목 일별 시세, 월말 배당·PER, 매년 6월 말 배당을 data/에 저장한다. 중단해도 이어받는다.

python download.py            10년 검증용 전체
python download.py --recent   매매 신호용 최근 약 13개월
"""
import argparse, ast, contextlib, io, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pandas as pd
import requests

D = Path(__file__).parent / "data"

def last_complete_day():
    now = datetime.now(timezone(timedelta(hours=9)))
    return (now if now.hour >= 18 else now - timedelta(days=1)).strftime("%Y%m%d")

def index(symbol, start, end):
    r = requests.get("https://api.finance.naver.com/siseJson.naver", timeout=30, params={
        "symbol": symbol, "requestType": 1, "startTime": start, "endTime": end, "timeframe": "day"})
    r.raise_for_status()
    return pd.Series({pd.Timestamp(x[0]): float(x[4]) for x in ast.literal_eval(r.text.strip())[1:]})

def fetch(job):
    from pykrx import stock
    kind, day = job
    out = D / kind / f"{day}.parquet"
    if out.exists():
        return None
    err = None
    for k in range(6):
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                x = (stock.get_market_ohlcv if kind == "px" else stock.get_market_fundamental)(day, market="ALL")
            if len(x) < 1000:
                raise ValueError(f"rows={len(x)}")
            tmp = out.with_suffix(".tmp"); x.to_parquet(tmp); tmp.replace(out)
            return None
        except Exception as e:
            err = f"{kind} {day} {type(e).__name__} {str(e)[:60]}"
            time.sleep(1.0 * (k + 1))
    return err

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recent", action="store_true")
    a = ap.parse_args()
    end = last_complete_day()
    start = (pd.Timestamp(end) - pd.Timedelta(days=400)).strftime("%Y%m%d") if a.recent else "20160901"
    for k in ("px", "fd", "fd_old"):
        (D / k).mkdir(parents=True, exist_ok=True)
    kospi = index("KOSPI", str(int(start[:4]) - 4) + "0101", end)
    kospi.to_frame("kospi").to_parquet(D / "kospi_long.parquet")
    days = kospi.loc[start:].index
    if not a.recent:
        pd.DataFrame({"kospi": kospi.loc[start:], "kosdaq": index("KOSDAQ", start, end)}).to_parquet(D / "index.parquet")
    f = lambda d: d.strftime("%Y%m%d")
    month_end = pd.Series(days, days).groupby([days.year, days.month]).last()
    old = kospi.index[(kospi.index.month == 6) & (kospi.index < days[0])]
    june = pd.Series(old, old).groupby(old.year).last()
    jobs = [("fd_old", f(d)) for d in june] + [("fd", f(d)) for d in month_end] + [("px", f(d)) for d in days]
    jobs = [j for j in jobs if not (D / j[0] / f"{j[1]}.parquet").exists()]
    print(f"받을 파일 {len(jobs)}개", flush=True)
    bad = []
    with ThreadPoolExecutor(4) as ex:
        for i, e in enumerate(ex.map(fetch, jobs), 1):
            if e:
                bad.append(e); print("실패", e, flush=True)
            if i % 20 == 0 or i == len(jobs):
                print(f"{i}/{len(jobs)}", flush=True)
    if bad:
        sys.exit(f"{len(bad)}개 실패: 다시 실행하면 이어받습니다")
    print("완료")

if __name__ == "__main__":
    main()
