// Token akses API (function key Azure Functions). Endpoint data tidak lagi publik: setiap permintaan
// mengirim header x-functions-key. Token TIDAK ditulis di kode (kode web dapat dibaca siapa pun);
// pengguna memasukkannya sekali, lalu disimpan di browser ini. Token dibagikan per orang dan bisa dicabut.
(function () {
  const KEY = "tcba7_token";
  const read = () => { try { return localStorage.getItem(KEY) || ""; } catch (e) { return window.__tcbaTok || ""; } };
  const save = v => { try { v ? localStorage.setItem(KEY, v) : localStorage.removeItem(KEY); } catch (e) { window.__tcbaTok = v; } };
  let waiting = null;
  const st = document.createElement("style");
  st.textContent = `.gate{position:fixed;inset:0;background:rgba(17,24,39,.55);backdrop-filter:blur(3px);display:grid;place-items:center;z-index:100}
.gate-card{background:#fff;border-radius:16px;padding:28px 28px 24px;width:min(380px,92vw);box-shadow:0 20px 50px rgba(0,0,0,.25);font-family:Inter,system-ui,sans-serif}
.gate-h{font-family:Fraunces,Georgia,serif;font-size:26px;font-weight:600;margin:0 0 8px;color:#111827}
.gate-p{font-size:14px;color:#4b5563;margin:0 0 14px;line-height:1.45}.gate-err{font-size:13px;color:#b91c1c;margin:0 0 10px}
.gate-card input{width:100%;box-sizing:border-box;border:1px solid #d1d5db;border-radius:10px;padding:11px 12px;font:inherit;margin-bottom:12px}
.gate-card button{width:100%;border:0;border-radius:10px;padding:11px;background:#4f46e5;color:#fff;font:inherit;font-weight:600;cursor:pointer}`;
  document.head.appendChild(st);

  function gate(msg) {
    if (waiting) return waiting;
    waiting = new Promise(resolve => {
      const d = document.createElement("div");
      d.className = "gate";
      d.innerHTML = `<form class="gate-card" autocomplete="off">
        <p class="gate-h">TeleProfit Radar</p>
        <p class="gate-p">Masukkan token akses untuk membuka data prediksi. Token diberikan oleh tim TCBA Kelompok 7.</p>
        ${msg ? `<p class="gate-err">${msg}</p>` : ""}
        <input type="password" name="t" placeholder="Token akses" required aria-label="Token akses">
        <button type="submit">Buka dashboard</button></form>`;
      document.body.appendChild(d);
      d.querySelector("input").focus();
      d.querySelector("form").addEventListener("submit", e => {
        e.preventDefault();
        const v = d.querySelector("input").value.trim();
        if (!v) return;
        save(v); d.remove(); waiting = null; resolve(v);
      });
    });
    return waiting;
  }

  async function tcbaFetch(url, opts = {}) {
    let tok = read() || await gate("");
    for (let i = 0; i < 3; i++) {
      const r = await fetch(url, { ...opts, headers: { ...(opts.headers || {}), "x-functions-key": tok } });
      if (r.status !== 401 && r.status !== 403) return r;
      save("");
      tok = await gate("Token tidak valid atau sudah dicabut. Coba lagi.");
    }
    throw new Error("Token akses ditolak");
  }
  window.tcbaFetch = tcbaFetch;
  window.tcbaLogout = () => { save(""); location.reload(); };
})();
