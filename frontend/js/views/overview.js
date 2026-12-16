/** View Ringkasan Operasional: alur 2-jalur, metrik DB, kuota IG 24h, dan aksi cepat. */
import { apiJson, escapeHtml, formatWib, safeUrl } from "../api.js";
import { icon } from "../icons.js";
import { errorBanner, loadingState } from "./shared.js";

function statBox({ label, value, sub, attention = false }) {
  return `
    <div class="stat-box ${attention ? "is-attention" : ""}">
      <span class="stat-label">${label}</span>
      <span class="stat-value">${value}</span>
      <span class="stat-sub">${sub}</span>
    </div>
  `;
}

export async function renderOverview(root, ctx) {
  root.innerHTML = loadingState("Memuat ringkasan operasional…");
  const { data } = await apiJson("/api/overview");

  const counts = data.db?.counts || {};
  const quotaGraph = data.quota?.graph;
  const quotaDb = data.quota?.db || {};
  const used24h = quotaGraph ? quotaGraph.quotaUsage : (quotaDb.published24hApi ?? 0);
  const ceiling = quotaGraph ? quotaGraph.effectiveCeiling : 50;
  const pct = Math.min(100, Math.round((used24h / Math.max(1, ceiling)) * 100));
  const meterClass = pct >= 90 ? "is-danger" : pct >= 70 ? "is-warn" : "";

  const pendingReview = counts.pending_image_review ?? 0;
  const waitingManual = counts.waiting_manual ?? 0;
  const workerQueue = (counts.queued ?? 0) + (counts.rendering ?? 0) + (counts.rendered ?? 0) + (counts.publishing ?? 0);

  const profile = data.profile;
  const avatarUrl = safeUrl(profile?.profile_picture_url || "");

  root.innerHTML = `
    ${data.dbError ? errorBanner(data.dbError) : ""}

    <section class="stats-grid" aria-label="Statistik antrean database">
      ${statBox({ label: "Moderasi Gambar", value: pendingReview, sub: "pending_image_review", attention: pendingReview > 0 })}
      ${statBox({ label: "Waiting List Manual", value: waitingManual, sub: "waiting_manual", attention: waitingManual > 0 })}
      ${statBox({ label: "Antrean Worker", value: workerQueue, sub: `queued ${counts.queued ?? 0} · rendered ${counts.rendered ?? 0}` })}
      ${statBox({ label: "Total Published", value: counts.published ?? 0, sub: `failed / takedown ${counts.failed ?? 0}` })}
    </section>

    <section class="surface stack">
      <div class="toolbar">
        <div class="profile">
          ${avatarUrl
            ? `<img class="avatar" src="${escapeHtml(avatarUrl)}" alt="Foto profil akun Instagram" width="52" height="52" />`
            : `<span class="avatar">${icon("instagram")}</span>`}
          <div>
            <h2 class="section-title">${escapeHtml(profile?.username ? `@${profile.username}` : "@umpomenfess")}</h2>
            <p class="text-sm muted">
              ${profile ? `${profile.followers_count ?? "—"} pengikut · ${profile.media_count ?? "—"} post` : "Profil IG belum terhubung — cek tab Pengaturan &amp; Sesi"}
            </p>
          </div>
        </div>
        <div class="action-row">
          <button type="button" class="btn btn-primary" data-jump="moderation">Buka Moderasi (${pendingReview})</button>
          <button type="button" class="btn" data-jump="waiting">Waiting List (${waitingManual})</button>
          <button type="button" class="btn" data-jump="content">Konten IG ${icon("arrowRight")}</button>
        </div>
      </div>

      <div class="stack-xs">
        <div class="toolbar">
          <span class="text-sm"><b>Kuota publish API 24 jam</b></span>
          <span class="meta-text">${used24h} / ${ceiling} terpakai · sisa ${Math.max(0, ceiling - used24h)}</span>
        </div>
        <div class="meter-track" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100" aria-label="Pemakaian kuota publish 24 jam">
          <div class="meter-fill ${meterClass}" style="width:${pct}%"></div>
        </div>
        ${quotaDb.quotaBlockedUntil ? `<span class="meta-text">Slot kuota worker diblokir hingga ${escapeHtml(formatWib(quotaDb.quotaBlockedUntil))}</span>` : ""}
      </div>
    </section>

    <section class="flow-note" aria-label="Alur kiriman menfess">
      <article class="flow-item">
        <div class="flow-head">
          <h2 class="flow-title">Jalur teks-only</h2>
          <span class="flow-tag">Lolos otomatis</span>
        </div>
        <div class="flow-path">queued → rendering → rendered → publishing → published</div>
        <p class="text-sm muted">
          Terbit langsung tanpa moderasi. Jika ada pelanggaran, cabut lewat Delete Content di
          <button type="button" class="link-btn" data-jump="content">Konten IG</button>.
        </p>
      </article>

      <article class="flow-item">
        <div class="flow-head">
          <h2 class="flow-title">Jalur gambar Pinterest</h2>
          <span class="flow-tag is-gate">Wajib moderasi</span>
        </div>
        <div class="flow-path">queued → rendering → <strong>pending_image_review</strong> → rendered / failed</div>
        <p class="text-sm muted">
          Ditahan setelah render hingga disetujui atau ditolak di
          <button type="button" class="link-btn" data-jump="moderation">Moderasi Gambar</button>.
        </p>
      </article>
    </section>
  `;

  root.querySelectorAll("[data-jump]").forEach((btn) => {
    btn.addEventListener("click", () => ctx.navigate(btn.dataset.jump));
  });
}
