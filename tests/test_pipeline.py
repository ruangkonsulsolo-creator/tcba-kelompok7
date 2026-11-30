"""Uji unit logika inti (`uv run python -m pytest`)."""

import numpy as np
import pandas as pd
import pytest

from local_training.gold import direction, ttm_ratios
from local_training.sentiment import lexicon_score


def test_ttm_from_ytd():
    # laba kumulatif 10, 25, 45, 70 -> kuartalan 10, 15, 20, 25 -> TTM Q4 = 70
    f = pd.DataFrame({"ticker": ["X"] * 4, "fiscal_year": [2024] * 4, "quarter": [1, 2, 3, 4],
                      "revenue_ytd": [100, 200, 300, 400], "net_income_ytd": [10, 25, 45, 70],
                      "total_assets": [1000] * 4, "total_equity": [500] * 4})
    r = ttm_ratios(f)
    assert len(r) == 1
    row = r.iloc[0]
    assert row["ni_ttm"] == pytest.approx(70)
    assert row["roe_ttm"] == pytest.approx(14.0)
    assert row["npm_ttm"] == pytest.approx(17.5)


def test_direction_rule():
    assert direction(0.6, 0.5) == "naik"
    assert direction(-0.6, 0.5) == "turun"
    assert direction(0.2, 0.5) == "stabil"
    assert direction(np.nan, 0.5) is None


def test_lexicon_sentiment():
    assert lexicon_score("Laba Telkom naik, kinerja solid")["sentiment"] == "positive"
    assert lexicon_score("Saham anjlok, rugi membengkak")["sentiment"] == "negative"
