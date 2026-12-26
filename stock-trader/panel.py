"""일별 파일을 (날짜 x 종목) 행렬로 합친다. 종목 스펙: 상장폐지 종목 포함, 보통주만."""
from pathlib import Path
import numpy as np
import pandas as pd

D = Path(__file__).parent / "data"

def build():
    px = {f.stem: pd.read_parquet(f) for f in sorted((D / "px").glob("*.parquet"))}
    days = pd.to_datetime(list(px))
    raw = pd.concat(px, names=["d", "t"])
    # 보통주는 코드가 0으로 끝난다(우선주 제외)
    raw = raw[raw.index.get_level_values("t").str.match(r"^\d{5}0$")]
    out = {}
    for k, c in dict(o="시가", h="고가", l="저가", c="종가", val="거래대금", r="등락률", cap="시가총액").items():
        m = raw[c].unstack("t").astype("float64")
        m.index = days
        out[k] = m
    # 등락률은 액면분할 등을 반영한 기준가 대비 값이므로 누적하면 수정주가 지수가 된다
    out["adj"] = (1 + out["r"].fillna(0) / 100).cumprod().where(out["c"].notna())
    cols = out["c"].columns
    for k in ("PER", "PBR", "EPS", "BPS"):
        m = pd.DataFrame({pd.Timestamp(f.stem): pd.read_parquet(f)[k] for f in sorted((D / "fd").glob("*.parquet"))}).T
        # 월말 값은 그 다음 거래일부터 사용(미래 정보 차단)
        out[k] = m.reindex(columns=cols).reindex(days, method="ffill").shift(1)
    np.savez_compressed(D / "panel.npz", days=days.values.astype("datetime64[D]"), cols=cols.values.astype(str),
                        **{k: v.values.astype("float32" if k != "cap" else "float64") for k, v in out.items()})
    print(out["c"].shape)

if __name__ == "__main__":
    build()
