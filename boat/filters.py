"""レースの絞り込み条件（フィルター）。どの手法のパラメータにも次のキーを足すだけで使えます。

  f_venue : "in_strong" = 1号艇の1着率が高い場（前日までの1年間で 58% 以上）
            "in_weak"   = 1号艇の1着率が低い場（50% 未満）
            "in_mid"    = 1号艇の1着率がやや高い以上の場（54% 以上）
  f_type  : "yosen" 予選 / "ippan" 一般戦 / "final" 準優勝戦・優勝戦 / "special" 特選・選抜など / "no_yosen" 予選・準優・優勝戦以外 / "no_final" 準優・優勝戦以外
  f_time  : "day" 締切17時前 / "night" 17時以降（ナイター）/ "morning" 12時前
  f_wind  : 整数N。風速 N m 以下のときだけ（直前情報）
  f_tenji : 整数N。1号艇の展示タイムが6艇中 N 位以内のときだけ（直前情報）
  f_cls1  : "A1" / "A" / "B" … 1号艇の級別
  f_motor : 数値X。1号艇のモーター2連率が X% 以上のときだけ

「直前情報」は締切の10分ほど前に公開される情報です（成績ファイルから取得）。
新しいフィルターを足すときは FILTERS に登録し、キー名は必ず "f_" で始めること。
使ってよいのはレース前に分かる情報（view の中身）と、前日までの集計（hist）だけです。
"""


def race_kind(t):
    if "優勝" in t and "準" not in t:
        return "final"
    if "準優" in t:
        return "final"
    if "予選" in t:
        return "yosen"
    if "一般" in t:
        return "ippan"
    return "special"


def f_venue(view, hist, value):
    rate = hist.lane_rate(view["v"], 1, view["d"])
    if value == "in_mid":
        return rate >= 0.54
    return rate >= 0.58 if value == "in_strong" else rate < 0.50


def f_type(view, hist, value):
    k = race_kind(view["type"])
    if value == "no_yosen":
        return k not in ("final", "yosen")
    return k != "final" if value == "no_final" else k == value


def f_time(view, hist, value):
    h = int(view["close"][:2])
    return {"day": h < 17, "night": h >= 17, "morning": h < 12}[value]


def f_wind(view, hist, n):
    return view["pre"]["wind"] <= int(n)


def f_tenji(view, hist, n):
    t = view["pre"]["tenji"]
    if t[0] is None:
        return False
    return sum(1 for x in t if x is not None and x < t[0]) < int(n)


def f_cls1(view, hist, value):
    c = view["b"][0]["cls"]
    return c == value if len(value) == 2 else c.startswith(value)


def f_motor(view, hist, x):
    return view["b"][0]["m2"] >= float(x)


def f_rival2(view, hist, x):
    """2号艇の全国勝率が X 以下（相手が弱いときだけ）。"""
    return view["b"][1]["nw"] <= float(x)


def f_rivmax(view, hist, x):
    """2〜6号艇の最大の全国勝率が X 以下（強い相手がいないときだけ）。"""
    return max(b["nw"] for b in view["b"][1:]) <= float(x)


FILTERS = {"f_rival2": f_rival2, "f_rivmax": f_rivmax, "f_venue": f_venue, "f_type": f_type, "f_time": f_time, "f_wind": f_wind,
           "f_tenji": f_tenji, "f_cls1": f_cls1, "f_motor": f_motor}


def split_params(params):
    core = {k: v for k, v in params.items() if not k.startswith("f_")}
    flt = {k: v for k, v in params.items() if k.startswith("f_")}
    return core, flt


def race_ok(view, hist, flt):
    for k, v in flt.items():
        if v in (None, 0, "", "none"):
            continue
        if not FILTERS[k](view, hist, v):
            return False
    return True
