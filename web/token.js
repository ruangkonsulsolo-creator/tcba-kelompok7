// Login dashboard. Endpoint data tidak publik: pengguna masuk dengan username + password (POST /api/login),
// server mengembalikan token bertanda tangan (berlaku 12 jam) yang dikirim di header Authorization.
// Password tidak pernah disimpan di browser; hanya token yang disimpan sementara (sessionStorage).
(function () {
  const KEY = "tcba7_session";
  const read = () => { try { return JSON.parse(sessionStorage.getItem(KEY) || "null"); } catch (e) { return window.__tcbaS || null; } };
  const save = v => { try { v ? sessionStorage.setItem(KEY, JSON.stringify(v)) : sessionStorage.removeItem(KEY); } catch (e) { window.__tcbaS = v; } };
  const base = () => (window.TCBA_API_BASE || "").replace(/\/$/, "") + "/api/";
  let waiting = null;

  const st = document.createElement("style");
  st.textContent = `.gate{position:fixed;inset:0;background:rgba(17,24,39,.6);backdrop-filter:blur(4px);display:grid;place-items:center;z-index:100}
.gate-card{background:#fff;border-radius:16px;padding:30px 30px 24px;width:min(380px,92vw);box-shadow:0 20px 50px rgba(0,0,0,.25);font-family:Inter,system-ui,sans-serif}
.gate-h{font-family:Fraunces,Georgia,serif;font-size:27px;font-weight:600;margin:0 0 4px;color:#111827}
.gate-p{font-size:14px;color:#4b5563;margin:0 0 16px;line-height:1.45}.gate-err{font-size:13px;color:#b91c1c;margin:0 0 10px}
.gate-card label{display:block;font-size:12px;font-weight:600;color:#374151;margin:0 0 4px}
.gate-card input{width:100%;box-sizing:border-box;border:1px solid #d1d5db;border-radius:10px;padding:11px 12px;font:inherit;margin-bottom:12px}
.gate-card button{width:100%;border:0;border-radius:10px;padding:11px;background:#4f46e5;color:#fff;font:inherit;font-weight:600;cursor:pointer}
.gate-card button[disabled]{opacity:.6}`;
  document.head.appendChild(st);

  function gate(msg) {
    if (waiting) return waiting;
    waiting = new Promise(resolve => {
      const d = document.createElement("div");
      d.className = "gate";
      d.innerHTML = `<form class="gate-card" autocomplete="on">
        <p class="gate-h">TeleProfit Radar</p>
        <p class="gate-p">Masuk untuk membuka data prediksi. Akun diberikan oleh tim TCBA Kelompok 7.</p>
        <p class="gate-err" ${msg ? "" : "hidden"}>${msg || ""}</p>
        <label for="g-u">Username</label><input id="g-u" name="username" autocomplete="username" required>
        <label for="g-p">Password</label><input id="g-p" name="password" type="password" autocomplete="current-password" required>
        <button type="submit">Masuk</button></form>`;
      document.body.appendChild(d);
      d.querySelector("#g-u").focus();
      const err = d.querySelector(".gate-err"), btn = d.querySelector("button");
      d.querySelector("form").addEventListener("submit", async e => {
        e.preventDefault();
        btn.disabled = true; btn.textContent = "Memeriksa…";
        try {
          const r = await fetch(base() + "login", { method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ username: d.querySelector("#g-u").value, password: d.querySelector("#g-p").value }) });
          const j = await r.json().catch(() => ({}));
          if (!r.ok || !j.token) throw new Error(j.error || "Gagal masuk");
          save({ token: j.token, user: j.user, exp: j.expires });
          d.remove(); waiting = null; showUser(); resolve(j.token);
        } catch (x) {
          err.hidden = false; err.textContent = x.message; btn.disabled = false; btn.textContent = "Masuk";
        }
      });
    });
    return waiting;
  }

  function showUser() {
    const s = read(), el = document.getElementById("who");
    if (el && s) el.textContent = "Masuk sebagai " + s.user;
  }

  async function tcbaFetch(url, opts = {}) {
    let s = read();
    let tok = s && s.exp * 1000 > Date.now() ? s.token : await gate("");
    for (let i = 0; i < 3; i++) {
      const r = await fetch(url, { ...opts, headers: { ...(opts.headers || {}), Authorization: "Bearer " + tok } });
      if (r.status !== 401 && r.status !== 403) return r;
      save(null);
      tok = await gate("Sesi berakhir atau akun tidak valid. Silakan masuk lagi.");
    }
    throw new Error("Akses ditolak");
  }
  window.tcbaFetch = tcbaFetch;
  window.tcbaLogout = () => { save(null); location.reload(); };
  document.addEventListener("DOMContentLoaded", showUser);
})();
