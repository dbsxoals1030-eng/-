"""목표 수익률에 닿기까지 걸린 기간: python goal.py 0.5 (전략 자산 곡선은 dividend.py가 저장)"""
import sys
import numpy as np
import pandas as pd
from dividend import D

g = float(sys.argv[1])
e = pd.read_parquet(D / "div_equity.parquet")["base"]
v = e.values
hit = np.array([next((k for k in range(1, len(v) - i) if v[i + k] >= v[i] * (1 + g)), np.inf) for i in range(len(v))])
for y in (1, 2, 3, 4, 5):
    n = len(v) - 245 * y
    print(f"{y}년 안에 도달: {np.mean(hit[:n] <= 245 * y):.1%} (시작일 {n}개)")
ok = pd.Series(e.index[:len(v) - 245][hit[:len(v) - 245] <= 245])
print("1년 안에 도달한 시작 시점(월):", ok.dt.strftime("%Y-%m").value_counts().sort_index().to_dict())
done = np.isfinite(hit)
print(f"도달 기간 중앙값(미도달은 무한대 처리): {np.median(hit)/245:.1f}년, 끝까지 미도달 {1-done.mean():.0%}")
low = np.array([v[i:i + 246].min() / v[i] - 1 for i in range(len(v) - 245)])
print("1년 내 최저점 중앙값/하위10%:", np.quantile(low, [.5, .1]).round(3))
