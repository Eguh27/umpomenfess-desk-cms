/** View Log Aktivitas dengan 3 tab: Aktivitas Menfess, Waiting List Manual, dan Aktivitas Admin. */
import { apiJson, escapeHtml, formatWib } from "../api.js";
import { bindTablist } from "../ui.js";
import { emptyState, errorBanner, loadingState } from "./shared.js";

const AUDIT_TABS = [
  { key: "menfess", label: "Aktivitas Menfess", showCode: true },
  { key: "waiting", label: "Waiting List Manual", showCode: true },
  { key: "admin", label: "Aktivitas Admin", showCode: false },
];

const ACTION_LABELS = {
  "menfess.accept": "Accept Moderasi",
  "menfess.decline": "Decline Moderasi",
  "menfess.publish": "Publish Menfess",
  "menfess.delete": "Delete Konten IG",
  "waiting.complete": "Selesai Manual",
  "waiting.requeue": "Requeue ke Worker",
  "waiting.fail": "Tandai Failed",
  "role.create": "Buat Role",
  "role.update": "Ubah Role",
  "role.delete": "Hapus Role",
  "user.create": "Buat Pengguna",
  "user.update": "Ubah Pengguna",
  "user.toggle_active": "Aktif/Nonaktif Pengguna",
  "user.reset_password": "Reset Password",
  "user.change_password": "Ganti Password Mandiri",
  "ig_auth.login": "Login Instagrapi",
  "ig_auth.logout": "Logout Instagrapi",
};

function formatDetail(detail) {
  if (!detail || typeof detail !== "object") return "—";
  const parts = [];
  for (const [k, v] of Object.entries(detail)) {
    if (v === null || v === undefined || v === "") continue;
    const val = Array.isArray(v) ? v.join(", ") : String(v);
    parts.push(`${k}: ${val}`);
  }
  return parts.length ? parts.join(" · ") : "—";
}

export async function renderAuditLogs(root, ctx) {
  if (!ctx.can("audit:read")) {
    root.innerHTML = errorBanner("Anda tidak memiliki izin untuk melihat Log Aktivitas.");
    return;
  }

  const state = {
    category: "menfess",
    action: "",
    code: "",
    actor: "",
    page: 1,
    pageSize: 50,
  };

  root.innerHTML = `
    <section class="surface stack">
      <div id="auditTablist" class="tablist" role="tablist" aria-label="Kategori log aktivitas">
        ${AUDIT_TABS.map((t, i) => `
          <button
            type="button"
            role="tab"
            id="audit-tab-${t.key}"
            aria-selected="${i === 0 ? "true" : "false"}"
            tabindex="${i === 0 ? "0" : "-1"}"
            class="tab-btn"
            data-tab="${t.key}"
          >${escapeHtml(t.label)}</button>
        `).join("")}
      </div>

      <form id="auditFilterForm" class="filter-bar">
        <div class="field">
          <label class="field-label" for="auditActionFilter">Aksi</label>
          <select id="auditActionFilter" class="select">
            <option value="">Semua aksi</option>
          </select>
        </div>
        <div class="field" id="auditCodeWrap">
          <label class="field-label" for="auditCodeFilter">Kode Fess</label>
          <input id="auditCodeFilter" class="input" type="text" placeholder="mis. AB2D-CD34" />
        </div>
        <div class="field">
          <label class="field-label" for="auditActorFilter">Aktor</label>
          <input id="auditActorFilter" class="input" type="text" placeholder="username…" />
        </div>
        <button type="submit" class="btn btn-primary btn-sm">Terapkan</button>
        <button type="button" class="btn-ghost btn-sm" id="auditResetBtn">Reset</button>
      </form>

      <div id="auditTableRegion">${loadingState("Memuat log aktivitas…")}</div>
    </section>
  `;

  const actionSelect = root.querySelector("#auditActionFilter");
  const codeWrap = root.querySelector("#auditCodeWrap");
  const codeInput = root.querySelector("#auditCodeFilter");
  const actorInput = root.querySelector("#auditActorFilter");
  const tableRegion = root.querySelector("#auditTableRegion");

  function syncCodeVisibility() {
    const tabMeta = AUDIT_TABS.find((t) => t.key === state.category);
    if (codeWrap) codeWrap.hidden = !tabMeta?.showCode;
  }

  async function loadLogs() {
    syncCodeVisibility();
    tableRegion.innerHTML = loadingState("Memuat log aktivitas…");
    const params = new URLSearchParams({
      category: state.category,
      page: String(state.page),
      page_size: String(state.pageSize),
    });
    if (state.action) params.set("action", state.action);
    if (state.code && !codeWrap.hidden) params.set("code", state.code);
    if (state.actor) params.set("actor", state.actor);

    const res = await apiJson(`/api/audit-logs?${params.toString()}`);
    if (!res.ok) {
      tableRegion.innerHTML = errorBanner(res.data?.error || "Gagal memuat log aktivitas.");
      return;
    }

    const { items = [], total = 0, page = 1, totalPages = 1, actions = [] } = res.data;

    // Sync action dropdown options for current tab
    const currentOpt = state.action;
    actionSelect.innerHTML = `
      <option value="">Semua aksi</option>
      ${actions.map((a) => `<option value="${escapeHtml(a)}" ${a === currentOpt ? "selected" : ""}>${escapeHtml(ACTION_LABELS[a] || a)}</option>`).join("")}
    `;

    if (!items.length) {
      tableRegion.innerHTML = emptyState({
        iconName: "activity",
        title: "Belum ada catatan log",
        desc: "Belum ada aktivitas yang cocok dengan filter pada tab ini.",
      });
      return;
    }

    const showCodeCol = state.category !== "admin";
    tableRegion.innerHTML = `
      <div class="table-wrap">
        <table class="cap-table">
          <thead>
            <tr>
              <th scope="col">Waktu (WIB)</th>
              <th scope="col">Aksi</th>
              <th scope="col">Aktor</th>
              <th scope="col">${showCodeCol ? "Kode / Target" : "Target"}</th>
              <th scope="col">Detail</th>
            </tr>
          </thead>
          <tbody>
            ${items.map((it) => `
              <tr>
                <td><span class="meta-text">${escapeHtml(formatWib(it.createdAt))}</span></td>
                <td>
                  <div><strong>${escapeHtml(ACTION_LABELS[it.action] || it.action)}</strong></div>
                  <div class="action-row">
                    <code>${escapeHtml(it.action)}</code>
                    <span class="badge-chip ${it.status === "failed" ? "is-danger" : "is-ok"}">${it.status === "failed" ? "Gagal" : "Sukses"}</span>
                  </div>
                </td>
                <td>
                  <div><code>${escapeHtml(it.actorUsername)}</code></div>
                  <span class="meta-text">${escapeHtml(it.actorRole)}</span>
                </td>
                <td>
                  ${it.submissionCode ? `<div><code class="code-tag">${escapeHtml(it.submissionCode)}</code></div>` : ""}
                  ${it.targetId ? `<span class="meta-text">${escapeHtml(it.targetId)}</span>` : (!it.submissionCode ? "—" : "")}
                </td>
                <td><div class="audit-detail">${escapeHtml(formatDetail(it.detail))}</div></td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      </div>
      <div class="pagination-bar">
        <span class="meta-text">Halaman ${page} dari ${totalPages} · Total ${total} catatan</span>
        <div class="action-row">
          <button type="button" class="btn btn-sm" id="auditPrevBtn" ${page <= 1 ? "disabled" : ""}>Sebelumnya</button>
          <button type="button" class="btn btn-sm" id="auditNextBtn" ${page >= totalPages ? "disabled" : ""}>Berikutnya</button>
        </div>
      </div>
    `;

    tableRegion.querySelector("#auditPrevBtn")?.addEventListener("click", () => {
      if (state.page > 1) {
        state.page -= 1;
        void loadLogs();
      }
    });
    tableRegion.querySelector("#auditNextBtn")?.addEventListener("click", () => {
      if (state.page < totalPages) {
        state.page += 1;
        void loadLogs();
      }
    });
  }

  bindTablist(root.querySelector("#auditTablist"), (nextCategory) => {
    state.category = nextCategory;
    state.action = "";
    state.code = "";
    state.page = 1;
    if (codeInput) codeInput.value = "";
    void loadLogs();
  });

  root.querySelector("#auditFilterForm")?.addEventListener("submit", (e) => {
    e.preventDefault();
    state.action = actionSelect.value;
    state.code = codeInput.value.trim();
    state.actor = actorInput.value.trim();
    state.page = 1;
    void loadLogs();
  });

  root.querySelector("#auditResetBtn")?.addEventListener("click", () => {
    state.action = "";
    state.code = "";
    state.actor = "";
    state.page = 1;
    actionSelect.value = "";
    codeInput.value = "";
    actorInput.value = "";
    void loadLogs();
  });

  await loadLogs();
}
