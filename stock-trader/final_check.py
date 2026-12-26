"""대형주 안(시총 1조 이상)의 안정성 점검: 손실 한도, 승인 지연, 종목 수, 운용 금액, 주변 기준값."""
from dataclasses import replace
from itertools import product
from multiprocessing import Pool
import pandas as pd
import backtest as B
from research import IS, OOS, ALL, job
from robust import V

h = V["H A large cap 1tn"]
W = {"H": h, "H halt10%": replace(h, halt=.10), "H delay2": replace(h, delay=2), "H delay3": replace(h, delay=3),
     "H 5 slots": replace(h, slots=5), "H cash 1M": replace(h, cash=1e6), "H cash 10M": replace(h, cash=1e7),
     "H no value": replace(h, value=False), "H no dip": replace(h, dipbuy=False)}
if __name__ == "__main__":
    with Pool(4) as pool:
        N = 16
        rows = {}
        for nm, span in (("IS", IS), ("OOS", OOS), ("ALL", ALL)):
            r = pd.DataFrame(pool.map(job, [(replace(p, seed=i), span) for p in W.values() for i in range(N)], chunksize=4))
            g = r.groupby([k for k in W for _ in range(N)], sort=False)
            rows[nm + "_cagr"], rows[nm + "_mdd"] = g.cagr.median(), g.mdd.median()
            if nm == "ALL":
                rows |= {"p10": g.cagr.quantile(.1), "p90": g.cagr.quantile(.9), "win": g.win.median(), "n": g.n.median(), "halted": g.halted.median()}
        print(pd.DataFrame(rows).round(3).to_string())
        near = [replace(h, dip=a, target=b, stop=c, pbr=d) for a, b, c, d in
                product((.15, .20, .25), (.10, .15, .20), (.07, .10, .15), (.8, 1.0, 1.2))]
        for nm, span in (("IS", IS), ("OOS", OOS)):
            q = pd.DataFrame(pool.map(job, [(replace(p, seed=i), span) for p in near for i in range(2)], chunksize=6))
            print("neighbours", nm, "positive", (q.cagr > 0).mean().round(2), "cagr 10/50/90", q.cagr.quantile([.1, .5, .9]).round(3).tolist())
    e = pd.concat([B.run(job.__globals__["M"], replace(h, seed=i), *ALL)[0] for i in range(16)], axis=1)
    y = e.groupby(e.index.year).last(); y = y.div(y.shift().fillna(h.cash)) - 1
    k = pd.read_parquet(B.D / "kospi_long.parquet").kospi; k = k.groupby(k.index.year).last().pct_change()
    print(pd.DataFrame({"H": y.median(axis=1), "kospi": k.loc[2017:]}).round(3).T.to_string())
