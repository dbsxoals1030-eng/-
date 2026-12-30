"""안정 배당주 전략: 신호(프로그램)와 10년 검증이 같은 select()를 쓴다.

종목: 시총·거래대금 하한, 최근 3년 연속 배당, 흑자, 배당성향 상한, 가격 변동성 하위.
배당수익률이 높은 순으로 slots개를 같은 금액으로 보유하고 정기적으로 교체한다.
"""
from dataclasses import dataclass, replace
from multiprocessing import Pool
from pathlib import Path
import numpy as np
import pandas as pd
from backtest import sell_tax

D = Path(__file__).parent / "data"
FEE, SLIP, DIV_TAX = 0.00015, 0.001, 0.154

@dataclass(frozen=True)
class C:
    slots: int = 15
    min_cap: float = 5e11
    min_val: float = 1e9
    min_yield: float = 3.0
    max_payout: float = 0.8
    vol_q: float = 0.5       # 변동성이 유동성 통과 종목의 이 분위 이하
    every: int = 3           # 교체 주기(개월)
    keep: float = 1.5        # 기존 보유 종목은 순위가 slots*keep 안이면 유지
    delay: int = 1
    cash: float = 5e7
    seed: int = -1           # 0 이상이면 통과 종목에서 무작위(비교용)

class Data:
    def __init__(self):
        z = np.load(D / "panel.npz")
        for k in ("days", "cols", "o", "c", "val", "cap", "adj", "PER", "EPS"):
            setattr(self, k, z[k])
        cols = self.cols
        files = sorted((D / "fd").glob("*.parquet"))
        fd = {pd.Timestamp(f.stem): pd.read_parquet(f) for f in files}
        idx = pd.DatetimeIndex(self.days)
        for k in ("DIV", "DPS"):
            m = pd.DataFrame({d: f[k] for d, f in fd.items()}).T.reindex(columns=cols)
            setattr(self, k, m.reindex(idx, method="ffill").shift(1).values)
        # 매년 6월 말 배당수익률: 직전 사업연도 배당이 반영된 값
        june = {int(f.stem[:4]): pd.read_parquet(f)["DIV"] for f in sorted((D / "fd_old").glob("*.parquet"))}
        june |= {d.year: f["DIV"] for d, f in fd.items() if d.month == 6}
        self.june = {y: s.reindex(cols).values for y, s in june.items()}
        a = pd.DataFrame(self.adj)
        self.vol = a.pct_change(fill_method=None).rolling(120, min_periods=80).std().values
        self.val20 = pd.DataFrame(self.val).rolling(20, min_periods=20).mean().values
        ok = self.o > 0
        self.last = np.where(ok.any(0), len(ok) - 1 - ok[::-1].argmax(0), -1)
        # y년에 쌓인 배당의 실제 지급액은 다음 해 6월 자료의 값으로 계산(신호에는 쓰지 않는다)
        self.pay = np.zeros((len(self.days), len(cols)), "float32")
        yrs = idx.year.values
        for y in np.unique(yrs):
            k = np.flatnonzero(yrs == y)
            j = np.flatnonzero((yrs == y + 1) & (idx.month.values == 6))
            if len(j) and y + 1 in self.june:
                per = self.june[y + 1] / 100 * self.adj[j[-1]]
            else:
                per = self.DIV[-1] / 100 * self.adj[-1]
            self.pay[k] = np.nan_to_num(per) / 245

    def loc(self, d):
        return int(np.searchsorted(self.days, np.datetime64(d)))

def candidates(m, i, p):
    """i일 종가까지의 정보만으로 조건 통과 종목을 배당수익률 순으로 돌려준다."""
    day = pd.Timestamp(m.days[i])
    y = day.year if day.month >= 7 else day.year - 1
    with np.errstate(all="ignore"):
        liq = (m.cap[i] >= p.min_cap) & (m.val20[i] >= p.min_val) & (m.o[i] > 0)
        hist = np.all([m.june[k] > 0 for k in (y, y - 1, y - 2)], axis=0)
        ok = liq & hist & (m.PER[i] > 0) & (m.DIV[i] >= p.min_yield) & (m.DPS[i] / m.EPS[i] <= p.max_payout)
        if p.vol_q < 1:
            ok &= m.vol[i] <= np.nanquantile(m.vol[i][liq], p.vol_q)
    j = np.flatnonzero(ok)
    return j[np.argsort(-m.DIV[i, j], kind="stable")]

def select(m, i, p, held=(), rng=None):
    r = list(candidates(m, i, p))
    if rng is not None:
        rng.shuffle(r)
        return r[:p.slots]
    keep = [j for j in r[:int(p.slots * p.keep)] if j in set(held)][:p.slots]
    return keep + [j for j in r if j not in keep][:p.slots - len(keep)]

def run(m, p, start="2017-01-01", end="2027-01-01"):
    a, b = m.loc(start), min(m.loc(end), len(m.days))
    rng = np.random.default_rng(p.seed) if p.seed >= 0 else None
    mon = pd.DatetimeIndex(m.days).month.values
    cash, pos, eq, divs, orders, traded = p.cash, {}, [], 0.0, None, 0.0
    for i in range(a, b):
        tax = sell_tax(m.days[i])
        if orders and orders[0] <= i:
            # 승인된 목표를 시가에 체결: 매도 먼저, 다음 매수
            tgt, wait = orders[1], []
            opx = lambda j: m.adj[i, j] * m.o[i, j] / m.c[i, j]
            worth = cash + sum(q * (opx(j) if m.o[i, j] > 0 else m.adj[max(i - 1, 0), j]) for j, q in pos.items())
            each = worth / p.slots
            for j in list(pos):
                if not m.o[i, j] > 0:
                    continue
                cur = pos[j] * opx(j)
                amt = cur if j not in tgt else max(0, cur - each)
                if amt > (0 if j not in tgt else each * .2):   # 20% 넘게 벗어난 경우만 비중 조정
                    cash += amt * (1 - SLIP) * (1 - FEE - tax); traded += amt
                    pos[j] -= amt / opx(j)
                    if j not in tgt:
                        del pos[j]
            for j in tgt:
                if not m.o[i, j] > 0:
                    continue
                cur = pos.get(j, 0) * opx(j)
                amt = min(each - cur, cash / (1 + FEE + SLIP))
                price = m.o[i, j]
                amt = amt // price * price
                if amt > each * .2:
                    cash -= amt * (1 + FEE + SLIP); traded += amt
                    pos[j] = pos.get(j, 0) + amt / opx(j)
            orders = None
        for j in [j for j in pos if i > m.last[j]]:
            cash += pos.pop(j) * m.adj[m.last[j], j] * .5   # 상장폐지: 마지막 가격의 절반만 회수 가정
        d = sum(q * m.pay[i, j] for j, q in pos.items()) * (1 - DIV_TAX)
        cash += d; divs += d
        eq.append(cash + sum(q * m.adj[i, j] for j, q in pos.items()))
        first = i == a or (mon[i] != mon[i - 1] and (mon[i] - 1) % p.every == 0)
        if first:
            orders = (i + p.delay, select(m, i, p, pos, rng))
    e = pd.Series(eq, index=pd.DatetimeIndex(m.days[a:b]))
    return e, dict(div=divs, turnover=traded / e.mean() / (len(e) / 245), names=len(pos))

def stat(e, base):
    v = np.r_[base, e.values]; r = v[1:] / v[:-1] - 1
    return dict(cagr=(v[-1] / v[0]) ** (245 / len(r)) - 1, mdd=(v / np.maximum.accumulate(v) - 1).min(),
                sr=r.mean() / r.std() * 245 ** .5)

def split(e, base):
    out = {}
    for n, lo, hi in (("IS", "2017", "2021"), ("OOS", "2022", "2026"), ("ALL", "2017", "2026")):
        x = e.loc[lo:hi]; prev = e.loc[:x.index[0]].iloc[:-1]
        s = stat(x, prev.iloc[-1] if len(prev) else base)
        out |= {n: s["cagr"], n + "_mdd": s["mdd"], n + "_sr": s["sr"]}
    return out

def one(p):
    e, x = run(DATA, p)
    return split(e, p.cash) | x | {"e": e}

DATA = None
if __name__ == "__main__":
    DATA = Data()
    b = C()
    V = {"BASE": b, "delay 3d": replace(b, delay=3), "monthly": replace(b, every=1), "yearly": replace(b, every=12),
         "10 names": replace(b, slots=10), "20 names": replace(b, slots=20), "yield>=4": replace(b, min_yield=4),
         "yield>=2": replace(b, min_yield=2), "no vol filter": replace(b, vol_q=1), "vol 30%": replace(b, vol_q=.3),
         "cap 1tn": replace(b, min_cap=1e12), "cap 3tn": replace(b, min_cap=3e12), "payout 60%": replace(b, max_payout=.6)}
    with Pool(4) as pool:
        R = pool.map(one, V.values())
        rnd = pd.DataFrame(pool.map(one, [replace(b, seed=i) for i in range(20)]))
    t = pd.DataFrame(R, index=list(V)).drop(columns="e")
    t["div"] /= b.cash
    print(t.astype(float).round(3).to_string())
    print("random pick from passed: ALL 10/50/90", rnd.ALL.quantile([.1, .5, .9]).round(3).tolist())
    import json
    from download import index
    end = pd.Timestamp(DATA.days[-1]).strftime("%Y%m%d")
    k = index("069500", "20161220", end)      # 분배금이 반영된 수정 가격
    base = k.loc[:"2016"].iloc[-1]; k = k.loc["2017":]
    e = R[0]["e"]; e.to_frame("base").to_parquet(D / "div_equity.parquet")
    year = lambda x, x0: {int(y): round(float(v), 4) for y, v in x.groupby(x.index.year).last().pipe(lambda s: s / s.shift().fillna(x0) - 1).items()}
    out = {"period": f"{e.index[0]:%Y-%m-%d} ~ {e.index[-1]:%Y-%m-%d}"}
    for nm, x, x0 in (("strategy", e, b.cash), ("kodex200", k, base)):
        q = (x.shift(-245) / x - 1).dropna()
        out[nm] = {a: round(float(v), 4) for a, v in split(x, x0).items()} | {
            "total": round(float(x.iloc[-1] / x0 - 1), 4), "years": year(x, x0),
            "y1_min": round(float(q.min()), 4), "y1_med": round(float(q.median()), 4), "y1_max": round(float(q.max()), 4),
            "y1_loss": round(float((q < 0).mean()), 4)}
    (Path(__file__).parent / "results.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    i = len(DATA.days) - 1
    print("현재 통과 종목", len(candidates(DATA, i, b)), [str(DATA.cols[j]) for j in select(DATA, i, b)])
