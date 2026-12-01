"""Uji modul sektor (20 emiten, 6 rasio, stream) memakai fixture offline — tanpa internet."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "functions"))
os.environ["TCBA_SECTOR_OFFLINE"] = "1"

from tcba import api, sector, sector_config as C  # noqa: E402
from tcba.lake import Lake  # noqa: E402


def test_ingest_train_api(tmp_path):
    lk = Lake(mode="local", root=str(tmp_path))
    out = sector.ingest(lk)
    assert out["status"] == "ok" and out["emiten"] == len(C.FUND_TICKERS)
    st, o = api.ROUTES["sector"](lk, {})
    assert st == 200 and len(o["scores"]) == len(C.UNIVERSE)
    assert {p["ratio"] for p in o["predictions"]} == set(C.RATIOS)
    assert all(a["mae_best"] <= a["mae_persistence"] + 1e-9 for a in o["accuracy"] if a["mae_persistence"] is not None)
    st, d = api.ROUTES["sector_detail"](lk, {"ticker": "TLKM"})
    assert st == 200 and d["history"] and d["prices"]
    st, s = api.ROUTES["stream"](lk, {})
    assert st == 200 and 0 <= s["geo_risk"]["value"] <= 100 and s["segment_pressure"]


def test_parsers():
    df = sector.parse_spark([b'{"TLKM.JK": {"timestamp": [1700000000, 1700086400], "close": [3000, 3050]}}'])
    assert len(df) == 2 and df["close"].iloc[-1] == 3050
    assert sector.war_score("Perang dan serangan rudal") >= 2.5
    assert "TLKM" in sector.tag_tickers("Laba Telkomsel naik")


def test_snapshot_stream(tmp_path):
    import datetime as dt
    lk = Lake(mode="local", root=str(tmp_path))
    t0 = dt.datetime(2026, 12, 1, 2, 15)
    a = sector.snapshot_stream(lk, now=t0)
    b = sector.snapshot_stream(lk, now=t0 + dt.timedelta(minutes=30))
    assert a["symbols"] > 30 and a["bronze_files"] >= 1
    assert b["silver_rows_today"] == 2 * a["symbols"] and b["irg_points"] == 2
    assert lk.list_paths("bronze", "sector/intraday/date=2026-12-01/")
    sector._MEM.clear()
    st, s = api.ROUTES["stream"](lk, {})
    assert st == 200 and len(s["irg_history"]) == 2
