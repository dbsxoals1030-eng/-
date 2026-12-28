"""코스피200 ETF(핵심) + 대형주 가치·낙폭 안(위성)을 비중별로 섞어 비교한다.

ETF는 배당이 빠진 코스피200 지수에서 보수를 뺀 값이다(위성도 배당 제외라 조건이 같다).
위성은 자기 몫의 금액으로만 매매하고, 매년 첫 거래일에 비중을 다시 맞춘다.
"""
import ast
from dataclasses import replace
from multiprocessing import Pool
import numpy as np
import pandas as pd
import requests
import backtest as B
from research import M
from robust import V

TOTAL = 5e6
ETF_FEE = 0.0015                    # 연 보수(가정)
REBAL = 0.0015 + B.SLIP             # 재조정 때 옮기는 금액에 매기는 비용(가정)
SEEDS = 32
SPAN = ("2017-01-01", "2027-01-01")

def etf():
    f = B.D / "k200.parquet"
    if not f.exists():
        r = requests.get("https://api.finance.naver.com/siseJson.naver", timeout=30, params={
            "symbol": "KPI200", "requestType": 1, "startTime": "20161201", "endTime": "20261224", "timeframe": "day"})
        rows = ast.literal_eval(r.text.strip())[1:]
        pd.DataFrame({"c": {pd.Timestamp(x[0]): float(x[4]) for x in rows}}).to_parquet(f)
    return pd.read_parquet(f).c

def sat(x):
    w, halt, seed = x
    p = replace(V["H A large cap 1tn"], halt=halt, seed=seed, cash=TOTAL * w)
    e, _, _ = B.run(M, p, *SPAN)
    return np.diff(np.r_[p.cash, e.values]) / np.r_[p.cash, e.values[:-1]]

def mix(core, s, w, years):
    a, b = 1 - w, w
    out = []
    for i in range(len(core)):
        if i and years[i] != years[i - 1]:
            t = a + b; cost = abs(b - t * w) * 2 * REBAL
            a, b = (t - cost) * (1 - w), (t - cost) * w
        a *= 1 + core[i]; b *= 1 + s[i]
        out.append(a + b)
    return np.array(out)

def stat(v, idx, lo, hi):
    k = (idx >= lo) & (idx < hi); first = np.argmax(k)
    base = v[first - 1] if first else 1.0
    y = np.r_[base, v[k]]
    r = y[1:] / y[:-1] - 1
    return (y[-1] / y[0]) ** (245 / k.sum()) - 1, (y / np.maximum.accumulate(y) - 1).min(), r.mean() / r.std() * 245 ** .5

if __name__ == "__main__":
    days = M.days[M.loc(SPAN[0]):]
    idx = pd.DatetimeIndex(days)
    k = etf(); r = k.pct_change().reindex(idx)
    assert r.notna().all(), "지수 날짜 누락"
    core = r.values - ETF_FEE / 245
    yrs = idx.year.values
    rows = []
    def add(name, vs):
        o = {"mix": name}
        for nm, lo, hi in (("IS", "2017", "2022"), ("OOS", "2022", "2027"), ("ALL", "2017", "2027")):
            z = np.array([stat(v, idx, lo, hi) for v in vs])
            o[nm], o[nm + "_mdd"] = np.median(z[:, 0]), np.median(z[:, 1])
            if nm == "ALL":
                o["sr"], o["p10"], o["p90"] = np.median(z[:, 2]), *np.quantile(z[:, 0], [.1, .9])
        rows.append(o)
    add("ETF 100", [mix(core, core * 0, 0, yrs)])
    for w in (.1, .2, .3, .5):
        add(f"ETF {1-w:.0%} + cash(0%)", [mix(core, core * 0, w, yrs)])
    with Pool(4) as pool:
        for halt in (0, .10):
            for w in (.1, .2, .3, .5, 1.0):
                S = pool.map(sat, [(w, halt, i) for i in range(SEEDS)], chunksize=4)
                add(f"ETF {1-w:.0%} + sat halt={halt:.0%}", [mix(core, s, w, yrs) for s in S])
                if w == .2:
                    print("corr with ETF daily", round(np.median([np.corrcoef(core, s)[0, 1] for s in S]), 2))
    print(pd.DataFrame(rows).set_index("mix").round(3).to_string())
    print("KOSPI200 by year", pd.Series(mix(core, core * 0, 0, yrs), yrs).groupby(level=0).last().pipe(lambda s: s / s.shift().fillna(1) - 1).round(3).to_dict())
