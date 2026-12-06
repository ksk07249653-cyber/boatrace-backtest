"""舟券購入シミュレーター（仮想口座・円建て）。

ルール:
  - 手法には「レース前に分かる情報」だけを渡す（着順・払戻金・進入・スタートは取り除く）
  - 払戻金は公式の確定払戻金（100円あたり）。こちらの購入で配当が下がる影響は無視できる少額を想定
  - 欠場・フライング・出遅れの艇を含む買い目は返還（購入額がそのまま戻る）
  - 1レースに使う金額は残高の BET_PCT（買い目が複数なら等分）、1点100円単位・最低100円
"""

import math

from boat.data import BET_TYPES, VENUES
from boat.filters import race_ok, race_kind, split_params
from boat.strategies import STRATEGIES

BET_PCT = 0.01
UNIT = 100
PRE_KEYS = ("id", "d", "v", "r", "type", "dist", "close", "b", "pre")


def view(race):
    """レース前に分かる情報だけを取り出す（先読み防止）。"""
    return {k: race[k] for k in PRE_KEYS}


def slot_key(strat, params):
    return strat + "|" + ",".join(f"{k}={params[k]}" for k in sorted(params))


FILTER_LABELS = {
    "f_venue": {"in_strong": "イン強い場", "in_weak": "イン弱い場"},
    "f_type": {"yosen": "予選", "ippan": "一般戦", "final": "準優・優勝戦", "special": "特選・選抜", "no_final": "準優・優勝戦以外"},
    "f_time": {"day": "昼", "night": "ナイター", "morning": "午前"},
}


def describe(strat, params):
    label = STRATEGIES[strat]["label"] if strat in STRATEGIES else strat
    core, flt = split_params(params)
    p = " ".join(f"{k}={v}" for k, v in core.items())
    f = []
    for k, v in flt.items():
        if v in (None, 0, "", "none"):
            continue
        if k in FILTER_LABELS:
            f.append(FILTER_LABELS[k].get(v, f"{k}={v}"))
        elif k == "f_wind":
            f.append(f"風{v}m以下")
        elif k == "f_tenji":
            f.append(f"1号艇展示{v}位以内")
        elif k == "f_cls1":
            f.append(f"1号艇{v}")
        elif k == "f_motor":
            f.append(f"1号艇モーター{v}%以上")
        else:
            f.append(f"{k}={v}")
    return f"{label}（{p}{'／' + '・'.join(f) if f else ''}）"


def bets_for(strat, params, race, hist):
    core, flt = split_params(params)
    v = race.get("_view")
    if v is None:
        v = race["_view"] = view(race)
    if not race_ok(v, hist, flt):
        return []
    return STRATEGIES[strat]["func"](v, hist, **core)


def refunded(race, combo):
    return any(int(x) in race["refund"] for x in combo.split("-"))


def payout(race, kind, combo, stake):
    """1点の払戻額。返還なら購入額、外れなら0。"""
    if refunded(race, combo):
        return stake
    return stake // 100 * race["pay"][kind].get(combo, 0)


def is_hit(race, kind, combo):
    """的中したか（元返しの100円払戻も的中に数える。返還は的中に数えない）。"""
    return not refunded(race, combo) and combo in race["pay"][kind]


def time_band(hm):
    h = int(hm[:2])
    return "午前" if h < 12 else "昼" if h < 15 else "夕方" if h < 17 else "ナイター"


def context(race):
    """分析用の切り口（レース前の情報から）。"""
    b = race["b"]
    gap = b[0]["nw"] - max(x["nw"] for x in b[1:])
    w = race["pre"]["wind"]
    return {
        "venue": VENUES.get(race["v"], str(race["v"])),
        "kind": {"yosen": "予選", "ippan": "一般戦", "final": "準優・優勝戦", "special": "特選・選抜など"}[race_kind(race["type"])],
        "cls1": b[0]["cls"],
        "time": time_band(race["close"]),
        "gap": "1号艇が2点以上上" if gap >= 2 else "1号艇が1〜2点上" if gap >= 1 else "1号艇が0〜1点上" if gap >= 0 else "1号艇が下",
        "wind": "無風〜2m" if w <= 2 else "3〜4m" if w <= 4 else "5m以上",
    }


def result_str(race):
    return "-".join(str(x) for x in race["order"][:3])


class Account:
    def __init__(self, balance, next_id=1):
        self.balance = balance
        self.next_id = next_id
        self.closed = []

    def play(self, race, slot, hist):
        tickets = bets_for(slot["strat"], slot["params"], race, hist)
        if not tickets:
            return None
        per = max(UNIT, int(self.balance * BET_PCT / len(tickets)) // UNIT * UNIT)
        cost = per * len(tickets)
        if cost > self.balance:
            return None
        res = []
        for kind, combo in tickets:
            res.append({"kind": kind, "combo": combo, "stake": per, "pay": payout(race, kind, combo, per),
                        "hit": is_hit(race, kind, combo)})
        ret = sum(t["pay"] for t in res)
        self.balance += ret - cost
        rec = {
            "id": self.next_id, "race": race["id"], "d": race["d"], "close": race["close"], "v": race["v"],
            "venue": VENUES.get(race["v"], ""), "r": race["r"], "type": race["type"],
            "strat": slot["strat"], "params": slot["params"], "desc": describe(slot["strat"], slot["params"]),
            "tickets": res, "stake": cost, "payout": ret, "pnl": ret - cost,
            "hit": any(t["hit"] for t in res), "result": result_str(race),
            "balance_after": self.balance, "ctx": context(race),
        }
        self.next_id += 1
        self.closed.append(rec)
        return rec


def flat_returns(strat, params, races, hist):
    """1点100円で買い続けた場合の、レースごとの (購入額, 払戻額, 的中したか)。"""
    out = []
    for race in races:
        tickets = bets_for(strat, params, race, hist)
        if not tickets:
            continue
        pays = [payout(race, k, c, UNIT) for k, c in tickets]
        out.append((UNIT * len(tickets), sum(pays), any(is_hit(race, k, c) for k, c in tickets)))
    return out


def flat_records(strat, params, races, hist):
    """flat_returns と同じ条件で、振り返り（analyze.py）に渡せる形の記録を作る。"""
    out = []
    desc = describe(strat, params)
    for race in races:
        tickets = bets_for(strat, params, race, hist)
        if not tickets:
            continue
        res = [{"kind": k, "combo": c, "stake": UNIT, "pay": payout(race, k, c, UNIT), "hit": is_hit(race, k, c)}
               for k, c in tickets]
        stake = UNIT * len(res)
        pay = sum(t["pay"] for t in res)
        out.append({"race": race["id"], "d": race["d"], "desc": desc, "tickets": res, "stake": stake,
                    "payout": pay, "pnl": pay - stake, "hit": any(t["hit"] for t in res),
                    "ctx": context(race)})
    return out


def metrics(rows):
    """rows: [(購入額, 払戻額, 的中)]。回収率・的中率・最大ドローダウン・統計的な確からしさ（z）。"""
    n = len(rows)
    stake = sum(r[0] for r in rows)
    ret = sum(r[1] for r in rows)
    hits = sum(1 for r in rows if r[2])
    bal = peak = mdd = 0
    streak = best = 0
    for s, p, h in rows:
        bal += p - s
        peak = max(peak, bal)
        mdd = max(mdd, peak - bal)
        streak = 0 if h else streak + 1
        best = max(best, streak)
    if n > 1 and stake:
        rs = [p / s for s, p, _ in rows]
        mu = sum(rs) / n
        sd = math.sqrt(sum((x - mu) ** 2 for x in rs) / (n - 1))
        z = (mu - 1) / (sd / math.sqrt(n)) if sd > 0 else 0.0
    else:
        z = 0.0
    return {
        "races": n, "stake": stake, "ret": ret, "net": ret - stake,
        "roi": round(ret / stake * 100, 1) if stake else 0.0,
        "hit_rate": round(hits / n * 100, 1) if n else 0.0,
        "max_dd": mdd, "max_miss": best, "z": round(z, 2),
    }


def account_metrics(bets, start_balance):
    """仮想口座の通算成績。"""
    rows = [(b["stake"], b["payout"], b["hit"]) for b in bets]
    m = metrics(rows)
    bal = peak = start_balance
    mdd = 0.0
    for b in bets:
        bal += b["pnl"]
        peak = max(peak, bal)
        mdd = max(mdd, (peak - bal) / peak if peak else 0)
    m["max_dd_pct"] = round(mdd * 100, 2)
    m["ret_pct"] = round(m["net"] / start_balance * 100, 2) if start_balance else 0
    return m


__all__ = ["Account", "BET_TYPES", "describe", "flat_returns", "metrics", "account_metrics", "slot_key", "view"]
