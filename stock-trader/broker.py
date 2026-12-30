"""시세 조회와 계좌. 실전 계좌 주문은 지원하지 않는다(모의투자 주소만 사용)."""
import ast, json, os
from pathlib import Path
import requests

D = Path(__file__).parent / "data"
UA = {"User-Agent": "Mozilla/5.0"}
num = lambda s: float(str(s).replace(",", "") or 0)

def quotes(codes):
    """{코드: (이름, 현재가)}"""
    out, codes = {}, sorted(set(codes))
    for i in range(0, len(codes), 40):
        r = requests.get("https://polling.finance.naver.com/api/realtime/domestic/stock/" + ",".join(codes[i:i + 40]),
                         headers=UA, timeout=15)
        r.raise_for_status()
        out |= {x["itemCode"]: (x["stockName"], num(x["closePrice"])) for x in r.json()["datas"]}
    return out

def next_open(code, after, until):
    """after(YYYYMMDD) 다음의 첫 거래일 (날짜, 시가). 아직 없으면 None."""
    r = requests.get("https://api.finance.naver.com/siseJson.naver", timeout=15, params={
        "symbol": code, "requestType": 1, "startTime": after, "endTime": until, "timeframe": "day"})
    r.raise_for_status()
    for x in ast.literal_eval(r.text.strip())[1:]:
        if x[0] > after and float(x[1]) > 0 and float(x[5]) > 0:
            return x[0], float(x[1])
    return None

class KiwoomMock:
    """키움 REST API 모의투자. 앱키는 환경변수나 data/kiwoom_keys.json에서만 읽는다."""
    URL = "https://mockapi.kiwoom.com"

    def __init__(self, post=requests.post):
        self.post, self.token = post, None
        f = D / "kiwoom_keys.json"
        k = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        self.key = os.getenv("KIWOOM_MOCK_APPKEY") or k.get("appkey")
        self.secret = os.getenv("KIWOOM_MOCK_SECRETKEY") or k.get("secretkey")

    def call(self, path, api, body, cont=None):
        if not (self.key and self.secret):
            raise RuntimeError("키움 모의투자 앱키가 없습니다. README의 '키움 모의투자 연결'을 확인하세요")
        if self.token is None:
            r = self.post(self.URL + "/oauth2/token", timeout=30, json={
                "grant_type": "client_credentials", "appkey": self.key, "secretkey": self.secret})
            d = r.json()
            if r.status_code >= 400 or d.get("return_code") not in (None, 0) or not d.get("token"):
                raise RuntimeError(f"토큰 발급 실패: {d.get('return_msg')}")
            self.token = d["token"]
        h = {"api-id": api, "authorization": f"Bearer {self.token}"}
        if cont:
            h |= {"cont-yn": "Y", "next-key": cont}
        r = self.post(self.URL + path, headers=h, json=body, timeout=30)
        d = r.json()
        # 업무 오류도 HTTP 200으로 오므로 return_code를 함께 본다
        if r.status_code >= 400 or d.get("return_code") != 0:
            if r.status_code == 401:
                self.token = None
            raise RuntimeError(f"{api} 실패({r.status_code}): {d.get('return_msg')}")
        return d, (r.headers.get("next-key") if r.headers.get("cont-yn") == "Y" else None)

    def account(self):
        pos, cont = {}, None
        while True:
            d, cont = self.call("/api/dostk/acnt", "kt00018", {"qry_tp": "1", "dmst_stex_tp": "KRX"}, cont)
            for x in d.get("acnt_evlt_remn_indv_tot") or []:
                q = int(num(x["rmnd_qty"]))
                if q:
                    pos[x["stk_cd"].lstrip("A")] = {"name": x["stk_nm"], "qty": q, "cost": num(x["pur_amt"])}
            if not cont:
                break
        d, _ = self.call("/api/dostk/acnt", "kt00001", {"qry_tp": "3"})
        return pos, num(d["ord_alow_amt"])

    def order(self, side, code, qty):
        """시장가 주문 후 주문번호. 자동 재시도하지 않는다(중복 주문 방지)."""
        d, _ = self.call("/api/dostk/ordr", {"매수": "kt10000", "매도": "kt10001"}[side], {
            "dmst_stex_tp": "KRX", "stk_cd": code, "ord_qty": str(int(qty)), "ord_uv": "", "trde_tp": "3", "cond_uv": ""})
        return d.get("ord_no", "")
