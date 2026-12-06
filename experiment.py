"""改善の実験: 仮説を立てて「今のやり方」と「改良版」を同じデータでバックテストして比べる。

手法の指定（SPEC）は JSON で書きます。
  {"strat": "in_tan", "params": {"gap": 1.0, "cls": "A1"}}
  - params に f_venue / f_type / f_time / f_wind / f_tenji / f_cls1 / f_motor を足すと絞り込み条件（boat/filters.py）

使い方:
  # 1) 診断: ある手法を直近1年で回し、どの条件で当たり外れしているかを大きなサンプルで見る（記録はしない）
  python experiment.py diagnose --spec SPEC

  # 2) 比較: 仮説を検証して docs/data/experiments.json に記録（判定は自動）
  python experiment.py compare --title "短い題名" --hypothesis "なぜ良くなると考えたか" --base SPEC --variant SPEC

判定ルール（1点100円で買い続けた場合の損益で比べる。過去への合わせ込みを避けるため、学習期間と検証期間の両方で確認する）:
  改善       : 検証期間の損益が上がり、学習期間でも下がらない、かつ改良版の検証期間の購入が60レース以上
  悪化       : 学習期間・検証期間の両方で損益が下がった
  判定保留   : それ以外（片方の期間だけ良い・購入レースが少ない）
"""

import argparse
import json
import os
import sys
import time
from datetime import date, timedelta

from analyze import analyze
from boat.data import load_races
from boat.engine import describe, flat_records
from boat.history import History
from boat.research import evaluate, MIN_TEST_RACES, split_date
from boat.strategies import STRATEGIES

OUT = os.path.join("docs", "data")
WINDOW_DAYS = 365


def load_window():
    races = load_races()
    if not races:
        sys.exit("レースデータがありません")
    end = races[-1]["d"]
    start = (date.fromisoformat(end) - timedelta(days=WINDOW_DAYS)).isoformat()
    return races, [r for r in races if r["d"] > start]


def parse_spec(s):
    if s.startswith("@"):
        s = open(s[1:], encoding="utf-8").read()
    spec = json.loads(s)
    spec.setdefault("params", {})
    if spec.get("strat") not in STRATEGIES:
        sys.exit(f"strat は {', '.join(STRATEGIES)} のどれかにしてください")
    return spec


def line(m):
    return f"{m['races']}R 回収率{m['roi']}% 的中{m['hit_rate']}% 損益{m['net']:+,}円 z={m['z']}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["diagnose", "compare"])
    ap.add_argument("--spec")
    ap.add_argument("--base")
    ap.add_argument("--variant")
    ap.add_argument("--title", default="")
    ap.add_argument("--hypothesis", default="")
    ap.add_argument("--out", default=OUT)
    args = ap.parse_args()

    races, window = load_window()
    hist = History(races)
    split = split_date(window)

    if args.mode == "diagnose":
        spec = parse_spec(args.spec)
        ev = evaluate(spec["strat"], spec["params"], window, hist, split)
        print("診断:", describe(spec["strat"], spec["params"]), f"（{window[0]['d']}〜{window[-1]['d']}、検証期間は {split} から）")
        print("  学習期間:", line(ev["train"]))
        print("  検証期間:", line(ev["test"]))
        print("  全期間  :", line(ev["all"]))
        res = analyze(flat_records(spec["strat"], spec["params"], window, hist))
        for name, rows in res["breakdown"].items():
            if name == "手法":
                continue
            print(f"■ {name}: " + " / ".join(f"{r['group']} {r['n']}R {r['roi']}%" for r in rows))
        print("■ 気づき")
        for x in res["findings"]:
            print("  - " + x)
        return

    base, var = parse_spec(args.base), parse_spec(args.variant)
    if not args.title or not args.hypothesis:
        sys.exit("--title と --hypothesis を指定してください")
    B = evaluate(base["strat"], base["params"], window, hist, split)
    V = evaluate(var["strat"], var["params"], window, hist, split)

    d_test = V["test"]["net"] - B["test"]["net"]
    d_train = V["train"]["net"] - B["train"]["net"]
    if V["test"]["races"] < MIN_TEST_RACES:
        verdict, reason = "判定保留", f"改良版の検証期間の購入が{MIN_TEST_RACES}レース未満で、判断材料が足りない"
    elif d_test > 0 and d_train >= 0:
        verdict, reason = "改善", "学習期間・検証期間の両方で損益が改善"
    elif d_test < 0 and d_train < 0:
        verdict, reason = "悪化", "学習期間・検証期間の両方で損益が悪化"
    else:
        verdict, reason = "判定保留", "片方の期間だけ改善（過去への合わせ込みの可能性）"

    path = os.path.join(args.out, "experiments.json")
    exps = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else []
    rec = {
        "id": (exps[-1]["id"] + 1) if exps else 1, "time": int(time.time()),
        "title": args.title, "hypothesis": args.hypothesis, "base": base, "variant": var,
        "base_desc": describe(base["strat"], base["params"]), "variant_desc": describe(var["strat"], var["params"]),
        "window": [window[0]["d"], window[-1]["d"]], "split": split,
        "result": {"base": {k: B[k] for k in ("train", "test", "all")}, "variant": {k: V[k] for k in ("train", "test", "all")}},
        "verdict": verdict, "verdict_reason": reason, "adopted": False, "lesson": "",
    }
    exps.append(rec)
    os.makedirs(args.out, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(exps, fh, ensure_ascii=False, indent=1)

    print(f"実験 #{rec['id']}: {args.title}")
    print(f"  今のやり方: {rec['base_desc']}")
    print(f"  改良版    : {rec['variant_desc']}")
    for w, label in (("train", "学習期間"), ("test", "検証期間")):
        print(f"  {label}: {line(B[w])}\n            → {line(V[w])}")
    print(f"  判定: {verdict}（{reason}）")
    print(f"  学びを記録: python note.py lesson {rec['id']} \"...\"" + (" --adopted" if verdict == "改善" else ""))


if __name__ == "__main__":
    main()
