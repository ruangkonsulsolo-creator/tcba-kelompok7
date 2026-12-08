"""Modul SEKTOR: 20 emiten telekomunikasi + data stream global + risiko geopolitik.

Alur (sama dengan pipeline utama: Bronze -> Silver -> Gold -> Azure ML -> API -> dashboard)
  BATCH (kuartalan/harian, Function `sector_ingest`, timer harian + manual):
    Yahoo fundamentals-timeseries (laporan kuartalan) ---> bronze/sector/fundamentals/<tgl>/<TICKER>.json
    Yahoo spark (harga harian 2 tahun, 1 permintaan per 20 simbol) -> bronze/sector/spark/<tgl>/*.json
    Google News RSS (berita emiten + geopolitik) ------> bronze/sector/news/<tgl>/*.xml
    -> silver/sector/{fundamentals,prices_daily,stream_daily,news}.parquet  (digabung, tanpa duplikat)
    -> gold/sector/features/features.parquet  (6 rasio + fitur pasar + fitur stream global per kuartal)
    -> Azure ML job train_sector.py -> gold/sector/ml/{predictions,backtest,metrics,model}
  STREAM (real-time):
    timer `sector_stream_snapshot` tiap 30 menit di jam bursa (08.15-16.45 WIB, Senin-Jumat):
      Yahoo spark intrahari 53 simbol (33 global + 20 emiten) -> bronze/sector/intraday/date=<tgl>/<HHMM>_<i>.json
      -> silver/sector/stream_intraday/date=<tgl>.parquet  (satu baris per simbol per snapshot)
      -> gold/sector/irg_history.parquet                    (riwayat Indeks Risiko Geopolitik)
    endpoint `stream` (cache 5 menit) memakai data langsung untuk dashboard + riwayat IRG dari Gold
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import time
import urllib.parse
from email.utils import parsedate_to_datetime
import xml.etree.ElementTree as ET

import numpy as np
import pandas as pd
import requests

from . import config
from . import sector_config as C
from .lake import Lake
from .sentiment import lexicon_score

B, S, G = config.BRONZE, config.SILVER, config.GOLD
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
      "Accept": "application/json,text/xml,*/*"}
_S = requests.Session()
_S.headers.update(UA)
FUND_TYPES = {"quarterlyTotalRevenue": "revenue", "quarterlyNetIncome": "net_income",
              "quarterlyOperatingIncome": "operating_income", "quarterlyEBITDA": "ebitda",
              "quarterlyStockholdersEquity": "equity", "quarterlyTotalAssets": "assets", "quarterlyTotalDebt": "debt"}
OFFLINE = os.getenv("TCBA_SECTOR_OFFLINE") == "1"      # tes lokal: pakai fixture, tanpa internet
_MEM: dict = {}


# =============================================================== HTTP
def _get(url: str, retries: int = 3) -> bytes:
    last = None
    for i in range(retries):
        for u in (url, url.replace("query1.", "query2.")) if "query1." in url else (url,):
            try:
                r = _S.get(u, timeout=config.HTTP_TIMEOUT)
                if r.status_code == 429 or r.status_code >= 500:
                    raise requests.HTTPError(f"HTTP {r.status_code}")
                r.raise_for_status()
                return r.content
            except Exception as e:  # noqa: BLE001
                last = e
        time.sleep(2.5 * (2 ** i))
    raise RuntimeError(f"Gagal mengambil {url[:90]}: {last}")


def _cached(key: str, ttl: int, fn):
    hit = _MEM.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    val = fn()
    _MEM[key] = (time.time(), val)
    return val


# =============================================================== Yahoo spark (banyak simbol sekali panggil)
def fetch_spark(symbols: list[str], rng: str, interval: str) -> list[bytes]:
    if OFFLINE:
        from . import sector_fixtures
        return [sector_fixtures.spark(symbols, rng, interval)]
    out = []
    for i in range(0, len(symbols), 20):
        chunk = ",".join(symbols[i:i + 20])
        url = (f"https://query1.finance.yahoo.com/v7/finance/spark?symbols={urllib.parse.quote(chunk, safe=',')}"
               f"&range={rng}&interval={interval}&includePrePost=false")
        out.append(_get(url))
        time.sleep(0.8)
    return out


def parse_spark(raws: list[bytes]) -> pd.DataFrame:
    """Mendukung dua format respons spark (v7 'spark.result[].response[]' dan format kamus per simbol)."""
    rows = []
    for raw in raws:
        j = json.loads(raw or b"{}")
        items = []
        if isinstance(j.get("spark"), dict):
            for r in j["spark"].get("result") or []:
                for resp in r.get("response") or []:
                    items.append((r.get("symbol") or (resp.get("meta") or {}).get("symbol"), resp))
        else:
            for sym, v in j.items():
                if isinstance(v, dict):
                    items.append((sym, v))
        for sym, v in items:
            ts = v.get("timestamp") or []
            if "indicators" in v:
                close = ((v["indicators"].get("quote") or [{}])[0]).get("close") or []
            else:
                close = v.get("close") or []
            prev = (v.get("meta") or {}).get("chartPreviousClose") or v.get("chartPreviousClose") or v.get("previousClose")
            for t, c in zip(ts, close):
                if c is not None:
                    rows.append({"symbol": sym, "ts": pd.to_datetime(t, unit="s", utc=True), "close": float(c), "prev_close": prev})
    df = pd.DataFrame(rows, columns=["symbol", "ts", "close", "prev_close"])
    return df.drop_duplicates(["symbol", "ts"]).sort_values(["symbol", "ts"])


# =============================================================== Yahoo laporan kuartalan
def fetch_fundamentals(yahoo_symbol: str) -> bytes:
    if OFFLINE:
        from . import sector_fixtures
        return sector_fixtures.fundamentals(yahoo_symbol)
    p2 = int(time.time())
    p1 = p2 - 86400 * 365 * 12
    url = (f"https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/"
           f"{urllib.parse.quote(yahoo_symbol)}?type={','.join(FUND_TYPES)}&period1={p1}&period2={p2}")
    return _get(url)


def parse_fundamentals(raw: bytes, ticker: str) -> pd.DataFrame:
    j = json.loads(raw or b"{}")
    recs: dict = {}
    for x in (j.get("timeseries") or {}).get("result") or []:
        typ = (x.get("meta") or {}).get("type", [None])[0]
        col = FUND_TYPES.get(typ)
        if not col:
            continue
        for d in x.get(typ) or []:
            if not d or "asOfDate" not in d:
                continue
            v = (d.get("reportedValue") or {}).get("raw")
            recs.setdefault(d["asOfDate"], {})[col] = v
    rows = [{"ticker": ticker, "period_end": pd.Timestamp(k), **v} for k, v in recs.items()]
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["quarter"] = df["period_end"].dt.to_period("Q").astype(str)
    return df.sort_values("period_end")


# =============================================================== Berita
def rss_url(q: str, lang: str = "id") -> str:
    if lang == "en":
        return f"https://news.google.com/rss/search?q={urllib.parse.quote(q + ' when:3d')}&hl=en-US&gl=US&ceid=US:en"
    return f"https://news.google.com/rss/search?q={urllib.parse.quote(q + ' when:7d')}&hl=id&gl=ID&ceid=ID:id"


def fetch_rss(q: str, lang: str = "id") -> bytes:
    if OFFLINE:
        from . import sector_fixtures
        return sector_fixtures.rss(q)
    return _get(rss_url(q, lang), retries=2)


def parse_rss(raw: bytes) -> pd.DataFrame:
    rows = []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return pd.DataFrame()
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        pub = it.findtext("pubDate")
        try:
            published = parsedate_to_datetime(pub).astimezone(dt.timezone.utc) if pub else None
        except Exception:  # noqa: BLE001
            published = None
        src = it.find("source")
        rows.append({"title": title, "url": it.findtext("link"), "published_utc": published,
                     "source": src.text if src is not None else None})
    return pd.DataFrame(rows)


def war_score(title: str) -> float:
    t = f" {title.lower()} "
    return float(sum(w for k, w in C.WAR_WORDS.items() if f" {k}" in t))


def tag_tickers(title: str) -> list[str]:
    t = f" {title.lower()} "
    return [k for k, keys in C.NEWS_KEYS.items() if any(key in t for key in keys)]


def score_headlines(df: pd.DataFrame, topic_w: float = 0.0, topic: str | None = None) -> pd.DataFrame:
    if df.empty:
        return df
    sc = [lexicon_score(t) for t in df["title"]]
    df = df.copy()
    df["sent"] = [s["score"] for s in sc]
    df["sent_label"] = [s["sentiment"] for s in sc]
    df["war"] = [war_score(t) for t in df["title"]]
    df["topic"] = topic
    df["topic_w"] = topic_w
    # risiko per judul: bobot topik x (dasar + kata perang) x (lebih berat bila nadanya negatif)
    df["risk"] = [topic_w * (0.5 + min(w, 2.0)) * (1.3 if s < 0 else 1.0) for w, s in zip(df["war"], df["sent"])]
    return df


# =============================================================== ingest batch (Bronze -> Silver -> Gold)
def _merge(lake: Lake, path: str, new: pd.DataFrame, keys: list[str], coalesce: bool = False) -> pd.DataFrame:
    old = lake.read_parquet_or_empty(S, path)
    df = pd.concat([old, new], ignore_index=True) if len(old) else new
    if coalesce:
        # nilai baru yang KOSONG tidak menimpa nilai lama (mis. Yahoo kadang tidak mengirim revenue/EBITDA)
        df = df.groupby(keys, as_index=False, sort=False).last()
    else:
        df = df.drop_duplicates(keys, keep="last")
    lake.write_parquet(S, path, df)
    return df


LOG_PATH = "sector/logs/pipeline_log.parquet"   # log ingest & pipeline (Gold), dibaca dashboard


def log_step(lake: Lake, stage: str, out: dict) -> dict:
    """Catat satu baris log tiap tahap pipeline: waktu, tahap, status, ringkasan angka (audit trail ingest)."""
    try:
        keep = {k: v for k, v in out.items() if k not in ("job", "status", "errors") and not isinstance(v, (list, dict))}
        row = pd.DataFrame([{"ts_utc": pd.Timestamp.utcnow(), "stage": stage, "status": out.get("status", "ok"),
                             "detail": json.dumps(keep, default=str)[:600],
                             "errors": len(out.get("errors", []) or []),
                             "run": str(out.get("stamp") or out.get("model_run") or out.get("aml_job_name") or "")}])
        old = lake.read_parquet_or_empty(G, LOG_PATH)
        lake.write_parquet(G, LOG_PATH, pd.concat([old, row], ignore_index=True).tail(3000))
    except Exception:  # noqa: BLE001  (log tidak boleh menggagalkan pipeline)
        pass
    return out


MANIFEST = "sector/_runs/latest.json"   # daftar file Bronze dari run terakhir (dibaca tahap Silver)


def stage_bronze(lake: Lake, years: str = "2y") -> dict:
    """Tahap 1 pipeline: ambil semua sumber batch dan simpan APA ADANYA di Bronze (tanpa olah)."""
    now = dt.datetime.utcnow()
    day, stamp = now.strftime("%Y-%m-%d"), now.strftime("%Y%m%dT%H%M%SZ")
    files, errors = [], []

    def put(path: str, raw: bytes, **meta):
        lake.write_bytes(B, path, raw)
        files.append({"path": path, **meta})

    for t in C.FUND_TICKERS:                                   # laporan kuartalan
        try:
            put(f"sector/fundamentals/date={day}/{t}_{stamp}.json", fetch_fundamentals(f"{t}.JK"), kind="fund", ticker=t)
        except Exception as e:  # noqa: BLE001
            errors.append(f"fund {t}: {e}")
        time.sleep(0.0 if OFFLINE else 1.0)
    for kind, syms in (("px", [f"{t}.JK" for t in C.UNIVERSE]), ("stream", list(C.STREAM))):   # harga harian
        try:
            for i, r in enumerate(fetch_spark(syms, years, "1d")):
                put(f"sector/spark/date={day}/{'emiten' if kind == 'px' else 'stream'}_{i}_{stamp}.json", r, kind=kind)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{kind}: {e}")
    for i, q in enumerate(C.NEWS_GROUP_QUERIES):               # berita emiten
        try:
            put(f"sector/news/date={day}/emiten_{i}_{stamp}.xml", fetch_rss(q), kind="news", i=i)
        except Exception as e:  # noqa: BLE001
            errors.append(f"berita {i}: {e}")
    for i, g in enumerate(C.GEO_QUERIES):                      # berita geopolitik
        try:
            put(f"sector/news/date={day}/geo_{i}_{stamp}.xml", fetch_rss(g["q"], g.get("lang", "id")), kind="geo", i=i)
        except Exception as e:  # noqa: BLE001
            errors.append(f"geo {i}: {e}")
    man = {"stamp": stamp, "day": day, "files": files, "errors": errors}
    lake.write_json(B, MANIFEST, man)
    lake.write_json(B, f"sector/_runs/{stamp}.json", man)
    return log_step(lake, "1_ingest_ke_bronze", {"job": "sector_bronze", "status": "failed" if not files else "ok",
                                                 "stamp": stamp, "bronze_files": len(files), "errors": errors})


def _fund_history(lake: Lake, errors: list) -> list:
    """Semua file laporan kuartalan di Bronze (urut waktu) -> list DataFrame."""
    out = []
    try:
        paths = sorted(p for p in lake.list_paths(B, "sector/fundamentals") if p.endswith(".json"))
    except Exception as e:  # noqa: BLE001
        errors.append(f"list fundamentals: {e}")
        return out
    for p in paths:
        try:
            t = p.rsplit("/", 1)[-1].split("_", 1)[0]
            out.append(parse_fundamentals(lake.read_bytes(B, p), t))
        except Exception as e:  # noqa: BLE001
            errors.append(f"{p}: {e}")
    return out


def stage_silver(lake: Lake) -> dict:
    """Tahap 2: baca file Bronze run terakhir -> parse, bersihkan, gabung tanpa duplikat -> Parquet Silver."""
    man = lake.read_json(B, MANIFEST)
    out = {"job": "sector_silver", "status": "ok", "stamp": man["stamp"], "errors": []}
    funds, px, st, news = [], [], [], []
    for f in man["files"]:
        try:
            raw = lake.read_bytes(B, f["path"])
            k = f["kind"]
            if k == "fund":
                funds.append(parse_fundamentals(raw, f["ticker"]))
            elif k in ("px", "stream"):
                (px if k == "px" else st).append(raw)
            elif k == "news":
                d = score_headlines(parse_rss(raw), 0.0, "emiten")
                d["tickers"] = [",".join(tag_tickers(t)) for t in d.get("title", [])]
                news.append(d)
            elif k == "geo":
                g = C.GEO_QUERIES[f["i"]]
                d = score_headlines(parse_rss(raw), g["w"], g["topic"])
                d["tickers"] = [",".join(tag_tickers(t)) for t in d.get("title", [])]
                news.append(d)
        except Exception as e:  # noqa: BLE001
            out["errors"].append(f"{f['path']}: {e}")
    old_q = set(lake.read_parquet_or_empty(S, "sector/fundamentals.parquet").get("quarter", pd.Series(dtype=str)).astype(str))
    # Silver fundamentals dibangun ulang dari SELURUH riwayat Bronze (file kecil), lalu digabung per kolom:
    # nilai terbaru yang terisi menang, nilai kosong tidak menghapus nilai lama.
    funds = _fund_history(lake, out["errors"]) + funds
    fund = pd.concat([x for x in funds if len(x)], ignore_index=True) if funds else pd.DataFrame()
    if len(fund):
        fund = _merge(lake, "sector/fundamentals.parquet", fund, ["ticker", "quarter"], coalesce=True)
    out["new_quarters"] = sorted(set(fund.get("quarter", pd.Series(dtype=str)).astype(str)) - old_q) if len(fund) else []
    if px:
        p = parse_spark(px)
        p["ticker"] = p["symbol"].str.replace(".JK", "", regex=False)
        p["date"] = p["ts"].dt.tz_convert("Asia/Jakarta").dt.date.astype(str)
        out["rows_prices"] = int(len(_merge(lake, "sector/prices_daily.parquet", p[["ticker", "date", "close"]], ["ticker", "date"])))
    if st:
        q = parse_spark(st)
        q["date"] = q["ts"].dt.tz_convert("Asia/Jakarta").dt.date.astype(str)
        out["rows_stream"] = int(len(_merge(lake, "sector/stream_daily.parquet", q[["symbol", "date", "close"]], ["symbol", "date"])))
    nd = pd.concat([n for n in news if len(n)], ignore_index=True) if news else pd.DataFrame()
    if len(nd):
        nd["published_utc"] = pd.to_datetime(nd["published_utc"], utc=True)
        out["rows_news"] = int(len(_merge(lake, "sector/news.parquet", nd, ["url"])))
    out["rows_fundamentals"] = int(len(fund))
    if not len(fund) and not px:
        out["status"] = "failed"
    return log_step(lake, "2_bronze_ke_silver", out)


def stage_gold(lake: Lake) -> dict:
    """Tahap 3: Silver -> fitur kuartalan siap model (Gold)."""
    feat = build_features(lake)
    return log_step(lake, "3_silver_ke_gold", {"job": "sector_gold", "status": "ok" if len(feat) else "failed", "rows_features": int(len(feat)),
            "emiten": int(feat["ticker"].nunique()) if len(feat) else 0,
            "quarters": sorted(feat["quarter"].astype(str).unique().tolist()) if len(feat) else []})


REG = "sector/ml/registry"


def _registry(lake: Lake) -> dict:
    return lake.read_json(G, f"{REG}/registry.json") if lake.exists(G, f"{REG}/registry.json") else {"production": None, "versions": []}


def model_score(metrics: dict) -> float | None:
    """Skor satu angka untuk membandingkan versi: rata-rata perbaikan MAE terhadap baseline persistence atas
    SEMUA 6 rasio. Rasio yang tidak bisa dilatih/dievaluasi dihitung 0, supaya versi yang kehilangan rasio
    tidak terlihat lebih baik daripada versi lengkap."""
    r = metrics.get("ratios") or {}
    v = [r.get(k, {}).get("improvement_vs_persistence") for k in C.RATIOS]
    v = [float(x) if x is not None else 0.0 for x in v]
    return round(sum(v) / len(v), 4) if any(k in r for k in C.RATIOS) else None


def register_model(lake: Lake) -> dict:
    """Versioning model (champion/challenger).

    Setiap hasil job Azure ML (ml/model.pkl + metrics.json) diberi nomor versi berurutan dan disalin ke
    ml/registry/v{N}/. Versi baru DIPROMOSIKAN menjadi 'production' hanya bila skornya >= skor production saat ini;
    bila lebih buruk, production tetap versi lama (versi baru tetap tercatat sebagai kandidat). Scoring selalu memakai
    versi production, jadi yang dipakai adalah versi TERBAIK yang sudah teruji, bukan sekadar yang paling baru.
    """
    if not lake.exists(G, "sector/ml/metrics.json") or not lake.exists(G, "sector/ml/model.pkl"):
        return {"job": "sector_register", "status": "skipped", "note": "belum ada model hasil Azure ML"}
    reg = _registry(lake)
    m = lake.read_json(G, "sector/ml/metrics.json")
    run_id = m.get("run_id")
    known = {v["run_id"]: v for v in reg["versions"]}
    if run_id in known:
        v = known[run_id]
        out = {"job": "sector_register", "status": "ok", "note": "versi sudah terdaftar", "version": v["version"],
               "production": reg["production"], "model_run": run_id}
        return log_step(lake, "4d_versi_model", out)
    # skor versi lama dihitung ulang dengan aturan yang sama (6 rasio), agar perbandingan adil
    for v in reg["versions"]:
        try:
            v["score"] = model_score(lake.read_json(G, f"{REG}/v{v['version']}/metrics.json"))
        except Exception:  # noqa: BLE001
            pass
    n = max([v["version"] for v in reg["versions"]] or [0]) + 1
    lake.write_bytes(G, f"{REG}/v{n}/model.pkl", lake.read_bytes(G, "sector/ml/model.pkl"))
    lake.write_json(G, f"{REG}/v{n}/metrics.json", m)
    sc = model_score(m)
    prod = next((v for v in reg["versions"] if v["version"] == reg["production"]), None)
    promote = prod is None or (sc is not None and (prod.get("score") is None or sc >= prod["score"]))
    entry = {"version": n, "run_id": run_id, "trained_at": m.get("trained_at"), "trigger": m.get("trigger"),
             "score": sc, "quarters": m.get("quarters"), "n_emiten": m.get("n_emiten"),
             "aml_model": m.get("aml_model"), "registered_at": pd.Timestamp.utcnow().isoformat(),
             "best_per_ratio": {r: x.get("best") for r, x in (m.get("ratios") or {}).items()},
             "status": "production" if promote else "kandidat (tidak lebih baik)"}
    if promote and prod is not None:
        prod["status"] = "arsip"
    reg["versions"].append(entry)
    if promote:
        reg["production"] = n
    reg["updated_at"] = entry["registered_at"]
    lake.write_json(G, f"{REG}/registry.json", reg)
    _MEM.pop("model_outputs", None)
    return log_step(lake, "4d_versi_model", {"job": "sector_register", "status": "ok", "version": n, "score": sc,
                                             "promoted": promote, "production": reg["production"], "model_run": run_id})


def stage_score(lake: Lake) -> dict:
    """Tahap 4 (ML harian): muat model.pkl hasil job Azure ML terakhir, prediksi kuartal berikutnya dari fitur Gold terbaru."""
    import io
    import joblib
    _aml_paths()
    import train_sector  # noqa: F401  (kelas model di dalam pickle)
    import __main__
    # Job Azure ML menjalankan train_sector.py sebagai skrip, jadi kelas model (mis. MeanRevert) tersimpan
    # di pickle sebagai __main__.MeanRevert. Daftarkan kelasnya di __main__ agar pickle bisa dimuat di Function.
    for k, v in vars(train_sector).items():
        if isinstance(v, type) and getattr(v, "__module__", "") == "train_sector" and not hasattr(__main__, k):
            setattr(__main__, k, v)
    reg = _registry(lake)
    if reg["production"] is None:
        register_model(lake)          # bootstrap: daftarkan model yang sudah ada sebagai v1
        reg = _registry(lake)
    if reg["production"] is None:
        return {"job": "sector_score", "status": "skipped", "note": "model belum ada; jalankan retrain dulu"}
    ver = reg["production"]
    bundle = joblib.load(io.BytesIO(lake.read_bytes(G, f"{REG}/v{ver}/model.pkl")))
    feat = lake.read_parquet(G, "sector/features/features.parquet")
    feat["quarter"] = feat["quarter"].astype(str)
    pred = train_sector.predict_latest(feat, bundle["results"])
    now = dt.datetime.utcnow().replace(microsecond=0).isoformat() + "Z"
    pred["run_id"], pred["generated_at"], pred["scored_by"] = bundle.get("run_id"), now, "pipeline_harian"
    pred["model_version"] = f"v{ver}"
    lake.write_parquet(G, "sector/ml/predictions.parquet", pred)
    hp = "sector/ml/history/predictions_history.parquet"
    lake.write_parquet(G, hp, pd.concat([lake.read_parquet_or_empty(G, hp), pred], ignore_index=True))
    _MEM.pop("model_outputs", None)
    return log_step(lake, "5_scoring_prediksi", {"job": "sector_score", "status": "ok", "model_version": f"v{ver}",
                                                  "model_run": bundle.get("run_id"), "rows": int(len(pred)),
                                                  "base_quarters": sorted(pred["base_quarter"].unique().tolist()) if len(pred) else []})


def ingest(lake: Lake, years: str = "2y") -> dict:
    """Bronze -> Silver -> Gold dalam satu panggilan (dipakai tes & pemanggilan manual; ADF memanggil tiap tahap terpisah)."""
    b = stage_bronze(lake, years)
    s = stage_silver(lake)
    g = stage_gold(lake)
    out = {"job": "sector_ingest", "status": g["status"], "errors": b["errors"] + s["errors"],
           "new_quarters": s["new_quarters"], **{k: g[k] for k in ("rows_features", "emiten", "quarters")}}
    return out


# =============================================================== Gold: fitur kuartalan
def _safe_div(a, b):
    a, b = pd.to_numeric(a, errors="coerce"), pd.to_numeric(b, errors="coerce")
    return np.where((b.abs() > 0) & a.notna() & b.notna(), a / b, np.nan)


def ratios_frame(fund: pd.DataFrame) -> pd.DataFrame:
    f = fund.copy().sort_values(["ticker", "period_end"])
    f["roe"] = _safe_div(f["net_income"] * 4, f["equity"]) * 100
    f["roa"] = _safe_div(f["net_income"] * 4, f["assets"]) * 100
    f["npm"] = _safe_div(f["net_income"], f["revenue"]) * 100
    f["ebitda_m"] = _safe_div(f.get("ebitda"), f["revenue"]) * 100
    f["opm"] = _safe_div(f.get("operating_income"), f["revenue"]) * 100
    f["der"] = _safe_div(f.get("debt"), f["equity"])
    f.loc[f["equity"] <= 0, ["roe", "der"]] = np.nan          # ekuitas negatif -> rasio tak bermakna
    f["rev_qoq"] = f.groupby("ticker")["revenue"].pct_change(fill_method=None) * 100
    return f


def _quarter_stats(daily: pd.DataFrame, key: str) -> pd.DataFrame:
    if daily.empty:
        return pd.DataFrame()
    d = daily.copy()
    d["date"] = pd.to_datetime(d["date"])
    d["quarter"] = d["date"].dt.to_period("Q").astype(str)
    d = d.sort_values([key, "date"])
    d["lr"] = d.groupby(key)["close"].transform(lambda s: np.log(s).diff())
    g = d.groupby([key, "quarter"])
    q = g["close"].agg(["first", "last", "mean"]).reset_index()
    q["ret"] = (q["last"] / q["first"] - 1) * 100
    q["vol"] = g["lr"].std().reset_index(drop=True) * math.sqrt(252) * 100
    return q


def build_features(lake: Lake) -> pd.DataFrame:
    fund = lake.read_parquet_or_empty(S, "sector/fundamentals.parquet")
    if fund.empty:
        return pd.DataFrame()
    fund["period_end"] = pd.to_datetime(fund["period_end"])
    f = ratios_frame(fund)
    px = _quarter_stats(lake.read_parquet_or_empty(S, "sector/prices_daily.parquet"), "ticker")
    st = _quarter_stats(lake.read_parquet_or_empty(S, "sector/stream_daily.parquet"), "symbol")
    if len(px):
        f = f.merge(px.rename(columns={"ret": "ret_q", "vol": "vol_q"})[["ticker", "quarter", "ret_q", "vol_q"]],
                    on=["ticker", "quarter"], how="left")
    if len(st):
        for sym, name in C.STREAM_FEATURES.items():
            s = st[st["symbol"] == sym]
            col = "vix_avg" if name == "vix" else f"{name}_ret"
            val = s.set_index("quarter")["mean" if name == "vix" else "ret"]
            f[col] = f["quarter"].map(val)
        if "ret_q" in f and "ihsg_ret" in f:
            f["rel_ihsg"] = f["ret_q"] - f["ihsg_ret"]
    for r in C.RATIOS:
        g = f.groupby("ticker")[r]
        f[f"{r}_chg1"] = g.diff()
        f[f"{r}_gap"] = f[r] - g.transform(lambda s: s.expanding().mean())
        f[f"{r}_next"] = g.shift(-1)
    f["seg"] = f["ticker"].map(lambda t: C.UNIVERSE.get(t, {}).get("seg"))
    f["period_end"] = f["period_end"].dt.date.astype(str)
    lake.write_parquet(G, "sector/features/features.parquet", f)
    lake.write_json(G, "sector/features/feature_list.json",
                    {"ratios": list(C.RATIOS), "built_at": dt.datetime.utcnow().isoformat() + "Z", "rows": int(len(f))})
    return f


# =============================================================== model (hasil Azure ML; cadangan: latih di Function)
def _aml_paths():
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (os.path.join(here, "..", "aml_src"), os.path.join(here, "..", "..", "aml", "src")):
        p = os.path.normpath(p)
        if os.path.isdir(p) and p not in sys.path:
            sys.path.append(p)


def model_outputs(lake: Lake) -> dict:
    """Prediksi & metrik dari job Azure ML terakhir. Bila belum ada, dilatih cepat di Function (ditandai)."""
    def load():
        if lake.exists(G, "sector/ml/predictions.parquet"):
            reg = _registry(lake)
            mp = f"{REG}/v{reg['production']}/metrics.json" if reg["production"] else "sector/ml/metrics.json"
            met = dict(lake.read_json(G, mp))
            met["model_version"] = f"v{reg['production']}" if reg["production"] else met.get("model_version")
            return {"pred": lake.read_parquet(G, "sector/ml/predictions.parquet"),
                    "metrics": met,
                    "backtest": lake.read_parquet_or_empty(G, "sector/ml/backtest.parquet"), "source": "azure_ml"}
        feat = lake.read_parquet_or_empty(G, "sector/features/features.parquet")
        if feat.empty:
            return {"pred": pd.DataFrame(), "metrics": {}, "backtest": pd.DataFrame(), "source": "belum_ada"}
        _aml_paths()
        import train_sector
        res = train_sector.run(feat, "function_fallback")
        return {"pred": res["pred"], "metrics": res["metrics"], "backtest": res["backtest"], "source": "function_fallback"}
    return _cached("model_outputs", 300, load)


def submit_retrain(trigger: str = "manual") -> dict:
    from azure.ai.ml import Input, MLClient, Output, command
    from azure.identity import DefaultAzureCredential
    from .retrain import AML_SRC
    ml = MLClient(DefaultAzureCredential(exclude_interactive_browser_credential=True),
                  os.environ["AML_SUBSCRIPTION_ID"], os.environ["AML_RESOURCE_GROUP"], os.environ["AML_WORKSPACE"])
    ds = os.getenv("AML_DATASTORE", "lakegold")
    stamp = dt.datetime.utcnow().strftime("%Y%m%d-%H%M%S")
    job = command(
        code=AML_SRC,
        command=("pip install -q -r requirements.txt && python train_sector.py --features ${{inputs.features}} "
                 "--out ${{outputs.ml}} --trigger " + trigger),
        inputs={"features": Input(type="uri_folder", path=f"azureml://datastores/{ds}/paths/sector/features/", mode="ro_mount")},
        outputs={"ml": Output(type="uri_folder", path=f"azureml://datastores/{ds}/paths/sector/ml/", mode="rw_mount")},
        environment=os.getenv("AML_ENVIRONMENT", "azureml://registries/azureml/environments/sklearn-1.5/labels/latest"),
        compute=os.getenv("AML_COMPUTE", "cpu-cluster"), experiment_name="tcba7-sektor",
        display_name=f"sektor-{trigger}-{stamp}", tags={"trigger": trigger, "project": "tcba7", "model": "sektor-v1"})
    created = ml.jobs.create_or_update(job)
    _MEM.pop("model_outputs", None)
    return {"job": "sector_retrain", "status": "submitted", "aml_job_name": created.name, "studio_url": created.studio_url}


def job_status(name: str) -> dict:
    """Apakah job Azure ML `name` sudah selesai? (dipakai aktivitas Until di ADF sebelum scoring).

    Dicek dari hasil job di Gold: train_sector.py menulis metrics.json dengan run_id = nama job.
    Cara ini ringan (tanpa SDK azure-ai-ml yang berat di Function) dan langsung memastikan
    keluaran model sudah tersedia untuk tahap scoring. Bila job gagal, Until berhenti oleh batas waktunya.
    """
    lake = Lake()
    m = lake.read_json(G, "sector/ml/metrics.json") if lake.exists(G, "sector/ml/metrics.json") else {}
    done = bool(name) and m.get("run_id") == name
    return {"job": "sector_job_status", "status": "ok", "aml_job_name": name, "done": done,
            "model_run": m.get("run_id"), "trained_at": m.get("trained_at")}


# =============================================================== teknikal & berita per emiten
def _rsi(s: pd.Series, n: int = 14) -> float:
    d = s.diff()
    up, dn = d.clip(lower=0).rolling(n).mean(), (-d.clip(upper=0)).rolling(n).mean()
    rs = up / dn.replace(0, np.nan)
    v = 100 - 100 / (1 + rs)
    return float(v.iloc[-1]) if len(v) and pd.notna(v.iloc[-1]) else float("nan")


def technicals(px: pd.DataFrame) -> pd.DataFrame:
    rows = []
    if px.empty:
        return pd.DataFrame()
    px = px.copy()
    px["date"] = pd.to_datetime(px["date"])
    for t, g in px.sort_values("date").groupby("ticker"):
        c = g["close"].astype(float).reset_index(drop=True)
        if len(c) < 25:
            continue
        last = c.iloc[-1]
        ma50 = c.rolling(50).mean().iloc[-1] if len(c) >= 50 else np.nan
        ma200 = c.rolling(200).mean().iloc[-1] if len(c) >= 200 else np.nan
        hi52, lo52 = c.tail(250).max(), c.tail(250).min()
        rows.append({"ticker": t, "close": float(last), "date": g["date"].iloc[-1].date().isoformat(),
                     "ret_5d": float((last / c.iloc[-6] - 1) * 100) if len(c) > 6 else np.nan,
                     "ret_20d": float((last / c.iloc[-21] - 1) * 100), "ret_60d": float((last / c.iloc[-61] - 1) * 100) if len(c) > 61 else np.nan,
                     "rsi14": _rsi(c), "vs_ma50": float((last / ma50 - 1) * 100) if pd.notna(ma50) else np.nan,
                     "vs_ma200": float((last / ma200 - 1) * 100) if pd.notna(ma200) else np.nan,
                     "pos52": float((last - lo52) / (hi52 - lo52) * 100) if hi52 > lo52 else np.nan})
    tdf = pd.DataFrame(rows)
    if tdf.empty:
        return tdf
    z = lambda s: (s - s.mean()) / (s.std() or 1)  # noqa: E731
    rsi_sc = -(tdf["rsi14"] - 50).abs().where(tdf["rsi14"] > 70, 0) + (tdf["rsi14"] - 50) * 0.5
    tdf["tech_score"] = pd.concat([z(tdf["ret_20d"]), z(tdf["ret_60d"].fillna(0)), z(tdf["vs_ma50"].fillna(0)),
                                   z(tdf["vs_ma200"].fillna(0)), z(rsi_sc.fillna(0))], axis=1).mean(axis=1)
    tdf["tech_signal"] = np.where(tdf["tech_score"] > 0.4, "Bullish", np.where(tdf["tech_score"] < -0.4, "Bearish", "Netral"))
    return tdf


def news_stats(news: pd.DataFrame, days: int = 30) -> pd.DataFrame:
    if news.empty or "tickers" not in news:
        return pd.DataFrame(columns=["ticker", "n_news", "n_7d", "pos_share", "neg_share", "sent_mean"])
    n = news.copy()
    n["published_utc"] = pd.to_datetime(n["published_utc"], utc=True)
    cut = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=days)
    n = n[n["published_utc"] >= cut]
    n = n.assign(ticker=n["tickers"].fillna("").str.split(",")).explode("ticker")
    n = n[n["ticker"].isin(list(C.UNIVERSE))]
    if n.empty:
        return pd.DataFrame(columns=["ticker", "n_news", "n_7d", "pos_share", "neg_share", "sent_mean"])
    wk = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=7)
    g = n.groupby("ticker")
    return pd.DataFrame({"n_news": g.size(), "n_7d": g["published_utc"].apply(lambda s: int((s >= wk).sum())),
                         "pos_share": g["sent"].apply(lambda s: float((s > 0).mean())),
                         "neg_share": g["sent"].apply(lambda s: float((s < 0).mean())),
                         "sent_mean": g["sent"].mean()}).reset_index()


# =============================================================== STREAM real-time + Indeks Risiko Geopolitik
STREAM_SYMBOLS = list(C.STREAM) + [f"{t}.JK" for t in C.UNIVERSE]


def _stream_quotes(raws: list[bytes] | None = None) -> pd.DataFrame:
    raws = raws if raws is not None else fetch_spark(STREAM_SYMBOLS, "5d", "30m")
    df = parse_spark(raws)
    rows = []
    for sym, g in df.groupby("symbol"):
        g = g.sort_values("ts")
        local = g["ts"].dt.tz_convert("UTC").dt.date
        days = sorted(local.unique())
        last = g["close"].iloc[-1]
        prev_day = g[local < days[-1]]["close"].iloc[-1] if len(days) > 1 else g["prev_close"].iloc[-1]
        first = g["close"].iloc[0]
        meta = C.STREAM.get(sym) or {"n": sym.replace(".JK", ""), "g": "Emiten", "w": 0.0, "s": 0}
        rows.append({"symbol": sym, "name": meta.get("n", sym), "group": meta.get("g"), "w": meta.get("w", 0.3),
                     "s": meta.get("s", 1), "last": float(last), "ts": g["ts"].iloc[-1].isoformat(),
                     "chg_1d": float((last / prev_day - 1) * 100) if prev_day else None,
                     "chg_5d": float((last / first - 1) * 100) if first else None,
                     "spark": [round(float(x), 4) for x in g["close"].tail(60)]})
    return pd.DataFrame(rows)


def _geo_news() -> pd.DataFrame:
    parts = []
    for g in C.GEO_QUERIES:
        try:
            d = score_headlines(parse_rss(fetch_rss(g["q"], g.get("lang", "id"))), g["w"], g["topic"])
            parts.append(d)
        except Exception:  # noqa: BLE001
            continue
        time.sleep(0.0 if OFFLINE else 0.3)
    if not parts:
        return pd.DataFrame()
    n = pd.concat(parts, ignore_index=True).drop_duplicates("title")
    n["published_utc"] = pd.to_datetime(n["published_utc"], utc=True)
    return n.sort_values("published_utc", ascending=False)


def geo_risk(quotes: pd.DataFrame, geo: pd.DataFrame) -> dict:
    """IRG 0-100: 50% berita (volume x bobot perang 48 jam) + 50% pasar (VIX, minyak, emas, ETF pertahanan, DXY)."""
    q = quotes.set_index("symbol") if len(quotes) else pd.DataFrame()
    def chg(sym, col="chg_5d"):
        try:
            v = q.loc[sym, col]
            return float(v) if v is not None and np.isfinite(v) else 0.0
        except KeyError:
            return 0.0
    vix = float(q.loc["^VIX", "last"]) if "^VIX" in q.index else 18.0
    comp = {
        "VIX": float(np.clip((vix - 12) / 28, 0, 1)),
        "Minyak 5h": float(np.clip(chg("BZ=F") / 10 + 0.3, 0, 1)),
        "Emas 5h": float(np.clip(chg("GC=F") / 6 + 0.3, 0, 1)),
        "ETF pertahanan 5h": float(np.clip(chg("ITA") / 6 + 0.3, 0, 1)),
        "Dolar (DXY) 5h": float(np.clip(chg("DX-Y.NYB") / 3 + 0.3, 0, 1)),
    }
    market = float(np.mean(list(comp.values())))
    news_c, topics, recent = 0.0, [], pd.DataFrame()
    if len(geo):
        cut = pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=48)
        recent = geo[geo["published_utc"] >= cut]
        # rata-rata bobot risiko per judul (seberapa "perang") + volume berita (skala log, jenuh di ±800 judul/48 jam)
        mean_r = float(recent["risk"].mean()) if len(recent) else 0.0
        vol = float(np.log1p(len(recent)) / np.log1p(800))
        news_c = float(np.clip(0.6 * np.clip((mean_r - 0.35) / 1.2, 0, 1) + 0.4 * np.clip(vol, 0, 1), 0, 1))
        tp = recent.groupby("topic").agg(n=("title", "size"), risk=("risk", "sum"), war=("war", "mean")).reset_index()
        topics = tp.sort_values("risk", ascending=False).to_dict(orient="records")
    gri = round(100 * (0.5 * news_c + 0.5 * market), 1)
    level = "Rendah" if gri < 35 else "Sedang" if gri < 55 else "Tinggi" if gri < 75 else "Sangat tinggi"
    return {"value": gri, "level": level, "news_component": round(100 * news_c, 1), "market_component": round(100 * market, 1),
            "market_parts": {k: round(100 * v, 1) for k, v in comp.items()}, "topics": topics,
            "n_headlines_48h": int(len(recent))}


def segment_pressure(quotes: pd.DataFrame, gri: float) -> list[dict]:
    """Tekanan stream ke profitabilitas per segmen (-100..100): sum(arah x bobot x perubahan 5 hari) + risiko geopolitik."""
    segs = sorted({v["seg"] for v in C.UNIVERSE.values()})
    out = []
    for seg in segs:
        tot, wsum, parts = 0.0, 0.0, []
        for _, r in quotes[quotes["group"] != "Emiten"].iterrows():
            ch = r["chg_5d"]
            if ch is None or not np.isfinite(ch):
                continue
            mult = (C.STREAM.get(r["symbol"], {}).get("seg") or {}).get(seg, 1.0)
            w = (0.5 + r["w"]) * mult
            v = r["s"] * w * float(np.tanh(ch / 4))
            tot, wsum = tot + v, wsum + w
            parts.append({"symbol": r["symbol"], "name": r["name"], "kontribusi": v})
        base = tot / wsum if wsum else 0.0
        geo = -(gri - 40) / 60 * C.GEO_SENS.get(seg, 1.0)
        val = float(np.clip(70 * base + 30 * geo, -100, 100))
        top = sorted(parts, key=lambda p: -abs(p["kontribusi"]))[:5]
        out.append({"segmen": seg, "tekanan": round(val, 1), "geo_sens": C.GEO_SENS.get(seg, 1.0),
                    "penggerak": [{"name": p["name"], "kontribusi": round(p["kontribusi"], 3)} for p in top]})
    return out


def snapshot_stream(lake: Lake, now: dt.datetime | None = None) -> dict:
    """Snapshot pasar intrahari (dipanggil timer tiap 30 menit): Bronze mentah -> Silver per hari -> riwayat IRG di Gold."""
    now = now or dt.datetime.utcnow()
    day, hhmm = now.strftime("%Y-%m-%d"), now.strftime("%H%M")
    raws = fetch_spark(STREAM_SYMBOLS, "5d", "30m")
    for i, r in enumerate(raws):
        lake.write_bytes(B, f"sector/intraday/date={day}/{hhmm}_{i}.json", r)
    quotes = _stream_quotes(raws)
    snap = quotes.drop(columns=["spark"], errors="ignore").copy()
    snap["snapshot_utc"] = pd.Timestamp(now, tz="UTC")
    path = f"sector/stream_intraday/date={day}.parquet"
    old = lake.read_parquet_or_empty(S, path)
    allq = pd.concat([old, snap], ignore_index=True).drop_duplicates(["symbol", "snapshot_utc"], keep="last")
    lake.write_parquet(S, path, allq)
    geo = _geo_news()
    gri = geo_risk(quotes, geo)
    hist = lake.read_parquet_or_empty(G, "sector/irg_history.parquet")
    row = pd.DataFrame([{"snapshot_utc": pd.Timestamp(now, tz="UTC"), "value": gri["value"], "level": gri["level"],
                         "news_component": gri["news_component"], "market_component": gri["market_component"],
                         "n_headlines_48h": gri["n_headlines_48h"]}])
    hist = pd.concat([hist, row], ignore_index=True).drop_duplicates("snapshot_utc", keep="last").sort_values("snapshot_utc").tail(5000)
    lake.write_parquet(G, "sector/irg_history.parquet", hist)
    _MEM["stream_quotes"] = (time.time(), quotes)
    _MEM["geo_news"] = (time.time(), geo)
    return log_step(lake, "stream_snapshot_30m", {"snapshot_utc": now.isoformat() + "Z", "symbols": int(len(quotes)),
                                                   "bronze_files": len(raws), "silver_rows_today": int(len(allq)),
                                                   "irg": gri["value"], "irg_points": int(len(hist))})


def irg_history(lake: Lake, n: int = 200) -> list[dict]:
    h = _cached("irg_hist", 300, lambda: lake.read_parquet_or_empty(G, "sector/irg_history.parquet"))
    if h.empty:
        return []
    h = h.sort_values("snapshot_utc").tail(n)
    return [{"t": pd.Timestamp(r.snapshot_utc).isoformat(), "value": float(r.value)} for r in h.itertuples()]


def stream(lake: Lake, q: dict | None = None):
    def load():
        quotes = _stream_quotes()
        return quotes
    try:
        quotes = _cached("stream_quotes", 300, load)
    except Exception as e:  # noqa: BLE001
        quotes = pd.DataFrame()
        err = str(e)
    else:
        err = None
    geo = _cached("geo_news", 1200, _geo_news)
    gri = geo_risk(quotes, geo)
    press = segment_pressure(quotes, gri["value"]) if len(quotes) else []
    heads = []
    if len(geo):
        for _, r in geo.head(40).iterrows():
            heads.append({"title": r["title"], "url": r["url"], "source": r["source"], "topic": r["topic"],
                          "published_utc": r["published_utc"].isoformat() if pd.notna(r["published_utc"]) else None,
                          "war": round(float(r["war"]), 2), "risk": round(float(r["risk"]), 2), "sent": round(float(r["sent"]), 2)})
    items = [] if quotes.empty else [{k: (None if isinstance(v, float) and not np.isfinite(v) else v) for k, v in rec.items()}
                                     for rec in quotes.to_dict(orient="records")]
    try:
        hist = irg_history(lake)
    except Exception:  # noqa: BLE001
        hist = []
    return 200, {"as_of": dt.datetime.utcnow().isoformat() + "Z", "quotes": items, "geo_risk": gri, "irg_history": hist,
                 "segment_pressure": press, "headlines": heads, "error": err,
                 "catatan": "Bobot w/arah s/pengali segmen adalah asumsi analis (sector_config.py), bukan hasil latih."}


# =============================================================== API sektor
def _clean(v):
    if isinstance(v, (float, np.floating)):
        return None if not np.isfinite(v) else float(v)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (pd.Timestamp, dt.date)):
        return v.isoformat()
    return v


def _rec(df: pd.DataFrame) -> list[dict]:
    return [{k: _clean(v) for k, v in r.items()} for r in df.to_dict(orient="records")]


def overview(lake: Lake, q: dict | None = None):
    mo = model_outputs(lake)
    pred = mo["pred"]
    feat = lake.read_parquet_or_empty(G, "sector/features/features.parquet")
    px = _cached("px_daily", 600, lambda: lake.read_parquet_or_empty(S, "sector/prices_daily.parquet"))
    news = _cached("news_all", 600, lambda: lake.read_parquet_or_empty(S, "sector/news.parquet"))
    tech = technicals(px)
    ns = news_stats(news)
    # rasio terkini
    latest = feat.sort_values("quarter").groupby("ticker").tail(1) if len(feat) else pd.DataFrame()
    # skor model: rata-rata perubahan prediksi (dinormalisasi) — DER dibalik karena turun = membaik
    ms = pd.DataFrame({"ticker": list(C.UNIVERSE)})
    if len(pred):
        p = pred.copy()
        sd = p.groupby("ratio")["delta"].transform(lambda s: s.std() or 1)
        p["z"] = p["delta"] / sd * p["good_dir"].fillna(1)
        ms = ms.merge(p.groupby("ticker")["z"].mean().rename("model_score").reset_index(), on="ticker", how="left")
        p["better"] = ((p["direction"] == "naik") & (p["good_dir"] > 0)) | ((p["direction"] == "turun") & (p["good_dir"] < 0))
        p["worse"] = ((p["direction"] == "turun") & (p["good_dir"] > 0)) | ((p["direction"] == "naik") & (p["good_dir"] < 0))
        cnt = p.groupby("ticker").agg(n_membaik=("better", "sum"), n_memburuk=("worse", "sum")).reset_index()
        ms = ms.merge(cnt, on="ticker", how="left")
    if len(tech):
        ms = ms.merge(tech[["ticker", "tech_score", "tech_signal", "ret_20d", "ret_60d", "rsi14", "vs_ma50", "vs_ma200", "close", "pos52"]],
                      on="ticker", how="left")
    ms = ms.merge(ns, on="ticker", how="left")
    # tekanan stream per segmen (dari cache stream bila sudah ada; tidak memaksa ambil ulang)
    seg_p = {}
    hit = _MEM.get("stream_quotes")
    if hit is not None and len(hit[1]):
        geo = _MEM.get("geo_news", (0, pd.DataFrame()))[1]
        seg_p = {d["segmen"]: d["tekanan"] for d in segment_pressure(hit[1], geo_risk(hit[1], geo)["value"])}
    ms["seg"] = ms["ticker"].map(lambda t: C.UNIVERSE[t]["seg"])
    ms["stream_score"] = ms["seg"].map(lambda s: seg_p.get(s, 0.0) / 50)
    z = lambda s: (s - s.mean()) / (s.std() or 1)  # noqa: E731
    sent = (ms["pos_share"].fillna(0.5) - ms["neg_share"].fillna(0.5))
    comp = (C.COMPOSITE_W["model"] * z(ms.get("model_score", pd.Series(0, index=ms.index)).fillna(0))
            + C.COMPOSITE_W["teknikal"] * z(ms.get("tech_score", pd.Series(0, index=ms.index)).fillna(0))
            + C.COMPOSITE_W["sentimen"] * z(sent.fillna(0))
            + C.COMPOSITE_W["stream"] * ms["stream_score"].fillna(0))
    ms["composite"] = comp
    ms["rank"] = ms["composite"].rank(ascending=False, method="first").astype(int)
    for t, v in C.UNIVERSE.items():
        ms.loc[ms["ticker"] == t, ["name", "color", "highlight", "has_fund"]] = [v["name"], v["c"], bool(v.get("hl")), bool(v["fund"])]
    metrics = mo["metrics"] or {}
    acc = []
    for r, m in (metrics.get("ratios") or {}).items():
        ev = m.get("eval") or {}
        acc.append({"ratio": r, "label": C.RATIOS[r]["label"], "best": m.get("best"), "test_quarter": m.get("test_quarter"),
                    "mae_best": (ev.get(m.get("best")) or {}).get("mae"), "mae_persistence": (ev.get("persistence") or {}).get("mae"),
                    "dir_acc": (ev.get(m.get("best")) or {}).get("dir_acc"), "n_test": (ev.get(m.get("best")) or {}).get("n"),
                    "n_train_rows": m.get("n_train_rows"), "drivers": m.get("drivers", [])})
    lat_cols = ["ticker", "quarter", "period_end"] + [r for r in C.RATIOS] + ["revenue", "net_income"]
    return 200, {
        "universe": [{"ticker": t, **v} for t, v in C.UNIVERSE.items()], "ratios": C.RATIOS,
        "predictions": _rec(pred) if len(pred) else [], "latest": _rec(latest[[c for c in lat_cols if c in latest]]) if len(latest) else [],
        "scores": _rec(ms.sort_values("rank")), "accuracy": acc, "model_source": mo["source"],
        "model": {k: metrics.get(k) for k in ("model_version", "run_id", "trained_at", "trigger", "n_emiten", "n_rows", "quarters")},
        "weights": C.COMPOSITE_W,
    }


def detail(lake: Lake, q: dict | None = None):
    t = (q or {}).get("ticker", "TLKM").upper()
    feat = lake.read_parquet_or_empty(G, "sector/features/features.parquet")
    hist = feat[feat["ticker"] == t].sort_values("quarter") if len(feat) else pd.DataFrame()
    px = lake.read_parquet_or_empty(S, "sector/prices_daily.parquet")
    px = px[px["ticker"] == t].sort_values("date") if len(px) else px
    if len(px):
        px = px.copy()
        px["ma50"] = px["close"].rolling(50).mean()
        px["ma200"] = px["close"].rolling(200).mean()
        px = px.tail(int((q or {}).get("days", 500)))
    news = lake.read_parquet_or_empty(S, "sector/news.parquet")
    if len(news) and "tickers" in news:
        news = news[news["tickers"].fillna("").str.split(",").apply(lambda xs: t in xs)]
        news = news.sort_values("published_utc", ascending=False).head(25)
    pred = model_outputs(lake)["pred"]
    pred = pred[pred["ticker"] == t] if len(pred) else pred
    cols = ["quarter", "period_end"] + list(C.RATIOS) + ["revenue", "net_income", "ebitda", "operating_income", "equity", "assets", "debt"]
    return 200, {"ticker": t, "info": C.UNIVERSE.get(t, {}),
                 "history": _rec(hist[[c for c in cols if c in hist]]) if len(hist) else [],
                 "prices": _rec(px[["date", "close", "ma50", "ma200"]]) if len(px) else [],
                 "news": _rec(news[[c for c in ("title", "url", "source", "published_utc", "sent", "war") if c in news]]) if len(news) else [],
                 "predictions": _rec(pred) if len(pred) else []}


def model_registry(lake: Lake, q: dict | None = None):
    return 200, _registry(lake)


def pipeline_log(lake: Lake, q: dict | None = None):
    df = lake.read_parquet_or_empty(G, LOG_PATH)
    n = min(int((q or {}).get("n", 60)), 500)
    return 200, {"rows": _rec(df.sort_values("ts_utc", ascending=False).head(n)) if len(df) else []}


def accuracy(lake: Lake, q: dict | None = None):
    mo = model_outputs(lake)
    bt = mo["backtest"]
    return 200, {"source": mo["source"], "metrics": mo["metrics"], "backtest": _rec(bt) if len(bt) else []}
