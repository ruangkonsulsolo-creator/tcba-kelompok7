from pathlib import Path
from shutil import copyfile

import pandas as pd
import pytest

from local_training import gold, train
from local_training.data_checks import load_checked_data

DATA = Path(__file__).resolve().parents[1] / "data"


def test_data_quality_and_optional_news():
    frames, summary, warnings = load_checked_data(DATA)
    assert len(summary) == 4
    assert not frames["news_quarterly"].empty
    assert any("total_equity" in msg for msg in warnings)
    assert "news_quarterly" not in load_checked_data(DATA, use_news=False)[0]


def test_duplicate_macromonth_is_rejected(tmp_path):
    copyfile(DATA / "fundamentals.csv", tmp_path / "fundamentals.csv")
    (tmp_path / "bi_rate.csv").write_text("date,bi_rate\n2024-01-01,6\n2024-01-02,6\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplikat bulan"):
        load_checked_data(tmp_path, use_news=False)


def test_target_does_not_jump_a_missing_quarter():
    base = pd.DataFrame({"ticker": ["X"] * 3, "period": pd.PeriodIndex(["2024Q1", "2024Q3", "2025Q1"], freq="Q"),
                         "roe_ttm": [1., 2., 3.], "roa_ttm": [1., 2., 3.], "npm_ttm": [1., 2., 3.]})
    empty = pd.DataFrame()
    panel, _ = gold.assemble(base, gold.market_quarterly(empty), gold.macro_quarterly(empty, empty, empty),
                             gold.sentiment_quarterly(empty))
    assert panel["target_next"].isna().all()
    assert panel["roe_ttm_chg1"].isna().all()
    assert panel.loc[0, "target_next4"] == 3


def test_walk_forward_excludes_current_and_future_targets(monkeypatch):
    quarters = pd.period_range("2019Q1", "2022Q4", freq="Q").astype(str).tolist()
    frame = pd.DataFrame({"ticker": "X", "quarter": quarters, "predicted_quarter": quarters,
                          "label": ["naik", "turun"] * 8, "target_value": 0., "target_next": 1.})
    origin = quarters[-2]

    class Model:
        classes_ = ["naik", "turun"]

        def predict_proba(self, values):
            import numpy as np
            return np.tile([0.8, 0.2], (len(values), 1))

    def fit(kind, feats, est, rows):
        assert len(rows) == 14
        assert (rows["predicted_quarter"] < origin).all()
        return Model()

    monkeypatch.setattr(train, "_fit", fit)
    assert train.walk_forward(frame, "clf", [], None, [origin])["predicted"].tolist() == ["naik"]
