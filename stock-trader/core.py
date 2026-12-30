"""제안 -> 승인 -> 체결 상태 관리. 화면(app.py)과 분리해 테스트한다."""
import csv, json, threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
import broker
from backtest import sell_tax
from dividend import C, FEE, SLIP
import numpy as np

D = Path(__file__).parent / "data"
LOCK = threading.RLock()
KST = timezone(timedelta(hours=9))
today = lambda: datetime.now(KST).strftime("%Y%m%d")

class Book:
    def __init__(self, path=D / "state.json", quotes=broker.quotes, next_open=broker.next_open):
        self.path, self.quotes, self.next_open = Path(path), quotes, next_open
        self.s = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else None

    def save(self):
        t = self.path.with_suffix(".tmp")
        t.write_text(json.dumps(self.s, ensure_ascii=False, indent=1), encoding="utf-8"); t.replace(self.path)

    def start(self, holdings, cash):
        """holdings: [{code, name, qty, cost}]. 원금 = 매입금액 합 + 현금."""
        pos = {h["code"]: {"name": h["name"], "qty": int(h["qty"]), "cost": float(h["cost"])} for h in holdings}
        self.s = {"mode": "paper", "cash": float(cash), "pos": pos, "orders": [], "seq": 0, "signal_day": "",
                  "goal": sum(p["cost"] for p in pos.values()) + float(cash)}
        self.save()

    def value(self, q=None):
        q = q or self.quotes(self.s["pos"])
        return self.s["cash"] + sum(p["qty"] * q[c][1] for c, p in self.s["pos"].items())

    def propose(self, target, day, p=C(), known=None):
        """목표 종목과 현재 보유의 차이를 주문 제안으로 만든다. 승인 전에는 아무것도 하지 않는다."""
        with LOCK:
            if any(o["status"] in ("승인", "확인필요") for o in self.s["orders"]):
                raise ValueError("체결되지 않은 승인 주문이 있어 새 제안을 만들 수 없습니다")
            q = self.quotes(list(self.s["pos"]) + list(target))
            missing = [c for c in list(self.s["pos"]) + list(target) if c not in q or q[c][1] <= 0]
            if missing:
                raise ValueError(f"시세를 받지 못한 종목: {missing}")
            each = self.value(q) / p.slots
            self.s["orders"] = [o for o in self.s["orders"] if o["status"] != "제안"]
            def add(side, code, qty, why):
                if qty > 0:
                    self.s["seq"] += 1
                    self.s["orders"].append(dict(id=self.s["seq"], side=side, code=code, name=q[code][0], qty=int(qty),
                                                 price=q[code][1], why=why, status="제안", made=today()))
            for c, h in self.s["pos"].items():
                over = h["qty"] * q[c][1] - each
                if c not in target:
                    add("매도", c, h["qty"], "이번 목표 종목에 없음" if known is None or c in known else "평가 자료 없음(ETF·펀드)")
                elif over > each * .2:
                    add("매도", c, over // q[c][1], "목표 비중 초과")
            for c in target:
                gap = each - self.s["pos"].get(c, {"qty": 0})["qty"] * q[c][1]
                if gap > each * .2:
                    add("매수", c, gap // q[c][1], "목표 종목")
            self.s["signal_day"] = day
            self.save()

    def decide(self, oid, ok):
        with LOCK:
            o = next(o for o in self.s["orders"] if o["id"] == oid)
            if o["status"] != "제안":
                raise ValueError("이미 처리한 주문입니다")
            o["status"], o["decided"] = ("승인" if ok else "거절"), today()
            self.save()

    def cancel(self, oid):
        with LOCK:
            o = next(o for o in self.s["orders"] if o["id"] == oid)
            if o["status"] != "승인":
                raise ValueError("승인 대기 상태가 아닙니다")
            o["status"] = "취소"; self.save()

    def fill_paper(self):
        """승인한 다음 거래일 시가로 가상 체결. 매도를 먼저 처리하고 현금 안에서만 매수한다."""
        if self.s["mode"] != "paper":
            return
        with LOCK:
            wait = [o for o in self.s["orders"] if o["status"] == "승인"]
            fills = []
            for o in wait:
                x = self.next_open(o["code"], o["decided"], today())
                if x:
                    fills.append((x[0], o["side"] != "매도", o["id"], o, x[1]))
            for day, _, _, o, px in sorted(fills, key=lambda f: f[:3]):
                self._fill(o, day, px)
            if fills:
                self.save()

    def _fill(self, o, day, px):
        s, c = self.s, o["code"]
        if o["side"] == "매도":
            h = s["pos"].get(c)
            n = min(o["qty"], h["qty"]) if h else 0
            if not n:
                o["status"] = "취소"; return
            px *= 1 - SLIP
            tax = sell_tax(np.datetime64(f"{day[:4]}-{day[4:6]}-{day[6:]}"))   # ETF에도 물려 보수적으로 계산
            s["cash"] += n * px * (1 - FEE - tax)
            h["cost"] -= h["cost"] * n / h["qty"]; h["qty"] -= n
            if not h["qty"]:
                del s["pos"][c]
        else:
            px *= 1 + SLIP
            n = min(o["qty"], int(s["cash"] // (px * (1 + FEE))))
            if n < 1:
                o["status"], o["why"] = "취소", "현금 부족"; return
            s["cash"] -= n * px * (1 + FEE)
            h = s["pos"].setdefault(c, {"name": o["name"], "qty": 0, "cost": 0.0})
            h["qty"] += n; h["cost"] += n * px
        o |= {"status": "체결", "filled": day, "fill_price": round(px, 1), "fill_qty": n}

    def send_kiwoom(self, api):
        """승인된 주문만 키움 모의투자로 보낸다. 매도가 남아 있으면 매수는 보내지 않는다."""
        with LOCK:
            now = datetime.now(KST)
            if now.weekday() > 4 or not 900 <= now.hour * 100 + now.minute < 1520:
                raise ValueError("장중(평일 09:00~15:20)에만 보낼 수 있습니다")
            wait = [o for o in self.s["orders"] if o["status"] == "승인"]
            sells = [o for o in wait if o["side"] == "매도"]
            for o in sells or wait:
                # 전송 전에 기록해 두어, 응답이 끊겨도 같은 주문을 다시 보내지 않는다
                o["status"] = "확인필요"; self.save()
                try:
                    o["ord_no"] = api.order(o["side"], o["code"], o["qty"])
                    o["status"] = "전송"
                except RuntimeError as e:
                    o["status"], o["why"] = "실패", str(e)
                except Exception as e:
                    o["why"] = f"응답을 받지 못함({type(e).__name__}). 키움 앱에서 주문 여부를 확인하세요"
                self.save()

    def resolve(self, oid):
        with LOCK:
            o = next(o for o in self.s["orders"] if o["id"] == oid)
            if o["status"] != "확인필요":
                raise ValueError("확인이 필요한 주문이 아닙니다")
            o["status"] = "확인함"; self.save()

    def sync_kiwoom(self, api):
        with LOCK:
            pos, cash = api.account()
            self.s["pos"], self.s["cash"] = pos, cash
            self.save()

def read_holdings(path=D / "holdings.csv"):
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))
