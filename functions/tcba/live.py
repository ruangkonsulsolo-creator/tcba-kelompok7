"""Inferensi real-time (nowcast) — dipakai endpoint GET /api/predict_live.

Prediksi batch (/api/predictions) dihitung sekali per retrain dari tabel Gold kuartalan.
Endpoint ini menghitung ulang fitur pasar, makro, dan sentimen SAAT DIPANGGIL dari data Silver terbaru
(jendela bergulir 90 hari s.d. data terakhir), menggabungkannya dengan rasio fundamental dari laporan
keuangan terakhir di Gold, lalu langsung menjalankan model hasil retrain terakhir.

Definisi fitur jendela 90 hari dibuat setara dengan fitur kuartalan di gold.py:
  ret_q        = return harga 90 hari (%)              vol_q        = volatilitas tahunan log-return (%)
  volume_chg   = perubahan rata-rata volume vs 90 hari sebelumnya (%)
  ret_jkse     = return IHSG 90 hari (%)               excess_ret_q = ret_q - ret_jkse
  usd_idr_avg  = rata-rata kurs 90 hari                usd_idr_chg  = perubahan vs 90 hari sebelumnya (%)
  bi_rate      = BI-Rate terakhir                      bi_rate_chg  = selisih vs 90 hari sebelumnya (pp)
  inflation_yoy= rata-rata inflasi 90 hari (fallback: nilai terakhir)
  sent_*       = sentimen berita 90 hari terakhir

Parameter query opsional dengan nama fitur (mis. ?bi_rate=6.5&sent_mean=-0.3) dipakai untuk SIMULASI
"what-if": nilainya menimpa fitur hasil hitungan sebelum prediksi. Endpoint tetap read-only.
"""
from __future__ import annotations

import io
import os
import time

import numpy as np
import pandas as pd

from . import config
from .lake import Lake

G, S = config.GOLD, config.SILVER
ML = "ml/latest"
WINDOW_DAYS = 90
DATA_TTL_SECONDS = 120          # data Silver di-cache singkat agar panggilan beruntun tetap cepat

MARKET_FEATURES = ("ret_q", "vol_q", "volume_chg", "excess_ret_q", "ret_jkse")
MACRO_FEATURES = ("usd_idr_avg", "usd_idr_chg", "bi_rate", "bi_rate_chg", "inflation_yoy")
NEWS_FEATURES = ("sent_mean", "sent_n", "sent_neg_share", "has_news")
LIVE_FEATURES = MARKET_FEATURES + MACRO_FEATURES + NEWS_FEATURES

_MODEL: dict = {}
_DATA: dict = {}


def _utcnow() -> pd.Timestamp:
    return pd.Timestamp.now(tz="UTC").tz_localize(None)


# ----------------------------------------------------------------------------- cache
def _model_paths() -> None:
    """model.pkl bisa memuat kelas RegDirection dari aml/src/tcba_model.py (di Azure: functions/aml_src)."""
    import os
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (os.path.join(here, "..", "aml_src"), os.path.join(here, "..", "..", "aml", "src")):
        p = os.path.normpath(p)
        if os.path.isdir(p) and p not in sys.path:
            sys.path.append(p)


def model_dir(horizon: int = 1, variant: str = "kuartal") -> str:
    """kuartal = ml/latest, tahunan = ml/latest/h4, realtime = ml/latest/realtime (model yang memakai data harian)."""
    if variant == "realtime":
        return f"{ML}/realtime"
    return ML if horizon == 1 else f"{ML}/h4"


def variant_of(q: dict | None) -> str:
    return "realtime" if str((q or {}).get("model", "")).strip().lower() == "realtime" else "kuartal"


def load_model(lake: Lake, horizon: int = 1, variant: str = "kuartal") -> dict | None:
    """Model di-cache per (horizon, varian, run_id): setelah retrain, panggilan berikutnya otomatis memakai model baru."""
    import joblib
    _model_paths()
    d = model_dir(horizon, variant)
    if not lake.exists(G, f"{d}/model.pkl"):
        return None
    run_id = "latest"
    if lake.exists(G, f"{d}/metrics.json"):
        run_id = str(lake.read_json(G, f"{d}/metrics.json").get("run_id") or "latest")
    key = (1 if variant == "realtime" else horizon, variant)
    hit = _MODEL.get(key)
    if not hit or hit["run_id"] != run_id:
        _MODEL[key] = {"run_id": run_id, "bundle": joblib.load(io.BytesIO(lake.read_bytes(G, f"{d}/model.pkl")))}
    return _MODEL[key]["bundle"]


def _cached(lake: Lake, container: str, path: str) -> pd.DataFrame:
    key = (container, path)
    hit = _DATA.get(key)
    if hit and time.time() - hit[0] < DATA_TTL_SECONDS:
        return hit[1]
    df = lake.read_parquet_or_empty(container, path)
    _DATA[key] = (time.time(), df)
    return df


# ----------------------------------------------------------------------------- fitur jendela 90 hari
def _ret(px: pd.DataFrame, end: pd.Timestamp, days: int = WINDOW_DAYS) -> float:
    """Return (%) dari penutupan terakhir <= (end - days) ke penutupan terakhir <= end."""
    s = px.set_index("date")["adj_close"].dropna().sort_index()
    s_end = s[s.index <= end]
    s_start = s[s.index <= end - pd.Timedelta(days=days)]
    if s_end.empty or s_start.empty:
        return np.nan
    return float((s_end.iloc[-1] / s_start.iloc[-1] - 1) * 100)


def market_window(prices: pd.DataFrame, ticker: str, as_of: pd.Timestamp | None = None) -> dict:
    out = {k: np.nan for k in MARKET_FEATURES}
    out["prices_as_of"] = None
    if prices.empty:
        return out
    p = prices.copy()
    p["date"] = pd.to_datetime(p["date"])
    if as_of is not None:
        p = p[p["date"] <= as_of]
    me = p[p["ticker"] == ticker].sort_values("date")
    if me.empty:
        return out
    end = me["date"].max()
    start, prev_start = end - pd.Timedelta(days=WINDOW_DAYS), end - pd.Timedelta(days=2 * WINDOW_DAYS)
    win = me[me["date"] > start]
    prev = me[(me["date"] > prev_start) & (me["date"] <= start)]
    logret = np.log(win["adj_close"]).diff()
    out["ret_q"] = _ret(me, end)
    out["vol_q"] = float(logret.std() * np.sqrt(252) * 100) if logret.notna().sum() > 2 else np.nan
    if len(prev) and prev["volume"].mean() > 0:
        out["volume_chg"] = float((win["volume"].mean() / prev["volume"].mean() - 1) * 100)
    idx = p[p["ticker"].isin(config.MARKET_INDEX)]
    out["ret_jkse"] = _ret(idx, end) if len(idx) else np.nan
    out["excess_ret_q"] = out["ret_q"] - out["ret_jkse"] if not np.isnan(out["ret_jkse"]) else np.nan
    out["prices_as_of"] = str(end.date())
    return out


def macro_window(fx: pd.DataFrame, bi: pd.DataFrame, infl: pd.DataFrame, as_of: pd.Timestamp | None = None) -> dict:
    out = {k: np.nan for k in MACRO_FEATURES}
    out["fx_as_of"] = None
    if as_of is not None:
        fx, bi, infl = (d[pd.to_datetime(d["date"]) <= as_of] if len(d) else d for d in (fx, bi, infl))
    if len(fx):
        f = fx.assign(date=pd.to_datetime(fx["date"])).sort_values("date")
        end = f["date"].max()
        start, prev_start = end - pd.Timedelta(days=WINDOW_DAYS), end - pd.Timedelta(days=2 * WINDOW_DAYS)
        cur = f[f["date"] > start]["usd_idr"].mean()
        prv = f[(f["date"] > prev_start) & (f["date"] <= start)]["usd_idr"].mean()
        out["usd_idr_avg"] = float(cur)
        out["usd_idr_chg"] = float((cur / prv - 1) * 100) if prv and not np.isnan(prv) else np.nan
        out["fx_as_of"] = str(end.date())
    now = (as_of if as_of is not None else _utcnow()).normalize()
    if len(bi):
        b = bi.assign(date=pd.to_datetime(bi["date"])).sort_values("date")
        out["bi_rate"] = float(b["bi_rate"].iloc[-1])
        before = b[b["date"] <= now - pd.Timedelta(days=WINDOW_DAYS)]
        out["bi_rate_chg"] = float(out["bi_rate"] - before["bi_rate"].iloc[-1]) if len(before) else 0.0
    if len(infl):
        i = infl.assign(date=pd.to_datetime(infl["date"])).sort_values("date")
        recent = i[i["date"] > now - pd.Timedelta(days=WINDOW_DAYS)]["inflation_yoy"]
        out["inflation_yoy"] = float(recent.mean()) if len(recent) else float(i["inflation_yoy"].iloc[-1])
    return out


def news_window(news: pd.DataFrame, ticker: str, as_of: pd.Timestamp | None = None) -> dict:
    out = {"sent_mean": 0.0, "sent_n": 0.0, "sent_neg_share": 0.0, "has_news": 0, "news_as_of": None}
    if news.empty or "method" not in news:
        return out
    n = news[(news["ticker"] == ticker) & news["method"].notna()].copy()
    if n.empty:
        return out
    n["published_utc"] = pd.to_datetime(n["published_utc"], utc=True, errors="coerce").dt.tz_localize(None)
    ref = _utcnow() if as_of is None else as_of + pd.Timedelta(days=1)
    n = n[n["published_utc"] < ref]
    if n.empty:
        return out
    end = n["published_utc"].max()
    w = n[n["published_utc"] > ref - pd.Timedelta(days=WINDOW_DAYS)]   # berita 90 hari terakhir dari SEKARANG
    if w.empty:
        return out
    out.update(sent_mean=float(w["score"].mean()), sent_n=float(len(w)),
               sent_neg_share=float((w["sentiment"] == "negative").mean()), has_news=1,
               news_as_of=str(end.date()))
    return out


# ----------------------------------------------------------------------------- endpoint
def _num(v):
    if v is None or (isinstance(v, float) and (np.isnan(v) or np.isinf(v))):
        return None
    return round(float(v), 4)


# ----------------------------------------------------------------------------- data real-time (langsung dari sumber)
_FRESH: dict = {}
LABELS = {"ret_q": "Return saham 90 hari", "vol_q": "Volatilitas saham", "volume_chg": "Perubahan volume",
          "excess_ret_q": "Return vs IHSG", "ret_jkse": "Return IHSG", "usd_idr_avg": "Kurs USD/IDR",
          "usd_idr_chg": "Perubahan kurs USD/IDR", "bi_rate": "BI-Rate", "bi_rate_chg": "Perubahan BI-Rate",
          "inflation_yoy": "Inflasi (YoY)", "sent_mean": "Sentimen berita emiten", "sent_n": "Jumlah berita",
          "sent_neg_share": "Porsi berita negatif", "has_news": "Ada berita"}


def _score_news(df: pd.DataFrame, cache: pd.DataFrame) -> pd.DataFrame:
    """Rapikan judul RSS seperti Silver; skor sentimen diambil dari cache Silver, judul baru dinilai leksikon."""
    from . import sentiment
    from .silver import _nid, _norm_title
    if df.empty:
        return df
    df = df.copy()
    df["title"] = df["title"].map(_norm_title)
    df = df[df["title"].str.len() > 15].copy()
    df["published_utc"] = pd.to_datetime(df["published_utc"], utc=True, errors="coerce")
    df = df.dropna(subset=["published_utc"])
    df["news_id"] = [_nid(t, x) for t, x in zip(df["ticker"], df["title"])]
    df = df.drop_duplicates("news_id")
    known = cache.set_index("news_id") if len(cache) and "news_id" in cache else pd.DataFrame()
    rows = []
    for _, r in df.iterrows():
        if len(known) and r["news_id"] in known.index and pd.notna(known.at[r["news_id"], "score"]):
            k = known.loc[r["news_id"]]
            sc = {c: k[c] for c in ("sentiment", "pos", "neu", "neg", "score", "method")}
        else:
            sc = sentiment.lexicon_score(r["title"])
        rows.append({**r.to_dict(), **sc})
    return pd.DataFrame(rows)


def fresh_frames(lake: Lake, save: bool = False) -> dict:
    """Ambil harga (Yahoo), kurs (Frankfurter), dan berita (Google News RSS) TERBARU langsung dari sumber, lalu
    gabungkan dengan riwayat di Silver. Di-cache REALTIME_TTL_SECONDS. save=True: respons mentah juga disimpan ke
    Bronze (dipakai pemicu terjadwal), sehingga Silver malam ikut memakainya."""
    import datetime as dt
    from concurrent.futures import ThreadPoolExecutor
    from . import config, sources
    hit = _FRESH.get("v")
    if hit and not save and time.time() - hit[0] < config.REALTIME_TTL_SECONDS:
        return hit[1]
    offline = os.getenv("TCBA_REALTIME_FETCH", "1") == "0"          # untuk tes/offline: pakai Silver saja
    today = pd.Timestamp.now(tz="Asia/Jakarta").date()
    start, end = today - dt.timedelta(days=150), today + dt.timedelta(days=1)
    stamp = pd.Timestamp.now(tz="Asia/Jakarta")
    day, ts = stamp.strftime("%Y-%m-%d"), stamp.strftime("%Y%m%dT%H%M%S")
    symbols = {k: v["yahoo"] for k, v in config.TICKERS.items()} | config.MARKET_INDEX
    jobs = {("px", t): (lambda s=s: sources.fetch_yahoo_chart(s, start, end)) for t, s in symbols.items()}
    jobs[("fx", "USDIDR")] = lambda: sources.fetch_frankfurter(start, today)
    for t, v in config.TICKERS.items():
        jobs[("news", t)] = (lambda q=v["news_query"]: sources.fetch_google_news_rss(q))
    jobs[("news", "MAKRO")] = lambda: sources.fetch_google_news_rss(config.MACRO_NEWS_QUERY)
    raw, status = {}, {}
    if offline:
        jobs = {}
        status = {"semua": "dimatikan (TCBA_REALTIME_FETCH=0)"}
    with ThreadPoolExecutor(max_workers=max(1, len(jobs))) as ex:
        futs = {k: ex.submit(f) for k, f in jobs.items()}
        for k, f in futs.items():
            try:
                raw[k] = f.result(timeout=25)
                status[f"{k[0]}:{k[1]}"] = "ok"
            except Exception as e:  # noqa: BLE001
                status[f"{k[0]}:{k[1]}"] = f"gagal: {str(e)[:80]}"
    if save:
        for (kind, t), b in raw.items():
            path = {"px": f"market/prices/symbol={symbols.get(t)}/ingest_date={day}/yahoo_chart_{ts}.json",
                    "fx": f"macro/fx_usdidr/ingest_date={day}/frankfurter_{ts}.json",
                    "news": (f"news/source=googlenews/ticker={t}/ingest_date={day}/rss_{ts}.xml" if t != "MAKRO"
                             else f"news_makro/source=googlenews/ingest_date={day}/rss_{ts}.xml")}[kind]
            try:
                lake.write_bytes(config.BRONZE, path, b, overwrite=False)
            except Exception:  # noqa: BLE001
                pass

    prices = _cached(lake, S, "market/prices_daily.parquet")
    fr = [sources.parse_yahoo_chart(b, t) for (k, t), b in raw.items() if k == "px"]
    fr = [f for f in fr if len(f)]
    if fr:
        new = pd.concat(fr, ignore_index=True)
        new["date"] = pd.to_datetime(new["date"])
        prices = (pd.concat([prices.assign(date=pd.to_datetime(prices["date"])), new], ignore_index=True)
                  if len(prices) else new).drop_duplicates(["ticker", "date"], keep="last")
    fx = _cached(lake, S, "macro/fx_usdidr_daily.parquet")
    if ("fx", "USDIDR") in raw:
        nf = sources.parse_frankfurter(raw[("fx", "USDIDR")])
        if len(nf):
            nf["date"] = pd.to_datetime(nf["date"])
            fx = (pd.concat([fx.assign(date=pd.to_datetime(fx["date"])), nf], ignore_index=True) if len(fx) else nf
                  ).drop_duplicates("date", keep="last").sort_values("date")
    cache = _cached(lake, S, "news/news_scored.parquet")
    nn = [sources.parse_rss(b, t) for (k, t), b in raw.items() if k == "news" and t != "MAKRO"]
    nn = _score_news(pd.concat(nn, ignore_index=True), cache) if any(len(x) for x in nn) else pd.DataFrame()
    news = cache
    if len(nn):
        news = pd.concat([cache, nn[[c for c in nn.columns if c in cache.columns or not len(cache)]]], ignore_index=True)
        news["published_utc"] = pd.to_datetime(news["published_utc"], utc=True, errors="coerce")
        news = news.drop_duplicates("news_id", keep="first")
    makro = pd.DataFrame()
    if ("news", "MAKRO") in raw:
        makro = _score_news(sources.parse_rss(raw[("news", "MAKRO")], "MAKRO"), pd.DataFrame())
    out = {"prices": prices, "fx": fx, "news": news, "makro": makro, "status": status,
           "fetched_at": stamp.strftime("%Y-%m-%d %H:%M:%S") + " WIB"}
    _FRESH["v"] = (time.time(), out)
    return out


def makro_summary(makro: pd.DataFrame, days: int = 7, top: int = 8) -> dict:
    if makro is None or makro.empty:
        return {"n": 0, "sent_mean": None, "headlines": []}
    m = makro[makro["published_utc"] > pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=days)]
    m = m.sort_values("published_utc", ascending=False)
    return {"n": int(len(m)), "days": days, "sent_mean": _num(m["score"].mean()) if len(m) else None,
            "neg_share": _num((m["sentiment"] == "negative").mean()) if len(m) else None,
            "headlines": [{"title": r["title"], "score": _num(r["score"]), "sentiment": r["sentiment"],
                           "published_utc": str(r["published_utc"])[:16], "source": r.get("source"), "url": r.get("url")}
                          for _, r in m.head(top).iterrows()]}


def _medians(lake: Lake, cols: list[str]) -> dict:
    f = _cached(lake, G, "features/features_quarterly.parquet")
    return {c: float(pd.to_numeric(f[c], errors="coerce").median()) for c in cols if c in f}


def predict_live(lake: Lake, q: dict | None = None, as_of: pd.Timestamp | None = None):
    t0 = time.perf_counter()
    q = q or {}
    from .api import horizon_of
    variant = variant_of(q)
    horizon = 1 if variant == "realtime" else horizon_of(q)
    bundle = load_model(lake, horizon, variant)
    if bundle is None:
        return 404, {"error": "Model belum tersedia. Jalankan retrain dulu.", "items": []}
    feats = _cached(lake, G, "features/features_quarterly.parquet")
    if feats.empty:
        return 404, {"error": "Fitur Gold belum tersedia.", "items": []}
    model, cols = bundle["model"], bundle["features"]

    sim = {}
    for k, v in q.items():
        if k in ("ticker", "horizon", "model", "fresh", "faktor"):
            continue
        if k in cols:
            try:
                sim[k] = float(v)
            except (TypeError, ValueError):
                pass

    fresh = as_of is None and (variant == "realtime" or str(q.get("fresh", "")) == "1")
    fr = fresh_frames(lake) if fresh else None
    prices = fr["prices"] if fr else _cached(lake, S, "market/prices_daily.parquet")
    macro = macro_window(fr["fx"] if fr else _cached(lake, S, "macro/fx_usdidr_daily.parquet"),
                         _cached(lake, S, "manual_clean/bi_rate.parquet"),
                         _cached(lake, S, "manual_clean/inflation.parquet"), as_of)
    news = fr["news"] if fr else _cached(lake, S, "news/news_scored.parquet")
    want_contrib = as_of is None and (variant == "realtime" or str(q.get("faktor", "")) == "1")
    med = _medians(lake, [c for c in cols if c in LIVE_FEATURES]) if want_contrib else {}

    latest = feats.sort_values("quarter").groupby("ticker").tail(1)
    want = str(q.get("ticker") or "").upper()
    if want:
        latest = latest[latest["ticker"] == want]
    cur_q = str(_utcnow().to_period("Q"))

    items = []
    for _, base in latest.sort_values("ticker").iterrows():
        tic = base["ticker"]
        mk, nw = market_window(prices, tic, as_of), news_window(news, tic, as_of)
        row = {c: base.get(c) for c in cols}
        live = {**{k: mk[k] for k in MARKET_FEATURES}, **{k: macro[k] for k in MACRO_FEATURES},
                **{k: nw[k] for k in NEWS_FEATURES}}
        for k, v in live.items():                       # nilai live menggantikan nilai kuartal dasar
            if k in row and not (isinstance(v, float) and np.isnan(v)):
                row[k] = v
        row.update(sim)
        row["ticker"] = tic
        X = pd.DataFrame([row])
        for c in cols:
            X[c] = pd.to_numeric(X[c], errors="coerce")
        pr = model.predict_proba(X)[0]
        classes = list(model.classes_)
        proba = {c: round(float(v), 4) for c, v in zip(classes, pr)}
        contrib = []
        if med:                        # sumbangan tiap faktor harian: skor sekarang - skor bila faktor itu "normal"
            ci = {c: i for i, c in enumerate(classes)}
            sc = lambda p: float(p[ci["naik"]] - p[ci["turun"]]) if "naik" in ci and "turun" in ci else 0.0  # noqa: E731
            s0 = sc(pr)
            for f, mv in med.items():
                if pd.isna(X.at[0, f]) or np.isnan(mv):
                    continue
                X2 = X.copy()
                X2.loc[0, f] = mv
                contrib.append({"fitur": f, "label": LABELS.get(f, f), "nilai": _num(X.at[0, f]), "median_latih": _num(mv),
                                "sumbangan": round(s0 - sc(model.predict_proba(X2)[0]), 4)})
            contrib.sort(key=lambda d: -abs(d["sumbangan"]))
        pred_q = str(base.get("predicted_quarter" if horizon == 1 else "predicted_quarter_4q",
                              base.get("predicted_quarter")))
        items.append({
            "ticker": tic, "fundamental_quarter": str(base["quarter"]), "predicted_quarter": pred_q,
            "current_value": _num(base.get("target_value")),
            "prediction": classes[int(np.argmax(pr))], "confidence": round(float(np.max(pr)), 4),
            "proba_naik": proba.get("naik", 0.0), "proba_stabil": proba.get("stabil", 0.0),
            "proba_turun": proba.get("turun", 0.0),
            "live_features": {k: _num(sim.get(k, live.get(k))) for k in LIVE_FEATURES},
            "data_as_of": {"prices": mk["prices_as_of"], "fx": macro["fx_as_of"], "news": nw["news_as_of"]},
            "fundamentals_stale": str(base["quarter"]) < str(pd.Period(cur_q, freq="Q") - 1),
            "faktor": contrib,
        })

    return 200, {
        "mode": "simulasi" if sim else "live", "horizon": horizon, "varian": variant,
        "data_langsung": bool(fr), "diambil": fr["fetched_at"] if fr else None,
        "status_sumber": fr["status"] if fr else None,
        "makro_geopolitik": makro_summary(fr["makro"]) if fr else None,
        "simulation": sim,
        "window_days": WINDOW_DAYS,
        "generated_at": _utcnow().isoformat() + "Z",
        "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        "model": bundle.get("model_name"), "run_id": bundle.get("run_id"), "trained_at": bundle.get("trained_at"),
        "current_quarter": cur_q, "fitur_model": list(cols),
        "fitur_live_dipakai": [k for k in LIVE_FEATURES if k in cols],
        "items": items,
        "note": ("Rasio fundamental dari laporan keuangan terakhir; fitur pasar, kurs, makro, dan sentimen "
                 f"dihitung saat ini dari {WINDOW_DAYS} hari data terakhir."),
    }


# ----------------------------------------------------------------------------- riwayat prediksi real-time
HISTORY = "ml/history/realtime.parquet"
BACKFILL_DAYS = 30


def _snap_rows(res: dict, when: pd.Timestamp, source: str) -> list[dict]:
    rows = []
    for x in res.get("items", []):
        lf = x.get("live_features") or {}
        rows.append({"ts": when.strftime("%Y-%m-%d %H:%M"), "date": when.strftime("%Y-%m-%d"), "ticker": x["ticker"],
                     "prediction": x["prediction"], "proba_naik": x["proba_naik"], "proba_stabil": x["proba_stabil"],
                     "proba_turun": x["proba_turun"], "fundamental_quarter": x["fundamental_quarter"],
                     "predicted_quarter": x["predicted_quarter"],
                     "ret_q": lf.get("ret_q"), "vol_q": lf.get("vol_q"), "excess_ret_q": lf.get("excess_ret_q"),
                     "usd_idr_chg": lf.get("usd_idr_chg"), "bi_rate": lf.get("bi_rate"), "inflation_yoy": lf.get("inflation_yoy"),
                     "sent_mean": lf.get("sent_mean"), "sent_neg_share": lf.get("sent_neg_share"),
                     "makro_sent": (res.get("makro_geopolitik") or {}).get("sent_mean"),
                     "prices_as_of": (x.get("data_as_of") or {}).get("prices"),
                     "model": res.get("model"), "run_id": str(res.get("run_id")), "sumber": source,
                     "recorded_at": _utcnow().isoformat() + "Z"})
    return rows


def snapshot_realtime(lake: Lake, save: bool = False, source: str = "terjadwal") -> dict:
    """Catat prediksi real-time saat ini ke riwayat. Dipanggil pemicu terjadwal (tiap 30 menit di jam bursa) dan
    setelah build_gold. Saat model real-time baru pertama dipakai, 30 hari ke belakang dihitung mundur (harian)
    memakai data pasar/kurs/berita pada tiap tanggal dan laporan keuangan terakhir (sumber='hitung_mundur')."""
    bundle = load_model(lake, 1, "realtime")
    if bundle is None:
        return {"status": "skipped", "reason": "model real-time belum ada (jalankan retrain)"}
    _DATA.clear()
    _FRESH.clear()
    q = {"model": "realtime"}
    hist = lake.read_parquet_or_empty(G, HISTORY)
    run_id = str(bundle.get("run_id"))
    rows = []
    prices = _cached(lake, S, "market/prices_daily.parquet")
    if len(prices) and (hist.empty or run_id not in set(hist["run_id"].astype(str))):
        days = pd.to_datetime(prices["date"]).drop_duplicates().sort_values()
        days = days[days > days.max() - pd.Timedelta(days=BACKFILL_DAYS)].iloc[:-1]
        for d in days:
            st, res = predict_live(lake, q, as_of=d)
            if st == 200:
                rows += _snap_rows(res, d + pd.Timedelta(hours=16), "hitung_mundur")
    if save:
        fresh_frames(lake, save=True)
    status, res = predict_live(lake, q)
    if status != 200:
        return {"status": "failed", "reason": res.get("error")}
    now = pd.Timestamp.now(tz="Asia/Jakarta").tz_localize(None)
    rows += _snap_rows(res, now, source)
    new = pd.DataFrame(rows)
    out = pd.concat([hist, new], ignore_index=True) if len(hist) else new
    out = out.drop_duplicates(["ts", "ticker", "run_id"], keep="last").sort_values(["ts", "ticker"]).reset_index(drop=True)
    lake.write_parquet(G, HISTORY, out)
    return {"status": "ok", "rows_added": len(new), "rows_total": len(out), "ts": now.strftime("%Y-%m-%d %H:%M"),
            "status_sumber": res.get("status_sumber"),
            "prediksi": {x["ticker"]: x["prediction"] for x in res["items"]}}
