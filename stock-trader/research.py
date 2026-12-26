"""앞 5년(2017~2021)에서만 기준값을 고르고 뒤 5년(2022~2026)에서 확인한다."""
from dataclasses import replace
from itertools import product
from multiprocessing import Pool
import numpy as np
import pandas as pd
import backtest as B

IS, OOS, ALL = ("2017-01-01", "2022-01-01"), ("2022-01-01", "2027-01-01"), ("2017-01-01", "2027-01-01")
M = B.Market()
KEYS = ["per", "pbr", "dip", "target", "stop"]
GRID = [B.P(per=a, pbr=b, dip=c, target=d, stop=e) for a, b, c, d, e in
        product((8, 12), (.6, 1.0), (.15, .20, .30), (.10, .15, .20), (.07, .10, .15))]

def job(x):
    p, span = x
    e, t, h = B.run(M, p, *span)
    return B.stats(e, t, p.cash) | {"halted": h}

def show(name, s):
    print(f"{name:26s} CAGR {s['cagr']:7.1%} MDD {s['mdd']:7.1%} SR {s['sharpe']:5.2f} "
          f"n {s['n']:4d} win {s['win']:4.0%} avg {s['avg']:6.2%} hold {s['hold']:4.0f}d halted {s['halted']}")

if __name__ == "__main__":
    ix = pd.read_parquet(B.D / "index.parquet")
    for nm, (a, b) in (("IS", IS), ("OOS", OOS), ("ALL", ALL)):
        for k in ix:
            x = ix.loc[:b, k]; s0 = x[:a].iloc[-1]; y = x[a:]
            z = pd.concat([pd.Series([s0]), y])
            print(f"{nm} {k:7s} CAGR {(y.iloc[-1]/s0)**(245/len(y))-1:6.1%} MDD {(z/z.cummax()-1).min():6.1%}")
    with Pool(4) as pool:
        # 손실 한도는 기준값 선택 뒤에 적용해야 매수 규칙 자체를 비교할 수 있다
        g = [replace(p, halt=0) for p in GRID]
        r = pd.DataFrame(pool.map(job, [(p, IS) for p in g], chunksize=4))
        for k in KEYS:
            r[k] = [getattr(p, k) for p in g]
        # 한 칸만 우연히 좋은 값을 피하려고 각 값의 평균 성적으로 고른다
        best = {k: r.groupby(k).sharpe.mean().idxmax() for k in KEYS}
        for k in KEYS:
            print(k, r.groupby(k).sharpe.mean().round(2).to_dict())
        print("grid IS: positive", (r.cagr > 0).mean().round(2), "median CAGR", round(r.cagr.median(), 3), "chosen", best)
        r2 = pd.DataFrame(pool.map(job, [(p, OOS) for p in g], chunksize=4))
        print("grid OOS: positive", (r2.cagr > 0).mean().round(2), "median CAGR", round(r2.cagr.median(), 3),
              "rank corr IS/OOS", round(r.sharpe.rank().corr(r2.sharpe.rank()), 2))
        r.join(r2, rsuffix="_oos").to_csv(B.D / "grid.csv", index=False)
        c = B.P(**{k: v.item() if hasattr(v, "item") else v for k, v in best.items()})
        V = {"chosen +halt": c, "chosen no halt": replace(c, halt=0), "delay 2d": replace(c, delay=2),
             "max hold 40d": replace(c, maxhold=40), "10 slots": replace(c, slots=10),
             "no dip (value only)": replace(c, dipbuy=False, halt=0), "no value (dip only)": replace(c, value=False, halt=0)}
        for nm, span in (("IS", IS), ("OOS", OOS), ("ALL", ALL)):
            print("==", nm)
            for k, s in zip(V, pool.map(job, [(p, span) for p in V.values()])):
                show(k, s)
        rnd = pd.DataFrame(pool.map(job, [(replace(c, halt=0, dipbuy=False, seed=i), ALL) for i in range(40)]))
        print("random value stocks, same exits, ALL: CAGR 10/50/90%", rnd.cagr.quantile([.1, .5, .9]).round(3).tolist())
