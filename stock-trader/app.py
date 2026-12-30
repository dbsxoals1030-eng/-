"""배당주 매매 프로그램. python app.py 실행 후 http://127.0.0.1:8765 접속(이 PC에서만 열린다)."""
import html, json, secrets, subprocess, sys, threading, traceback, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs
import broker, core

HERE, PORT = Path(__file__).parent, 8765
TOKEN = secrets.token_hex(16)
JOB = {"run": False, "log": "", "err": ""}
BOOK, API = core.Book(), broker.KiwoomMock()
won = lambda v: f"{v:,.0f}원"
pct = lambda v: f"{v:+.1%}"
esc = lambda s: html.escape(str(s))

def work():
    """데이터 갱신 -> 행렬 생성 -> 신호 계산 -> 제안. 주문은 하지 않는다."""
    try:
        for cmd in (["download.py", "--recent"], ["panel.py"]):
            p = subprocess.Popen([sys.executable, "-X", "utf8", *cmd], cwd=HERE, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
            for line in p.stdout:
                if "로그인" not in line:
                    JOB["log"] = line.strip()
            if p.wait():
                raise RuntimeError(f"{cmd[0]} 실패: {JOB['log']}")
        import dividend as V
        m = V.Data(); i = len(m.days) - 1
        at = {c: j for j, c in enumerate(m.cols)}
        held = [at[c] for c in BOOK.s["pos"] if c in at]
        pick = V.select(m, i, V.C(), held)
        if len(pick) < V.C().slots:
            raise RuntimeError(f"기준 통과 종목이 {len(pick)}개뿐이라 제안을 만들지 않았습니다")
        if BOOK.s["mode"] == "kiwoom":
            BOOK.sync_kiwoom(API)
        info = {str(m.cols[j]): round(float(m.DIV[i, j]), 2) for j in pick}
        BOOK.propose(list(info), str(m.days[i]), known={str(c) for c, x in zip(m.cols, m.PER[i]) if x == x})
        BOOK.s["yield"] = info; BOOK.save()
        JOB["log"] = "완료"
    except Exception as e:
        traceback.print_exc(); JOB["err"] = str(e)
    finally:
        JOB["run"] = False

def btn(act, label, oid="", cls=""):
    return (f'<form method=post action="/{act}"><input type=hidden name=t value={TOKEN}><input type=hidden name=id value="{oid}">'
            f'<button class="{cls}">{label}</button></form>')

def table(head, rows):
    return ("<div class=w><table><tr>" + "".join(f"<th>{h}" for h in head) + "</tr>" +
            "".join("<tr>" + "".join(f"<td>{c}" for c in r) + "</tr>" for r in rows) + "</table></div>")

def page(msg=""):
    s = BOOK.s
    b = ["<h1>배당주 매매 프로그램</h1>"]
    if msg:
        b.append(f"<p class=msg>{esc(msg)}</p>")
    if s is None:
        ok = (core.D / "holdings.csv").exists()
        b.append("<h2>시작</h2><p>data/holdings.csv의 보유 종목으로 가상 계좌를 만듭니다. 실제 주문은 나가지 않습니다.</p>" +
                 (f'<form method=post action="/start"><input type=hidden name=t value={TOKEN}>보유 현금(원) <input name=cash value=0 inputmode=numeric> <button class=go>가상 계좌 만들기</button></form>'
                  if ok else "<p class=msg>data/holdings.csv가 없습니다. README를 보고 만들어 주세요.</p>"))
        return shell(b)
    try:
        q = BOOK.quotes(s["pos"]); v = BOOK.value(q)
    except Exception as e:
        return shell(b + [f"<p class=msg>시세를 받지 못했습니다: {esc(e)}</p>"])
    gap = s["goal"] / v - 1
    mode = "가상 계좌(이 PC 안에서만 계산)" if s["mode"] == "paper" else "키움 모의투자"
    b.append(f"<p>{mode}</p><div class=cards><div>평가금액+현금<b>{won(v)}</b></div><div>원금<b>{won(s['goal'])}</b></div>"
             f"<div>원금 대비<b>{pct(v / s['goal'] - 1)}</b></div><div>회복에 필요한 수익률<b>{pct(gap) if gap > 0 else '회복'}</b></div>"
             f"<div>현금<b>{won(s['cash'])}</b></div></div>")
    b.append("<h2>매매 제안</h2><p>1·4·7·10월 첫 거래일 장 마감 후에 실행하는 규칙입니다. 승인하지 않으면 매매하지 않습니다.</p>")
    b.append(f"<p>계산 중: {esc(JOB['log'])}</p>" if JOB["run"] else btn("propose", "최신 데이터로 제안 만들기", cls="go"))
    if JOB["err"]:
        b.append(f"<p class=msg>{esc(JOB['err'])}</p>")
    rows = []
    for o in s["orders"]:
        act = {"제안": lambda: btn("ok", "승인", o["id"], "go") + btn("no", "거절", o["id"]),
               "승인": lambda: btn("cancel", "승인 취소", o["id"]),
               "확인필요": lambda: btn("resolve", "앱에서 확인함", o["id"])}.get(o["status"], lambda: "")()
        fill = f"{o['fill_qty']}주 × {won(o['fill_price'])}" if o["status"] == "체결" else ""
        y = s.get("yield", {}).get(o["code"])
        rows.append((f"<span class={'s' if o['side'] == '매도' else 'b'}>{o['side']}</span>", esc(o["name"]), f"{o['qty']:,}주",
                     won(o["qty"] * o["price"]), f"{y}%" if y else "-", esc(o["why"]), o["status"] + (f"<br>{fill}" if fill else ""), act))
    if rows:
        b.append(f"<p>기준일 {esc(s['signal_day'])}, 제안 금액은 조회 당시 시세 기준</p>" +
                 table(("구분", "종목", "수량", "금액", "배당수익률", "이유", "상태", ""), rows))
    if s["mode"] == "kiwoom":
        b.append(btn("send", "승인한 주문을 키움 모의투자로 전송", cls="go") + btn("sync", "잔고 새로고침") + btn("paper", "가상 계좌로 돌아가기"))
    else:
        b.append("<p>승인한 주문은 다음 거래일 시가로 가상 체결됩니다. 배당금은 가상 계좌에 자동 반영되지 않습니다.</p>" + btn("kiwoom", "키움 모의투자로 전환"))
    b.append("<h2>보유 종목</h2>" + table(("종목", "수량", "평가금액", "손익", "비중"), [
        (esc(p["name"]), f"{p['qty']:,}주", won(p["qty"] * q[c][1]), f"{won(p['qty'] * q[c][1] - p['cost'])} ({pct(p['qty'] * q[c][1] / p['cost'] - 1) if p['cost'] else '-'})",
         f"{p['qty'] * q[c][1] / v:.1%}") for c, p in sorted(s["pos"].items(), key=lambda x: -x[1]["qty"] * q[x[0]][1])]))
    f = HERE / "results.json"
    if f.exists():
        r = json.loads(f.read_text(encoding="utf-8")); a, k = r["strategy"], r["kodex200"]
        b.append(f"<h2>10년 검증</h2><p>{r['period']}, 세금·수수료·배당 반영. 과거 결과이며 앞으로의 수익을 보장하지 않습니다.</p>" +
                 table(("", "이 전략", "KODEX 200"), [("연평균", pct(a["ALL"]), pct(k["ALL"])), ("최대 낙폭", pct(a["ALL_mdd"]), pct(k["ALL_mdd"])),
                       ("1년 보유 시 손실 비율", f"{a['y1_loss']:.0%}", f"{k['y1_loss']:.0%}")] +
                       [(y, pct(a["years"][y]), pct(k["years"][y])) for y in a["years"]]))
    return shell(b)

def shell(b):
    r = "<meta http-equiv=refresh content=5>" if JOB["run"] else ""
    return f"""<!doctype html><html lang=ko><meta charset=utf-8><meta name=viewport content="width=device-width">{r}<title>배당주 매매 프로그램</title>
<style>body{{font:16px/1.6 "Malgun Gothic",sans-serif;max-width:1080px;margin:32px auto;padding:0 16px;color:#1c2430;background:#fff}}
h1{{font-size:24px}}h2{{font-size:19px;margin-top:40px}}.cards{{display:flex;flex-wrap:wrap;gap:12px 36px}}.cards b{{display:block;font-size:21px}}
.w{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}}td,th{{padding:8px;border-bottom:1px solid #dde2e8;text-align:left;white-space:nowrap}}
form{{display:inline-block;margin:2px 6px 2px 0}}button,input{{font:inherit;padding:5px 12px;border:1px solid #9aa5b1;border-radius:6px;background:#fff}}button{{cursor:pointer}}
.go{{background:#1f4e79;color:#fff;border-color:#1f4e79}}.s{{color:#1b4fd1;font-weight:700}}.b{{color:#c62828;font-weight:700}}.msg{{background:#fff4d6;padding:10px 14px;border-radius:6px}}</style>{''.join(b)}</html>"""

def act(name, f):
    oid = int(f.get("id") or 0)
    if name == "start":
        if BOOK.s is None:
            cash = float((f.get("cash") or "0").replace(",", ""))
            if not 0 <= cash < 1e12:
                raise ValueError("현금 금액을 확인하세요")
            BOOK.start(core.read_holdings(), cash)
        return
    if BOOK.s is None:
        raise ValueError("먼저 가상 계좌를 만드세요")
    if JOB["run"]:
        raise ValueError("제안을 계산하는 중입니다. 끝난 뒤 다시 누르세요")
    if name == "propose":
        JOB.update(run=True, log="시작", err=""); threading.Thread(target=work, daemon=True).start()
    elif name in ("ok", "no"):
        BOOK.decide(oid, name == "ok")
    elif name == "cancel":
        BOOK.cancel(oid)
    elif name == "resolve":
        BOOK.resolve(oid)
    elif name == "kiwoom":
        if BOOK.s["mode"] == "paper":
            pos, cash = API.account()     # 연결이 확인된 뒤에만 전환한다
            BOOK.s["paper"] = {k: BOOK.s[k] for k in ("cash", "pos", "orders", "goal", "signal_day")}
            BOOK.s |= {"mode": "kiwoom", "pos": pos, "cash": cash, "orders": [], "signal_day": "",
                       "goal": cash + sum(p["cost"] for p in pos.values())}
            BOOK.save()
    elif name == "paper":
        if BOOK.s["mode"] == "kiwoom":
            BOOK.s |= {"mode": "paper"} | BOOK.s.pop("paper"); BOOK.save()
    elif name in ("send", "sync"):
        if BOOK.s["mode"] != "kiwoom":
            raise ValueError("키움 모의투자 모드가 아닙니다")
        BOOK.send_kiwoom(API) if name == "send" else BOOK.sync_kiwoom(API)
    else:
        raise ValueError("알 수 없는 요청")

class H(BaseHTTPRequestHandler):
    def out(self, body, code=200):
        d = body.encode("utf-8"); self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(d)))
        self.send_header("X-Frame-Options", "DENY"); self.end_headers()
        try:
            self.wfile.write(d)
        except ConnectionError:
            pass    # 브라우저가 먼저 이동함

    def ok(self):
        # 다른 웹사이트가 이 프로그램에 요청을 보내지 못하게 막는다
        return self.headers.get("Host") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

    def do_GET(self):
        if not self.ok() or self.path != "/":
            return self.out("없는 주소", 404)
        try:
            if BOOK.s and not JOB["run"]:
                BOOK.fill_paper()
            self.out(page())
        except Exception as e:
            traceback.print_exc(); self.out(shell([f"<p class=msg>오류: {esc(e)}</p>"]), 500)

    def do_POST(self):
        f = {k: v[0] for k, v in parse_qs(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 4096)).decode()).items()}
        if not self.ok() or not secrets.compare_digest(f.get("t", ""), TOKEN):
            return self.out("화면을 새로고침한 뒤 다시 누르세요", 403)
        try:
            with core.LOCK:
                act(self.path[1:], f)
        except Exception as e:
            return self.out(page(str(e)))
        self.send_response(303); self.send_header("Location", "/"); self.send_header("Content-Length", "0"); self.end_headers()

    def log_message(self, *a):
        pass

if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    print(f"http://127.0.0.1:{PORT} 에서 실행 중입니다. 끄려면 Ctrl+C")
    if "--no-browser" not in sys.argv:
        webbrowser.open(f"http://127.0.0.1:{PORT}")
    srv.serve_forever()
