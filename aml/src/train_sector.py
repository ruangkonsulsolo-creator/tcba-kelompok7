"""Training model SEKTOR (20 emiten telekomunikasi, 6 rasio) — dijalankan sebagai command job Azure ML.

Input : folder Gold `sector/features/` berisi features.parquet (satu baris = emiten x kuartal) dari Function
        ingest_sector. Kolom target: <rasio>_next (nilai rasio kuartal berikutnya).
Output: folder Gold `sector/ml/`: predictions.parquet, backtest.parquet, metrics.json, model.pkl,
        history/predictions_history.parquet (riwayat semua prediksi untuk diuji saat laporan terbit).

Untuk tiap rasio dibandingkan 3 kandidat secara jujur (uji maju-bertahap: latih s.d. kuartal t-1, uji kuartal t):
  persistence  : kuartal depan = kuartal ini (baseline wajib)
  mean_revert  : rasio bergerak sebagian ke rata-rata historis emitennya (1 parameter dilatih)
  ridge_panel  : regresi Ridge atas PERUBAHAN rasio dengan fitur fundamental, pasar, dan data stream global
                 (IHSG, Nasdaq 100, VIX, emas, minyak, USD/IDR, DXY, ETF pertahanan, tembaga)
Model dengan MAE uji terkecil dipakai, lalu dilatih ulang dengan semua data dan memprediksi kuartal berikutnya.
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import math
import os

import joblib
import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

RATIOS = ["roe", "roa", "npm", "ebitda_m", "opm", "der"]
GOOD = {"der": -1}
MARKET = ["ret_q", "vol_q", "rel_ihsg", "rev_qoq"]
STREAMQ = ["ihsg_ret", "ndx_ret", "vix_avg", "gold_ret", "oil_ret", "usdidr_ret", "dxy_ret", "defense_ret", "copper_ret"]
MODEL_VERSION = "sektor-v1"


def feature_cols(r: str, cols) -> list[str]:
    own = [r, f"{r}_chg1", f"{r}_gap"]
    return [c for c in own + MARKET + STREAMQ if c in cols]


def _ncdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


class MeanRevert:
    """y_next = y + k * (rata-rata historis emiten - y); k dicari dengan kuadrat terkecil, dibatasi 0..1."""

    def fit(self, y, gap, target):
        x = -np.asarray(gap, float)            # gap = y - mean  ->  mean - y = -gap
        d = np.asarray(target, float) - np.asarray(y, float)
        m = np.isfinite(x) & np.isfinite(d)
        self.k = float(np.clip((x[m] @ d[m]) / max(x[m] @ x[m], 1e-9), 0, 1)) if m.sum() >= 3 else 0.0
        return self

    def predict(self, y, gap):
        g = np.nan_to_num(np.asarray(gap, float))
        return np.asarray(y, float) - self.k * g


def _ridge() -> Pipeline:
    return Pipeline([("imp", SimpleImputer(strategy="median")), ("sc", StandardScaler()), ("m", Ridge(alpha=10.0))])


def _fit(name: str, tr: pd.DataFrame, r: str, X: list[str]):
    if name == "persistence":
        return None
    if name == "mean_revert":
        return MeanRevert().fit(tr[r], tr[f"{r}_gap"], tr[f"{r}_next"])
    m = _ridge()
    m.fit(tr[X], tr[f"{r}_next"] - tr[r])
    return m


def _pred(name: str, model, df: pd.DataFrame, r: str, X: list[str]) -> np.ndarray:
    y = df[r].to_numpy(float)
    if name == "persistence":
        return y
    if name == "mean_revert":
        return model.predict(y, df[f"{r}_gap"])
    return y + model.predict(df[X])


def _direction(delta: float, thr: float, good: int) -> str:
    if delta is None or not np.isfinite(delta) or abs(delta) <= thr:
        return "stabil"
    up = delta > 0
    return "naik" if up else "turun"


def trim_outliers(ref: pd.DataFrame, df: pd.DataFrame, r: str) -> pd.DataFrame:
    """Buang baris `df` yang rasionya ekstrem (mis. ekuitas hampir nol) agar tidak merusak model panel.

    Batas dihitung dari `ref` saja. Saat evaluasi, `ref` = data latih, sehingga kuartal uji tidak ikut
    menentukan batas dan data uji sendiri tidak disaring (evaluasi jujur, tanpa kebocoran).
    """
    if len(ref) < 8:
        return df
    lo, hi = ref[r].quantile([0.02, 0.98])
    span = hi - lo
    return df[df[r].between(lo - span, hi + span)]


def train_ratio(feat: pd.DataFrame, r: str) -> dict:
    cols = feature_cols(r, feat.columns)
    lab = feat[feat[r].notna() & feat[f"{r}_next"].notna()].copy()
    lab = lab[np.isfinite(lab[r]) & np.isfinite(lab[f"{r}_next"])]
    quarters = sorted(lab["quarter"].unique())
    res = {"ratio": r, "n_train_rows": int(len(lab)), "quarters": [str(q) for q in quarters], "features": cols}
    if len(lab) < 6 or len(quarters) < 2:
        lab = trim_outliers(lab, lab, r)
        res.update(best="persistence", note="data latih terlalu sedikit -> persistence")
        thr = float(lab[f"{r}_next"].sub(lab[r]).abs().quantile(1 / 3)) if len(lab) else 0.0
        res["thr"] = thr
        res["resid_sd"] = float(lab[f"{r}_next"].sub(lab[r]).std() or 1.0) if len(lab) > 1 else 1.0
        res["models"] = {"persistence": None}
        return res
    test_q = quarters[-1]
    tr, te = lab[lab["quarter"] < test_q], lab[lab["quarter"] == test_q]
    tr = trim_outliers(tr, tr, r)          # batas dari data latih saja; data uji tidak disaring
    thr =float((tr[f"{r}_next"] - tr[r]).abs().quantile(1 / 3)) if len(tr) else 0.0
    evals, backtest = {}, []
    for name in ("persistence", "mean_revert", "ridge_panel"):
        if name != "persistence" and len(tr) < 5:
            continue
        mdl = _fit(name, tr, r, cols)
        p = _pred(name, mdl, te, r, cols)
        err = te[f"{r}_next"].to_numpy(float) - p
        d_true = [_direction(a - b, thr, 1) for a, b in zip(te[f"{r}_next"], te[r])]
        d_pred = [_direction(a - b, thr, 1) for a, b in zip(p, te[r])]
        evals[name] = {"mae": float(np.nanmean(np.abs(err))), "dir_acc": float(np.mean([a == b for a, b in zip(d_true, d_pred)])),
                       "n": int(len(te))}
        for t, q, cur, act, pr, dt_, dp in zip(te["ticker"], te["quarter"], te[r], te[f"{r}_next"], p, d_true, d_pred):
            backtest.append({"ratio": r, "model": name, "ticker": t, "base_quarter": str(q), "current": float(cur),
                             "actual": float(act), "predicted": float(pr), "dir_actual": dt_, "dir_pred": dp})
    best = min(evals, key=lambda k: evals[k]["mae"])
    # refit semua kandidat dengan seluruh data berlabel (yang terbaik dipakai untuk prediksi).
    # Di sini tidak ada evaluasi lagi, jadi batas outlier boleh dihitung dari semua data berlabel.
    lab = trim_outliers(lab, lab, r)
    models = {n: _fit(n, lab, r, cols) for n in evals}
    p_all = _pred(best, models[best], lab, r, cols)
    resid = lab[f"{r}_next"].to_numpy(float) - p_all
    drivers = []
    if best == "ridge_panel":
        coef = models[best].named_steps["m"].coef_
        drivers = sorted(({"fitur": c, "koef_std": float(v)} for c, v in zip(cols, coef)), key=lambda d: -abs(d["koef_std"]))[:8]
    res.update(best=best, test_quarter=str(test_q), eval=evals, thr=thr, resid_sd=float(np.nanstd(resid) or 1.0),
               models=models, backtest=backtest, drivers=drivers,
               improvement_vs_persistence=(1 - evals[best]["mae"] / evals["persistence"]["mae"]) if evals["persistence"]["mae"] else None)
    return res


def predict_latest(feat: pd.DataFrame, results: dict) -> pd.DataFrame:
    """Prediksi kuartal berikutnya dari baris terbaru tiap emiten."""
    last = feat.sort_values("quarter").groupby("ticker").tail(1)
    rows = []
    for r, res in results.items():
        if r not in last:
            continue
        best, mdl = res["best"], res["models"].get(res["best"])
        cols = res["features"]
        ok = last[last[r].notna() & np.isfinite(last[r])]
        if ok.empty:
            continue
        p = _pred(best, mdl, ok, r, cols)
        sd, thr = max(res.get("resid_sd", 1.0), 1e-6), res.get("thr", 0.0)
        for t, q, cur, pr in zip(ok["ticker"], ok["quarter"], ok[r], p):
            d = float(pr - cur)
            p_up = 1 - _ncdf((thr - d) / sd)
            p_dn = _ncdf((-thr - d) / sd)
            rows.append({"ticker": t, "ratio": r, "base_quarter": str(q), "predicted_quarter": _next_q(str(q)),
                         "current": float(cur), "predicted": float(pr), "delta": d,
                         "lo80": float(pr - 1.2816 * sd), "hi80": float(pr + 1.2816 * sd),
                         "p_naik": float(p_up), "p_turun": float(p_dn), "p_stabil": float(max(0.0, 1 - p_up - p_dn)),
                         "direction": _direction(d, thr, 1), "good_dir": GOOD.get(r, 1), "model": best})
    return pd.DataFrame(rows)


def _next_q(q: str) -> str:
    y, n = int(q[:4]), int(q[-1])
    return f"{y + (n == 4)}Q{1 if n == 4 else n + 1}"


def load_features(folder: str) -> pd.DataFrame:
    files = sorted(glob.glob(os.path.join(folder, "**", "*.parquet"), recursive=True))
    if not files:
        raise FileNotFoundError(f"Tidak ada parquet di {folder}")
    return pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)


def run(feat: pd.DataFrame, trigger: str = "manual") -> dict:
    feat = feat.copy()
    feat["quarter"] = feat["quarter"].astype(str)
    results = {r: train_ratio(feat, r) for r in RATIOS if r in feat}
    pred = predict_latest(feat, results)
    now = dt.datetime.utcnow().replace(microsecond=0).isoformat() + "Z"
    run_id = os.getenv("AZUREML_RUN_ID") or os.getenv("MLFLOW_RUN_ID") or f"local-{dt.datetime.utcnow():%Y%m%d%H%M%S}"
    pred["run_id"], pred["generated_at"] = run_id, now
    bt = pd.DataFrame([b for res in results.values() for b in res.get("backtest", [])])
    metrics = {"model_version": MODEL_VERSION, "run_id": run_id, "trained_at": now, "trigger": trigger,
               "n_emiten": int(feat["ticker"].nunique()), "n_rows": int(len(feat)),
               "quarters": sorted(feat["quarter"].unique().tolist()),
               "ratios": {r: {k: v for k, v in res.items() if k not in ("models", "backtest")} for r, res in results.items()}}
    bundle = {"version": MODEL_VERSION, "run_id": run_id, "results": {r: {k: v for k, v in res.items() if k != "backtest"}
                                                                       for r, res in results.items()}}
    return {"pred": pred, "backtest": bt, "metrics": metrics, "bundle": bundle}


def write_outputs(res: dict, out: str) -> None:
    os.makedirs(os.path.join(out, "history"), exist_ok=True)
    res["pred"].to_parquet(os.path.join(out, "predictions.parquet"), index=False)
    if len(res["backtest"]):
        res["backtest"].to_parquet(os.path.join(out, "backtest.parquet"), index=False)
    json.dump(res["metrics"], open(os.path.join(out, "metrics.json"), "w"), indent=2, default=str)
    joblib.dump(res["bundle"], os.path.join(out, "model.pkl"))
    hp = os.path.join(out, "history", "predictions_history.parquet")
    hist = pd.read_parquet(hp) if os.path.exists(hp) else pd.DataFrame()
    pd.concat([hist, res["pred"]], ignore_index=True).to_parquet(hp, index=False)


class SektorModel:
    """Pembungkus MLflow pyfunc: memuat bundle model sektor (6 rasio) dan memprediksi kuartal berikutnya."""

    def load_context(self, context):
        self.bundle = joblib.load(context.artifacts["bundle"])

    def predict(self, context, model_input):
        return predict_latest(model_input, self.bundle["results"])


def register_aml(res: dict, trigger: str) -> dict | None:
    """Catat metrik ke MLflow dan daftarkan model ke Azure ML Model Registry ('tcba7-sektor', versi otomatis naik).

    Best-effort: bila MLflow tidak tersedia (mis. dijalankan lokal), dilewati tanpa menggagalkan job.
    """
    try:
        import tempfile

        import mlflow
        import mlflow.pyfunc
        if not os.getenv("MLFLOW_TRACKING_URI"):
            return None

        class _Py(mlflow.pyfunc.PythonModel, SektorModel):
            pass

        for r, m in res["metrics"]["ratios"].items():
            ev = (m.get("eval") or {}).get(m.get("best"), {})
            if ev.get("mae") is not None:
                mlflow.log_metric(f"mae_{r}", float(ev["mae"]))
            if m.get("improvement_vs_persistence") is not None:
                mlflow.log_metric(f"perbaikan_{r}", float(m["improvement_vs_persistence"]))
        mlflow.log_params({"trigger": trigger, "n_emiten": res["metrics"]["n_emiten"],
                           "kuartal": ",".join(res["metrics"]["quarters"][-3:])})
        d = tempfile.mkdtemp()
        bp = os.path.join(d, "model.pkl")
        joblib.dump(res["bundle"], bp)
        info = mlflow.pyfunc.log_model("model_sektor", python_model=_Py(), artifacts={"bundle": bp},
                                       registered_model_name="tcba7-sektor")
        ver = getattr(info, "registered_model_version", None)
        print("[aml registry] tcba7-sektor versi", ver)
        return {"name": "tcba7-sektor", "version": str(ver) if ver is not None else None}
    except Exception as e:  # noqa: BLE001
        print("[aml registry] dilewati:", e)
        return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--features", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--trigger", default="manual")
    a = ap.parse_args()
    res = run(load_features(a.features), a.trigger)
    res["metrics"]["aml_model"] = register_aml(res, a.trigger)
    write_outputs(res, a.out)
    for r, m in res["metrics"]["ratios"].items():
        print(r, m.get("best"), json.dumps(m.get("eval"), default=str))
    print("prediksi:", len(res["pred"]), "baris")


if __name__ == "__main__":
    main()
