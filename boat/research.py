"""1つの手法を「学習期間（前半70%の日）」と「検証期間（後半30%の日）」に分けてバックテストする共通処理。

舟券は払い戻しが売上の75%なので、何も考えずに買うと回収率は平均75%前後になります。
「両方の期間で回収率100%超え」かつ「偶然では説明しにくい（z が基準以上）」ものだけを合格にします。
"""

from boat.engine import flat_returns, metrics

TRAIN_RATIO = 0.7
INITIAL_BALANCE = 100_000

MIN_TRAIN_RACES = 150
MIN_TEST_RACES = 60
MIN_Z = 1.0        # 全期間で「回収率100%」との差が標準誤差の何倍あるか


def split_date(races):
    days = sorted({r["d"] for r in races})
    return days[int(len(days) * TRAIN_RATIO)] if days else None


def evaluate(strat, params, races, hist, split=None, keep_rows=False):
    split = split or split_date(races)
    tr = [r for r in races if r["d"] < split]
    te = [r for r in races if r["d"] >= split]
    rows_tr = flat_returns(strat, params, tr, hist)
    rows_te = flat_returns(strat, params, te, hist)
    out = {"train": metrics(rows_tr), "test": metrics(rows_te), "all": metrics(rows_tr + rows_te), "split": split}
    if keep_rows:
        out["rows_train"], out["rows_test"] = rows_tr, rows_te
    return out


def passes(ev):
    tr, te, al = ev["train"], ev["test"], ev["all"]
    return (tr["races"] >= MIN_TRAIN_RACES and te["races"] >= MIN_TEST_RACES
            and tr["roi"] > 100 and te["roi"] > 100 and al["z"] >= MIN_Z)


def score(ev):
    """回収率の100%からの上乗せ（悪い方の期間）。合格しないものは None。"""
    if not passes(ev):
        return None
    return round(min(ev["train"]["roi"], ev["test"]["roi"]) - 100, 1)


def rank_value(ev):
    """合否に関係なく並べるための値（悪い方の期間の回収率。件数が少ないものは下げる）。"""
    tr, te = ev["train"], ev["test"]
    if tr["races"] < MIN_TRAIN_RACES or te["races"] < MIN_TEST_RACES:
        return -1
    return min(tr["roi"], te["roi"])
