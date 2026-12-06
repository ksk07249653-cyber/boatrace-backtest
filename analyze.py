"""成績の振り返り: 何が良くて何が悪かったかを切り口ごとに集計する。

  python analyze.py            # docs/data/bets.json を集計 → docs/data/analysis.json と画面に要点を出力
  python analyze.py --out DIR  # 別の出力先のデータを集計

切り口: 手法 / 券種 / 場 / レース種別 / 1号艇の級別 / 締切時刻帯 / 1号艇と他艇の勝率差 / 風速 / 的中時の配当帯。
それぞれレース数・的中率・回収率・損益を出し、目立って良い／悪いグループを「気づき」として列挙します。
"""

import argparse
import json
import os
import time

from boat.data import BET_TYPES

MIN_N = 30  # これ未満のグループは偶然の可能性が高いので「気づき」にしない


def stats(bs):
    n = len(bs)
    stake = sum(b["stake"] for b in bs)
    pay = sum(b["payout"] for b in bs)
    hits = sum(1 for b in bs if b["hit"])
    return {
        "n": n, "stake": stake, "payout": pay, "net": pay - stake,
        "hit_rate": round(hits / n * 100, 1) if n else 0,
        "roi": round(pay / stake * 100, 1) if stake else 0,
        "avg_hit_pay": round(pay / hits) if hits else 0,
    }


def pay_band(b):
    if not b["hit"]:
        return "外れ・返還"
    mult = b["payout"] / b["stake"]
    return "〜1.5倍" if mult < 1.5 else "1.5〜3倍" if mult < 3 else "3〜10倍" if mult < 10 else "10倍以上"


DIMENSIONS = {
    "手法": lambda b: b["desc"].split("（")[0],
    "券種": lambda b: "・".join(sorted({BET_TYPES[t["kind"]] for t in b["tickets"]})),
    "場": lambda b: b["ctx"]["venue"],
    "レース種別": lambda b: b["ctx"]["kind"],
    "1号艇の級別": lambda b: b["ctx"]["cls1"],
    "締切時刻帯": lambda b: b["ctx"]["time"],
    "勝率差": lambda b: b["ctx"]["gap"],
    "風速": lambda b: b["ctx"]["wind"],
    "払戻倍率": pay_band,
}


def max_miss(bs):
    best = cur = 0
    for b in bs:
        cur = 0 if b["hit"] else cur + 1
        best = max(best, cur)
    return best


def analyze(bets):
    now = int(time.time())
    last = max((b["d"] for b in bets), default=None)
    recent = [b for b in bets if last and b["d"] >= _minus(last, 7)]
    out = {"updated": now, "overall": stats(bets), "recent_7d": stats(recent),
           "max_miss": max_miss(bets), "breakdown": {}, "findings": []}
    for name, fn in DIMENSIONS.items():
        groups = {}
        for b in bets:
            groups.setdefault(fn(b), []).append(b)
        rows = [dict(group=k, **stats(v)) for k, v in groups.items()]
        rows.sort(key=lambda r: -r["roi"])
        out["breakdown"][name] = rows

    f = out["findings"]
    o = out["overall"]
    if o["n"] < 100:
        f.append(f"購入はまだ {o['n']} レースで、傾向を判断するには少なめ（舟券は当たり外れの振れ幅が大きいので100レース以上が目安）。")
    if o["n"]:
        if o["roi"] >= 100:
            f.append(f"良い点: 通算の回収率 {o['roi']}%（100%超え）。")
        else:
            f.append(f"悪い点: 通算の回収率 {o['roi']}%（100%未満）。控除率25%の壁を越えられていない。")
        if out["max_miss"] >= 15:
            f.append(f"注意: 最大 {out['max_miss']} レース連続で外れ。資金の配分に注意。")
    for name, rows in out["breakdown"].items():
        if name in ("払戻倍率",):
            continue
        big = [r for r in rows if r["n"] >= MIN_N]
        if len(big) < 2:
            continue
        best, worst = big[0], big[-1]
        if best["roi"] > 100:
            f.append(f"良い点［{name}］: 「{best['group']}」が回収率 {best['roi']}%（{best['n']}レース・的中率{best['hit_rate']}%・{best['net']:+,}円）。")
        if worst["roi"] < 90:
            f.append(f"悪い点［{name}］: 「{worst['group']}」が回収率 {worst['roi']}%（{worst['n']}レース・的中率{worst['hit_rate']}%・{worst['net']:+,}円）。")
    r = out["recent_7d"]
    if o["n"] >= 100 and r["n"] >= MIN_N and r["roi"] < o["roi"] - 20:
        f.append(f"注意: 直近7日の回収率 {r['roi']}% が通算 {o['roi']}% より大きく悪化。")
    return out


def _minus(d, days):
    from datetime import date, timedelta
    return (date.fromisoformat(d) - timedelta(days=days)).isoformat()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join("docs", "data"))
    args = ap.parse_args()
    p = os.path.join(args.out, "bets.json")
    bets = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else []
    source = "main"
    if not bets:
        # 本番の口座が購入見送り中のときは、参考口座（合格に最も近い買い方を続けた場合）を振り返る
        sp = os.path.join(args.out, "shadow_bets.json")
        bets = json.load(open(sp, encoding="utf-8")) if os.path.exists(sp) else []
        source = "shadow"
        print("本番の口座はまだ購入がないため、参考口座の記録を振り返ります。")
    res = analyze(bets)
    res["source"] = source
    with open(os.path.join(args.out, "analysis.json"), "w", encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False, indent=1)

    o = res["overall"]
    print(f"通算 {o['n']} レース / 購入 {o['stake']:,} 円 / 払戻 {o['payout']:,} 円 / 回収率 {o['roi']}% / 的中率 {o['hit_rate']}% / 最大連続外れ {res['max_miss']}")
    for name, rows in res["breakdown"].items():
        print(f"\n■ {name}")
        for r in rows:
            print(f"  {r['group']:<14} {r['n']:>5}R  的中{r['hit_rate']:>5}%  回収率{r['roi']:>6}%  損益{r['net']:>+10,} 円")
    print("\n■ 気づき")
    for x in res["findings"]:
        print("  - " + x)


if __name__ == "__main__":
    main()
