"""ボートレース バックテスト 1回分の実行。

  python run.py              # 本番: 新しいレース結果を取得 → 仮想口座で前回採用の手法を実行 → 総当たり検証 → 手法を選び直し → JSON 出力
  python run.py --backfill 30  # 口座がまだ無いとき、過去30日分を1日刻みで再現してから開始する
  python run.py --selftest   # 手法の追加後の簡易チェック（docs/data は書き換えない）

実際の舟券購入は一切行いません。すべて公式の過去データを使ったシミュレーションです。
"""

import argparse
import json
import os
import sys
import tempfile
import time
from datetime import date, datetime, timedelta, timezone

from boat import data as D
from boat.engine import Account, account_metrics, describe, slot_key
from boat.history import History
from boat.research import INITIAL_BALANCE, evaluate, rank_value, score
from boat.strategies import STRATEGIES

MAX_ACTIVE = 3        # 同時に採用する手法の数（手法の種類が重ならないように選ぶ）
SHADOW_MIN_RACES = 1500   # 参考口座に使う買い方の最低レース数（少ないサンプルの偶然を避ける）
WINDOW_DAYS = 365     # 総当たり検証に使う直近の期間
JST = timezone(timedelta(hours=9))


def load(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


# ---------------------------------------------------------------- 研究（総当たりバックテスト）
def research(races, hist, until):
    """until より前の WINDOW_DAYS 日間で全手法・全パラメータを検証し、採用する手法を選ぶ。"""
    start = (date.fromisoformat(until) - timedelta(days=WINDOW_DAYS)).isoformat()
    window = [r for r in races if start <= r["d"] < until]
    results = []
    for strat, spec in STRATEGIES.items():
        for params in spec["grid"]:
            ev = evaluate(strat, params, window, hist)
            results.append({"strat": strat, "label": spec["label"], "params": params,
                            "key": slot_key(strat, params), "desc": describe(strat, params),
                            "train": ev["train"], "test": ev["test"], "all": ev["all"],
                            "score": score(ev), "rank": rank_value(ev)})
    ranked = sorted([r for r in results if r["score"] is not None], key=lambda r: -r["score"])
    active, used = [], set()
    for r in ranked:
        if r["strat"] in used:
            continue
        active.append({k: r[k] for k in ("strat", "label", "params", "key", "desc", "score")})
        used.add(r["strat"])
        if len(active) >= MAX_ACTIVE:
            break
    near = sorted(results, key=lambda r: -r["rank"])[:10]
    # 参考口座: 合否に関係なく、十分な件数があって「悪い方の期間の回収率」が最も高い買い方
    big = [r for r in results if r["all"]["races"] >= SHADOW_MIN_RACES and r["rank"] > 0]
    shadow = max(big, key=lambda r: r["rank"], default=None)
    shadow = {k: shadow[k] for k in ("strat", "label", "params", "key", "desc")} if shadow else None
    return results, ranked, active, near, shadow, (window[0]["d"] if window else None, window[-1]["d"] if window else None)


# ---------------------------------------------------------------- 場の傾向（ダッシュボードの「場の傾向」タブ）
def venue_summary(races, until, days=90):
    start = (date.fromisoformat(until) - timedelta(days=days)).isoformat()
    by = {}
    for r in races:
        if not (start <= r["d"] <= until) or not r["order"]:
            continue
        s = by.setdefault(r["v"], {"n": 0, "in1": 0, "tan1": 0, "t3": 0, "man": 0, "last": r["d"]})
        s["n"] += 1
        s["in1"] += r["order"][0] == 1
        s["tan1"] += r["pay"]["tan"].get("1", 0)
        p3 = next(iter(r["pay"]["3t"].values()), 0)
        s["t3"] += p3
        s["man"] += p3 >= 10000
        s["last"] = max(s["last"], r["d"])
    out = []
    for v, s in sorted(by.items()):
        out.append({"v": v, "venue": D.VENUES.get(v, str(v)), "races": s["n"], "last": s["last"],
                    "in1_rate": round(s["in1"] / s["n"] * 100, 1), "tan1_roi": round(s["tan1"] / s["n"], 1),
                    "avg_3t": round(s["t3"] / s["n"]), "man_rate": round(s["man"] / s["n"] * 100, 1)})
    return {"from": start, "to": until, "days": days, "venues": out}


# ---------------------------------------------------------------- メイン
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--no-fetch", action="store_true", help="新しいデータを取得しない（保存済みのデータだけで実行）")
    ap.add_argument("--backfill", type=int, default=0,
                    help="口座がまだ無いとき、過去N日分を1日刻みで再現してから開始する")
    ap.add_argument("--out", default=os.path.join("docs", "data"))
    args = ap.parse_args()

    if args.selftest:
        if args.out == os.path.join("docs", "data"):
            args.out = tempfile.mkdtemp(prefix="boat-selftest-")
        args.no_fetch = True

    errors = []
    if not args.no_fetch:
        have = D.stored_days()
        last = max(have) if have else (date.today() - timedelta(days=WINDOW_DAYS + 30)).isoformat()
        start = date.fromisoformat(last) + timedelta(days=1)
        yesterday = datetime.now(JST).date() - timedelta(days=1)
        if start <= yesterday:
            print(f"新しいレース結果を取得: {start} 〜 {yesterday}")
            try:
                n = D.update(start, yesterday, log=lambda s: None)
                print(f"  {n} 日分を追加")
            except Exception as e:  # noqa: BLE001
                errors.append(str(e))
                print("  取得エラー:", e, file=sys.stderr)

    races = D.load_races()
    if not races:
        print("レースデータがありません。python -m boat.data YYYY-MM-DD YYYY-MM-DD で取得してください", file=sys.stderr)
        sys.exit(2)
    if args.selftest:
        cut = races[-1]["d"]
        lo = (date.fromisoformat(cut) - timedelta(days=60)).isoformat()
        races = [r for r in races if r["d"] >= lo]
    hist = History(races)
    days = sorted({r["d"] for r in races})

    state_path = os.path.join(args.out, "state.json")
    new_account = not os.path.exists(state_path)
    if new_account and args.backfill:
        steps = [d for d in days[-args.backfill:]]
    else:
        steps = [None]
    # 口座を作った時点で手元にある最後の日の翌日から先が「本当に未知のデータ」。それより前はバックフィル（過去の再現）。
    forward_from = (date.fromisoformat(days[-1]) + timedelta(days=1)).isoformat()
    for i, d in enumerate(steps):
        until = (date.fromisoformat(d) + timedelta(days=1)).isoformat() if d else None
        last = i == len(steps) - 1
        # バックフィル中は手法の選び直しを7日ごとにして時間を節約する（最後の回は必ず選び直す）
        run_once(races, hist, args.out, errors, until=until, quiet=not last,
                 research_every=1 if last else 7, selftest=args.selftest, forward_from=forward_from)

    if args.selftest:
        for name in STRATEGIES:
            if not any(r["strat"] == name for r in json.load(open(os.path.join(args.out, "research.json"), encoding="utf-8"))["results"]):
                raise RuntimeError(f"{name} が検証されていません")
        print("selftest OK")


def run_once(races, hist, out, errors, until=None, quiet=False, research_every=1, selftest=False, forward_from=None):
    """until（その日を含まない）までに結果が出たレースで1回分の処理を行う。"""
    started = time.time()
    avail = [r for r in races if until is None or r["d"] < until]
    last_day = avail[-1]["d"]
    state = load(os.path.join(out, "state.json"), None)
    bets = load(os.path.join(out, "bets.json"), [])
    runs = load(os.path.join(out, "runs.json"), [])
    if state is None:
        state = {"created": int(time.time()), "start_day": last_day, "initial_balance": INITIAL_BALANCE,
                 "balance": INITIAL_BALANCE, "last_day": last_day, "active": [], "next_bet_id": 1,
                 "run_count": 0, "last_research_day": None, "forward_from": forward_from}
    run_id = state["run_count"] + 1

    # 1) 前回までに採用されていた手法で、前回以降に終わったレースを買う（判断はレース前の情報だけ）
    acc = Account(state["balance"], state["next_bet_id"])
    new_races = [r for r in avail if r["d"] > state["last_day"]]
    slots = [{"strat": a["strat"], "params": a["params"]} for a in state["active"] if a["strat"] in STRATEGIES]
    for race in new_races:
        for s in slots:
            acc.play(race, s, hist)
    new_bets = acc.closed
    for b in new_bets:
        b["run_id"] = run_id
    bets.extend(new_bets)

    # 1b) 参考口座: 合格に最も近い買い方を、合否に関係なくそのまま続けた場合（本番の口座とは別）
    sh = state.setdefault("shadow", {"balance": INITIAL_BALANCE, "next_id": 1, "slot": None, "start_day": last_day})
    shadow_bets = load(os.path.join(out, "shadow_bets.json"), [])
    sacc = Account(sh["balance"], sh["next_id"])
    if sh["slot"] and sh["slot"]["strat"] in STRATEGIES:
        for race in new_races:
            sacc.play(race, sh["slot"], hist)
    for b in sacc.closed:
        b["run_id"] = run_id
    shadow_bets.extend(sacc.closed)
    sh.update(balance=sacc.balance, next_id=sacc.next_id)
    state["last_day"] = last_day

    # 2) 総当たりバックテストで、次回から使う手法を選び直す
    need = (state["last_research_day"] is None or research_every <= 1
            or (date.fromisoformat(last_day) - date.fromisoformat(state["last_research_day"])).days >= research_every)
    prev_keys = [a["key"] for a in state["active"]]
    research_until = (date.fromisoformat(last_day) + timedelta(days=1)).isoformat()
    if need:
        results, ranked, active, near, shadow, (w0, w1) = research(races, hist, research_until)
        state["active"] = active
        state["last_research_day"] = last_day
        if shadow:
            sh["slot"] = shadow
        save(os.path.join(out, "research.json"), {
            "time": int(time.time()), "window": [w0, w1], "tested": len(results), "passed": len(ranked),
            "results": [{k: r[k] for k in ("strat", "label", "params", "desc", "train", "test", "all", "score")}
                        for r in sorted(results, key=lambda r: -r["rank"])],
        })
    else:
        results, ranked, near = [], [], []
    state.update(balance=acc.balance, next_bet_id=acc.next_id, run_count=run_id, updated=int(time.time()))

    run_pnl = sum(b["pnl"] for b in new_bets)
    runs.append({
        "run_id": run_id, "time": int(time.time()), "data_until": last_day, "elapsed_s": round(time.time() - started, 1),
        "races": len(new_races), "bets": len(new_bets), "stake": sum(b["stake"] for b in new_bets),
        "payout": sum(b["payout"] for b in new_bets), "pnl": run_pnl, "hits": sum(1 for b in new_bets if b["hit"]),
        "balance": acc.balance, "tested": len(results), "passed": len(ranked),
        "top": [{k: r[k] for k in ("label", "desc", "score", "train", "test", "all")} for r in (ranked[:10] or near)],
        "top_passed": bool(ranked),
        "active": [a["desc"] for a in state["active"]],
        "active_changed": prev_keys != [a["key"] for a in state["active"]],
        "researched": need, "errors": errors, "note": "",
        "shadow": {"desc": sh["slot"]["desc"] if sh["slot"] else None, "bets": len(sacc.closed),
                   "pnl": sum(b["pnl"] for b in sacc.closed), "balance": sacc.balance},
    })

    save(os.path.join(out, "state.json"), state)
    save(os.path.join(out, "bets.json"), bets)
    save(os.path.join(out, "shadow_bets.json"), shadow_bets)
    save(os.path.join(out, "runs.json"), runs)
    save(os.path.join(out, "venues.json"), venue_summary(races, last_day))
    save(os.path.join(out, "summary.json"), {
        "updated": int(time.time()), "data_until": last_day, "initial_balance": state["initial_balance"],
        "balance": acc.balance, "active": state["active"], "run_count": run_id,
        "started": state["created"], "start_day": state["start_day"],
        "total": account_metrics(bets, state["initial_balance"]),
        "forward_from": state.get("forward_from"),
        "forward": account_metrics([b for b in bets if b["d"] >= (state.get("forward_from") or "")], state["initial_balance"]),
        "shadow_forward": account_metrics([b for b in shadow_bets if b["d"] >= (state.get("forward_from") or "")], INITIAL_BALANCE),
        "shadow": {"desc": sh["slot"]["desc"] if sh["slot"] else None, "balance": sacc.balance,
                   "initial_balance": INITIAL_BALANCE, "start_day": sh["start_day"],
                   "total": account_metrics(shadow_bets, INITIAL_BALANCE)},
    })
    if quiet:
        return
    print(f"実行 #{run_id}: 対象レース {len(new_races)} / 購入 {len(new_bets)} レース / 損益 {run_pnl:+,} 円（{last_day} までの結果）")
    print(f"  残高 {acc.balance:,} 円")
    if sh["slot"]:
        print(f"  参考口座（{sh['slot']['desc']}）: 今回 {len(sacc.closed)} レース / 損益 {sum(b['pnl'] for b in sacc.closed):+,} 円 / 残高 {sacc.balance:,} 円")
    if need:
        print(f"  検証した組み合わせ {len(results)} 件 / 合格 {len(ranked)} 件 / 採用 {len(state['active'])} 件")
        for a in state["active"]:
            print(f"    採用: {a['desc']} score={a['score']}")
        if not ranked:
            print("  合格した手法がないため、次回は購入を見送ります。合格に近かった候補:")
            for r in near[:5]:
                print(f"    {r['desc']}: 学習 {r['train']['roi']}%（{r['train']['races']}R）/ 検証 {r['test']['roi']}%（{r['test']['races']}R）/ z={r['all']['z']}")
    if errors:
        print("  取得エラー:", errors)
    print(f"  出力先: {out}")


if __name__ == "__main__":
    main()
