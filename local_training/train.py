"""Training, evaluasi, dan prediksi model arah rasio profitabilitas."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.base import clone
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier, RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score, precision_recall_fscore_support
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from .gold import direction
from .tcba_model import ProjectionRule, RegDirection

LABELS = ["turun", "stabil", "naik"]


# ----------------------------------------------------------------------------- models
# Fitur ringkas: fundamental, efek basis, variabel eksternal, dan penanda kejadian khusus.
RINGKAS = ["roe_ttm", "roe_ttm_chg1", "roe_ttm_chg4", "npm_ttm_chg1", "rev_growth_yoy",
           "roe_q", "roe_q_drop", "base_gap", "ni_base_gap",
           "vol_q", "volume_chg", "ret_q", "usd_idr_chg", "bi_rate_chg", "sent_mean", "sent_n",
           "evt_merger", "evt_akuntansi"]


def _pre(features: list[str], scale: bool):
    num = [("imp", SimpleImputer(strategy="median", keep_empty_features=True))] + ([("sc", StandardScaler())] if scale else [])
    return ColumnTransformer([("num", Pipeline(num), features),
                              ("cat", OneHotEncoder(handle_unknown="ignore"), ["ticker"])])


# Fitur "inti": efek basis TTM (korelasi ±0,7 dengan perubahan ROE kuartal depan pada data asli) + kejadian khusus.
INTI = ["base_gap", "ni_base_gap", "roe_q", "roe_q_drop", "roe_ttm_chg1"]
INTI_EVENT = INTI + ["evt_merger", "evt_akuntansi"]
# Fitur "proyeksi": proyeksi mekanis ROE TTM kuartal depan (point-in-time) + tren fundamental.
PROYEKSI = ["roe_proj_delta", "roe_ttm_chg1", "roe_ttm_chg4", "npm_ttm_chg1", "rev_growth_yoy"]


def make_candidates(all_features: list[str], thr: float, horizon: int = 1, target: str = "roe_ttm") -> dict:
    """Kandidat = (algoritma) × (set fitur). 'clf' = klasifikasi langsung, 'reg' = regresi Δ lalu jadi arah."""
    sets = {"lengkap": all_features, "ringkas": [f for f in RINGKAS if f in all_features] or all_features}
    if horizon == 4:
        annual = [f for f in ("roe_ttm", "roe_ttm_chg4", "roa_ttm_chg4", "npm_ttm_chg4", "rev_growth_yoy")
                  if f in all_features]
        if annual:
            sets["tren_tahunan"] = annual
    for name, lst in (("inti", INTI), ("inti_event", INTI_EVENT)):
        # Efek basis adalah mekanisme 1 kuartal (kuartal yang keluar dari jendela TTM); tidak relevan untuk 4 kuartal.
        if horizon == 1 and all(f in all_features for f in INTI):
            sets[name] = [f for f in lst if f in all_features]
    out = {}
    for sname, feats in sets.items():
        out[f"logistic_regression|{sname}"] = ("clf", feats, Pipeline([("pre", _pre(feats, True)), ("clf", LogisticRegression(
            C=0.3, max_iter=3000, class_weight="balanced"))]))
        out[f"random_forest|{sname}"] = ("clf", feats, Pipeline([("pre", _pre(feats, False)), ("clf", RandomForestClassifier(
            n_estimators=200, max_depth=3, min_samples_leaf=4, class_weight="balanced_subsample", random_state=42))]))
        out[f"hist_gradient_boosting|{sname}"] = ("clf", feats, Pipeline([("pre", _pre(feats, False)), ("clf", HistGradientBoostingClassifier(
            max_depth=2, learning_rate=0.05, max_iter=120, l2_regularization=2.0, class_weight="balanced", random_state=42))]))
        out[f"ridge_regresi_arah|{sname}"] = ("reg", feats, RegDirection(
            Pipeline([("pre", _pre(feats, True)), ("reg", Ridge(alpha=5.0))]), thr=thr))
        out[f"rf_regresi_arah|{sname}"] = ("reg", feats, RegDirection(
            Pipeline([("pre", _pre(feats, False)), ("reg", RandomForestRegressor(
                n_estimators=200, max_depth=3, min_samples_leaf=4, random_state=42))]), thr=thr))
    # Proyeksi mekanis: mekanisme 1 kuartal & khusus ROE (pembaginya ekuitas).
    if horizon == 1 and target == "roe_ttm" and "roe_proj_delta" in all_features:
        out["proyeksi_mekanis|roe_proj_delta"] = ("reg", ["roe_proj_delta"], ProjectionRule(thr=thr))
        feats = [f for f in PROYEKSI if f in all_features]
        out["logistic_regression|proyeksi"] = ("clf", feats, Pipeline([("pre", _pre(feats, True)), ("clf", LogisticRegression(
            C=1.0, max_iter=3000, class_weight="balanced"))]))
    return out


def macro_f1(y, p) -> float:
    return float(f1_score(y, p, labels=LABELS, average="macro", zero_division=0))


def persistence_pred(df: pd.DataFrame, thr: float, target: str, horizon: int = 1) -> list[str]:
    """Baseline naif: arah ke depan = arah perubahan terakhir (1 kuartal, atau 4 kuartal untuk horizon tahun)."""
    chg = df[f"{target}_chg{4 if horizon == 4 else 1}"]
    return ["naik" if c > thr else "turun" if c < -thr else "stabil" for c in chg.fillna(0)]


def _fit(kind, feats, est, d: pd.DataFrame):
    cols = feats + ["ticker"]
    y = d["target_delta"] if kind == "reg" else d["label"]
    return clone(est).fit(d[cols], y)


def walk_forward(lab: pd.DataFrame, kind, feats, est, eval_q: list[str]) -> pd.DataFrame:
    """Train each fold only on labels whose target quarter precedes the forecast origin."""
    rows = []
    cols = feats + ["ticker"]
    for q in eval_q:
        tr = lab[lab["predicted_quarter"] < q]
        te = lab[lab["quarter"] == q]
        if te.empty or tr["label"].nunique() < 2 or len(tr) < 12:
            continue
        m = _fit(kind, feats, est, tr)
        pr = m.predict_proba(te[cols])
        cls = list(m.classes_)
        r = te[["ticker", "quarter", "predicted_quarter", "label", "target_value", "target_next"]].copy()
        r["predicted"] = [cls[j] for j in pr.argmax(1)]
        r["majority"] = tr["label"].mode().iloc[0]
        for c in LABELS:
            r[f"proba_{c}"] = pr[:, cls.index(c)] if c in cls else 0.0
        rows.append(r)
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


# ----------------------------------------------------------------------------- horizons
HORIZONS = {1: {"pred_q": "predicted_quarter", "next": "target_next", "name": "kuartal depan"},
            4: {"pred_q": "predicted_quarter_4q", "next": "target_next4", "name": "tahun depan (4 kuartal)"}}


def run_horizon(df: pd.DataFrame, features: list[str], target: str, horizon: int,
                test_quarters: int, run_id: str, now: dt.datetime, trigger: str, *, stable_quantile=1 / 3) -> dict:
    """Pilih model terbaik lewat walk-forward (validasi) -> uji jujur pada kuartal terakhir -> refit -> prediksi."""
    h = HORIZONS[horizon]
    if test_quarters < 2 or not 0 < stable_quantile < 1:
        raise ValueError("Gunakan minimal dua kuartal uji dan kuantil stabil antara 0 dan 1.")
    df = df.copy()
    df["predicted_quarter"], df["target_next"] = df[h["pred_q"]], df[h["next"]]
    df["target_delta"] = df["target_next"] - df["target_value"]
    lab = df[np.isfinite(df["target_delta"])].sort_values(["period_end", "ticker"]).reset_index(drop=True)
    unl = df.sort_values("period_end").groupby("ticker").tail(1)
    quarters = sorted(lab["quarter"].unique())
    # Freeze the decision threshold using the initial train window, not validation or test.
    wf_q = [q for q in quarters if lab.loc[lab["predicted_quarter"] < q, "quarter"].nunique() >= 8]
    if len(wf_q) < horizon + 5:
        raise ValueError(f"Data t+{horizon} tidak cukup untuk train, validasi, dan uji.")
    n_test = min(test_quarters, max(2, len(wf_q) // 3))
    test_q = wf_q[-n_test:]
    val_end = pd.Period(test_q[0], freq="Q")
    val_q = [q for q in wf_q[:-n_test] if pd.Period(q, freq="Q") + horizon < val_end]
    if len(val_q) < 2:
        raise ValueError(f"Validasi t+{horizon} terlalu pendek setelah mengeluarkan target yang bertumpang tindih.")
    initial = lab["predicted_quarter"] < val_q[0]
    thr = round(float(lab.loc[initial, "target_delta"].abs().quantile(stable_quantile)), 4)
    lab["label"] = [direction(delta, thr) for delta in lab["target_delta"]]

    # ---- 1) seleksi kandidat pada kuartal validasi (walk-forward)
    cands = make_candidates(features, thr, horizon, target)
    val_scores, val_preds = {}, {}
    for name, (kind, feats, est) in cands.items():
        wf = walk_forward(lab, kind, feats, est, val_q)
        if wf.empty:
            raise ValueError(f"Tidak ada prediksi validasi t+{horizon}; periksa cakupan data dan kelas.")
        val_preds[name] = wf
        val_scores[name] = macro_f1(wf["label"], wf["predicted"]) if len(wf) else 0.0
    best_name = max(val_scores, key=lambda k: (round(val_scores[k], 3), -len(cands[k][1])))   # seri -> fitur lebih sedikit
    kind, feats, est = cands[best_name]
    old_name = "random_forest|lengkap"                                   # padanan model versi sebelumnya

    # ---- 2) uji jujur pada kuartal terakhir (walk-forward) untuk model terpilih + pembanding
    test = walk_forward(lab, kind, feats, est, test_q)
    if test.empty:
        raise ValueError(f"Tidak ada prediksi uji t+{horizon}.")
    old = walk_forward(lab, *cands[old_name], test_q) if old_name in cands else pd.DataFrame()
    allwf = pd.concat([val_preds[best_name], test], ignore_index=True)
    y, yp = test["label"], test["predicted"]
    p_, r_, f_, s_ = precision_recall_fscore_support(y, yp, labels=LABELS, zero_division=0)
    maj = test["majority"]
    pers = persistence_pred(lab.set_index(["ticker", "quarter"]).loc[list(zip(test["ticker"], test["quarter"]))]
                            .reset_index(), thr, target, horizon)
    test_metrics = {
        "accuracy": float(accuracy_score(y, yp)), "macro_f1": macro_f1(y, yp), "n": int(len(test)),
        "per_class": {lbl: {"precision": float(p_[i]), "recall": float(r_[i]), "f1": float(f_[i]), "support": int(s_[i])}
                      for i, lbl in enumerate(LABELS)},
        "confusion_matrix": {"labels": LABELS, "matrix": confusion_matrix(y, yp, labels=LABELS).tolist()},
    }
    baselines = {"majority": {"accuracy": float(accuracy_score(y, maj)), "macro_f1": macro_f1(y, maj)},
                 "persistence": {"accuracy": float(accuracy_score(y, pers)), "macro_f1": macro_f1(y, pers)},
                 "model_lama": ({"accuracy": float(accuracy_score(old["label"], old["predicted"])),
                                 "macro_f1": macro_f1(old["label"], old["predicted"])} if len(old) else None)}
    walk = {"n_prediksi": int(len(allwf)), "kuartal": [str(wf_q[0]), str(wf_q[-1])],
            "accuracy": float(accuracy_score(allwf["label"], allwf["predicted"])) if len(allwf) else None,
            "macro_f1": macro_f1(allwf["label"], allwf["predicted"]) if len(allwf) else None}

    # ---- 3) refit pada SEMUA data berlabel, prediksi kuartal berikutnya
    final = _fit(kind, feats, est, lab)
    cols = feats + ["ticker"]
    pre_test = lab[lab["predicted_quarter"] < test_q[0]]
    evaluated = val_preds[best_name]["quarter"].min()
    imp_model = _fit(kind, feats, est, lab[lab["predicted_quarter"] < evaluated])
    ev = lab[lab["quarter"].isin(val_q) & (lab["quarter"] >= evaluated)]
    pi = permutation_importance(imp_model, ev[cols], ev["label"], n_repeats=10, random_state=0,
                                scoring=lambda model, x, y: macro_f1(y, model.predict(x)))
    fi = pd.DataFrame({"feature": cols, "importance": pi.importances_mean, "std": pi.importances_std}) \
        .sort_values("importance", ascending=False)

    backtest = test.rename(columns={"label": "actual"})
    backtest["correct"] = backtest["actual"] == backtest["predicted"]
    pred = unl[["ticker", "quarter", "predicted_quarter", "target_value"]].rename(
        columns={"quarter": "base_quarter", "target_value": "current_value"}).copy()
    if len(unl):
        pr = final.predict_proba(unl[cols])
        cls = list(final.classes_)
        pred["prediction"] = [cls[j] for j in pr.argmax(1)]
        for c in LABELS:
            pred[f"proba_{c}"] = pr[:, cls.index(c)] if c in cls else 0.0
        pred["confidence"] = pr.max(1)
        if kind == "reg":
            pred["predicted_delta"] = final.predict_delta(unl[cols])
    pred["target_ratio"], pred["model_name"], pred["run_id"] = target, best_name, run_id
    pred["generated_at"], pred["horizon"] = now.isoformat(), horizon

    metrics = {"run_id": run_id, "trained_at": now.isoformat(), "trigger": trigger, "best_model": best_name,
               "jenis_model": "regresi→arah" if kind == "reg" else "klasifikasi", "n_fitur": len(feats),
               "fitur": feats, "horizon": horizon, "horizon_name": h["name"],
               "target_ratio": target, "stable_threshold_pp": thr, "stable_quantile": stable_quantile,
               "threshold_train_rows": int(initial.sum()), "label_counts": lab["label"].value_counts().to_dict(),
               "n_rows_labeled": len(lab), "n_train": int(len(pre_test)), "n_test": int(len(test)),
               "test_quarters": test_q, "validation_quarters": val_q,
               "data_max_quarter": str(df["quarter"].max()), "cv_macro_f1": val_scores, "test": test_metrics,
               "walk_forward": walk, "baselines": baselines, "sklearn_version": sklearn.__version__}
    bundle = {"model": final, "features": feats, "classes": list(final.classes_), "model_name": best_name,
              "run_id": run_id, "trained_at": now.isoformat(), "horizon": horizon}
    return {"pred": pred, "backtest": backtest, "fi": fi, "metrics": metrics, "bundle": bundle,
            "n_lab": len(lab), "cv_best": val_scores[best_name]}


def write_outputs(res: dict, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    res["pred"].to_parquet(folder / "predictions.parquet", index=False)
    res["backtest"].to_parquet(folder / "backtest.parquet", index=False)
    res["fi"].to_parquet(folder / "feature_importance.parquet", index=False)
    with (folder / "metrics.json").open("w", encoding="utf-8") as f:
        json.dump(res["metrics"], f, indent=2, default=str)
    joblib.dump(res["bundle"], folder / "model.pkl")
