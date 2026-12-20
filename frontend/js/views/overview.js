/** View Ringkasan Operasional: alur 2-jalur, metrik DB, kuota IG 24h, dan aksi cepat. */
import { apiJson, escapeHtml, formatWib, safeUrl } from "../api.js";
import { icon } from "../icons.js";
import { errorBanner, loadingState } from "./shared.js";

function statBox({ label, value, sub, attention = false, jump = null }) {
  const inner = `
    <span class="stat-label">${label}</span>
    <span class="stat-value">${value}</span>
    <span class="stat-sub">${sub}</span>
  `;
  if (jump) {
    return `<button type="button" class="stat-box stat-box--link ${attention ? "is-attention" : ""}" data-jump="${jump}">${inner}</button>`;
  }
  return `<div class="stat-box ${attention ? "is-attention" : ""}">${inner}</div>`;
}

export async function renderOverview(root, ctx) {
  root.innerHTML = loadingState("Memuat ringkasan operasional…");
  const { data } = await apiJson("/api/overview");

  const counts = data.db?.counts || {};
  const quotaGraph = data.quota?.graph;
  const quotaDb = data.quota?.db || {};
  const used24h = quotaGraph ? quotaGraph.quotaUsage : (quotaDb.published24hApi ?? 0);
  const ceiling = quotaGraph ? quotaGraph.effectiveCeiling : 50;
  const ratio = Math.min(1, Math.max(0, used24h / Math.max(1, ceiling)));
  const pct = Math.round(ratio * 100);
  const remaining = Math.max(0, ceiling - used24h);
  const meterClass = pct >= 90 ? "is-danger" : pct >= 70 ? "is-warn" : "";
  const quotaTone = pct >= 90 ? "is-danger" : pct >= 70 ? "is-warn" : "is-ok";

  const pendingReview = counts.pending_image_review ?? 0;
  const waitingManual = counts.waiting_manual ?? 0;
  const workerQueue = (counts.queued ?? 0) + (counts.rendering ?? 0) + (counts.rendered ?? 0) + (counts.publishing ?? 0);

  const profile = data.profile;
  const avatarUrl = safeUrl(profile?.profile_picture_url || "");

  root.innerHTML = `
    ${data.dbError ? errorBanner(data.dbError) : ""}

    <section class="stats-grid" aria-label="Statistik antrean database">
      ${statBox({
        label: "Moderasi Gambar",
        value: pendingReview,
        sub: pendingReview > 0 ? "Menunggu review gambar" : "Antrean bersih",
        attention: pendingReview > 0,
        jump: "moderation",
      })}
      ${statBox({
        label: "Waiting List Manual",
        value: waitingManual,
        sub: waitingManual > 0 ? "Perlu tindak lanjut manual" : "Tidak ada yang tertahan",
        attention: waitingManual > 0,
        jump: "waiting",
      })}
      ${statBox({
        label: "Antrean Worker",
        value: workerQueue,
        sub: `${counts.queued ?? 0} antre · ${counts.rendered ?? 0} siap publish`,
      })}
      ${statBox({
        label: "Total Published",
        value: counts.published ?? 0,
        sub: `${counts.failed ?? 0} ditolak / dicabut`,
        jump: "content",
      })}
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
        <span class="status-item ${quotaTone}">
          <span class="status-key">Kuota 24h</span>
          <span class="status-val">Sisa ${remaining} dari ${ceiling} slot</span>
        </span>
      </div>

      <div class="stack-xs">
        <div class="toolbar">
          <span class="text-sm"><b>Kuota publish API 24 jam</b></span>
          <span class="meta-text">${used24h} / ${ceiling} terpakai (${pct}%)</span>
        </div>
        <div class="meter-track" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100" aria-label="Pemakaian kuota publish 24 jam">
          <div class="meter-fill ${meterClass}" style="transform:scaleX(${ratio.toFixed(4)})"></div>
        </div>
        ${quotaDb.quotaBlockedUntil
          ? `<span class="meta-text">Slot kuota worker diblokir hingga ${escapeHtml(formatWib(quotaDb.quotaBlockedUntil))}</span>`
          : (waitingManual > 0
            ? `<span class="meta-text">Kuota API resmi masih tersedia (mode normal / cadangan carousel); item di Waiting List siap diproses.</span>`
            : "")}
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
