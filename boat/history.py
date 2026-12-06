"""過去のレース結果から作る集計（場ごとの枠別1着率など）。

先読みを防ぐため、ある日のレースに使えるのは「その前日までの結果」だけです。
lane_rate(v, lane, d) は d より前の WINDOW_DAYS 日間の集計を返します。
"""

from bisect import bisect_left
from datetime import date, timedelta

WINDOW_DAYS = 365
PRIOR_N = 200   # 件数が少ない場の補正（全国平均に寄せる強さ）


class History:
    def __init__(self, races):
        days = {}
        for r in races:
            if not r["order"]:
                continue
            per = days.setdefault(r["d"], {})
            c = per.setdefault(r["v"], [0] * 7)   # [レース数, 1枠1着, 2枠1着, ...]
            c[0] += 1
            c[r["order"][0]] += 1
        self.dates = sorted(days)
        # 場ごとの累積和（日付順）
        venues = {v for per in days.values() for v in per}
        self.cum = {v: [[0] * 7] for v in venues}
        self.cum[0] = [[0] * 7]  # 全国
        for d in self.dates:
            per = days[d]
            for v in self.cum:
                prev = self.cum[v][-1]
                add = per.get(v) if v else [sum(x[i] for x in per.values()) for i in range(7)]
                self.cum[v].append([prev[i] + (add[i] if add else 0) for i in range(7)])

    def _range(self, v, d):
        """d より前 WINDOW_DAYS 日間の [レース数, 枠別1着数...]。"""
        memo = self.__dict__.setdefault("_memo", {})
        key = (v, d)
        if key not in memo:
            memo[key] = self._range_calc(v, d)
        return memo[key]

    def _range_calc(self, v, d):
        if v not in self.cum:
            return [0] * 7
        end = bisect_left(self.dates, d)
        start = bisect_left(self.dates, (date.fromisoformat(d) - timedelta(days=WINDOW_DAYS)).isoformat())
        a, b = self.cum[v][start], self.cum[v][end]
        return [b[i] - a[i] for i in range(7)]

    def lane_rate(self, v, lane, d):
        """場 v・枠 lane の1着率（d の前日までの1年間。件数が少なければ全国平均に寄せる）。"""
        nat = self._range(0, d)
        prior = (nat[lane] / nat[0]) if nat[0] else [0, 0.55, 0.14, 0.12, 0.11, 0.06, 0.02][lane]
        loc = self._range(v, d)
        return (loc[lane] + PRIOR_N * prior) / (loc[0] + PRIOR_N)

    def venue_races(self, v, d):
        return self._range(v, d)[0]
