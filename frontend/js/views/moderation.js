/** View Moderasi Gambar Pinterest (pending_image_review). */
import { apiJson, copyText, escapeHtml, formatWib, safeUrl } from "../api.js";
import { icon } from "../icons.js";
import { openDeclineDialog, openLightbox, showToast } from "../ui.js";
import { emptyState, errorBanner, loadingState, setCardBusy, slidesStrip } from "./shared.js";

export async function renderModeration(root, ctx) {
  root.innerHTML = loadingState("Memuat antrean moderasi gambar…");
  const { ok, data } = await apiJson("/api/moderation");

  if (!ok && data.dbError) {
    root.innerHTML = errorBanner(data.dbError);
    return;
  }

  const items = data.items || [];
  ctx.updateBadges({ moderation: items.length });

  const headerBanner = `
    <div class="banner is-info">
      <p>Hanya kiriman bergambar Pinterest yang masuk ke daftar ini. Kiriman teks-only lolos otomatis.</p>
      <span class="pill is-accent">${items.length} menunggu review</span>
    </div>
  `;

  if (!items.length) {
    root.innerHTML = `
      ${headerBanner}
      ${emptyState({
        iconName: "shield",
        title: "Antrean moderasi bersih",
        desc: "Tidak ada kiriman bergambar Pinterest yang menunggu review saat ini.",
      })}
    `;
    return;
  }

  root.innerHTML = `
    ${headerBanner}
    <div class="queue-list">
      ${items.map(renderModCard).join("")}
    </div>
  `;

  root.querySelectorAll("[data-mod-card]").forEach((card) => {
    const code = card.dataset.code;
    const item = items.find((i) => i.code === code);
    if (!item) return;

    card.querySelectorAll("[data-zoom]").forEach((btn) => {
      btn.addEventListener("click", () => openLightbox(item.imageUrls, Number(btn.dataset.zoom), `Moderasi ${code}`));
    });

    card.querySelector("[data-copy-caption]")?.addEventListener("click", async () => {
      const copied = await copyText(item.caption);
      showToast(copied ? "Caption tersalin." : "Gagal menyalin caption.", { error: !copied });
    });

    card.querySelector("[data-accept]")?.addEventListener("click", async () => {
      setCardBusy(card, true);
      const res = await apiJson(`/api/moderation/${encodeURIComponent(code)}/accept`, { method: "POST" });
      if (!res.ok) {
        setCardBusy(card, false);
        showToast(res.data.error || "Gagal menyetujui kiriman.", { error: true });
        return;
      }
      showToast(
        res.data.dispatched
          ? `${code} diterima → rendered & worker dipicu.`
          : `${code} diterima → rendered (menunggu jadwal worker).`
      );
      await renderModeration(root, ctx);
    });

    card.querySelectorAll("[data-direct-publish]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const via = btn.dataset.directPublish;
        if (!confirm(`Terima & publish langsung ${code} ke Instagram via ${via}?`)) return;
        setCardBusy(card, true);
        const res = await apiJson(`/api/moderation/${encodeURIComponent(code)}/publish`, {
          method: "POST",
          body: { via },
        });
        if (!res.ok) {
          setCardBusy(card, false);
          showToast(res.data.error || "Gagal memulai publish langsung.", { error: true });
          return;
        }
        showToast(`Publish ${code} dimulai via ${via}…`);
        await pollJobUntilDone(res.data.jobId, async () => {
          await renderModeration(root, ctx);
        }, () => setCardBusy(card, false));
      });
    });

    card.querySelector("[data-decline]")?.addEventListener("click", () => {
      openDeclineDialog({
        title: `Tolak Kiriman ${code}?`,
        description: "Status akan berubah menjadi failed dan alasan penolakan akan terlihat di halaman /cek.",
        onConfirm: async (reason) => {
          const res = await apiJson(`/api/moderation/${encodeURIComponent(code)}/decline`, {
            method: "POST",
            body: { reason },
          });
          if (!res.ok) return res.data.error || "Gagal menolak kiriman.";
          showToast(`${code} ditolak.`);
          await renderModeration(root, ctx);
          return null;
        },
      });
    });
  });
}

function renderSources(sources) {
  if (!sources.length) return "";
  return `
    <div class="stack-xs">
      <span class="field-label">Sumber Pinterest (${sources.length})</span>
      <div class="card-meta">
        ${sources.map((s, i) => `
          <span class="pill">
            Pin #${i + 1}: ${escapeHtml(s.label)}
            ${safeUrl(s.url) ? `· <a href="${escapeHtml(safeUrl(s.url))}" target="_blank" rel="noopener noreferrer">Pin</a>` : ""}
            · <a href="${escapeHtml(safeUrl(s.imageUrl))}" target="_blank" rel="noopener noreferrer">Asal</a>
          </span>`).join("")}
      </div>
    </div>
  `;
}

function renderModCard(item) {
  return `
    <article class="queue-card" data-mod-card data-code="${escapeHtml(item.code)}">
      <div class="card-meta">
        <code class="code-tag">${escapeHtml(item.code)}</code>
        <span class="pill">${escapeHtml(item.template)}</span>
        <span class="pill is-accent">${item.slideCount} slide</span>
        ${item.from ? `<span class="pill">Dari ${escapeHtml(item.from)}</span>` : ""}
        ${item.to ? `<span class="pill">Untuk ${escapeHtml(item.to)}</span>` : ""}
        <span class="meta-text">Masuk ${escapeHtml(formatWib(item.queuedAt || item.createdAt))}</span>
      </div>

      ${slidesStrip(item.code, item.imageUrls, "Gambar hasil render belum tersedia pada row ini.")}
      ${renderSources(item.pinterestSources)}

      <div class="field">
        <div class="toolbar">
          <span class="field-label">Caption Instagram</span>
          <button type="button" class="btn btn-sm" data-copy-caption>${icon("copy")}Salin</button>
        </div>
        <pre class="caption-box" tabindex="0">${escapeHtml(item.caption)}</pre>
      </div>

      <div class="action-split card-actions">
        <div class="action-row">
          <button type="button" class="btn btn-primary" data-accept>${icon("check")}Terima ke antrean worker</button>
          <button type="button" class="btn" data-direct-publish="instagrapi">${icon("zap")}Publish via Instagrapi</button>
          <button type="button" class="btn" data-direct-publish="graph">${icon("zap")}Publish via Graph API</button>
        </div>
        <button type="button" class="btn btn-danger-outline" data-decline>${icon("x")}Tolak…</button>
      </div>
    </article>
  `;
}

export async function pollJobUntilDone(jobId, onDone, onFail) {
  let lastNotice = "";
  for (let i = 0; i < 160; i++) {
    await new Promise((r) => setTimeout(r, 1500));
    const res = await apiJson(`/api/jobs/${encodeURIComponent(jobId)}`);
    if (!res.ok) continue;
    const job = res.data;
    if (job.state === "running" && job.message && job.message !== lastNotice) {
      lastNotice = job.message;
      showToast(job.message);
      continue;
    }
    if (job.state === "ok") {
      showToast(job.warning || `Berhasil publish ${job.code} ke Instagram.`);
      await onDone(job);
      return;
    }
    if (job.state === "failed") {
      showToast(job.message || `Publish ${job.code} gagal.`, { error: true });
      onFail(job);
      return;
    }
  }
  showToast("Job publish masih berjalan di latar belakang.", { error: true });
  onFail({});
}
