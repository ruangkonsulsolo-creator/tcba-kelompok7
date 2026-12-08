# TCBA Kelompok 7 — Prediksi Arah Rasio Profitabilitas TLKM · ISAT · EXCL di Azure

Panduan lengkap langkah demi langkah ada di **`Panduan_Proyek_TCBA_Kelompok7.pdf`**. README ini ringkasan cara menjalankan.

## Arsitektur singkat
```
Yahoo Finance / Frankfurter / Google News RSS / GDELT / CSV manual (IDX, BI, BPS)
        │  (ADF schedule trigger, hari bursa 17:30 WIB  |  ADF storage-event trigger untuk CSV baru)
        ▼
Azure Data Factory ──► Azure Function (ingest) ──► ADLS Gen2  bronze/  (data ASLI: JSON/XML/CSV, tidak diubah)
        │                                                     silver/  (PARQUET: bersih, tipe benar, dedup, sentimen)
        ├─ Copy activity CSV → PARQUET ───────────────────►   silver/manual/
        └─ Azure Function build_gold ─────────────────────►   gold/features/ (PARQUET: fitur kuartalan + label)
                                                             gold/ml/      (prediksi, metrik, model, log retrain)
Azure ML (command job, cluster 0–1 node)  ◄── retrain: ADF mingguan · ADF saat laporan keuangan baru · manual
Azure Function API (/api/predictions …) ──► Dashboard web (Static Website: tabel + grafik)  [+ Power BI opsional]
Azure AI Language F0 (sentimen) · Key Vault · Managed Identity/RBAC · Log Analytics · Budget alert
```

## 1) Coba lokal dulu (gratis, ±5 menit)
```bash
make setup          # atau: python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
make local          # data SINTETIS -> Bronze -> Silver -> Gold -> 4x training
make serve          # buka http://localhost:8000
make test
```
> Data sintetis diberi penanda `SAMPLE`. Jangan dipakai untuk laporan.

## 2) Deploy ke Azure (oleh pemilik akun — Jonnathan)
```bash
az login
cp config/project.env.example config/project.env   # isi email, UPN teman, region
make azure-check azure-core azure-kv azure-func azure-aml azure-adf azure-web azure-team
```
Urutan penting: `azure-aml` sebelum `azure-adf` tidak wajib, tetapi `azure-func` harus sebelum `azure-adf` (ADF butuh host key Function).

## 3) Data asli (Raihan)
```bash
export LAKE_MODE=adls LAKE_ACCOUNT=<st...lake...>
python scripts/backfill_prices.py --start 2014-01-01
python scripts/backfill_news_gdelt.py --start 2017Q1 --end 2026Q3
python scripts/upload_bronze.py manual --name bi_rate --file data/bi_rate.csv
python scripts/upload_bronze.py manual --name inflation --file data/inflation.csv
python scripts/upload_bronze.py manual --name fundamentals --file data/fundamentals.csv   # memicu retrain
```

## 4) Harian
```bash
make cost      # cek biaya & resource berisiko
```

## Model v3 — data 10 tahun + proyeksi mekanis (Nov 2026)
- **Data**: fundamental TLKM/ISAT/EXCL kini 2015Q1–2026Q3 (sebelumnya 2020+), BI-Rate & inflasi 2015–2026.
  Baris berlabel 67 → 128. TLKM 2015–2019 dari Info Memo/laporan keuangan resmi Telkom. ISAT & EXCL
  2015–2019: pendapatan & laba YTD dari rilis/berita keuangan (link per baris di `source_url`), neraca
  akhir tahun dari laporan tahunan resmi; neraca Q1–Q3 tidak tersedia publik → diinterpolasi untuk LABEL
  (ditandai `total_equity_interp`), sedangkan FITUR proyeksi memakai neraca terakhir yang sudah dirilis (point-in-time).
  BI-Rate: BI Rate lama s.d. Mar-2016, BI 7-Day RR Rate sejak Apr-2016 (ada lompatan karena ganti instrumen).
- **Fitur baru** `roe_proj_delta` (Gold): proyeksi ROE TTM kuartal depan = laba TTM − laba kuartal yang keluar
  dari jendela TTM + run-rate 2 kuartal terakhir, dibagi ekuitas rata-rata dengan pola musiman ekuitas (dividen).
- **Kandidat model baru** `proyeksi_mekanis` (`ProjectionRule` di `aml/src/tcba_model.py`): arah = ambang 'stabil'
  yang sama dengan label; tidak ada parameter arah yang dilatih. Dipilih otomatis lewat validasi walk-forward.
- **Hasil uji jujur (walk-forward, tanpa data masa depan)**, ambang stabil ±0,91 pp, 3 kelas seimbang:

  | Evaluasi | n prediksi | Akurasi | Macro-F1 |
  |---|---|---|---|
  | Uji 2023Q4–2026Q2 (model terpilih) | 32 | **75,0%** | 0,74 |
  | Walk-forward penuh 2017Q4–2026Q2 | 104 | **64,4%** | 0,64 |
  | Baseline persistence (uji) | 32 | 28,1% | 0,27 |
  | Model lama `random_forest|lengkap` (uji) | 32 | 59,4% | 0,60 |

  Per emiten (walk-forward penuh): TLKM 69%, ISAT 66%, EXCL 59%. Horizon tahun depan (4 kuartal) masih lemah (±38–52%).

## Model v5 — tiga prediksi: Real-time, Kuartal depan, Tahun depan (Nov 2026)
| Prediksi | Model | Berubah kapan |
|---|---|---|
| **Real-time** (`?model=realtime`) | terbaik di antara kandidat yang memakai data harian (pasar, makro, sentimen) | setiap 5 menit saat dashboard dibuka; dicatat tiap 30 menit jam bursa |
| **Kuartal depan** | terbaik dari semua kandidat (saat ini proyeksi mekanis v3) | saat laporan keuangan baru + retrain |
| **Tahun depan** (`?horizon=4`) | terbaik dari semua kandidat, horizon 4 kuartal | saat laporan keuangan baru + retrain |

- **Data langsung**: `predict_live?model=realtime` mengambil harga Yahoo, kurs Frankfurter, dan berita Google News
  langsung dari sumber (paralel, cache 5 menit `REALTIME_TTL_SECONDS`), digabung dengan riwayat Silver.
- **Faktor penggerak**: tiap prediksi real-time membawa `faktor` = sumbangan tiap fitur harian ke skor arah
  (P naik − P turun), dihitung dengan mengganti satu fitur ke nilai tengah data latih.
- **Berita makro & geopolitik**: `MACRO_NEWS_QUERY` (rupiah, IHSG, suku bunga, perang dagang, geopolitik), dinilai
  sentimennya dan ditampilkan sebagai konteks. Belum dipakai model karena arsip historisnya belum ada.
- **Riwayat**: Function timer `realtime_snapshot` (tiap 30 menit, Senin–Jumat 08.00–16.30 WIB) menyimpan respons
  mentah ke Bronze dan mencatat prediksi ke `gold/ml/history/realtime.parquet`; `build_gold` malam juga mencatat.
  Saat model real-time baru dipakai, 30 hari ke belakang dihitung mundur. Endpoint `/api/realtime_history`.
- **Akurasi jujur**: tab Akurasi pada mode Real-time menampilkan model real-time dibanding model v3.
- Offline/tes: `TCBA_REALTIME_FETCH=0` (pakai Silver saja). `make gold-now`, `make retrain-now`.

## API untuk dashboard / Power BI (GET, wajib login: `POST /api/login` → `Authorization: Bearer <token>`; hanya /api/health publik)
| Endpoint | Isi |
|---|---|
| `/api/predictions?horizon=1\|4` | prediksi batch hasil retrain terakhir (1 = kuartal depan, 4 = tahun depan) |
| `/api/predict_live?ticker=&horizon=&bi_rate=…` | inferensi real-time dari data 90 hari terakhir (+ simulasi what-if) |
| `/api/evaluation?horizon=` | prediksi yang pernah dibuat vs nilai aktual setelah laporan terbit |
| `/api/analysis?ratio=roe\|roa\|npm&lag=next\|same&ticker=` | uji korelasi + regresi panel + kontribusi blok pasar/makro/sentimen |
| `/api/predict_live?model=realtime` | prediksi real-time + faktor penggerak + berita makro/geopolitik |
| `/api/realtime_history?days=` | riwayat prediksi real-time (alias `/api/prediksi_harian`) |
| `/api/backtest`, `/api/metrics`, `/api/retrain_log`, `/api/ratios`, `/api/prices` | evaluasi model, riwayat retrain, rasio, harga |

## Struktur folder
| Folder | Isi |
|---|---|
| `functions/` | Azure Function App (Python v2) + paket `tcba` (lake, sumber, Silver, Gold, API, retrain) |
| `aml/` | `src/train.py` (scikit-learn), template job Azure ML |
| `adf/` | JSON linked service, dataset, pipeline, trigger Data Factory |
| `infra/` | Skrip Azure CLI bernomor (00–08), cost guard, pause, destroy |
| `web/` | Dashboard statis (HTML + Chart.js) |
| `scripts/` | Data sampel, backfill, unggah Bronze, runner lokal, server lokal |
| `data_templates/` | Template CSV laporan keuangan, BI rate, inflasi |
| `sql/` | View Synapse serverless (opsional) |
| `tests/` | Pytest |

## Modul Sektor & Dashboard Dinamis (TeleProfit Radar)

> Logo 20 emiten diunduh saat deploy oleh `infra/96_logos.sh` (`make logos`) ke `web/logo/`; bila gagal, dashboard menampilkan lencana ticker.

Pengembangan dari model utama (TLKM/ISAT/EXCL, ROE 10 tahun) menjadi **20 emiten telekomunikasi** dan **6 rasio**
(ROE, ROA, NPM, EBITDA margin, OPM, DER), ditambah **data stream global** dan **risiko geopolitik**.

| Lapisan | Isi |
|---|---|
| Sumber batch | Yahoo Finance fundamentals-timeseries (laporan kuartalan 18 emiten), harga harian 2 tahun (spark, 20 simbol/permintaan) |
| Sumber stream | 33 simbol: 15 indeks (IHSG, S&P 500, Nasdaq Composite, Nasdaq 100, Dow, SOX, Nikkei, Hang Seng, Shanghai, KOSPI, STI, Sensex, FTSE, DAX, ASX), ETF teknologi XLK, emas, perak, WTI, Brent, gas, tembaga, gandum, USD/EUR/SGD/CNY/JPY-IDR, DXY, US10Y, VIX, ETF pertahanan, Bitcoin; Google News 10 topik geopolitik |
| Bobot perang | Tiap simbol punya bobot keterkaitan perang `w` dan arah dampak `s` (`functions/tcba/sector_config.py`); kata kunci perang membobot judul berita |
| Indeks Risiko Geopolitik | 50% berita 48 jam (volume × bobot topik × kata perang) + 50% pasar (VIX, minyak, emas, ETF pertahanan, DXY) |
| Model | `aml/src/train_sector.py` di Azure ML: persistence vs mean-revert vs Ridge panel (fitur rasio + pasar + stream global), uji maju-bertahap, pilih MAE terkecil per rasio |
| API | `/api/sector`, `/api/sector_detail?ticker=`, `/api/stream` (cache 5 menit), `/api/sector_accuracy`; job `POST /api/sector_ingest`, `POST /api/sector_retrain` |
| Jadwal | ingest tiap hari kerja 18.15 WIB (retrain otomatis bila ada kuartal baru), retrain tiap Sabtu 08.00 WIB |
| Dashboard | `web/index.html` (dashboard lama: `web/klasik.html`) — auto-refresh 60 detik |

Deploy: `make deploy-func && make sector`. Tes lokal tanpa internet: `TCBA_SECTOR_OFFLINE=1` (fixture `sector_fixtures.py`, **data contoh**).

Keterbatasan: sumber otomatis hanya menyediakan ±5 kuartal per emiten, jadi data latih masih kecil; bobot stream & geopolitik
adalah asumsi analis (ditampilkan di dashboard), bukan hasil latih. Riwayat bertambah tiap kuartal karena Silver digabung, bukan ditimpa.

## Pipeline tunggal & token akses (revisi setelah presentasi, Des 2026)

**Satu pipeline ADF `pl_tcba7`** (folder `TCBA7`), setiap tahap terlihat sebagai aktivitas sendiri:

```
1_Ingest_ke_Bronze -> 2_Bronze_ke_Silver -> 3_Silver_ke_Gold -> 4a_SiapLatih -> 4b_PerluRetrain (If retrain) -> 4c_TungguPelatihan (Until job Azure ML selesai) -> 4d_VersiModel -> 5_Scoring_Prediksi
```

| Trigger | Jadwal | retrain |
|---|---|---|
| `tr_tcba7_harian` | Senin–Jumat 18:15 WIB | false → scoring harian dengan model terakhir |
| `tr_tcba7_retrain_mingguan` | Sabtu 08:00 WIB | **true** (trigger retrain terpisah) |
| `tr_tcba7_retrain_laporan` | file baru di `bronze/manual/fundamentals/` | **true** (trigger retrain terpisah) |

Pipeline & trigger versi lama dihentikan dan dipindah ke folder `arsip_v1 (nonaktif)`. Pasang: `make pipeline`
(`UJI_RETRAIN=1 make pipeline` untuk uji jalan dengan retrain).

**Token akses API.** Semua endpoint data memakai function key (header `x-functions-key`). Dashboard meminta token
sekali lalu menyimpannya di browser; token tidak ditulis di kode web. Token dibuat per orang dan bisa dicabut:
`make akses` (atau `TOKEN_NAMES="dosen raihan" make akses`). Skrip yang sama membatasi jumlah instance Function App
dan, dengan `ADF_MEMBER=email`, mengundang anggota tim serta memberi peran *Data Factory Contributor*.

## CI/CD

- **CI** (`.github/workflows/ci.yml`): setiap push/PR menjalankan `pytest` dan pipeline lokal end-to-end.
- **CD** (`.github/workflows/deploy.yml`): setiap merge ke `main` yang mengubah `functions/`, `aml/`, `web/`, `adf/`
  atau `infra/` → tes → deploy Function App → unggah dashboard → pasang pipeline `pl_tcba7` + trigger → uji jalan
  pipeline (harus Succeeded) → cek API (health 200, tanpa token 401). Bisa juga dijalankan manual (*Run workflow*).
- Login Azure memakai **OIDC** (federated credential untuk branch `main`), dibuat sekali dengan `infra/99_cd_oidc.sh`;
  tidak ada password/secret Azure yang disimpan di GitHub. Variabel repo: `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`,
  `AZURE_SUBSCRIPTION_ID`.

## Versi model, login, dan log pipeline (finalisasi, Des 2026)

**Versioning model (champion/challenger).** Setiap retrain (job Azure ML `train_sector.py`) menghasilkan:
1. model terdaftar di **Azure ML Model Registry** `tcba7-sektor` (versi naik otomatis, lewat MLflow) beserta metrik per rasio;
2. salinan di Gold `ml/registry/v{N}/` + `registry.json` (dicatat aktivitas ADF `4d_VersiModel` / Function `sector_register`).

Versi baru **dipromosikan ke production hanya bila skornya ≥ production** (skor = rata-rata perbaikan MAE terhadap
baseline persistence pada 6 rasio). Bila lebih buruk, versi baru tercatat sebagai *kandidat* dan production tidak
berubah. `5_Scoring_Prediksi` selalu memakai versi **production** → yang dipakai adalah versi terbaik yang sudah
teruji, bukan otomatis yang paling baru. Daftar versi: `GET /api/sector_registry` dan tab *Model & akurasi*.

**Jadwal & pemicu (Data Factory, satu pipeline `pl_tcba7`).**

| Trigger | Kapan | retrain | Isi |
|---|---|---|---|
| `tr_tcba7_harian` | Senin–Jumat 18.15 WIB (setelah bursa tutup 16.00) | false | ingest → Bronze → Silver → Gold → scoring dengan model production |
| `tr_tcba7_retrain_mingguan` | Sabtu 08.00 WIB | true | sama + latih ulang di Azure ML → versi baru → promosi bila lebih baik → scoring |
| `tr_tcba7_retrain_laporan` | saat file laporan baru masuk `bronze/manual/fundamentals/` | true | sama dengan mingguan, langsung saat laporan terbit |

**Login dashboard.** `POST /api/login` (username + password) → token HMAC 12 jam. Password di-hash PBKDF2 (hash di
Key Vault `dashboard-users`, password asli per akun di Key Vault `pwd-<username>`). Buat/ubah akun: `infra/98b_login.sh`.

**Log ingest/pipeline.** Setiap tahap (`1_ingest_ke_bronze` … `5_scoring_prediksi`, `4d_versi_model`,
`stream_snapshot_30m`) menulis satu baris ke `gold/sector/logs/pipeline_log.parquet` (waktu, tahap, status, jumlah file/
baris). Lihat di `GET /api/sector_log` atau tab *Model & akurasi*. Jejak detail ada di Application Insights.

**Penyimpanan.** Data lake ADLS Gen2 berformat **Parquet** (bukan Delta Lake). Di kontainer `silver`, yang dipakai
`pl_tcba7` hanya folder `sector/`; `market/`, `macro/`, `news/`, `manual/`, `manual_clean/` adalah keluaran versi lama
(`arsip_v1`) dan `delta/` adalah uji coba Delta Lake yang tidak dipakai.
