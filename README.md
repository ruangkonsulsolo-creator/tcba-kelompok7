# TCBA Kelompok 7: Prediksi Arah ROE TLKM, ISAT, dan EXCL

Notebook CPU memprediksi arah perubahan ROE TTM (return on equity selama 12 bulan terakhir): `turun`, `stabil`, atau `naik` untuk **1 kuartal (`t+1`)** dan **4 kuartal (`t+4`)** ke depan. Pelatihan memakai CSV lokal, tanpa GPU, harga saham, atau kurs.

## Menjalankan Notebook

1. Dari root proyek, jalankan `uv sync --locked`.
2. Buka folder proyek di VS Code, lalu buka [notebooks/train_local_cpu.ipynb](notebooks/train_local_cpu.ipynb).
3. Pilih **Select Kernel > Python Environments > `.venv`**, lalu klik **Run All**.

Jika `.venv` lama bermasalah di Windows, buat environment terpisah dengan `$env:UV_PROJECT_ENVIRONMENT = '.venv-training'` lalu `uv sync --locked`. Pilih `.venv-training\Scripts\python.exe` sebagai kernel.

Notebook memvalidasi CSV, menampilkan evaluasi *walk-forward*, dan memprediksi arah terbaru per emiten. Ambang kelas ditetapkan dari data train awal. Pada setiap fold, target untuk training harus berasal dari kuartal sebelum kuartal prediksi. Evaluasi ini bukan backtest *point-in-time* yang ketat karena pembagian data mengikuti kuartal, bukan tanggal publikasi laporan.

## Data Masukan

| CSV | Isi dan sumber |
|---|---|
| [fundamentals.csv](data/fundamentals.csv) | Laporan keuangan kuartalan sejak 2015Q1 hingga 2026Q3 untuk TLKM dan ISAT, serta hingga 2026Q2 untuk EXCL. Tautan sumber per baris ada di `source_url`. |
| [bi_rate.csv](data/bi_rate.csv) | Suku bunga acuan bulanan, Januari 2015 hingga Oktober 2026. Seri beralih dari BI Rate lama ke BI 7-Day Reverse Repo Rate pada April 2016. |
| [inflation.csv](data/inflation.csv) | Inflasi umum tahunan (YoY) dari BPS, dicatat bulanan dari Januari 2015 hingga Oktober 2026. |
| [news_quarterly.csv](data/news_quarterly.csv) | Judul berita dari arsip publik Selular.ID untuk TLKM, ISAT, dan EXCL. Lihat [rekap cakupan per emiten dan kuartal](data/news_quarterly_coverage.csv) untuk 2017Q1 hingga 2026Q3. |

Data TLKM 2015–2019 berasal dari Info Memo dan laporan keuangan resmi Telkom. Untuk ISAT dan EXCL pada periode yang sama, pendapatan dan laba kumulatif (YTD) berasal dari rilis emiten dan berita keuangan, sedangkan neraca akhir tahun berasal dari laporan tahunan resmi. Neraca kuartalan yang kosong diisi dari nilai terakhir yang tersedia, tanpa menggunakan kuartal mendatang.

Kuartal berita ditentukan dari tanggal terbit dalam WIB. Satu artikel bisa terkait dengan lebih dari satu emiten. Status `below_target` berarti pencarian di arsip Selular.ID belum menemukan 25 judul yang cocok untuk emiten dan kuartal tersebut, bukan berarti tidak ada berita tambahan di arsip lain.

## Opsi Notebook

- `USE_NEWS = True` (bawaan) memakai fitur sentimen dari judul berita. Ubah ke `False` untuk membandingkan hasil tanpa berita.
- `STABLE_QUANTILE = 1 / 3` menetapkan ambang dari distribusi besar perubahan ROE pada jendela train awal.
- `EXPORT_ARTIFACTS = True` (bawaan) menyimpan keluaran tiap horizon di `artifacts/<run-id>/h1/` dan `artifacts/<run-id>/h4/`.

Untuk memperbarui CSV berita dari arsip publik Selular.ID (opsional, perlu internet), jalankan dari root proyek:

```bash
uv run --locked --extra news-collector python scripts/collect_quarterly_news.py
```

## Pengujian

```bash
uv run --locked python -m pytest
```

## Struktur Proyek

| Folder | Isi |
|---|---|
| `local_training/` | Pembuatan fitur dan label, sentimen, pelatihan, dan evaluasi. |
| `notebooks/` | Notebook pelatihan CPU. |
| `data/` | CSV masukan dan rekap cakupan berita. |
| `scripts/` | Skrip pendukung, termasuk pengumpul berita. |
| `tests/` | Pengujian dengan pytest. |
