"""가치 선별 + 낙폭 매수 전략의 일별 모의 매매.

장 마감 후 신호 -> 사용자가 승인 -> 다음 거래일(delay=1) 시가 체결. 매수와 매도 모두 같다.
"""
from dataclasses import dataclass, replace
from pathlib import Path
import numpy as np
import pandas as pd

D = Path(__file__).parent / "data"
FEE = 0.00015      # 편도 위탁수수료(가정)
SLIP = 0.001       # 편도 체결 오차(가정)

@dataclass(frozen=True)
class P:
    per: float = 10
    pbr: float = 1.0
    roe: float = 0.05        # EPS/BPS 하한
    dip: float = 0.20        # 60일 최고 종가 대비 하락률
    target: float = 0.15
    stop: float = 0.10
    maxhold: int = 0         # 0이면 제한 없음
    slots: int = 5
    min_cap: float = 1e11    # 시가총액 하한
    min_val: float = 1e9     # 20일 평균 거래대금 하한
    delay: int = 1
    halt: float = 0.10       # 고점 대비 손실이 이만큼이면 신규 매수 중단
    pause: int = 20          # 중단 후 재개까지 거래일
    cash: float = 5e6
    dipbuy: bool = True      # False면 낙폭 조건 없이 매수(비교용)
    value: bool = True       # False면 가치 조건 없이 매수(비교용)
    mkt: int = 0             # 코스피가 이 기간 이동평균 위일 때만 매수(0이면 미사용)
    up: bool = False         # 종목이 120일 이동평균 위일 때만 매수
    seed: int = -1           # 0 이상이면 후보 중 무작위 선택(비교용)

def sell_tax(day):
    """코스피·코스닥 매도 세율(농어촌특별세 포함)."""
    for until, t in (("2019-06-03", .003), ("2021-01-01", .0025), ("2023-01-01", .0023),
                     ("2024-01-01", .0020), ("2025-01-01", .0018), ("2026-01-01", .0015)):
        if day < np.datetime64(until):
            return t
    return .0020

class Market:
    def __init__(self, path=D / "panel.npz"):
        z = np.load(path)
        for k in z.files:
            setattr(self, k, z[k])
        adj = pd.DataFrame(self.adj)
        self.hi60 = adj.rolling(60, min_periods=60).max().values
        self.val20 = pd.DataFrame(self.val).rolling(20, min_periods=20).mean().values
        self.ma120 = adj.rolling(120, min_periods=120).mean().values
        k = pd.read_parquet(D / "kospi_long.parquet")["kospi"]
        self.mkt = {n: (k > k.rolling(n).mean()).reindex(pd.DatetimeIndex(self.days)).values for n in (120, 200)}
        self.tax = np.array([sell_tax(d) for d in self.days])
        # 마지막 거래 가능일(이후 상장폐지)
        ok = self.o > 0
        self.last = np.where(ok.any(0), len(ok) - 1 - ok[::-1].argmax(0), -1)

    def loc(self, day):
        return int(np.searchsorted(self.days, np.datetime64(day)))

def signals(m, p):
    with np.errstate(all="ignore"):
        s = (m.cap >= p.min_cap) & (m.val20 >= p.min_val) & (m.o > 0)
        if p.value:
            s &= (m.PER > 0) & (m.PER <= p.per) & (m.PBR > 0) & (m.PBR <= p.pbr) & (m.EPS / m.BPS >= p.roe)
        dd = m.adj / m.hi60 - 1
        s &= np.isfinite(dd)
        if p.dipbuy:
            s &= dd <= -p.dip
        if p.up:
            s &= m.adj > m.ma120
        if p.mkt:
            s &= m.mkt[p.mkt][:, None]
    return s, dd

def run(m, p, start, end):
    a, b = m.loc(start), m.loc(end)
    sig, dd = signals(m, p)
    rng = np.random.default_rng(p.seed) if p.seed >= 0 else None
    cash, pos, trades, eq = p.cash, {}, [], []
    peak, resume = p.cash, -1
    buys, sells = {}, {}
    halted = 0
    for i in range(a, min(b, len(m.days))):
        # 1) 승인된 주문을 시가에 체결
        for j in [j for j, d in sells.items() if d <= i and m.o[i, j] > 0]:
            q = pos.pop(j); del sells[j]
            # 보유 수량은 수정주가 비율로 분할 등을 반영한다
            openadj = m.adj[i, j] * m.o[i, j] / m.c[i, j]
            gross = q["cost"] * openadj / q["adj"] * (1 - SLIP)
            net = gross * (1 - FEE - m.tax[i]); cash += net
            trades.append((m.cols[j], m.days[q["i"]], m.days[i], i - q["i"], net / (q["cost"] * (1 + FEE)) - 1))
        for j, d in list(buys.items()):
            if d > i:
                continue
            del buys[j]
            if not m.o[i, j] > 0 or j in pos or len(pos) >= p.slots:
                continue
            price = m.o[i, j] * (1 + SLIP)
            budget = min(eq[-1] / p.slots if eq else p.cash / p.slots, cash / (1 + FEE))
            n = int(budget // price)
            if n < 1:
                continue
            cash -= n * price * (1 + FEE)
            pos[j] = dict(i=i, cost=n * price, adj=m.adj[i, j] * price / m.c[i, j])
        # 2) 종가 평가. 상장폐지로 거래가 끝나면 마지막 가격의 절반만 회수한다고 가정
        for j in [j for j in pos if i > m.last[j]]:
            q = pos.pop(j); sells.pop(j, None)
            v = q["cost"] * m.adj[m.last[j], j] / q["adj"] * .5; cash += v
            trades.append((m.cols[j], m.days[q["i"]], m.days[i], i - q["i"], v / q["cost"] - 1))
        worth = cash
        for j, q in pos.items():
            x = m.adj[i, j]
            q["last"] = x if np.isfinite(x) else q.get("last", q["adj"])
            worth += q["cost"] * q["last"] / q["adj"]
        eq.append(worth)
        # 3) 매도 신호
        for j, q in pos.items():
            g = q["last"] / q["adj"] - 1
            if j not in sells and (g >= p.target or g <= -p.stop or (p.maxhold and i - q["i"] >= p.maxhold)):
                sells[j] = i + p.delay
        # 4) 손실 한도
        peak = max(peak, worth)
        if p.halt and resume < 0 and worth <= peak * (1 - p.halt):
            resume = i + p.pause; buys.clear()
        if resume >= 0:
            halted += 1
            if i >= resume:
                resume, peak = -1, worth
            continue
        # 5) 매수 신호: 낙폭이 큰 순
        room = p.slots - len(pos) - len(buys) + len(sells)
        if room > 0:
            c = np.flatnonzero(sig[i])
            c = [j for j in c if j not in pos and j not in buys and m.c[i, j] <= worth / p.slots]
            if rng is not None:
                rng.shuffle(c)
            else:
                c.sort(key=lambda j: dd[i, j])
            for j in c[:room]:
                buys[j] = i + p.delay
    e = pd.Series(eq, index=m.days[a:a + len(eq)])
    t = pd.DataFrame(trades, columns=["code", "in", "out", "days", "ret"])
    return e, t, halted

def stats(e, t, start_cash):
    yrs = len(e) / 245
    r = np.diff(np.r_[start_cash, e.values]) / np.r_[start_cash, e.values[:-1]]
    return dict(cagr=(e.iloc[-1] / start_cash) ** (1 / yrs) - 1,
                mdd=(e / np.maximum.accumulate(np.r_[start_cash, e.values])[1:] - 1).min(),
                sharpe=r.mean() / (r.std() + 1e-12) * 245 ** .5, n=len(t),
                win=(t.ret > 0).mean(), avg=t.ret.mean(), hold=t.days.mean())
