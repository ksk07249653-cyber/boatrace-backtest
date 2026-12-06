"""レースデータの取得と保存（ボートレース公式のダウンロードデータ・APIキー不要）。

  番組表（B ファイル）: レース前に公開される情報。選手の級別・勝率・モーター/ボートの2連率など
  競走成績（K ファイル）: 着順・展示タイム・進入・スタート・天候・全券種の払戻金と人気

1日分ずつ取得して解析し、data/races/YYYY-MM.json.gz に月ごとにまとめて保存します。
保存済みの日は再取得しません（公式サーバーに負担をかけないため、取得間隔も空けます）。
"""

import gzip
import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import date, timedelta

from boat.lzh import extract

BASE = "https://www1.mbrace.or.jp/od2"
STORE = os.path.join("data", "races")
FETCH_INTERVAL = 0.4   # 秒。連続アクセスを避ける

VENUES = {
    1: "桐生", 2: "戸田", 3: "江戸川", 4: "平和島", 5: "多摩川", 6: "浜名湖", 7: "蒲郡", 8: "常滑",
    9: "津", 10: "三国", 11: "びわこ", 12: "住之江", 13: "尼崎", 14: "鳴門", 15: "丸亀", 16: "児島",
    17: "宮島", 18: "徳山", 19: "下関", 20: "若松", 21: "芦屋", 22: "福岡", 23: "唐津", 24: "大村",
}

# 券種の略号（払戻金の辞書のキー）
BET_TYPES = {"tan": "単勝", "fuku": "複勝", "2t": "2連単", "2f": "2連複", "kf": "拡連複", "3t": "3連単", "3f": "3連複"}
_LABELS = {"単勝": "tan", "複勝": "fuku", "2連単": "2t", "2連複": "2f", "拡連複": "kf", "3連単": "3t", "3連複": "3f"}
ORDERED = {"tan", "2t", "3t"}       # 着順どおりに当てる券種（それ以外は組み合わせを小さい順に並べて扱う）


def nfkc(s):
    return unicodedata.normalize("NFKC", s)


def norm_combo(kind, combo):
    if kind in ORDERED or kind == "fuku":
        return combo
    return "-".join(sorted(combo.split("-")))


# ---------------------------------------------------------------- 取得
def _get(url, retries=3):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (boatrace-backtest)"})
    last = None
    for k in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            last = e
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(2 * (k + 1))
    raise RuntimeError(f"取得に失敗: {url}: {last}")


def fetch_day(d):
    """d の番組表と競走成績の本文（str）を返す。まだ公開されていない場合は None。"""
    ym, ymd = d.strftime("%Y%m"), d.strftime("%y%m%d")
    out = []
    for kind in ("B", "K"):
        blob = _get(f"{BASE}/{kind}/{ym}/{kind.lower()}{ymd}.lzh")
        time.sleep(FETCH_INTERVAL)
        if not blob:
            return None
        files = extract(blob)
        out.append("".join(v.decode("cp932", "replace") for v in files.values()))
    return tuple(out)


# ---------------------------------------------------------------- 解析: 番組表
_B_RACER = re.compile(
    r"^([1-6]) (\d{4})(.{4})(\d{2})(.{2})(\d{2})([AB][12])\s*(\d+\.\d+)\s+(\d+\.\d+)\s+(\d+\.\d+)\s+(\d+\.\d+)"
    r"\s+(\d+)\s+(\d+\.\d+)\s+(\d+)\s+(\d+\.\d+)")
_B_RACE = re.compile(r"^\s*(\d+)R\s+(.+?)\s+H(\d+)m.*?(\d{1,2}:\d{2})")


def parse_program(text):
    races, venue, cur = {}, None, None
    for line in text.splitlines():
        m = re.match(r"^(\d{2})BBGN", line)
        if m:
            venue, cur = int(m.group(1)), None
            continue
        if venue is None:
            continue
        if "電話投票締切予定" in line:
            m = _B_RACE.match(nfkc(line))
            if m:
                cur = {"v": venue, "r": int(m.group(1)), "type": m.group(2).replace(" ", ""),
                       "dist": int(m.group(3)), "close": m.group(4).zfill(5), "b": []}
                races[(venue, cur["r"])] = cur
            continue
        m = _B_RACER.match(line)
        if m and cur is not None:
            g = m.groups()
            cur["b"].append({
                "lane": int(g[0]), "reg": int(g[1]), "age": int(g[3]), "wt": int(g[5]), "cls": g[6],
                "nw": float(g[7]), "n2": float(g[8]), "lw": float(g[9]), "l2": float(g[10]),
                "m2": float(g[12]), "b2": float(g[14]),
            })
    return races


# ---------------------------------------------------------------- 解析: 競走成績
_K_RACE = re.compile(r"^\s*(\d+)R\s+(.+?)\s+H(\d+)m\s+(\S+)\s+風\s+(\S+)\s+(\d+)m\s+波\s+(\d+)cm")
_K_ROW = re.compile(r"^\s{2}(\S\S|\S )\s+([1-6]) (\d{4}) (.{8})(.*)$")
_COMBO = re.compile(r"([1-6](?:-[1-6]){0,2})\s+(\d+)")


def parse_results(text):
    races, venue, cur, ptype = {}, None, None, None
    for raw in text.splitlines():
        m = re.match(r"^(\d{2})KBGN", raw)
        if m:
            venue, cur = int(m.group(1)), None
            continue
        if venue is None:
            continue
        line = nfkc(raw)
        m = _K_RACE.match(line)
        if m:
            tail = line[m.end():].strip()
            cur = {"v": venue, "r": int(m.group(1)), "weather": m.group(4), "wdir": m.group(5),
                   "wind": int(m.group(6)), "wave": int(m.group(7)), "kimarite": tail,
                   "rows": [], "pay": {k: {} for k in BET_TYPES}, "pop": {}}
            races[(venue, cur["r"])] = cur
            ptype = None
            continue
        if cur is None:
            continue
        m = _K_ROW.match(raw)
        if m:
            pos, lane = m.group(1).strip(), int(m.group(2))
            rest = m.group(5).split()
            row = {"pos": pos, "lane": lane}
            try:
                row["tenji"] = float(rest[2])
                row["course"] = int(rest[3])
                st = rest[4]
                row["st"] = float(st) if re.match(r"^\d*\.\d+$", st) else None
            except (IndexError, ValueError):
                pass
            cur["rows"].append(row)
            continue
        s = line.strip()
        label = next((lb for lb in _LABELS if s.startswith(lb)), None)
        if label:
            ptype = _LABELS[label]
            s = s[len(label):]
        elif not (ptype == "kf" and re.match(r"^[1-6]-[1-6]\s", s)):
            if not s:
                ptype = None if ptype != "kf" else ptype
            continue
        pm = re.search(r"人気\s+(\d+)", s)
        for combo, amount in _COMBO.findall(re.sub(r"人気\s+\d+", "", s)):
            need = {"tan": 1, "fuku": 1, "2t": 2, "2f": 2, "kf": 2, "3t": 3, "3f": 3}[ptype]
            if combo.count("-") + 1 != need:
                continue
            cur["pay"][ptype][norm_combo(ptype, combo)] = int(amount)
        if pm and ptype not in cur["pop"]:
            cur["pop"][ptype] = int(pm.group(1))
    return races


def merge_day(d, btxt, ktxt):
    prog, res = parse_program(btxt), parse_results(ktxt)
    out = []
    for key in sorted(prog):
        p, r = prog[key], res.get(key)
        if not r or len(p["b"]) != 6 or not r["pay"]["3t"]:
            continue  # 中止・不成立・6艇そろわないレースは対象外
        order, refund = [], []
        rows = {x["lane"]: x for x in r["rows"]}
        for x in sorted(r["rows"], key=lambda x: x["pos"]):
            if x["pos"].isdigit():
                order.append(x["lane"])
            elif x["pos"][0] in "FLK欠":
                refund.append(x["lane"])
        out.append({
            "id": f"{d:%Y%m%d}_{p['v']:02d}_{p['r']:02d}", "d": d.isoformat(), "v": p["v"], "r": p["r"],
            "type": p["type"], "dist": p["dist"], "close": p["close"], "b": p["b"],
            "order": order, "refund": refund,
            "pre": {  # 直前情報（締切前に公開される。成績ファイルから取得）
                "tenji": [rows.get(i, {}).get("tenji") for i in range(1, 7)],
                "weather": r["weather"], "wdir": r["wdir"], "wind": r["wind"], "wave": r["wave"],
            },
            "post": {  # レース後にしか分からない情報（分析専用。手法の判断には使わない）
                "course": [rows.get(i, {}).get("course") for i in range(1, 7)],
                "st": [rows.get(i, {}).get("st") for i in range(1, 7)],
                "kimarite": r["kimarite"],
            },
            "pay": r["pay"], "pop": r["pop"],
        })
    return out


# ---------------------------------------------------------------- 保存・読み込み
def _month_path(ym):
    return os.path.join(STORE, f"{ym}.json.gz")


def _load_month(ym):
    p = _month_path(ym)
    if not os.path.exists(p):
        return {"days": [], "races": []}
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return json.load(f)


def _save_month(ym, obj):
    os.makedirs(STORE, exist_ok=True)
    obj["races"].sort(key=lambda x: (x["d"], x["close"], x["v"], x["r"]))
    obj["days"] = sorted(set(obj["days"]))
    tmp = _month_path(ym) + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=9) as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, _month_path(ym))


def stored_days():
    days = set()
    if os.path.isdir(STORE):
        for fn in os.listdir(STORE):
            if fn.endswith(".json.gz"):
                days.update(_load_month(fn[:7])["days"])
    return days


def update(start, end, log=print, workers=4):
    """start〜end（date）のうち未保存の日を取得して保存する。追加した日数を返す。

    公式サーバーは1ファイルの応答に数秒〜10秒ほどかかることがあるため、同時に最大 workers 日分まで並行して取得する。
    """
    from concurrent.futures import ThreadPoolExecutor

    have = stored_days()
    todo, d = [], start
    while d <= end:
        if d.isoformat() not in have:
            todo.append(d)
        d += timedelta(days=1)
    months, added = {}, 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for d, got in zip(todo, ex.map(fetch_day, todo)):
            if got is None:
                log(f"  {d}: まだ公開されていません（スキップ）")
                continue
            races = merge_day(d, *got)
            ym = d.strftime("%Y-%m")
            if ym not in months:
                months[ym] = _load_month(ym)
            months[ym]["races"] = [r for r in months[ym]["races"] if r["d"] != d.isoformat()] + races
            months[ym]["days"].append(d.isoformat())
            added += 1
            log(f"  {d}: {len(races)} レース")
            if added % 20 == 0:
                for k in list(months):
                    _save_month(k, months[k])
                    if k < ym:
                        del months[k]  # 書き終えた月はメモリから外す
    for k, v in months.items():
        _save_month(k, v)
    return added


def load_races(start=None, end=None):
    """保存済みのレースを時刻順に返す（start/end は 'YYYY-MM-DD' 文字列）。"""
    out = []
    if not os.path.isdir(STORE):
        return out
    for fn in sorted(os.listdir(STORE)):
        if not fn.endswith(".json.gz"):
            continue
        ym = fn[:7]
        if start and ym < start[:7]:
            continue
        if end and ym > end[:7]:
            continue
        for r in _load_month(ym)["races"]:
            if (not start or r["d"] >= start) and (not end or r["d"] <= end):
                out.append(r)
    out.sort(key=lambda x: (x["d"], x["close"], x["v"], x["r"]))
    return out


if __name__ == "__main__":
    import sys
    a = date.fromisoformat(sys.argv[1])
    b = date.fromisoformat(sys.argv[2])
    n = update(a, b, log=lambda s: print(s, flush=True))
    print(f"追加 {n} 日")
