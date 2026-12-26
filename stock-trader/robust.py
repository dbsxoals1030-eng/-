"""미리 정한 개선안을 후보 무작위 선택 30회로 비교한다. 뒤 5년은 이미 한 번 본 구간이므로 완전한 미래 검증이 아니다."""
from dataclasses import replace
from multiprocessing import Pool
import pandas as pd
import backtest as B
from research import IS, OOS, ALL, job

b = B.P(per=12, pbr=1.0, dip=.20, target=.15, stop=.10, halt=0, slots=10)
V = {
    "A base 10 slots": b,
    "B A+KOSPI>200MA": replace(b, mkt=200),
    "C A+stock>120MA dip10": replace(b, dip=.10, up=True),
    "D B+C": replace(b, dip=.10, up=True, mkt=200),
    "E A wide 30/20": replace(b, target=.30, stop=.20),
    "F B wide 30/20": replace(b, target=.30, stop=.20, mkt=200),
    "G D wide 30/20": replace(b, dip=.10, up=True, mkt=200, target=.30, stop=.20),
    "H A large cap 1tn": replace(b, min_cap=1e12),
    "I F large cap 1tn": replace(b, min_cap=1e12, target=.30, stop=.20, mkt=200),
    "J value only wide": replace(b, dipbuy=False, target=.30, stop=.20),
    "K J+KOSPI>200MA": replace(b, dipbuy=False, target=.30, stop=.20, mkt=200),
}
N = 30
if __name__ == "__main__":
    with Pool(4) as pool:
        for nm, span in (("IS", IS), ("OOS", OOS), ("ALL", ALL)):
            jobs = [(replace(p, seed=i), span) for p in V.values() for i in range(N)]
            r = pd.DataFrame(pool.map(job, jobs, chunksize=5))
            r["v"] = [k for k in V for _ in range(N)]
            g = r.groupby("v")
            t = pd.DataFrame({"cagr10": g.cagr.quantile(.1), "cagr50": g.cagr.median(), "cagr90": g.cagr.quantile(.9),
                              "mdd": g.mdd.median(), "sr": g.sharpe.median(), "n": g.n.median(), "win": g.win.median(),
                              "avg": g.avg.median(), "hold": g.hold.median()})
            print("==", nm); print(t.round(3).to_string())
