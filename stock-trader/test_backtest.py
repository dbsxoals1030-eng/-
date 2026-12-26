import numpy as np
import backtest as B

def market(close, opens=None, factor=None):
    """종목 1개 시장. factor: 액면분할 등으로 명목 가격이 나뉘는 배수."""
    m = object.__new__(B.Market)
    c = np.array(close, float)[:, None]; T = len(c)
    f = np.ones((T, 1)) if factor is None else np.array(factor, float)[:, None]
    m.days = np.arange(np.datetime64("2017-01-01"), np.datetime64("2017-01-01") + T)
    m.cols = np.array(["000010"])
    m.adj = c / c[0]; m.c = c / f
    m.o = (c if opens is None else np.array(opens, float)[:, None]) / f
    one = np.ones((T, 1))
    m.cap, m.val20, m.PER, m.PBR, m.EPS, m.BPS = one * 1e12, one * 1e10, one * 5, one * .5, one * 10, one * 100
    m.hi60 = np.maximum.accumulate(m.adj)
    m.tax = np.full(T, .003); m.last = np.array([T - 1])
    return m

def go(m, **k):
    k = dict(slots=1, halt=0) | k
    return B.run(m, B.P(**k), m.days[0], m.days[-1] + 1)

def test_next_open_fill_and_costs():
    # 2일째 -25% 신호 -> 3일째 시가 80 매수 -> 100 도달 신호 -> 다음날 시가 98 매도
    e, t, _ = go(market([100, 75, 80, 100, 98, 98], [100, 75, 80, 90, 98, 98]))
    r = t.iloc[0]
    assert (r["in"] - np.datetime64("2017-01-01")).days == 2
    assert (r["out"] - np.datetime64("2017-01-01")).days == 4
    want = 98 * .999 * (1 - B.FEE - .003) / (80 * 1.001 * (1 + B.FEE)) - 1
    assert abs(r.ret - want) < 1e-9
    assert abs(e.iloc[4] - 5e6 - 5e6 * want) < 200  # 정수 주식 수 때문에 남는 현금만큼 차이

def test_split_is_not_a_loss():
    _, t, _ = go(market([100, 75, 80, 80, 80, 80], factor=[1, 1, 1, 50, 50, 50]))
    assert len(t) == 0

def test_gap_down_fills_below_stop():
    _, t, _ = go(market([100, 75, 80, 70, 50, 50], [100, 75, 80, 75, 50, 50]))
    assert t.iloc[0].ret < -.35

def test_halted_stock_waits_until_it_trades():
    m = market([100, 75, 80, 70, 70, 60, 60], [100, 75, 80, 75, 0, 60, 60])
    assert (go(m)[1].iloc[0].out - np.datetime64("2017-01-01")).days == 5

def test_loss_limit_blocks_buys():
    p = [100, 75, 80, 60, 60] + [60] * 10
    assert go(market(p), halt=.10, pause=100)[2] > 0
    assert len(go(market(p), halt=.10, pause=100)[1]) == 1
