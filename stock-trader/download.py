"""KRX 전 종목 일별 시세와 월말 PER/PBR을 data/에 저장한다. 중단해도 이어받는다."""
import ast, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pandas as pd
import requests
from pykrx import stock

START, END = "20160901", "20261224"
D = Path(__file__).parent / "data"
(D / "px").mkdir(parents=True, exist_ok=True)
(D / "fd").mkdir(exist_ok=True)

def fetch(job):
    kind, day = job
    out = D / kind / f"{day}.parquet"
    if out.exists():
        return None
    err = None
    for k in range(4):
        try:
            if kind == "px":
                x = stock.get_market_ohlcv(day, market="ALL")
            else:
                x = stock.get_market_fundamental(day, market="ALL")
            if len(x) < 1000:
                raise ValueError(f"rows={len(x)}")
            x.to_parquet(out)
            return None
        except Exception as e:
            err = f"{kind} {day} {type(e).__name__} {str(e)[:60]}"
            time.sleep(1.5 * (k + 1))
    return err

idx = D / "index.parquet"
if not idx.exists():
    parts = {}
    for name in ("KOSPI", "KOSDAQ"):
        r = requests.get("https://api.finance.naver.com/siseJson.naver", timeout=30, params={
            "symbol": name, "requestType": 1, "startTime": START, "endTime": END, "timeframe": "day"})
        rows = ast.literal_eval(r.text.strip())[1:]
        parts[name.lower()] = pd.Series({pd.Timestamp(x[0]): float(x[4]) for x in rows})
    pd.DataFrame(parts).to_parquet(idx)
if not (D / "kospi_long.parquet").exists():  # 200일 이동평균 준비 기간 포함
    r = requests.get("https://api.finance.naver.com/siseJson.naver", timeout=30, params={
        "symbol": "KOSPI", "requestType": 1, "startTime": "20150101", "endTime": END, "timeframe": "day"})
    rows = ast.literal_eval(r.text.strip())[1:]
    pd.DataFrame({"kospi": {pd.Timestamp(x[0]): float(x[4]) for x in rows}}).to_parquet(D / "kospi_long.parquet")
days = pd.read_parquet(idx).loc[START:].index
month_end = pd.Series(days, days).groupby([days.year, days.month]).last()
jobs = [("fd", d.strftime("%Y%m%d")) for d in month_end]
jobs += [("px", d.strftime("%Y%m%d")) for d in days]
print(len(jobs), "jobs", flush=True)
bad = []
with ThreadPoolExecutor(4) as ex:
    for i, e in enumerate(ex.map(fetch, jobs), 1):
        if e:
            bad.append(e); print("FAIL", e, flush=True)
        if i % 250 == 0:
            print(i, flush=True)
print("done, failed:", len(bad))
sys.exit(bool(bad))
