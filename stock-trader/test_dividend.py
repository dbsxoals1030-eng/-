"""python test_dividend.py"""
import json, tempfile
from pathlib import Path
import numpy as np
import pandas as pd
import broker, core, dividend as V

def data(T=400, N=4):
    m = object.__new__(V.Data)
    m.days = pd.bdate_range("2018-01-01", periods=T).values.astype("datetime64[D]")
    m.cols = np.array([f"{i:05d}0" for i in range(N)])
    one = np.ones((T, N))
    m.o = m.c = one * 1000.; m.adj = one.copy(); m.cap = one * 1e13; m.val20 = one * 1e11
    m.PER, m.EPS, m.DPS, m.DIV = one * 10, one * 100, one * 40, one * np.array([6., 5., 4., 1.])
    m.vol = one * .01; m.june = {y: np.ones(N) * 3 for y in range(2013, 2021)}
    m.last = np.full(N, T - 1); m.pay = np.zeros((T, N)); return m

def test_select_ranks_by_yield_and_filters():
    m = data(); p = V.C(slots=2)
    assert V.select(m, 200, p) == [0, 1]
    assert V.select(m, 200, p, held=[2]) == [2, 0]          # 순위가 기준 안이면 기존 종목 유지
    m.june[2017] = np.array([0, 3, 3, 3.]); assert 0 not in V.select(m, 200, p)   # 무배당 이력
    m.PER[200, 1] = 0; assert V.select(m, 200, p) == [2]    # 적자

def test_no_future_information():
    m = data(); a = V.select(m, 200, V.C(slots=2))
    for k in ("DIV", "PER", "cap", "vol", "adj"):
        getattr(m, k)[201:] = np.nan
    m.june[2019] = m.june[2020] = np.zeros(4)
    assert V.select(m, 200, V.C(slots=2)) == a

def test_flat_prices_lose_only_costs_and_earn_dividends():
    m = data(); p = V.C(slots=2, cash=1e7)
    e, _ = V.run(m, p, "2018-01-01", "2030-01-01")
    assert abs(e.iloc[-1] / 1e7 - (1 - V.FEE - V.SLIP)) < 1e-4
    m.pay[:] = .05 / 245
    e2, x = V.run(m, p, "2018-01-01", "2030-01-01")
    assert abs(x["div"] / 1e7 - .05 * 399 / 245 * (1 - V.DIV_TAX)) < 2e-3

def book(opens=None, prices=None):
    f = Path(tempfile.mkdtemp()) / "s.json"
    px = prices or {"A": 1000., "B": 500., "C": 2000.}
    b = core.Book(f, quotes=lambda c: {k: (k, px[k]) for k in c if k in px}, next_open=lambda c, a, u: opens and opens.get(c))
    b.start([dict(code="A", name="A", qty=100, cost=200000)], 0); return b

def test_nothing_happens_without_approval():
    b = book({"A": ("20270104", 1000.), "B": ("20270104", 500.)})
    b.propose(["B"], "d", V.C(slots=1)); b.fill_paper()
    assert b.s["cash"] == 0 and set(b.s["pos"]) == {"A"} and all(o["status"] == "제안" for o in b.s["orders"])

def test_sell_then_buy_within_cash():
    b = book({"A": ("20270104", 1000.), "B": ("20270104", 500.)})
    b.propose(["B"], "d", V.C(slots=1))
    assert [(o["side"], o["qty"]) for o in b.s["orders"]] == [("매도", 100), ("매수", 200)]
    for o in list(b.s["orders"])[::-1]: b.decide(o["id"], True)
    b.fill_paper(); s = json.loads(b.path.read_text(encoding="utf-8"))
    assert "A" not in s["pos"] and s["pos"]["B"]["qty"] == 199 and s["cash"] >= 0
    n = s["cash"]; b.fill_paper(); assert b.s["cash"] == n    # 두 번 체결되지 않는다

def test_missing_quote_blocks_proposal():
    b = book(prices={"A": 1000.})
    try: b.propose(["B"], "d", V.C(slots=1)); assert False
    except ValueError: pass

def test_double_decision_rejected():
    b = book(); b.propose(["B"], "d", V.C(slots=1)); i = b.s["orders"][0]["id"]; b.decide(i, False)
    try: b.decide(i, True); assert False
    except ValueError: pass

class R:
    def __init__(s, d, h={}, c=200): s.d, s.headers, s.status_code = d, h, c
    def json(s): return s.d

def test_kiwoom_request_shape():
    calls = []
    def post(u, **k):
        calls.append((u, k))
        if u.endswith("token"): return R({"token": "t", "return_code": 0})
        a = k["headers"]["api-id"]
        if a == "kt00018":
            if "next-key" in k["headers"]: return R({"return_code": 0, "acnt_evlt_remn_indv_tot": [dict(stk_cd="A000020", stk_nm="b", rmnd_qty="0002", pur_amt="00010")]})
            return R({"return_code": 0, "acnt_evlt_remn_indv_tot": [dict(stk_cd="A005930", stk_nm="a", rmnd_qty="0003", pur_amt="00030")]}, {"cont-yn": "Y", "next-key": "k"})
        if a == "kt00001": return R({"return_code": 0, "ord_alow_amt": "000100"})
        if k["json"]["stk_cd"] == "BAD": return R({"return_code": 20, "return_msg": "거부"})
        return R({"return_code": 0, "ord_no": "7"})
    k = broker.KiwoomMock(post); k.key = k.secret = "x"
    pos, cash = k.account(); assert set(pos) == {"005930", "000020"} and cash == 100
    assert k.order("매도", "005930", 3) == "7"
    u, q = calls[-1]; assert u == "https://mockapi.kiwoom.com/api/dostk/ordr" and q["headers"]["api-id"] == "kt10001"
    assert q["json"] == dict(dmst_stex_tp="KRX", stk_cd="005930", ord_qty="3", ord_uv="", trde_tp="3", cond_uv="")
    try: k.order("매수", "BAD", 1); assert False
    except RuntimeError: pass

def test_timeout_is_never_resent():
    b = book(); b.s["mode"] = "kiwoom"; b.propose(["B"], "d", V.C(slots=1))
    for o in list(b.s["orders"]): b.decide(o["id"], True)
    real, n = core.datetime, []
    class Now(real):
        @classmethod
        def now(c, tz=None): return real(2026, 12, 28, 10, 0, tzinfo=tz)
    class Api:
        def order(s, *a): n.append(a); raise TimeoutError
    core.datetime = Now
    try: b.send_kiwoom(Api()); 
    finally: core.datetime = real
    assert len(n) == 1 and b.s["orders"][0]["status"] == "확인필요" and b.s["orders"][1]["status"] == "승인"

if __name__ == "__main__":
    for k, v in list(globals().items()):
        if k.startswith("test_"): v(); print("통과", k)
