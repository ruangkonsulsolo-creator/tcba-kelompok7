"""Azure Function App — Kelompok 7 TCBA (Python v2 programming model).

Endpoint (prefix /api):
  Dipanggil ADF (butuh function key):
    POST ingest_market | ingest_fx | ingest_news | bronze_to_silver | build_gold | ml_retrain
  API dashboard (hanya baca, WAJIB login: POST /api/login -> token, lalu header Authorization: Bearer <token>; hanya /health publik):
    GET  health | predictions | backtest | retrain_log | metrics | ratios | prices
    GET  predict_live   inferensi real-time dari data terbaru (+ simulasi what-if lewat query)
    GET  evaluation     prediksi yang pernah dibuat vs nilai aktual yang sudah terbit
    GET  analysis       uji korelasi & regresi pengaruh pasar/makro/sentimen terhadap rasio profitabilitas
    GET  realtime_history    riwayat prediksi real-time (tiap 30 menit jam bursa + harian); alias: prediksi_harian
  Parameter ?model=realtime pada predict_live/predictions/metrics/backtest = model real-time.
  Parameter ?horizon=4 pada predictions/backtest/metrics/predict_live/evaluation = prediksi tahun depan.
  API prediksi on-demand (butuh function key):
    POST predict
"""
import json
import logging
import re

import azure.functions as func

from tcba import api, gold, jobs, silver
from tcba.lake import Lake

app = func.FunctionApp(http_auth_level=func.AuthLevel.FUNCTION)
_lake = None


def lake() -> Lake:
    global _lake
    if _lake is None:
        _lake = Lake()
    return _lake


def _json(obj, status: int = 200) -> func.HttpResponse:
    return func.HttpResponse(json.dumps(obj, ensure_ascii=False, default=str), status_code=status,
                             mimetype="application/json")


def _body(req: func.HttpRequest) -> dict:
    try:
        return req.get_json() or {}
    except ValueError:
        return {}


def _run(name: str, fn):
    try:
        out = fn()
        logging.info("%s -> %s", name, json.dumps(out, default=str)[:2000])
        # ADF Azure Function activity menganggap HTTP 200 = sukses; 500 = gagal (lalu retry).
        return _json(out, 500 if out.get("status") == "failed" else 200)
    except Exception as e:
        logging.exception("%s gagal", name)
        return _json({"job": name, "status": "failed", "error": str(e)}, 500)


# ----------------------------------------------------------------------------- jobs (ADF)
@app.route(route="ingest_market", methods=["POST"])
def ingest_market(req: func.HttpRequest) -> func.HttpResponse:
    days = int(_body(req).get("days", 10))
    return _run("ingest_market", lambda: jobs.ingest_market(lake(), days=days))


@app.route(route="ingest_fx", methods=["POST"])
def ingest_fx(req: func.HttpRequest) -> func.HttpResponse:
    days = int(_body(req).get("days", 15))
    return _run("ingest_fx", lambda: jobs.ingest_fx(lake(), days=days))


@app.route(route="ingest_news", methods=["POST"])
def ingest_news(req: func.HttpRequest) -> func.HttpResponse:
    return _run("ingest_news", lambda: jobs.ingest_news(lake()))


@app.route(route="bronze_to_silver", methods=["POST"])
def bronze_to_silver(req: func.HttpRequest) -> func.HttpResponse:
    max_new = _body(req).get("max_new_sentiment")
    return _run("bronze_to_silver", lambda: silver.run_silver(lake(), None if max_new is None else int(max_new)))


@app.route(route="build_gold", methods=["POST"])
def build_gold(req: func.HttpRequest) -> func.HttpResponse:
    return _run("build_gold", lambda: gold.build_features(lake()))


@app.route(route="ml_retrain", methods=["POST"])
def ml_retrain(req: func.HttpRequest) -> func.HttpResponse:
    trigger = re.sub(r"[^a-zA-Z0-9_]", "", str(_body(req).get("trigger", "manual")))[:40] or "manual"
    from tcba import retrain  # import berat (azure-ai-ml) hanya saat dibutuhkan
    return _run("ml_retrain", lambda: retrain.submit(trigger))


@app.route(route="sector_ingest", methods=["POST"])
def sector_ingest(req: func.HttpRequest) -> func.HttpResponse:
    from tcba import sector
    b = _body(req)
    def job():
        out = sector.ingest(lake(), years=str(b.get("range", "2y")))
        if b.get("retrain") or out.get("new_quarters"):
            try:
                out["retrain"] = sector.submit_retrain("laporan_baru" if out.get("new_quarters") else "manual")
            except Exception as e:  # noqa: BLE001
                out["retrain"] = {"status": "failed", "error": str(e)}
        return out
    return _run("sector_ingest", job)


# Tahap pipeline tunggal pl_tcba7 (ADF memanggil berurutan): Bronze -> Silver -> Gold -> Scoring
@app.route(route="sector_bronze", methods=["POST"])
def sector_bronze(req: func.HttpRequest) -> func.HttpResponse:
    from tcba import sector
    rng = re.sub(r"[^0-9a-z]", "", str(_body(req).get("range", "2y")))[:4] or "2y"
    return _run("sector_bronze", lambda: sector.stage_bronze(lake(), rng))


@app.route(route="sector_silver", methods=["POST"])
def sector_silver(req: func.HttpRequest) -> func.HttpResponse:
    from tcba import sector
    return _run("sector_silver", lambda: sector.stage_silver(lake()))


@app.route(route="sector_gold", methods=["POST"])
def sector_gold(req: func.HttpRequest) -> func.HttpResponse:
    from tcba import sector
    return _run("sector_gold", lambda: sector.stage_gold(lake()))


@app.route(route="sector_register", methods=["POST"])
def sector_register(req: func.HttpRequest) -> func.HttpResponse:
    from tcba import sector
    return _run("sector_register", lambda: sector.register_model(lake()))


@app.route(route="sector_score", methods=["POST"])
def sector_score(req: func.HttpRequest) -> func.HttpResponse:
    from tcba import sector
    return _run("sector_score", lambda: sector.stage_score(lake()))


@app.route(route="sector_retrain", methods=["POST"])
def sector_retrain(req: func.HttpRequest) -> func.HttpResponse:
    from tcba import sector
    trigger = re.sub(r"[^a-zA-Z0-9_]", "", str(_body(req).get("trigger", "manual")))[:40] or "manual"
    return _run("sector_retrain", lambda: sector.submit_retrain(trigger))


@app.route(route="sector_job_status", methods=["POST"])
def sector_job_status(req: func.HttpRequest) -> func.HttpResponse:
    from tcba import sector
    name = re.sub(r"[^a-zA-Z0-9_\-]", "", str(_body(req).get("name", "")))[:80]
    return _run("sector_job_status", lambda: sector.job_status(name))


@app.route(route="sector_snapshot", methods=["POST"])
def sector_snapshot(req: func.HttpRequest) -> func.HttpResponse:
    from tcba import sector
    return _run("sector_snapshot", lambda: sector.snapshot_stream(lake()))


# Modul sektor — pembagian penjadwalan:
#   * Data Factory (adf/pipeline/pl_sector_*.json) mengorkestrasi batch: ingest harian 18:15 WIB,
#     retrain mingguan Sabtu 08:00 WIB, dan ingest+retrain saat file laporan baru diunggah ke bronze/manual/fundamentals/.
#   * Timer di bawah ini mengambil snapshot pasar real-time tiap 30 menit pada jam bursa
#     (08:15–16:45 WIB = 01:15–09:45 UTC, Senin–Jumat; selang 15 menit dari realtime_snapshot agar tidak bentrok batas Yahoo) ke Bronze/Silver/Gold.
@app.timer_trigger(schedule="0 15,45 1-9 * * 1-5", arg_name="timer", run_on_startup=False, use_monitor=False)
def sector_stream_snapshot(timer: func.TimerRequest) -> None:
    from tcba import sector
    try:
        logging.info("sector_stream_snapshot %s", json.dumps(sector.snapshot_stream(lake()), default=str))
    except Exception:  # noqa: BLE001
        logging.exception("sector_stream_snapshot gagal")


# ----------------------------------------------------------------------------- API dashboard (read-only, wajib token)
def _api(name: str, req: func.HttpRequest) -> func.HttpResponse:
    if name != "health":
        from tcba import auth
        if not auth.require(req.headers):
            return _json({"error": "perlu login"}, 401)
    try:
        status, payload = api.ROUTES[name](lake(), dict(req.params))
        return _json(payload, status)
    except Exception as e:
        logging.exception("api %s gagal", name)
        return _json({"error": str(e)}, 500)


@app.route(route="login", methods=["POST"], auth_level=func.AuthLevel.ANONYMOUS)
def login(req: func.HttpRequest) -> func.HttpResponse:
    from tcba import auth
    b = _body(req)
    try:
        status, payload = auth.login(str(b.get("username", ""))[:64], str(b.get("password", ""))[:128])
    except Exception as e:  # noqa: BLE001
        logging.exception("login gagal")
        return _json({"error": str(e)}, 500)
    logging.info("login %s -> %s", str(b.get("username", ""))[:64], status)
    return _json(payload, status)


@app.route(route="sector_registry", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def sector_registry(req): return _api("sector_registry", req)


@app.route(route="sector_log", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def sector_log(req): return _api("sector_log", req)


@app.route(route="health", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def health(req): return _api("health", req)


@app.route(route="predictions", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def predictions(req): return _api("predictions", req)


@app.route(route="backtest", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def backtest(req): return _api("backtest", req)


@app.route(route="retrain_log", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def retrain_log(req): return _api("retrain_log", req)


@app.route(route="metrics", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def metrics(req): return _api("metrics", req)


@app.route(route="ratios", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def ratios(req): return _api("ratios", req)


@app.route(route="prices", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def prices(req): return _api("prices", req)


@app.route(route="predict_live", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def predict_live(req): return _api("predict_live", req)


@app.route(route="evaluation", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def evaluation(req): return _api("evaluation", req)


@app.route(route="analysis", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def analysis(req): return _api("analysis", req)


@app.route(route="sector", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def sector_api(req): return _api("sector", req)


@app.route(route="sector_detail", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def sector_detail(req): return _api("sector_detail", req)


@app.route(route="sector_accuracy", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def sector_accuracy(req): return _api("sector_accuracy", req)


@app.route(route="stream", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def stream_api(req): return _api("stream", req)


@app.route(route="prediksi_harian", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def prediksi_harian(req): return _api("prediksi_harian", req)


@app.route(route="realtime_history", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def realtime_history(req): return _api("realtime_history", req)


# Prediksi real-time terjadwal: tiap 30 menit, Senin-Jumat 08:00-16:30 WIB (01:00-09:30 UTC).
# Mengambil harga/kurs/berita terbaru (disimpan juga ke Bronze) lalu mencatat prediksi ke riwayat real-time.
@app.timer_trigger(schedule="0 */30 1-9 * * 1-5", arg_name="timer", run_on_startup=False, use_monitor=False)
def realtime_snapshot(timer: func.TimerRequest) -> None:
    from tcba.live import snapshot_realtime
    try:
        logging.info("realtime_snapshot %s", snapshot_realtime(lake(), save=True, source="terjadwal"))
    except Exception:  # noqa: BLE001
        logging.exception("realtime_snapshot gagal")


@app.route(route="predict", methods=["POST"])
def predict(req: func.HttpRequest) -> func.HttpResponse:
    try:
        status, payload = api.predict(lake(), _body(req))
        return _json(payload, status)
    except Exception as e:
        logging.exception("predict gagal")
        return _json({"error": str(e)}, 500)
