/** View Pengaturan & Sesi: Login Instagrapi berlapis & Matrix Kapabilitas Graph API. */
import { apiJson, escapeHtml } from "../api.js";
import { icon } from "../icons.js";
import { bindTablist, showToast } from "../ui.js";
import { loadingState, setButtonBusy } from "./shared.js";

export async function renderSettings(root, ctx) {
  root.innerHTML = loadingState("Memuat status sesi & kapabilitas API…");
  const [authRes, capRes] = await Promise.all([
    apiJson("/api/ig/auth"),
    apiJson("/api/ig/capabilities"),
  ]);

  const auth = authRes.data?.auth || {};
  const browsers = authRes.data?.browsers || ["chromium", "chrome", "firefox"];
  const caps = capRes.data?.graph || [];
  const igRule = authRes.data?.instagrapiRule;
  const ruleSuffix = igRule
    ? ` Jeda aman publish: ${igRule.minGapSeconds}–${igRule.maxGapSeconds} detik antar post.`
    : "";

  root.innerHTML = `
    <section class="surface stack">
      <div class="section-head">
        <div>
          <h2 class="section-title">Sesi Instagrapi (Private API)</h2>
          <p class="section-desc">
            Dipakai untuk publish fallback, edit caption, pin/arsip, dan fallback <b>Delete Content</b> bila Graph Instagram Login menolak DELETE.${escapeHtml(ruleSuffix)}
          </p>
        </div>
        <div class="action-row">
          <span class="status-item ${auth.ready ? "is-ok" : "is-warn"}">
            <span class="status-val">${auth.ready ? `Aktif: @${escapeHtml(auth.username || auth.userId)} (${escapeHtml(auth.source)})` : "Belum Login"}</span>
          </span>
          ${auth.ready ? `<button type="button" class="btn-ghost is-danger" id="btnLogoutPrivate">${icon("trash")}Hapus Sesi</button>` : ""}
        </div>
      </div>

      ${auth.error ? `<div class="banner is-warn">${escapeHtml(auth.error)}</div>` : ""}

      <div id="authTablist" class="tablist" role="tablist" aria-label="Metode login Instagrapi">
        <button type="button" role="tab" id="auth-tab-browser" aria-selected="true" tabindex="0" class="tab-btn" data-tab="browser">Cookie Browser</button>
        <button type="button" role="tab" id="auth-tab-sessionid" aria-selected="false" tabindex="-1" class="tab-btn" data-tab="sessionid">IG_SESSIONID</button>
        <button type="button" role="tab" id="auth-tab-password" aria-selected="false" tabindex="-1" class="tab-btn" data-tab="password">Username &amp; Password</button>
      </div>

      <div id="auth-panel-browser" role="tabpanel" aria-labelledby="auth-tab-browser" class="tabpanel" tabindex="0">
        <div class="action-split">
          <div class="field grow">
            <label class="field-label" for="browserSelect">Pilih browser yang sedang login IG</label>
            <select id="browserSelect" class="select">
              ${browsers.map((b) => `<option value="${escapeHtml(b)}">${escapeHtml(b)}</option>`).join("")}
            </select>
          </div>
          <button type="button" class="btn btn-primary" id="btnLoginBrowser">Ambil Cookie &amp; Login</button>
        </div>
      </div>

      <div id="auth-panel-sessionid" role="tabpanel" aria-labelledby="auth-tab-sessionid" class="tabpanel" hidden>
        <div class="action-split">
          <div class="field grow">
            <label class="field-label" for="sessionIdInput">Nilai cookie sessionid</label>
            <input id="sessionIdInput" class="input" type="password" autocomplete="off" placeholder="178414…" />
          </div>
          <button type="button" class="btn btn-primary" id="btnLoginSessionId">Login via Session ID</button>
        </div>
      </div>

      <div id="auth-panel-password" role="tabpanel" aria-labelledby="auth-tab-password" class="tabpanel" hidden>
        <div class="stack">
          <div class="form-grid">
            <div class="field">
              <label class="field-label" for="igUserInput">Username</label>
              <input id="igUserInput" class="input" type="text" autocomplete="username" />
            </div>
            <div class="field">
              <label class="field-label" for="igPassInput">Password</label>
              <input id="igPassInput" class="input" type="password" autocomplete="current-password" />
            </div>
            <div class="field">
              <label class="field-label" for="ig2faInput">Kode 2FA (jika diminta)</label>
              <input id="ig2faInput" class="input" type="text" inputmode="numeric" autocomplete="one-time-code" />
            </div>
          </div>
          <div>
            <button type="button" class="btn btn-primary" id="btnLoginPassword">Login Password</button>
          </div>
        </div>
      </div>
    </section>

    <section class="surface stack">
      <div class="section-head">
        <div>
          <h2 class="section-title">Matrix Kapabilitas Instagram API</h2>
          <p class="section-desc">
            Pemeriksaan endpoint resmi <code>graph.instagram.com/v21.0</code> untuk token saat ini.
          </p>
        </div>
        <button type="button" class="btn-ghost" id="btnReprobeCaps">${icon("refresh")}<span>Uji Ulang API</span></button>
      </div>
      <div class="table-wrap">
        <table class="cap-table">
          <thead>
            <tr>
              <th scope="col">Fitur</th>
              <th scope="col">Endpoint</th>
              <th scope="col">Status</th>
              <th scope="col">Catatan</th>
            </tr>
          </thead>
          <tbody>
            ${caps.map((c) => `
              <tr>
                <td><strong>${escapeHtml(c.name)}</strong></td>
                <td><code>${escapeHtml(c.endpoint)}</code></td>
                <td><span class="status-item ${c.supported ? "is-ok" : "is-warn"}"><span class="status-val">${c.supported ? "Aktif" : "Terbatas"}</span></span></td>
                <td>${escapeHtml(c.note)}</td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      </div>
    </section>
  `;

  const authPanels = {
    browser: root.querySelector("#auth-panel-browser"),
    sessionid: root.querySelector("#auth-panel-sessionid"),
    password: root.querySelector("#auth-panel-password"),
  };
  bindTablist(root.querySelector("#authTablist"), (name) => {
    Object.entries(authPanels).forEach(([key, el]) => {
      const active = key === name;
      el.hidden = !active;
      if (active) el.tabIndex = 0;
      else el.removeAttribute("tabindex");
    });
  });

  root.querySelector("#btnLogoutPrivate")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    setButtonBusy(btn, true);
    try {
      await apiJson("/api/ig/auth/logout", { method: "POST" });
      showToast("Sesi Instagrapi dihapus.");
      await ctx.refreshStatusPills();
      await renderSettings(root, ctx);
    } finally {
      setButtonBusy(btn, false);
    }
  });

  async function submitAuth(btn, path, body, successMsg) {
    setButtonBusy(btn, true);
    try {
      const res = await apiJson(path, { method: "POST", body });
      showToast(res.ok ? successMsg : (res.data?.error || "Login gagal."), { error: !res.ok });
      await ctx.refreshStatusPills();
      if (res.ok) await renderSettings(root, ctx);
    } finally {
      setButtonBusy(btn, false);
    }
  }

  root.querySelector("#btnLoginBrowser")?.addEventListener("click", (e) => {
    const browser = root.querySelector("#browserSelect").value;
    void submitAuth(e.currentTarget, "/api/ig/auth/browser", { browser }, `Login Instagrapi sukses (${browser}).`);
  });

  root.querySelector("#btnLoginSessionId")?.addEventListener("click", (e) => {
    const sessionid = root.querySelector("#sessionIdInput").value;
    void submitAuth(e.currentTarget, "/api/ig/auth/sessionid", { sessionid }, "Login Instagrapi via sessionid sukses.");
  });

  root.querySelector("#btnLoginPassword")?.addEventListener("click", (e) => {
    void submitAuth(
      e.currentTarget,
      "/api/ig/auth/password",
      {
        username: root.querySelector("#igUserInput").value,
        password: root.querySelector("#igPassInput").value,
        verification_code: root.querySelector("#ig2faInput").value,
      },
      "Login Instagrapi sukses."
    );
  });

  root.querySelector("#btnReprobeCaps")?.addEventListener("click", () => renderSettings(root, ctx));
}
