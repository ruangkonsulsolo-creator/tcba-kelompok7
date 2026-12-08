"""Uji modul sektor (20 emiten, 6 rasio, stream) memakai fixture offline — tanpa internet."""
import json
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


def test_outlier_batas_dari_data_latih_saja():
    """Kuartal uji tidak boleh ikut menentukan batas outlier, dan data uji tidak boleh disaring."""
    import numpy as np
    import pandas as pd

    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "aml", "src"))
    import train_sector as T

    rng = np.random.default_rng(0)
    rows = []
    for qi, q in enumerate(["2025Q1", "2025Q2", "2025Q3", "2025Q4", "2026Q1"]):
        for k in range(10):
            v = float(rng.normal(10, 2))
            rows.append({"ticker": f"E{k}", "quarter": q, "roe": v, "roe_next": v + float(rng.normal(0, 1))})
    latih = pd.DataFrame(rows)
    uji_ekstrem = pd.DataFrame([{"ticker": "E0", "quarter": "2026Q2", "roe": 500.0, "roe_next": 480.0}])

    # batas dari data latih: nilai 500 jauh di luar -> akan terbuang bila disaring dengan batas latih
    assert len(T.trim_outliers(latih, uji_ekstrem, "roe")) == 0
    # batas latih tidak berubah oleh data uji (fungsi hanya membaca `ref`)
    a = T.trim_outliers(latih, latih, "roe")
    b = T.trim_outliers(latih, pd.concat([latih, uji_ekstrem]), "roe")
    assert len(a) == len(b)

    # train_ratio: baris uji ekstrem tetap dievaluasi (n uji = 11, tidak tersaring)
    feat = pd.concat([latih, uji_ekstrem.assign(roe=40.0, roe_next=38.0)] +
                     [latih[latih.quarter == "2026Q1"].assign(quarter="2026Q2")], ignore_index=True)
    feat["roe_chg1"] = 0.0
    feat["roe_gap"] = 0.0
    res = T.train_ratio(feat, "roe")
    assert res["test_quarter"] == "2026Q2"
    assert res["eval"]["persistence"]["n"] == 11


def test_pipeline_tunggal_bertahap(tmp_path):
    """Urutan pl_tcba7: Bronze -> Silver -> Gold -> (model dari 'Azure ML') -> Scoring harian."""
    import io
    import joblib
    lk = Lake(mode="local", root=str(tmp_path))
    b = sector.stage_bronze(lk)
    assert b["status"] == "ok" and b["bronze_files"] > 0
    assert lk.read_json("bronze", sector.MANIFEST)["stamp"] == b["stamp"]
    s = sector.stage_silver(lk)
    assert s["status"] == "ok" and s["rows_fundamentals"] > 0
    g = sector.stage_gold(lk)
    assert g["status"] == "ok" and g["emiten"] == len(C.FUND_TICKERS)
    # tanpa model -> scoring dilewati (bukan gagal)
    assert sector.stage_score(lk)["status"] == "skipped"
    # simulasikan keluaran job Azure ML (model.pkl di Gold), lalu scoring harian memakai model itu
    sector._aml_paths()
    import train_sector
    feat = lk.read_parquet("gold", "sector/features/features.parquet")
    res = train_sector.run(feat, "uji")
    buf = io.BytesIO(); joblib.dump(res["bundle"], buf)
    lk.write_bytes("gold", "sector/ml/model.pkl", buf.getvalue())
    lk.write_json("gold", "sector/ml/metrics.json", res["metrics"])
    sc = sector.stage_score(lk)
    assert sc["status"] == "ok" and sc["rows"] > 0 and sc["model_run"] == res["bundle"]["run_id"]
    pred = lk.read_parquet("gold", "sector/ml/predictions.parquet")
    assert set(pred["ratio"]) == set(C.RATIOS) and (pred["scored_by"] == "pipeline_harian").all()


def test_scoring_muat_pickle_dari_skrip_aml(tmp_path):
    """model.pkl dari job Azure ML berisi kelas __main__.MeanRevert (skrip dijalankan langsung) -> tetap bisa dimuat."""
    import io
    import subprocess
    import textwrap
    lk = Lake(mode="local", root=str(tmp_path))
    sector.stage_bronze(lk); sector.stage_silver(lk); sector.stage_gold(lk)
    feat = os.path.join(str(tmp_path), "gold", "sector", "features")
    out = os.path.join(str(tmp_path), "gold", "sector", "ml")
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "aml", "src", "train_sector.py")
    subprocess.run([sys.executable, src, "--features", feat, "--out", out, "--trigger", "uji"], check=True,
                   capture_output=True)
    sc = sector.stage_score(lk)
    assert sc["status"] == "ok" and sc["rows"] > 0


def test_job_status_dari_metrics(tmp_path, monkeypatch):
    lk = Lake(mode="local", root=str(tmp_path))
    monkeypatch.setattr(sector, "Lake", lambda: lk)
    assert sector.job_status("job_a")["done"] is False
    lk.write_json("gold", "sector/ml/metrics.json", {"run_id": "job_b"})
    assert sector.job_status("job_a")["done"] is False
    lk.write_json("gold", "sector/ml/metrics.json", {"run_id": "job_a", "trained_at": "x"})
    assert sector.job_status("job_a")["done"] is True


def test_versi_model_champion_challenger(tmp_path):
    """Versi baru jadi production hanya bila skornya >= production; log pipeline tercatat."""
    lk = Lake(mode="local", root=str(tmp_path))
    lk.write_bytes("gold", "sector/ml/model.pkl", b"x")
    mk = lambda run, imp: {"run_id": run, "trained_at": "t", "ratios": {"roe": {"best": "ridge", "improvement_vs_persistence": imp}}}  # noqa: E731
    lk.write_json("gold", "sector/ml/metrics.json", mk("job_a", 0.20))
    r1 = sector.register_model(lk)
    assert r1["version"] == 1 and r1["promoted"] and r1["production"] == 1
    assert sector.register_model(lk)["note"] == "versi sudah terdaftar"          # idempoten (run harian)
    lk.write_json("gold", "sector/ml/metrics.json", mk("job_b", 0.10))           # lebih buruk
    r2 = sector.register_model(lk)
    assert r2["version"] == 2 and not r2["promoted"] and r2["production"] == 1
    lk.write_json("gold", "sector/ml/metrics.json", mk("job_c", 0.30))           # lebih baik
    r3 = sector.register_model(lk)
    assert r3["version"] == 3 and r3["promoted"] and r3["production"] == 3
    reg = sector.model_registry(lk)[1]
    assert [v["status"] for v in reg["versions"]] == ["arsip", "kandidat (tidak lebih baik)", "production"]
    log = sector.pipeline_log(lk)[1]["rows"]
    assert len(log) >= 3 and log[0]["stage"] == "4d_versi_model"


def test_login_token(monkeypatch):
    from tcba import auth
    monkeypatch.setenv("AUTH_SECRET", "rahasia-uji-0123456789")
    monkeypatch.setenv("DASHBOARD_USERS", json.dumps({"dosen": {"salt": "s1", "hash": auth.hash_password("benar", "s1")}}))
    monkeypatch.setattr(auth.time, "sleep", lambda s: None)
    assert auth.login("dosen", "salah")[0] == 401
    st, out = auth.login("Dosen", "benar")
    assert st == 200 and auth.verify(out["token"]) == "dosen"
    assert auth.require({"Authorization": "Bearer " + out["token"]}) == "dosen"
    assert auth.require({}) is None and auth.verify(out["token"] + "x") is None


def test_merge_fundamentals_tidak_menghapus_nilai_lama(tmp_path):
    """Yahoo kadang mengirim laporan tanpa revenue/EBITDA: nilai lama tidak boleh terhapus."""
    import pandas as pd
    from tcba import sector
    from tcba.lake import Lake
    lake = Lake(mode="local", root=str(tmp_path))
    old = pd.DataFrame([{"ticker": "TLKM", "quarter": "2026Q2", "revenue": 100.0, "net_income": 10.0}])
    sector._merge(lake, "sector/fundamentals.parquet", old, ["ticker", "quarter"], coalesce=True)
    new = pd.DataFrame([{"ticker": "TLKM", "quarter": "2026Q2", "revenue": None, "net_income": 12.0}])
    df = sector._merge(lake, "sector/fundamentals.parquet", new, ["ticker", "quarter"], coalesce=True)
    assert len(df) == 1 and df.revenue.iloc[0] == 100.0 and df.net_income.iloc[0] == 12.0
    assert sector.model_score({"ratios": {"roe": {"improvement_vs_persistence": 0.6}}}) == 0.1
