/** Panel Monitor Auto-Queue Instagrapi: progres posting, jeda real-time, antrean & riwayat. */
import { escapeHtml, formatWib, safeUrl } from "../api.js";
import { icon } from "../icons.js";

function formatSeconds(sec) {
  const s = Math.max(0, Math.ceil(Number(sec) || 0));
  if (s < 60) return `${s} dtk`;
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return rem > 0 ? `${m} mnt ${rem} dtk` : `${m} mnt`;
}

function formatAgo(iso) {
  if (!iso) return "";
  const ts = new Date(iso).getTime();
  if (Number.isNaN(ts)) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (diffSec < 60) return `${diffSec} dtk lalu`;
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `${mins} mnt lalu`;
  const hrs = Math.floor(mins / 60);
  return `${hrs} jam lalu`;
}

function statusMeta(q, cooldownSec) {
  if (q.paused) return { label: "Dijeda", tone: "is-warn" };
  if (q.running) {
    const isWait = q.current?.phase === "menunggu_jeda" || cooldownSec > 0;
    return { label: isWait ? "Menunggu Jeda" : "Memproses", tone: isWait ? "is-warn" : "is-ok" };
  }
  if (q.pendingCount > 0) return { label: "Siap Jalan", tone: "is-ok" };
  if (cooldownSec > 0) return { label: "Cooldown Aman", tone: "is-warn" };
  if (q.publishedCount > 0) return { label: "Selesai", tone: "is-ok" };
  return { label: "Standby", tone: "" };
}

function historyBadge(state) {
  if (state === "ok") return '<span class="badge-chip is-ok">Published</span>';
  if (state === "skipped") return '<span class="badge-chip is-warn">Dilewati</span>';
  return '<span class="badge-chip is-danger">Gagal</span>';
}

export function renderQueueMonitorHtml(queueState, { canPublish = false, cooldownSec = 0, historyOpen = false } = {}) {
  const q = queueState || {
    paused: false,
    pauseReason: null,
    running: false,
    active: false,
    pendingCount: 0,
    publishedCount: 0,
    failedCount: 0,
    skippedCount: 0,
    completedCount: 0,
    totalBatch: 0,
    lastPublishedAt: null,
    lastGapSeconds: null,
    rule: { minGapSeconds: 60, maxGapSeconds: 90, throttleBackoffSeconds: 300, cooldownRemaining: 0 },
    current: null,
    queue: [],
    history: [],
  };

  const rule = q.rule || { minGapSeconds: 60, maxGapSeconds: 90, throttleBackoffSeconds: 300 };
  const status = statusMeta(q, cooldownSec);
  const inQueueTotal = (q.running ? 1 : 0) + (q.pendingCount || 0);
  const hasAnyActivity = q.active || q.completedCount > 0 || q.paused || cooldownSec > 0;
  const lastGapText =
    q.lastGapSeconds !== null && q.lastGapSeconds !== undefined
      ? q.lastGapSeconds > 0
        ? formatSeconds(q.lastGapSeconds)
        : "Langsung (post ke-1)"
      : "—";
  const lastPostSub = q.lastPublishedAt
    ? `${formatWib(q.lastPublishedAt)} · ${formatAgo(q.lastPublishedAt)}`
    : `Aturan: ${rule.minGapSeconds}–${rule.maxGapSeconds} dtk acak`;
  const nextGapText = cooldownSec > 0 ? formatSeconds(cooldownSec) : "Siap";
  const nextGapSub =
    cooldownSec > 0
      ? `Sisa jeda aman sebelum post berikut`
      : `Rentang ${rule.minGapSeconds}–${rule.maxGapSeconds} dtk antar post`;

  const progressHtml =
    q.totalBatch > 0
      ? `
        <div class="igq-progress-wrap">
          <div class="toolbar">
            <span class="meta-text">Progres antrean sesi ini: <strong>${q.completedCount} / ${q.totalBatch}</strong> selesai</span>
            <span class="meta-text">${q.publishedCount} tayang${q.failedCount ? ` · ${q.failedCount} gagal` : ""}${q.skippedCount ? ` · ${q.skippedCount} dilewati` : ""}</span>
          </div>
          <progress class="igq-progress" max="${q.totalBatch}" value="${q.completedCount}" aria-label="Progres auto-queue Instagrapi">${q.completedCount} dari ${q.totalBatch}</progress>
        </div>
      `
      : "";

  const pauseBannerHtml = q.paused
    ? `
      <div class="banner is-warn" role="status">
        <span><strong>Antrean Instagrapi dijeda:</strong> ${escapeHtml(q.pauseReason || "Dijeda oleh admin.")}</span>
      </div>
    `
    : "";

  const currentHtml = q.current
    ? `
      <div class="igq-current" role="status">
        <div class="igq-current-head">
          <span class="badge-chip is-ok">Sedang Diproses</span>
          <code class="code-tag">${escapeHtml(q.current.code)}</code>
          <span class="igq-current-msg" data-igq-phase>${escapeHtml(q.current.message || "Memproses publish…")}</span>
          <span class="meta-text" data-igq-elapsed>${formatSeconds(q.current.elapsedSeconds)}</span>
        </div>
        ${q.current.contentPreview ? `<p class="meta-text">${escapeHtml(q.current.contentPreview)}</p>` : ""}
      </div>
    `
    : "";

  const pendingHtml =
    q.queue && q.queue.length
      ? `
        <div class="igq-pending">
          <span class="field-label">Menunggu Giliran (${q.queue.length})</span>
          <ol class="igq-chips" aria-label="Urutan antrean Instagrapi">
            ${q.queue
              .map(
                (entry) => `
                  <li class="igq-chip">
                    <span class="igq-pos">#${entry.position}</span>
                    <code class="igq-code">${escapeHtml(entry.code)}</code>
                    ${
                      canPublish
                        ? `<button type="button" class="igq-chip-remove" data-igq-remove="${escapeHtml(entry.code)}" aria-label="Hapus ${escapeHtml(entry.code)} dari antrean" title="Hapus dari antrean">${icon("x")}</button>`
                        : ""
                    }
                  </li>
                `
              )
              .join("")}
          </ol>
        </div>
      `
      : "";

  const historyHtml =
    q.history && q.history.length
      ? `
        <details class="igq-history" data-igq-history ${historyOpen ? "open" : ""}>
          <summary class="igq-history-summary">
            <span>Riwayat post sesi ini (${q.history.length})</span>
            <span class="meta-text">Klik untuk lihat kode, jam tayang &amp; jeda</span>
          </summary>
          <ul class="igq-history-list">
            ${q.history
              .map((h) => {
                const link = safeUrl(h.permalink);
                const gapLabel = h.gapSeconds > 0 ? `jeda ${formatSeconds(h.gapSeconds)}` : "tanpa tunggu jeda";
                return `
                  <li class="igq-history-item">
                    <div class="igq-history-main">
                      ${historyBadge(h.state)}
                      <code class="igq-code">${escapeHtml(h.code)}</code>
                      <span class="meta-text">${escapeHtml(formatWib(h.finishedAt))} · ${escapeHtml(gapLabel)}</span>
                      ${
                        link
                          ? `<a class="link-btn text-sm" href="${escapeHtml(link)}" target="_blank" rel="noopener noreferrer">Lihat IG</a>`
                          : ""
                      }
                    </div>
                    ${h.message ? `<p class="meta-text">${escapeHtml(h.message)}</p>` : ""}
                    ${h.warning ? `<p class="meta-text">${escapeHtml(h.warning)}</p>` : ""}
                  </li>
                `;
              })
              .join("")}
          </ul>
        </details>
      `
      : "";

  const controlsHtml = canPublish
    ? `
      <div class="action-row">
        ${
          q.paused
            ? `<button type="button" class="btn btn-primary btn-sm" data-igq-action="resume">${icon("play")}Lanjutkan Antrean</button>`
            : q.active
              ? `<button type="button" class="btn btn-sm" data-igq-action="pause">${icon("pause")}Jeda Antrean</button>`
              : ""
        }
        ${
          q.pendingCount > 0
            ? `<button type="button" class="btn-ghost btn-sm is-danger" data-igq-action="clear">${icon("trash")}Kosongkan (${q.pendingCount})</button>`
            : ""
        }
        ${
          !q.active && q.completedCount > 0
            ? `<button type="button" class="btn-ghost btn-sm" data-igq-action="clear-history">Bersihkan Riwayat</button>`
            : ""
        }
      </div>
    `
    : "";

  return `
    <section class="igq-monitor" aria-label="Monitor Auto-Queue Instagrapi" data-igq-monitor>
      <div class="igq-head">
        <div class="igq-title-wrap">
          <h2 class="igq-title">Auto-Queue Instagrapi</h2>
          <span class="badge-chip ${status.tone}">${escapeHtml(status.label)}</span>
        </div>
        ${controlsHtml}
      </div>

      ${
        !hasAnyActivity
          ? `
            <p class="igq-empty-hint">
              Belum ada kiriman di antrean. Klik <strong>Tambah ke Antrean (Instagrapi)</strong> pada postingan <strong>Single</strong> di bawah — sistem akan memposting satu per satu dengan jeda aman ${rule.minGapSeconds}–${rule.maxGapSeconds} dtk acak tanpa me-reset posisi scroll.
            </p>
          `
          : `
            ${pauseBannerHtml}
            <div class="igq-stats">
              <div class="igq-stat">
                <span class="igq-stat-label">Dalam Antrean</span>
                <span class="igq-stat-value">${inQueueTotal}</span>
                <span class="igq-stat-sub">${q.running ? "1 diproses · " : ""}${q.pendingCount} menunggu</span>
              </div>
              <div class="igq-stat">
                <span class="igq-stat-label">Sudah Dipost</span>
                <span class="igq-stat-value">${q.publishedCount}</span>
                <span class="igq-stat-sub">${q.failedCount > 0 ? `${q.failedCount} gagal` : "Sesi aktif CMS"}</span>
              </div>
              <div class="igq-stat">
                <span class="igq-stat-label">Jeda Berikutnya</span>
                <span class="igq-stat-value" data-igq-cooldown>${escapeHtml(nextGapText)}</span>
                <span class="igq-stat-sub">${escapeHtml(nextGapSub)}</span>
              </div>
              <div class="igq-stat">
                <span class="igq-stat-label">Jeda Terakhir Dipost</span>
                <span class="igq-stat-value">${escapeHtml(lastGapText)}</span>
                <span class="igq-stat-sub">${escapeHtml(lastPostSub)}</span>
              </div>
            </div>
            ${progressHtml}
            ${currentHtml}
            ${pendingHtml}
            ${historyHtml}
          `
      }
    </section>
  `;
}

export function updateCooldownDisplay(container, cooldownSec) {
  const el = container?.querySelector("[data-igq-cooldown]");
  if (!el) return;
  el.textContent = cooldownSec > 0 ? formatSeconds(cooldownSec) : "Siap";
}
