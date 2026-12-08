// TeleProfit Radar — dashboard dinamis TCBA Kelompok 7.
// Membaca API Azure Function: /api/sector (batch: prediksi 6 rasio, skor, akurasi), /api/stream (real-time, cache 5 menit),
// /api/sector_detail (per emiten). Data stream diperbarui otomatis tiap 60 detik, data batch tiap 5 menit.
const API = (window.TCBA_API_BASE || "").replace(/\/$/, "") + "/api/";
const LOGOS = window.TCBA_LOGOS || {};          // opsional: override per ticker; default logo/<ticker>.png
const RK = ["roe", "roa", "npm", "ebitda_m", "opm", "der"];
const S = { sector: null, stream: null, tab: "ringkasan", seg: "Semua", sort: "composite", emiten: "TLKM", ratio: "roe",
            picks: ["TLKM", "ISAT", "EXCL"], charts: {}, lastStream: 0, lastSector: 0, timer: null, perf: "sektor", lb: "skor" };
const TITLES = {
  ringkasan: ["Ringkasan", "Pantau prediksi profitabilitas dan aktivitas pasar 20 emiten telekomunikasi secara langsung."],
  prediksi: ["Prediksi 6 rasio", "Nilai kuartal berikutnya hasil model Azure ML untuk setiap emiten dan rasio."],
  leaderboard: ["Leaderboard", "Lima sudut pandang: model, teknikal, volume berita, sentimen, dan skor gabungan."],
  stream: ["Stream & geopolitik", "Pasar global, komoditas, kurs, dan berita geopolitik yang memengaruhi sektor."],
  detail: ["Detail emiten", "Riwayat rasio, prediksi, harga saham, dan berita per emiten."],
  komparasi: ["Komparasi", "Bandingkan profil rasio dan perubahan yang diprediksi antar-emiten."],
  model: ["Model & akurasi", "Hasil uji maju-bertahap model Azure ML terhadap baseline persistence."],
};
const fmt = (v, d = 1) => (v == null || !isFinite(v) ? "–" : Number(v).toLocaleString("id-ID", { minimumFractionDigits: d, maximumFractionDigits: d }));
const sgn = (v, d = 1) => (v == null || !isFinite(v) ? "–" : (v > 0 ? "+" : "") + fmt(v, d));
const $ = (s, el = document) => el.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const ago = iso => { if (!iso) return ""; const m = (Date.now() - new Date(iso)) / 60000; return m < 60 ? `${Math.max(1, m | 0)} mnt lalu` : m < 1440 ? `${(m / 60) | 0} jam lalu` : `${(m / 1440) | 0} hari lalu`; };

async function get(path) {
  const r = await tcbaFetch(API + path, { cache: "no-store" });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}
function toast(msg) { const t = $("#toast"); t.textContent = msg; t.hidden = false; clearTimeout(toast.h); toast.h = setTimeout(() => (t.hidden = true), 4000); }
function info(t) { return (S.sector?.universe || []).find(u => u.ticker === t) || { ticker: t, name: t, c: "#6b7a8f", seg: "" }; }
function logo(t, size = "") {
  const u = info(t); const src = LOGOS[t] || `logo/${t.toLowerCase()}.png`;
  // bila file logo gagal dimuat, tampilkan lencana ticker berwarna
  return `<span class="logo ${size}" title="${esc(u.name)}"><img src="${src}" alt="Logo ${esc(u.name)}" loading="lazy"
    onerror="this.parentNode.classList.add('badge');this.parentNode.style.background='${u.c}';this.replaceWith('${t}')"></span>`;
}
function emCell(t) { const u = info(t); return `<div class="em">${logo(t)}<div class="nm"><b>${t}</b><span>${esc(u.name)}</span></div></div>`; }
function cls(p) { if (!p) return "na"; const good = (p.direction === "naik" && p.good_dir > 0) || (p.direction === "turun" && p.good_dir < 0); return p.direction === "stabil" ? "fl" : good ? "up" : "dn"; }
const ARW = { naik: "▲", turun: "▼", stabil: "■" };
const rlabel = r => S.sector?.ratios?.[r]?.label || r;
const runit = r => (S.sector?.ratios?.[r]?.unit === "x" ? "x" : "%");
const predOf = (t, r) => (S.sector?.predictions || []).find(p => p.ticker === t && p.ratio === r);
const scoreOf = t => (S.sector?.scores || []).find(s => s.ticker === t) || {};
function chart(id, cfg) { if (S.charts[id]) S.charts[id].destroy(); const el = document.getElementById(id); if (!el) return; S.charts[id] = new Chart(el, cfg); return S.charts[id]; }
Chart.defaults.font.family = "Inter"; Chart.defaults.color = "#6b7280"; Chart.defaults.borderColor = "#eef0f3"; Chart.defaults.plugins.legend.labels.boxWidth = 12;

// ------------------------------------------------------------------ status & refresh
function setLive(ok, txt, sub) { $("#live-dot").className = "dot " + (ok ? "on" : "err"); $("#live-t").textContent = txt; $("#live-s").textContent = sub || ""; }
async function loadSector(force) {
  if (!force && S.sector && Date.now() - S.lastSector < 300000) return;
  S.sector = await get("sector"); S.lastSector = Date.now();
  $("#em-list").innerHTML = (S.sector.universe || []).map(u => `<option value="${u.ticker} · ${esc(u.name)}">`).join("");
}
async function loadStream() { S.stream = await get("stream"); S.lastStream = Date.now(); }
async function refresh(force = false) {
  try {
    await Promise.all([loadSector(force), loadStream()]);
    const m = S.sector.model || {};
    const src = { azure_ml: "model Azure ML", function_fallback: "model cadangan Function", belum_ada: "model belum dilatih" }[S.sector.model_source] || "";
    setLive(!S.stream.error, S.stream.error ? "Stream tertunda (pakai data batch)" : "LIVE · data stream", `diperbarui ${new Date().toLocaleTimeString("id-ID")} · ${src}`);
    renderAll();
  } catch (e) {
    setLive(false, "Gagal memuat data", e.message); toast("API belum merespons: " + e.message);
    if (S.sector) renderAll();
  }
}
function schedule() { clearInterval(S.timer); if ($("#auto").checked) S.timer = setInterval(() => refresh(false), 60000); }

// ------------------------------------------------------------------ ticker tape
function renderTape() {
  const q = S.stream?.quotes || [];
  const order = ["Emiten", "Indeks", "Komoditas", "Kurs", "Risiko"];
  const items = [...q].sort((a, b) => order.indexOf(a.group) - order.indexOf(b.group)).map(x => {
    const c = x.chg_1d; const em = x.group === "Emiten";
    const name = em ? x.symbol.replace(".JK", "") : x.name;
    return `<span class="tk">${em ? logo(name, "xs") : ""}<b>${esc(name)}</b><span class="v">${fmt(x.last, x.last > 1000 ? 0 : 2)}</span><span class="${c >= 0 ? "u" : "d"}">${c == null ? "" : (c >= 0 ? "+" : "−") + fmt(Math.abs(c), 2) + "%"}</span></span>`;
  }).join("");
  $("#tape").innerHTML = items + items;
}

// ------------------------------------------------------------------ gauge
function drawGauge(v) {
  const c = $("#gauge"); const x = c.getContext("2d"); const W = c.width, H = c.height; x.clearRect(0, 0, W, H);
  const cx = W / 2, cy = H - 40, r = 92, segs = [[0, 35, "#27b36a"], [35, 55, "#f0b429"], [55, 75, "#f0772a"], [75, 100, "#d1352b"]];
  x.lineWidth = 20;
  for (const [a, b, col] of segs) { x.beginPath(); x.strokeStyle = col; x.arc(cx, cy, r, Math.PI + Math.PI * a / 100, Math.PI + Math.PI * b / 100); x.stroke(); }
  const ang = Math.PI + Math.PI * Math.min(100, Math.max(0, v || 0)) / 100;
  x.strokeStyle = "#14181f"; x.lineWidth = 4; x.beginPath(); x.moveTo(cx, cy); x.lineTo(cx + Math.cos(ang) * (r - 26), cy + Math.sin(ang) * (r - 26)); x.stroke();
  x.fillStyle = "#14181f"; x.beginPath(); x.arc(cx, cy, 7, 0, 2 * Math.PI); x.fill();
}

// ------------------------------------------------------------------ RINGKASAN
function ratioTile(t, r) {
  const p = predOf(t, r); const u = runit(r);
  if (!p) return `<div class="rt"><div class="l">${rlabel(r)}</div><div class="v">–</div><div class="c">belum ada data</div></div>`;
  return `<div class="rt ${cls(p)}" title="Rentang 80%: ${fmt(p.lo80, 2)}–${fmt(p.hi80, 2)}${u}. Peluang naik ${fmt(p.p_naik * 100, 0)}%, turun ${fmt(p.p_turun * 100, 0)}%.">
    <div class="l">${rlabel(r)}</div><div class="v">${fmt(p.predicted, u === "x" ? 2 : 1)}${u}</div>
    <div class="c">${ARW[p.direction]} ${sgn(p.delta, u === "x" ? 2 : 1)} dari ${fmt(p.current, u === "x" ? 2 : 1)}</div></div>`;
}
function renderRingkasan() {
  const sec = S.sector, st = S.stream;
  const g = st?.geo_risk || {}; drawGauge(g.value); $("#gri-v").textContent = fmt(g.value, 0); $("#gri-l").textContent = g.level || "–";
  const uni = sec?.universe || []; $("#k-emiten").textContent = uni.length; $("#k-emiten-s").textContent = `${uni.filter(u => u.fund).length} dengan laporan kuartalan otomatis`;
  const up = (sec?.scores || []).filter(s => (s.n_membaik || 0) > (s.n_memburuk || 0)).length; $("#k-up").textContent = `${up} / ${(sec?.scores || []).filter(s => s.has_fund).length}`;
  const m = sec?.model || {};
  $("#k-model").textContent = sec?.model_source === "azure_ml" ? (m.model_version || "sektor-v1") : sec?.model_source === "function_fallback" ? "cadangan (Function)" : "belum dilatih";
  $("#k-model-s").textContent = m.trained_at ? `dilatih ${new Date(m.trained_at).toLocaleString("id-ID")} · ${m.n_rows || 0} baris` : "–";
  // sorotan
  const hl = uni.filter(u => u.hl).map(u => u.ticker);
  $("#hl").innerHTML = hl.map(t => {
    const s = scoreOf(t), u = info(t);
    return `<article class="card hlc" style="--c:${u.c}"><div class="head"><div class="em">${logo(t, "lg")}<div class="nm"><b>${t}</b><span>${esc(u.name)}</span></div></div>
      <span class="rank-pill">Peringkat #${s.rank ?? "–"} / ${uni.length}</span></div>
      <div class="rgrid">${RK.map(r => ratioTile(t, r)).join("")}</div>
      <div class="meta"><span>Harga <b>${fmt(s.close, 0)}</b> (${sgn(s.ret_20d)}% 20h)</span><span>Teknikal <b>${s.tech_signal || "–"}</b></span>
      <span>Berita 30h <b>${s.n_news ?? 0}</b> · positif ${fmt((s.pos_share || 0) * 100, 0)}%</span></div></article>`;
  }).join("");
  // top5
  const sc = sec?.scores || []; const mx = Math.max(...sc.map(s => Math.abs(s.composite || 0)), 1);
  if ($("#top5")) $("#top5").innerHTML = sc.slice(0, 5).map((s, i) => `<li><span class="n">${i + 1}</span>${emCell(s.ticker)}<div class="meter"><i style="width:${50 + 50 * (s.composite || 0) / mx}%;background:${info(s.ticker).c}"></i></div></li>`).join("");
  renderPerf(); renderWatch(); renderLb(); renderMarket();
  // tekanan segmen
  const sp = st?.segment_pressure || [];
  chart("c-seg", { type: "bar", data: { labels: sp.map(d => d.segmen), datasets: [{ data: sp.map(d => d.tekanan), backgroundColor: sp.map(d => d.tekanan >= 0 ? "#27b36a" : "#e0483e"), borderRadius: 6 }] },
    options: { indexAxis: "y", maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { x: { min: -100, max: 100, grid: { color: "#eef1f6" } }, y: { grid: { display: false } } } } });
}

// ------------------------------------------------------------------ widget ringkasan (gaya dashboard pasar)
const emQ = () => (S.stream?.quotes || []).filter(q => q.group === "Emiten");
const qOf = t => emQ().find(q => q.symbol === t + ".JK");
function chg(v, d = 2) { return v == null ? '<span class="muted">–</span>' : `<span class="${v >= 0 ? "up-t" : "dn-t"}">${v >= 0 ? "↑" : "↓"} ${fmt(Math.abs(v), d)}%</span>`; }
function renderPerf() {
  const st = S.stream; if (!st) return;
  let labels = [], data = [], val = "–", sub = "", lab = "";
  if (S.perf === "irg") {
    const ih = st.irg_history || []; const g = st.geo_risk || {};
    labels = ih.map(p => new Date(p.t).toLocaleString("id-ID", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }));
    data = ih.map(p => p.value); lab = "Indeks Risiko Geopolitik · snapshot 30 menit";
    val = fmt(g.value, 1); const d0 = data.length > 1 ? data[data.length - 1] - data[0] : null;
    sub = `${g.level || ""}${d0 == null ? "" : ` · ${d0 >= 0 ? "naik" : "turun"} ${fmt(Math.abs(d0), 1)} poin sejak ${labels[0]}`}`;
  } else {
    // indeks sama-bobot 20 saham telko: tiap seri dinormalisasi = 100 di titik awal
    const ser = emQ().map(q => q.spark || []).filter(a => a.length > 5); const n = Math.min(...ser.map(a => a.length));
    if (ser.length && isFinite(n)) {
      data = Array.from({ length: n }, (_, i) => ser.reduce((acc, a) => acc + a[a.length - n + i] / a[a.length - n] * 100, 0) / ser.length);
      labels = data.map((_, i) => i === n - 1 ? "kini" : `${Math.round((n - 1 - i) / 2)} jam`);
    }
    const jam = isFinite(n) ? Math.round((n - 1) / 2) : 0;
    lab = `Indeks saham telko sama-bobot · ${ser.length} emiten · ${jam} jam perdagangan terakhir`;
    const last = data[data.length - 1]; val = last ? fmt(last, 2) : "–";
    sub = last ? `${last >= 100 ? "↑" : "↓"} ${fmt(Math.abs(last - 100), 2)}% vs ${jam} jam perdagangan lalu` : "";
  }
  $("#perf-l").textContent = lab; $("#perf-v").textContent = val; $("#perf-c").innerHTML = sub;
  const col = S.perf === "irg" ? "#dc2626" : "#4f46e5";
  chart("c-perf", { type: "line", data: { labels, datasets: [{ data, borderColor: col, borderWidth: 2, tension: .35, pointRadius: 0, fill: true,
    backgroundColor: c => { const g = c.chart.ctx.createLinearGradient(0, 0, 0, 300); g.addColorStop(0, col + "33"); g.addColorStop(1, col + "00"); return g; } }] },
    options: { maintainAspectRatio: false, interaction: { mode: "index", intersect: false }, plugins: { legend: { display: false } },
      scales: { x: { grid: { display: false }, ticks: { maxTicksLimit: 8 } }, y: { grid: { color: "#f0f1f4" }, border: { display: false } } } } });
}
function renderWatch() {
  const uni = S.sector?.universe || []; const sc = S.sector?.scores || [];
  const hl = uni.filter(u => u.hl).map(u => u.ticker);
  const extra = sc.map(s => s.ticker).filter(t => !hl.includes(t)).slice(0, 3);
  $("#watch").innerHTML = [...hl, ...extra].map(t => {
    const q = qOf(t) || {}; const s = scoreOf(t);
    return `<li data-t="${t}">${emCell(t)}<div><div class="pv">${fmt(q.last ?? s.close, 0)}</div><div class="pc">${chg(q.chg_1d)}</div></div></li>`;
  }).join("");
}
function renderLb() {
  const sc = [...(S.sector?.scores || [])];
  const key = { skor: s => s.composite, naik: s => s.model_score, turun: s => -(s.model_score ?? 0) }[S.lb];
  const rows = sc.filter(s => (S.lb === "skor" ? s.composite : s.model_score) != null).sort((a, b) => key(b) - key(a)).slice(0, 6);
  document.querySelectorAll("#lb-mode button").forEach(b => b.classList.toggle("on", b.dataset.lb === S.lb));
  $("#lb-list").innerHTML = rows.map(s => {
    const p = predOf(s.ticker, "roe"); const c = cls(p);
    const v = S.lb === "skor" ? s.composite : s.model_score;
    return `<li data-t="${s.ticker}">${emCell(s.ticker)}<div class="r"><b>${fmt(v, 2)}</b>
      <span class="pill ${c}">${p ? `ROE ${ARW[p.direction]} ${fmt(p.predicted, 1)}%` : "tanpa laporan"}</span></div></li>`;
  }).join("") || '<p class="empty">Belum ada data</p>';
}
function renderMarket() {
  const uni = S.sector?.universe || [];
  const rows = [...uni].sort((a, b) => (scoreOf(a.ticker).rank ?? 99) - (scoreOf(b.ticker).rank ?? 99));
  const head = `<tr><th>Emiten</th><th>Tren 5 hari</th><th class="r">Harga</th><th class="r">1 hari</th><th class="r">5 hari</th><th>Prediksi ROE</th><th class="r">Skor</th><th class="r">Peringkat</th></tr>`;
  $("#t-market").innerHTML = `<thead>${head}</thead><tbody>${rows.map(u => {
    const t = u.ticker, q = qOf(t) || {}, s = scoreOf(t), p = predOf(t, "roe");
    return `<tr data-t="${t}"><td>${emCell(t)}</td><td>${spark(q.spark, (q.chg_5d || 0) >= 0, 96, 30, true)}</td>
      <td class="r"><b>${fmt(q.last ?? s.close, 0)}</b></td><td class="r">${chg(q.chg_1d)}</td><td class="r">${chg(q.chg_5d)}</td>
      <td>${p ? `<span class="pill ${cls(p)}" title="dari ${fmt(p.current, 1)}% kuartal terakhir">${ARW[p.direction]} ${fmt(p.predicted, 1)}%</span>` : '<span class="pill na">tanpa laporan</span>'}</td>
      <td class="r">${fmt(s.composite, 2)}</td><td class="r"><b>#${s.rank ?? "–"}</b></td></tr>`;
  }).join("")}</tbody>`;
}

// ------------------------------------------------------------------ PREDIKSI
function renderPrediksi() {
  const sec = S.sector; if (!sec) return;
  const segs = ["Semua", ...new Set(sec.universe.map(u => u.seg))];
  $("#seg-filter").innerHTML = segs.map(s => `<button class="chip ${s === S.seg ? "on" : ""}" data-seg="${s}">${s}</button>`).join("");
  let rows = sec.universe.filter(u => S.seg === "Semua" || u.seg === S.seg).map(u => u.ticker);
  const key = t => S.sort === "composite" ? -(scoreOf(t).composite ?? -9) : -((predOf(t, S.sort)?.delta ?? -999) * (S.sort === "der" ? -1 : 1));
  rows.sort((a, b) => key(a) - key(b));
  const head = `<tr><th>Emiten</th><th>Segmen</th>${RK.map(r => `<th>${rlabel(r)}</th>`).join("")}<th>Skor</th></tr>`;
  const body = rows.map(t => {
    const u = info(t), s = scoreOf(t);
    const cells = RK.map(r => {
      const p = predOf(t, r); const d = runit(r) === "x" ? 2 : 1;
      if (!p) return `<td><span class="cell na">${u.fund ? "–" : "tidak ada<br><small>laporan otomatis</small>"}</span></td>`;
      return `<td><span class="cell ${cls(p)}" title="Rentang 80%: ${fmt(p.lo80, d)}–${fmt(p.hi80, d)}"><b>${ARW[p.direction]} ${fmt(p.predicted, d)}</b><small>dari ${fmt(p.current, d)}</small></span></td>`;
    }).join("");
    return `<tr class="${u.hl ? "hlrow" : ""}" style="--c:${u.c}" data-t="${t}"><td>${emCell(t)}</td><td><span class="tag">${u.seg}</span></td>${cells}<td class="num"><b>#${s.rank ?? "–"}</b></td></tr>`;
  }).join("");
  $("#t-pred").innerHTML = `<thead>${head}</thead><tbody>${body}</tbody>`;
}

// ------------------------------------------------------------------ LEADERBOARD
function renderBoards() {
  const sc = S.sector?.scores || [];
  const boards = [
    ["Skor gabungan", "composite", v => fmt(v, 2), "Gabungan model, teknikal, sentimen, stream"],
    ["Prediksi model (profit naik)", "model_score", v => fmt(v, 2), "Rata-rata perubahan 6 rasio yang diprediksi (DER dibalik)"],
    ["Teknikal", "tech_score", v => fmt(v, 2), "Momentum 20/60 hari, posisi vs MA50/MA200, RSI"],
    ["Paling banyak diberitakan", "n_news", v => fmt(v, 0), "Jumlah judul berita 30 hari terakhir"],
    ["Sentimen paling positif", "pos_share", v => fmt(v * 100, 0) + "%", "Porsi judul bernada positif (≥3 berita)"],
  ];
  $("#boards").innerHTML = boards.map(([title, k, f, note]) => {
    let rows = sc.filter(s => s[k] != null && (k !== "pos_share" || (s.n_news || 0) >= 3)).sort((a, b) => b[k] - a[k]).slice(0, 10);
    const vals = rows.map(r => r[k]); const lo = Math.min(...vals, 0), hi = Math.max(...vals, 1e-9);
    return `<article class="card board"><h3>${title}</h3><p class="foot" style="margin:-6px 0 8px">${note}</p><ol>${rows.map((r, i) => {
      const u = info(r.ticker);
      return `<li class="${u.hl ? "hlb" : ""}" style="--c:${u.c}"><span class="n">${i + 1}</span><div class="em">${logo(r.ticker, "sm")}<b>${r.ticker}</b></div><span class="s">${f(r[k])}</span>
      <div class="meter"><i style="width:${8 + 92 * (r[k] - lo) / ((hi - lo) || 1)}%;background:${u.c}"></i></div></li>`;
    }).join("") || '<p class="empty">Belum ada data</p>'}</ol></article>`;
  }).join("");
}

// ------------------------------------------------------------------ STREAM
function spark(points, up, W = 84, H = 26, area = false) {
  if (!points || points.length < 2) return "";
  const lo = Math.min(...points), hi = Math.max(...points); const col = up ? "#16a34a" : "#dc2626";
  const pts = points.map((p, i) => [(i / (points.length - 1)) * W, H - 2 - ((p - lo) / ((hi - lo) || 1)) * (H - 4)]);
  const d = pts.map(p => p.join(",")).join(" ");
  const fill = area ? `<polygon points="0,${H} ${d} ${W},${H}" fill="${col}" fill-opacity=".12" stroke="none"/>` : "";
  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${fill}<polyline fill="none" stroke="${col}" stroke-width="1.6" points="${d}"/></svg>`;
}
function renderStream() {
  const st = S.stream; if (!st) return;
  $("#q-asof").textContent = st.as_of ? `· ${new Date(st.as_of).toLocaleTimeString("id-ID")}` : "";
  const groups = ["Indeks", "Komoditas", "Kurs", "Risiko", "Emiten"];
  $("#qgroups").innerHTML = groups.map(g => {
    const q = st.quotes.filter(x => x.group === g); if (!q.length) return "";
    return `<article class="card"><h3>${g === "Emiten" ? "Saham telekomunikasi (intrahari)" : g}</h3>${q.map(x => {
      const c = x.chg_1d;
      return `<div class="q"><div class="nm">${esc(g === "Emiten" ? x.symbol.replace(".JK", "") : x.name)}${x.w >= 0.8 ? '<span class="wbadge" title="Bobot keterkaitan dengan perang/geopolitik tinggi">PERANG ' + fmt(x.w, 1) + "</span>" : ""}
        <small>${esc(x.symbol)} · 5h ${sgn(x.chg_5d, 2)}%</small></div>${spark(x.spark, (x.chg_5d || 0) >= 0)}
        <div><div class="pv">${fmt(x.last, x.last > 1000 ? 0 : 2)}</div><div class="pc ${c >= 0 ? "up-t" : "dn-t"}">${c == null ? "–" : sgn(c, 2) + "%"}</div></div></div>`;
    }).join("")}</article>`;
  }).join("");
  const g = st.geo_risk || {};
  const parts = { "Berita (48 jam)": g.news_component, ...(g.market_parts || {}) };
  chart("c-gri", { type: "bar", data: { labels: Object.keys(parts), datasets: [{ data: Object.values(parts), backgroundColor: Object.values(parts).map(v => v > 60 ? "#e0483e" : v > 40 ? "#f0a32a" : "#27b36a"), borderRadius: 6 }] },
    options: { maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { y: { min: 0, max: 100 } } } });
  const ih = st.irg_history || [];
  $("#irg-hist-empty").hidden = ih.length > 0;
  chart("c-irg-hist", { type: "line", data: { labels: ih.map(p => new Date(p.t).toLocaleString("id-ID", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" })),
    datasets: [{ label: "IRG", data: ih.map(p => p.value), borderColor: "#e0483e", backgroundColor: "rgba(224,72,62,.12)", fill: true, tension: .25, pointRadius: ih.length > 40 ? 0 : 3 }] },
    options: { maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { y: { min: 0, max: 100 } } } });
  const tp = (g.topics || []).slice(0, 8);
  chart("c-topic", { type: "bar", data: { labels: tp.map(t => t.topic), datasets: [{ label: "Skor risiko", data: tp.map(t => t.risk), backgroundColor: "#e6631b", borderRadius: 6 }, { label: "Jumlah berita", data: tp.map(t => t.n), backgroundColor: "#9fb3d9", borderRadius: 6 }] },
    options: { indexAxis: "y", maintainAspectRatio: false } });
  $("#geo-news").innerHTML = (st.headlines || []).slice(0, 30).map(h => `<li><a href="${esc(h.url)}" target="_blank" rel="noopener">${esc(h.title)}</a>
    <div class="m"><span class="tag">${esc(h.topic)}</span>${h.war >= 0.7 ? `<span class="tag war">kata perang ${fmt(h.war, 1)}</span>` : ""}${h.sent < 0 ? '<span class="tag neg">negatif</span>' : h.sent > 0 ? '<span class="tag pos">positif</span>' : ""}<span>${esc(h.source || "")}</span><span>${ago(h.published_utc)}</span></div></li>`).join("") || '<p class="empty">Belum ada berita</p>';
  $("#seg-drivers").innerHTML = (st.segment_pressure || []).map(s => `<div class="sd"><div class="h"><span>${s.segmen}</span><span class="${s.tekanan >= 0 ? "up-t" : "dn-t"}">${sgn(s.tekanan, 1)}</span></div>
    <div class="p">Kepekaan geopolitik ×${fmt(s.geo_sens, 1)} · ${s.penggerak.map(p => `${esc(p.name)} ${p.kontribusi >= 0 ? "▲" : "▼"}`).join(" · ")}</div></div>`).join("");
  $("#w-note").textContent = st.catatan || "";
}

// ------------------------------------------------------------------ DETAIL
async function renderDetail() {
  const sec = S.sector; if (!sec) return;
  const sel = $("#sel-emiten");
  if (!sel.options.length) {
    sel.innerHTML = sec.universe.map(u => `<option value="${u.ticker}">${u.ticker} · ${esc(u.name)}</option>`).join("");
    $("#sel-ratio").innerHTML = RK.map(r => `<option value="${r}">${rlabel(r)}</option>`).join("");
  }
  sel.value = S.emiten; $("#sel-ratio").value = S.ratio;
  const t = S.emiten, u = info(t), s = scoreOf(t);
  $("#d-head").innerHTML = `${logo(t, "lg")}<div><h2>${t} · ${esc(u.name)}</h2><span class="tag">${u.seg}</span></div>
    <div class="stat"><div class="l">Harga</div><div class="v">${fmt(s.close, 0)}</div></div>
    <div class="stat"><div class="l">Return 20h</div><div class="v ${s.ret_20d >= 0 ? "up-t" : "dn-t"}">${sgn(s.ret_20d)}%</div></div>
    <div class="stat"><div class="l">RSI 14</div><div class="v">${fmt(s.rsi14, 0)}</div></div>
    <div class="stat"><div class="l">Sinyal teknikal</div><div class="v">${s.tech_signal || "–"}</div></div>
    <div class="stat"><div class="l">Peringkat</div><div class="v">#${s.rank ?? "–"}</div></div>`;
  $("#d-ratios").innerHTML = RK.map(r => ratioTile(t, r)).join("");
  let d;
  try { d = await get(`sector_detail?ticker=${t}`); } catch (e) { toast(e.message); return; }
  const r = S.ratio, hist = d.history || [], p = predOf(t, r);
  $("#d-rt").textContent = `Riwayat ${rlabel(r)} per kuartal + prediksi kuartal berikutnya`;
  const labels = hist.map(h => h.quarter).concat(p ? [p.predicted_quarter] : []);
  const actual = hist.map(h => h[r]).concat(p ? [null] : []);
  const pr = labels.map((_, i) => (p && i === labels.length - 1 ? p.predicted : p && i === labels.length - 2 ? p.current : null));
  chart("c-dratio", { type: "line", data: { labels, datasets: [
    { label: "Aktual", data: actual, borderColor: u.c, backgroundColor: u.c, tension: .25, pointRadius: 4 },
    { label: "Prediksi", data: pr, borderColor: "#7a3cf0", borderDash: [6, 4], pointRadius: 6, pointStyle: "rectRot", spanGaps: true },
    ...(p ? [{ label: "Rentang 80%", data: labels.map((_, i) => (i === labels.length - 1 ? [p.lo80, p.hi80] : null)), type: "bar", backgroundColor: "rgba(122,60,240,.15)", barPercentage: .3 }] : [])] },
    options: { maintainAspectRatio: false, plugins: { legend: { position: "bottom" } } } });
  const px = d.prices || [];
  chart("c-dprice", { type: "line", data: { labels: px.map(x => x.date), datasets: [
    { label: "Harga", data: px.map(x => x.close), borderColor: u.c, pointRadius: 0, borderWidth: 1.8 },
    { label: "MA50", data: px.map(x => x.ma50), borderColor: "#f0a32a", pointRadius: 0, borderWidth: 1.2 },
    { label: "MA200", data: px.map(x => x.ma200), borderColor: "#7a8599", pointRadius: 0, borderWidth: 1.2 }] },
    options: { maintainAspectRatio: false, plugins: { legend: { position: "bottom" } }, scales: { x: { ticks: { maxTicksLimit: 8 } } } } });
  $("#d-news").innerHTML = (d.news || []).map(n => `<li><a href="${esc(n.url)}" target="_blank" rel="noopener">${esc(n.title)}</a><div class="m">${n.sent < 0 ? '<span class="tag neg">negatif</span>' : n.sent > 0 ? '<span class="tag pos">positif</span>' : '<span class="tag">netral</span>'}<span>${esc(n.source || "")}</span><span>${ago(n.published_utc)}</span></div></li>`).join("") || '<p class="empty">Belum ada berita yang menyebut emiten ini</p>';
}

// ------------------------------------------------------------------ KOMPARASI
function pctRank(r, v) {
  const vals = (S.sector?.predictions || []).filter(p => p.ratio === r).map(p => p.predicted).sort((a, b) => a - b);
  if (v == null || !vals.length) return null;
  const k = vals.filter(x => x <= v).length / vals.length * 100;
  return r === "der" ? 100 - k : k;
}
function renderKomparasi() {
  const sec = S.sector; if (!sec) return;
  $("#picks").innerHTML = sec.universe.filter(u => u.fund).map(u => `<button class="chip ${S.picks.includes(u.ticker) ? "on" : ""}" data-pick="${u.ticker}">${u.ticker}</button>`).join("");
  const ds = S.picks.map(t => ({ label: t, data: RK.map(r => pctRank(r, predOf(t, r)?.predicted)), borderColor: info(t).c, backgroundColor: info(t).c + "33", pointRadius: 3 }));
  chart("c-radar", { type: "radar", data: { labels: RK.map(rlabel), datasets: ds }, options: { maintainAspectRatio: false, scales: { r: { min: 0, max: 100, ticks: { stepSize: 25 } } } } });
  chart("c-cmp", { type: "bar", data: { labels: RK.map(rlabel), datasets: S.picks.map(t => ({ label: t, data: RK.map(r => predOf(t, r)?.delta ?? null), backgroundColor: info(t).c, borderRadius: 5 })) },
    options: { maintainAspectRatio: false, plugins: { legend: { position: "bottom" } }, scales: { y: { title: { display: true, text: "Δ prediksi (pp; DER dalam x)" } } } } });
  const sc = sec.scores.filter(s => s.model_score != null);
  chart("c-scatter", { type: "bubble", data: { datasets: sc.map(s => ({ label: s.ticker, data: [{ x: s.tech_score ?? 0, y: s.model_score, r: 5 + Math.sqrt(s.n_news || 0) * 2 }],
    backgroundColor: info(s.ticker).c + (info(s.ticker).hl ? "ee" : "77"), borderColor: info(s.ticker).hl ? "#14181f" : "transparent", borderWidth: 2 })) },
    options: { maintainAspectRatio: false, plugins: { legend: { display: false }, tooltip: { callbacks: { label: c => `${c.dataset.label}: model ${fmt(c.raw.y, 2)}, teknikal ${fmt(c.raw.x, 2)}` } } },
      scales: { x: { title: { display: true, text: "Skor teknikal" } }, y: { title: { display: true, text: "Skor prediksi model" } } } },
    plugins: [{ id: "lbl", afterDatasetsDraw(ch) { const x = ch.ctx; x.font = "600 11px Plus Jakarta Sans"; x.fillStyle = "#14181f";
      ch.data.datasets.forEach((d, i) => { const m = ch.getDatasetMeta(i).data[0]; if (m) x.fillText(d.label, m.x + 8, m.y - 6); }); } }] });
}

// ------------------------------------------------------------------ MODEL
async function renderRegistry() {
  try {
    const [rg, lg] = await Promise.all([get("sector_registry"), get("sector_log?n=40")]);
    const vs = (rg.versions || []).slice().reverse();
    $("#t-reg").innerHTML = `<thead><tr><th>Versi</th><th>Status</th><th class="num">Skor</th><th>Dilatih</th><th>Pemicu</th><th>Job Azure ML</th></tr></thead><tbody>${vs.map(v =>
      `<tr><td><b>v${v.version}</b>${v.aml_model && v.aml_model.version ? ` <span class="foot">(AML ${v.aml_model.version})</span>` : ""}</td><td>${v.status === "production" ? "<b class='up-t'>production</b>" : v.status}</td><td class="num">${v.score == null ? "–" : sgn(v.score * 100, 1) + "%"}</td><td>${(v.trained_at || "").replace("T", " ").slice(0, 16)}</td><td>${v.trigger || "–"}</td><td><code>${v.run_id || "–"}</code></td></tr>`).join("")}</tbody>`;
    $("#reg-note").textContent = rg.production ? `Scoring memakai v${rg.production} (production). Skor = rata-rata perbaikan MAE terhadap persistence pada 6 rasio.` : "Belum ada versi terdaftar.";
    const rows = lg.rows || [];
    $("#t-log").innerHTML = `<thead><tr><th>Waktu (WIB)</th><th>Tahap</th><th>Status</th><th>Ringkasan</th></tr></thead><tbody>${rows.map(r => {
      const t = new Date(r.ts_utc).toLocaleString("id-ID", { timeZone: "Asia/Jakarta", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
      let d = ""; try { d = Object.entries(JSON.parse(r.detail || "{}")).slice(0, 4).map(([k, v]) => `${k}=${v}`).join(" · "); } catch (e) { d = r.detail; }
      return `<tr><td>${t}</td><td><code>${r.stage}</code></td><td class="${r.status === "ok" ? "up-t" : ""}" style="${r.status === "ok" ? "" : "color:#b91c1c"}">${r.status}</td><td class="foot">${d}</td></tr>`;
    }).join("")}</tbody>`;
  } catch (e) { $("#reg-note").textContent = "Registry/log belum tersedia: " + e.message; }
}

function renderModel() {
  renderRegistry();
  const acc = S.sector?.accuracy || [];
  $("#t-acc").innerHTML = `<thead><tr><th>Rasio</th><th>Model terpilih</th><th class="num">MAE model</th><th class="num">MAE persistence</th><th class="num">Perbaikan</th><th class="num">Ketepatan arah</th><th>Kuartal uji</th></tr></thead><tbody>${acc.map(a => {
    const imp = a.mae_persistence ? (1 - a.mae_best / a.mae_persistence) * 100 : null;
    return `<tr><td><b>${a.label}</b></td><td>${a.best || "–"}</td><td class="num">${fmt(a.mae_best, 2)}</td><td class="num">${fmt(a.mae_persistence, 2)}</td><td class="num ${imp > 0 ? "up-t" : ""}">${imp == null ? "–" : sgn(imp, 0) + "%"}</td><td class="num">${a.dir_acc == null ? "–" : fmt(a.dir_acc * 100, 0) + "%"}</td><td>${a.test_quarter || "–"} (n=${a.n_test ?? 0})</td></tr>`;
  }).join("")}</tbody>`;
  const m = S.sector?.model || {};
  $("#acc-note").textContent = `Sumber model: ${S.sector?.model_source === "azure_ml" ? "job Azure ML" : "cadangan di Function"} · run ${m.run_id || "–"} · ${m.n_emiten || 0} emiten, kuartal ${(m.quarters || []).join(", ")}`;
  chart("c-acc", { type: "bar", data: { labels: acc.map(a => a.label), datasets: [
    { label: "Model terpilih", data: acc.map(a => a.mae_best), backgroundColor: "#2457d6", borderRadius: 5 },
    { label: "Persistence", data: acc.map(a => a.mae_persistence), backgroundColor: "#c3cbe0", borderRadius: 5 }] },
    options: { maintainAspectRatio: false, plugins: { legend: { position: "bottom" } }, scales: { y: { title: { display: true, text: "MAE (makin kecil makin baik)" } } } } });
}

// ------------------------------------------------------------------ router
function renderAll() {
  renderTape(); renderRingkasan();
  if (S.tab === "prediksi") renderPrediksi();
  if (S.tab === "leaderboard") renderBoards();
  if (S.tab === "stream") renderStream();
  if (S.tab === "detail") renderDetail();
  if (S.tab === "komparasi") renderKomparasi();
  if (S.tab === "model") renderModel();
}
function go(tab) {
  S.tab = tab;
  const [ti, sub] = TITLES[tab] || TITLES.ringkasan; $("#page-title").textContent = ti; $("#page-sub").textContent = sub; window.scrollTo(0, 0);
  document.querySelectorAll("#tabs button").forEach(b => b.classList.toggle("on", b.dataset.tab === tab));
  document.querySelectorAll(".tab").forEach(s => s.classList.toggle("on", s.id === "tab-" + tab));
  history.replaceState(null, "", "#" + tab); renderAll();
}
document.addEventListener("click", e => {
  const b = e.target.closest("[data-tab]"); if (b) return go(b.dataset.tab);
  const g = e.target.closest("[data-go]"); if (g) { e.preventDefault(); return go(g.dataset.go); }
  const s = e.target.closest("[data-seg]"); if (s) { S.seg = s.dataset.seg; return renderPrediksi(); }
  const r = e.target.closest("tr[data-t], li[data-t]"); if (r) { S.emiten = r.dataset.t; return go("detail"); }
  const pm = e.target.closest("[data-perf]"); if (pm) { S.perf = pm.dataset.perf; document.querySelectorAll("#perf-mode button").forEach(b => b.classList.toggle("on", b === pm)); return renderPerf(); }
  const lm = e.target.closest("[data-lb]"); if (lm) { S.lb = lm.dataset.lb; return renderLb(); }
  const p = e.target.closest("[data-pick]"); if (p) { const t = p.dataset.pick; S.picks = S.picks.includes(t) ? S.picks.filter(x => x !== t) : [...S.picks, t].slice(-5); return renderKomparasi(); }
});
$("#sort-pred").addEventListener("change", e => { S.sort = e.target.value; renderPrediksi(); });
$("#sel-emiten").addEventListener("change", e => { S.emiten = e.target.value; renderDetail(); });
$("#sel-ratio").addEventListener("change", e => { S.ratio = e.target.value; renderDetail(); });
$("#auto").addEventListener("change", schedule);
$("#search").addEventListener("change", e => {
  const v = e.target.value.trim().toUpperCase().split(" ")[0]; const u = (S.sector?.universe || []).find(x => x.ticker === v || x.name.toUpperCase().includes(v));
  if (u) { S.emiten = u.ticker; e.target.value = ""; go("detail"); } else toast("Emiten tidak ditemukan: " + e.target.value);
});
function tick() { $("#clock").textContent = new Date().toLocaleString("id-ID", { timeZone: "Asia/Jakarta", weekday: "short", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" }) + " WIB"; }
setInterval(tick, 1000); tick();
window.addEventListener("hashchange", () => { const h = location.hash.slice(1); if (h && h !== S.tab && document.getElementById("tab-" + h)) go(h); });
const start = (location.hash || "").slice(1);
if (start && document.getElementById("tab-" + start)) go(start);
refresh(true); schedule();
