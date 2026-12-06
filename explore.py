"""探索的な集計: 「どこに賭けると回収率が高いか」を、全レースに機械的に賭けた場合で調べる。

  python explore.py [--start YYYY-MM-DD] [--end YYYY-MM-DD]

回収率 = 払戻金の合計 ÷ 購入額の合計。どの券種も売上の75%しか払い戻されないので、
平均すると 75% になる。100% を超える切り口があるかどうかを見る。
"""

import argparse
import itertools
import math
from collections import defaultdict

from boat.data import VENUES, load_races


def roi_row(stakes, pays):
    n = len(pays)
    if not n:
        return None
    tot = sum(pays)
    mean = tot / stakes
    # 1点ごとのリターン（払戻/100円）のばらつきから標準誤差
    rs = [p / 100 for p in pays]
    mu = sum(rs) / n
    var = sum((x - mu) ** 2 for x in rs) / max(n - 1, 1)
    se = math.sqrt(var / n) if n > 1 else float("nan")
    hits = sum(1 for p in pays if p > 0)
    return {"n": n, "hit": hits / n * 100, "roi": mean * 100, "se": se * 100}


def show(title, rows):
    print(f"\n■ {title}")
    print(f"  {'区分':<16}{'点数':>8}{'的中率':>8}{'回収率':>9}{'±2σ':>8}")
    for k, r in rows:
        if r:
            print(f"  {str(k):<16}{r['n']:>8}{r['hit']:>7.1f}%{r['roi']:>8.1f}%{2 * r['se']:>7.1f}")


def pay_of(race, kind, combo):
    if any(int(x) in race["refund"] for x in combo.split("-")):
        return 100  # 返還
    return race["pay"][kind].get(combo, 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start")
    ap.add_argument("--end")
    a = ap.parse_args()
    races = load_races(a.start, a.end)
    print(f"対象: {len(races)} レース（{races[0]['d']} 〜 {races[-1]['d']}）")

    # 1) 券種ごと: 全通りを1点ずつ買った場合（＝人気薄も本命も同じ額）
    combos = {
        "tan": [str(i) for i in range(1, 7)],
        "fuku": [str(i) for i in range(1, 7)],
        "2t": [f"{a}-{b}" for a, b in itertools.permutations(range(1, 7), 2)],
        "2f": [f"{a}-{b}" for a, b in itertools.combinations(range(1, 7), 2)],
        "kf": [f"{a}-{b}" for a, b in itertools.combinations(range(1, 7), 2)],
        "3t": [f"{a}-{b}-{c}" for a, b, c in itertools.permutations(range(1, 7), 3)],
        "3f": [f"{a}-{b}-{c}" for a, b, c in itertools.combinations(range(1, 7), 3)],
    }
    rows = []
    for kind, cs in combos.items():
        pays = [pay_of(r, kind, c) for r in races for c in cs]
        rows.append((kind, roi_row(len(pays) * 100, pays)))
    show("券種ごと：全通りを同額で買った場合", rows)

    # 2) 枠（コース）ごとの単勝・複勝
    for kind in ("tan", "fuku"):
        rows = []
        for lane in range(1, 7):
            pays = [pay_of(r, kind, str(lane)) for r in races]
            rows.append((f"{lane}号艇", roi_row(len(pays) * 100, pays)))
        show(f"{kind} 枠ごと", rows)

    # 3) 1号艇の単勝を、級別・場・レース種別・選手の実力差で分ける
    def seg(title, keyfn, kind="tan", combo="1"):
        g = defaultdict(list)
        for r in races:
            k = keyfn(r)
            if k is not None:
                g[k].append(pay_of(r, kind, combo))
        rows = sorted(((k, roi_row(len(v) * 100, v)) for k, v in g.items()), key=lambda x: -x[1]["roi"])
        show(title, rows)

    seg("1号艇単勝 × 1号艇の級別", lambda r: r["b"][0]["cls"])
    seg("1号艇単勝 × 場", lambda r: VENUES[r["v"]])
    seg("1号艇単勝 × レース種別", lambda r: kind_of(r["type"]))

    def gap(r):
        g = r["b"][0]["nw"] - max(b["nw"] for b in r["b"][1:])
        return f"{math.floor(g):+d}点台"
    seg("1号艇単勝 × 勝率差（1号艇−他の最高）", gap)

    def top_lane(r):
        best = max(r["b"], key=lambda b: b["nw"])
        return f"最高勝率={best['lane']}号艇"
    seg("1号艇単勝 × 勝率トップの枠", top_lane)

    # 4) 勝率トップの選手の単勝（枠を問わない）
    g = defaultdict(list)
    for r in races:
        best = max(r["b"], key=lambda b: b["nw"])
        g[f"{best['lane']}号艇"].append(pay_of(r, "tan", str(best["lane"])))
    show("勝率トップ選手の単勝（枠別）", sorted(((k, roi_row(len(v) * 100, v)) for k, v in g.items())))

    # 5) 3連単: 1着の枠別に全通り買い
    g = defaultdict(list)
    for r in races:
        for c in combos["3t"]:
            g[c[0] + "-?-?"].append(pay_of(r, "3t", c))
    show("3連単（1着の枠ごとに全通り）", sorted(((k, roi_row(len(v) * 100, v)) for k, v in g.items())))

    # 6) 締切時刻帯
    seg("1号艇単勝 × 締切時刻帯", lambda r: time_band(r["close"]))
    # 7) 風（直前情報）
    seg("1号艇単勝 × 風速", lambda r: f"{min(r['pre']['wind'], 7)}m" + ("以上" if r["pre"]["wind"] >= 7 else ""))

    # 8) 展示タイム（直前情報）: 1号艇の展示タイムの順位
    def tenji_rank(r):
        t = r["pre"]["tenji"]
        if t[0] is None or any(x is None for x in t):
            return None
        return f"{1 + sum(1 for x in t if x < t[0])}位"
    seg("1号艇単勝 × 1号艇の展示タイム順位", tenji_rank)
    seg("1号艇複勝 × 1号艇の展示タイム順位", tenji_rank, kind="fuku")

    # 9) モーター
    seg("1号艇単勝 × 1号艇のモーター2連率", lambda r: band(r["b"][0]["m2"], [25, 30, 35, 40, 45], "%"))
    # 10) 級別 × 勝率差
    seg("1号艇単勝 × 級別と勝率差", lambda r: r["b"][0]["cls"] + ("・格上" if r["b"][0]["nw"] >= max(b["nw"] for b in r["b"][1:]) else "・格下"))
    # 11) 2〜6号艇の単勝・複勝 × その艇が勝率トップか
    for kind in ("tan", "fuku"):
        g = defaultdict(list)
        for r in races:
            best = max(r["b"], key=lambda b: b["nw"])["lane"]
            for lane in range(2, 7):
                g[f"{lane}号艇{'・勝率トップ' if lane == best else ''}"].append(pay_of(r, kind, str(lane)))
        show(f"{kind} 2〜6号艇 × 勝率トップかどうか", sorted(((k, roi_row(len(v) * 100, v)) for k, v in g.items())))
    # 12) 2連単 1-X（X=2着の枠）
    g = defaultdict(list)
    for r in races:
        for x in range(2, 7):
            g[f"1-{x}"].append(pay_of(r, "2t", f"1-{x}"))
    show("2連単 1-X", sorted(((k, roi_row(len(v) * 100, v)) for k, v in g.items())))
    # 13) 曜日
    import datetime as _dt
    seg("1号艇単勝 × 曜日", lambda r: "月火水木金土日"[_dt.date.fromisoformat(r["d"]).weekday()])


def band(x, edges, unit=""):
    lo = None
    for e in edges:
        if x < e:
            return f"{lo or 0}〜{e}{unit}"
        lo = e
    return f"{edges[-1]}{unit}以上"


def kind_of(t):
    if "優勝" in t and "準" not in t:
        return "優勝戦"
    if "準優" in t:
        return "準優勝戦"
    if "予選" in t:
        return "予選"
    if "一般" in t:
        return "一般戦"
    return "特別・選抜など"


def time_band(hm):
    h = int(hm[:2])
    return "〜12時" if h < 12 else "12〜15時" if h < 15 else "15〜17時" if h < 17 else "17時〜（ナイター）"


if __name__ == "__main__":
    main()
