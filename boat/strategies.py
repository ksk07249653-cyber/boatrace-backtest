"""買い方（手法）の定義。

各手法は「1レース分の買い目」を返す関数です。
  引数: view（レース前に分かる情報だけ）, hist（前日までの集計）, **params
  戻り値: [(券種, 組み合わせ), ...]  買わないときは []
  券種: "tan" 単勝 / "fuku" 複勝 / "2t" 2連単 / "2f" 2連複 / "kf" 拡連複 / "3t" 3連単 / "3f" 3連複
  組み合わせ: "1" / "1-3" / "1-3-4"（2連複・拡連複・3連複は順不同）

view に入っているのはレース前に公開される情報だけです（エンジンが着順や払戻金を取り除いて渡します）。
  view["b"][i]  : i+1 号艇の選手（cls 級別, nw 全国勝率, n2 全国2連率, lw 当地勝率, l2 当地2連率,
                  m2 モーター2連率, b2 ボート2連率, age 年齢, wt 体重）
  view["type"]  : レース種別（予選・一般・準優勝戦・優勝戦 など）
  view["v"]     : 場コード（1〜24）, view["close"]: 締切予定時刻 "HH:MM", view["d"]: 日付
  view["pre"]   : 直前情報（tenji 展示タイム[6], wind 風速m, wave 波cm, weather 天候, wdir 風向）
  hist.lane_rate(v, lane, d) : 場 v の枠 lane の1着率（前日までの1年間）

新しい手法を追加するとき:
  1. 買い目を返す関数を書く
  2. STRATEGIES に {"label": 日本語名, "func": 関数, "grid": [パラメータの候補...]} を追加（24通り以内）
  3. python run.py --selftest で動作確認
"""

import math


def _grid(**axes):
    out = [{}]
    for k, vals in axes.items():
        out = [dict(d, **{k: v}) for d in out for v in vals]
    return out


def strength(b, motor=0.0):
    """選手の強さの目安: 全国勝率 ＋ モーター2連率の上振れ分（motor=0なら勝率だけ）。"""
    return b["nw"] + motor * (b["m2"] - 33.0) / 10.0


def others(view, motor=0.0):
    """2〜6号艇を強い順に並べた枠番のリスト。"""
    return [b["lane"] for b in sorted(view["b"][1:], key=lambda b: -strength(b, motor))]


def gap1(view, motor=0.0):
    """1号艇の強さ − 他の5艇の最高値。"""
    return strength(view["b"][0], motor) - max(strength(b, motor) for b in view["b"][1:])


def cls_ok(b, cls):
    return cls == "any" or b["cls"] == cls or (len(cls) == 1 and b["cls"].startswith(cls))


def win_probs(view, hist, k=1.0, motor=0.0):
    """各艇の1着確率の推定: 場の枠別1着率 × exp(k × 強さの平均との差)。合計1に正規化。"""
    s = [strength(b, motor) for b in view["b"]]
    mean = sum(s) / 6
    w = [hist.lane_rate(view["v"], i + 1, view["d"]) * math.exp(k * (s[i] - mean)) for i in range(6)]
    tot = sum(w)
    return [x / tot for x in w]


# ---------------------------------------------------------------- 手法
def in_tan(view, hist, gap, cls):
    """1号艇の単勝: 1号艇が他艇より勝率で gap 点以上上回り、級別が cls のとき。"""
    if gap1(view) >= gap and cls_ok(view["b"][0], cls):
        return [("tan", "1")]
    return []


def in_fuku(view, hist, gap, cls):
    """1号艇の複勝（2着以内）: 条件は単勝と同じ。的中率が高く、払戻は小さめ。"""
    if gap1(view) >= gap and cls_ok(view["b"][0], cls):
        return [("fuku", "1")]
    return []


def in_2t(view, hist, gap, points):
    """1号艇1着の2連単: 2着は残りで強い順に points 艇。"""
    if gap1(view) < gap:
        return []
    return [("2t", f"1-{x}") for x in others(view)[:points]]


def in_3t(view, hist, gap, points):
    """1号艇1着の3連単: 2・3着は残りの強い艇から。points=2 は上位2艇の表裏、6 は上位3艇の組み合わせ。"""
    if gap1(view) < gap:
        return []
    o = others(view)
    if points == 2:
        a, b = o[:2]
        return [("3t", f"1-{a}-{b}"), ("3t", f"1-{b}-{a}")]
    top = o[:3]
    return [("3t", f"1-{a}-{b}") for a in top for b in top if a != b]


def in_kf(view, hist, gap, points):
    """1号艇と強い艇の拡連複（ワイド）: 2艇とも3着以内なら的中。"""
    if gap1(view) < gap:
        return []
    return [("kf", "-".join(sorted(["1", str(x)]))) for x in others(view)[:points]]


def ace_tan(view, hist, lead, lanes):
    """2〜6号艇に飛び抜けて強い選手がいるときの単勝（外枠の実力者狙い）。"""
    lo, hi = map(int, lanes.split("-"))
    s = sorted(view["b"], key=lambda b: -b["nw"])
    top, second = s[0], s[1]
    if lo <= top["lane"] <= hi and top["nw"] - second["nw"] >= lead:
        return [("tan", str(top["lane"]))]
    return []


def model_pick(view, hist, k, thr, kind):
    """1着確率の推定（場の枠別1着率 × 選手の強さ）が thr 以上の艇がいるとき、その艇から買う。
    kind="tan" は単勝、"2t" はその艇1着・2着は推定2番手の2連単。"""
    p = win_probs(view, hist, k=k)
    i = max(range(6), key=lambda j: p[j])
    if p[i] < thr:
        return []
    if kind == "tan":
        return [("tan", str(i + 1))]
    # 2着: 1着を除いた中で確率が最大の艇（Harville の考え方）
    j = max((x for x in range(6) if x != i), key=lambda x: p[x])
    return [("2t", f"{i + 1}-{j + 1}")]


def in_underdog(view, hist, below, kind):
    """1号艇の選手が他艇より勝率で below 点以上劣るレースで、それでも1号艇を買う。
    「級別・勝率の高い外枠の選手が過剰に買われ、1コースの有利さが軽く見られる」という仮説の検証用。"""
    if gap1(view) > -below:
        return []
    return [(kind, "1")]


def tenji_rank1(view):
    """1号艇の展示タイムの順位（1=最速）。展示タイムが無ければ None。"""
    t = view["pre"]["tenji"]
    if t[0] is None or any(x is None for x in t):
        return None
    return 1 + sum(1 for x in t if x < t[0])


def in_plus(view, hist, tenji, motor, wind, kind):
    """1号艇に「少しずつ有利な条件」が重なったときだけ買う:
    展示タイムが tenji 位以内（直前情報）、モーター2連率が motor% 以上、風速が wind m 以下。"""
    rk = tenji_rank1(view)
    if rk is None or rk > tenji:
        return []
    if view["b"][0]["m2"] < motor or view["pre"]["wind"] > wind:
        return []
    return [(kind, "1")]


def in_tenji_margin(view, hist, margin, kind):
    """1号艇の展示タイムが、2号艇〜6号艇の最速より margin 秒以上速いときだけ1号艇を買う（直前情報のみ）。
    「展示タイムは同レース内の差を見る」「差がはっきりしたときだけ信頼できる」という解説に基づく。"""
    t = view["pre"]["tenji"]
    if any(x is None for x in t):
        return []
    if min(t[1:]) - t[0] < margin:
        return []
    return [(kind, "1")]


def upset_2f(view, hist, maxgap, points):
    """1号艇が弱い（勝率で他艇に maxgap 点以上劣る）レースで、強い2艇の2連複を買う（荒れ狙い）。"""
    if gap1(view) > -maxgap:
        return []
    o = others(view)[:points + 1]
    return [("2f", f"{min(a, b)}-{max(a, b)}") for idx, a in enumerate(o) for b in o[idx + 1:]][:points]


STRATEGIES = {
    "in_tan": {"label": "1号艇の単勝", "func": in_tan,
               "grid": _grid(gap=[-9, 0.0, 1.0, 2.0], cls=["any", "A1", "A", "B"])},
    "in_fuku": {"label": "1号艇の複勝", "func": in_fuku,
                "grid": _grid(gap=[0.0, 1.0, 2.0], cls=["any", "A1"])},
    "in_2t": {"label": "1号艇頭の2連単", "func": in_2t,
              "grid": _grid(gap=[0.0, 1.0, 2.0], points=[1, 2])},
    "in_3t": {"label": "1号艇頭の3連単", "func": in_3t,
              "grid": _grid(gap=[0.0, 1.0, 2.0], points=[2, 6])},
    "in_kf": {"label": "1号艇絡みの拡連複", "func": in_kf,
              "grid": _grid(gap=[0.0, 1.0, 2.0], points=[1, 2])},
    "ace_tan": {"label": "外枠の実力者の単勝", "func": ace_tan,
                "grid": _grid(lead=[0.5, 1.0, 1.5, 2.0], lanes=["2-3", "4-6"])},
    "model_pick": {"label": "確率推定モデル", "func": model_pick,
                   "grid": _grid(k=[0.6, 1.0], thr=[0.55, 0.65, 0.75], kind=["tan", "2t"])},
    "in_plus": {"label": "条件が重なった1号艇", "func": in_plus,
                "grid": _grid(tenji=[1, 2], motor=[0, 38], wind=[4, 99], kind=["tan", "fuku"]) + [
                    # 初期分析で見つけた候補（2026-12 時点）。答え合わせ期間を含むデータを見て思いついた絞り込みなので、
                    # 今後の実績（docs/data の forward 成績）で確かめること。
                    {"tenji": 2, "motor": 38, "wind": 4, "kind": "fuku", "f_venue": "in_strong"},
                    {"tenji": 2, "motor": 38, "wind": 4, "kind": "fuku", "f_venue": "in_strong", "f_cls1": "B1"},
                    {"tenji": 2, "motor": 38, "wind": 4, "kind": "fuku", "f_cls1": "B1"},
                    {"tenji": 2, "motor": 38, "wind": 4, "kind": "fuku", "f_venue": "in_strong", "f_cls1": "B1", "f_type": "no_final"},
                    {"tenji": 2, "motor": 35, "wind": 4, "kind": "fuku", "f_venue": "in_strong", "f_cls1": "B1", "f_type": "no_final"},
                    {"tenji": 2, "motor": 35, "wind": 4, "kind": "fuku", "f_venue": "in_mid", "f_cls1": "B1", "f_type": "no_final"},
                    {"tenji": 2, "motor": 35, "wind": 2, "kind": "fuku", "f_venue": "in_mid", "f_cls1": "B1", "f_type": "no_final"},
                    {"tenji": 2, "motor": 35, "wind": 2, "kind": "fuku", "f_venue": "in_mid", "f_cls1": "B1", "f_type": "no_final", "f_rivmax": 7.5},
                ]},
    "in_underdog": {"label": "格下の1号艇", "func": in_underdog,
                    "grid": _grid(below=[0.5, 1.0, 1.5, 2.0], kind=["tan", "fuku"])},
    "in_tenji_margin": {"label": "展示タイムで抜けた1号艇", "func": in_tenji_margin,
                        "grid": _grid(margin=[0.0, 0.01, 0.02, 0.03], kind=["tan", "fuku"])},
    "upset_2f": {"label": "1号艇が弱いレースの2連複", "func": upset_2f,
                 "grid": _grid(maxgap=[0.5, 1.0, 2.0], points=[1, 3])},
}
