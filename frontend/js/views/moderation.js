/** View Moderasi Gambar Pinterest (pending_image_review). */
import { apiJson, copyText, escapeHtml, formatWib, safeUrl } from "../api.js";
import { icon } from "../icons.js";
import { bindTablist, openConfirmDialog, openDeclineDialog, openLightbox, showToast } from "../ui.js";
import { emptyState, errorBanner, loadingState, mediaPreviewColumn, setCardBusy } from "./shared.js";

export async function renderModeration(root, ctx) {
  root.innerHTML = loadingState("Memuat antrean moderasi gambar…");
  const { ok, data } = await apiJson("/api/moderation");

  if (!ok) {
    root.innerHTML = errorBanner(data.dbError || data.error || "Gagal memuat antrean moderasi.");
    return;
  }

  const items = data.items || [];
  ctx.updateBadges({ moderation: items.length });

  if (!items.length) {
    root.innerHTML = emptyState({
      iconName: "shield",
      title: "Antrean moderasi bersih",
      desc: "Tidak ada kiriman bergambar Pinterest yang menunggu review saat ini.",
    });
    return;
  }

  const canReview = ctx.can("moderation:review");
  const canPublish = ctx.can("moderation:publish");
  root.innerHTML = `<div class="queue-list">${items.map((item) => renderModCard(item, { canReview, canPublish })).join("")}</div>`;

  root.querySelectorAll("[data-mod-card]").forEach((card) => {
    const code = card.dataset.code;
    const item = items.find((i) => i.code === code);
    if (!item) return;

    const tabsEl = card.querySelector("[data-mod-tabs]");
    if (tabsEl) {
      const panels = {
        worker: card.querySelector('[data-mod-panel="worker"]'),
        direct: card.querySelector('[data-mod-panel="direct"]'),
      };
      bindTablist(tabsEl, (name) => {
        Object.entries(panels).forEach(([key, el]) => {
          if (!el) return;
          const active = key === name;
          el.hidden = !active;
          if (active) el.tabIndex = 0;
          else el.removeAttribute("tabindex");
        });
      });
    }

    card.querySelectorAll("[data-zoom]").forEach((btn) => {
      btn.addEventListener("click", () => openLightbox(item.imageUrls, Number(btn.dataset.zoom), `Moderasi ${code}`));
    });

    card.querySelector("[data-copy-caption]")?.addEventListener("click", async () => {
      const copied = await copyText(item.caption);
      showToast(copied ? "Caption tersalin." : "Gagal menyalin caption.", { error: !copied });
    });

    card.querySelector("[data-accept]")?.addEventListener("click", async () => {
      setCardBusy(card, true);
      try {
        const res = await apiJson(`/api/moderation/${encodeURIComponent(code)}/accept`, { method: "POST" });
        if (!res.ok) {
          setCardBusy(card, false);
          showToast(res.data.error || "Gagal menyetujui kiriman.", { error: true });
          if (res.status === 409) void renderModeration(root, ctx);
          return;
        }
        showToast(
          res.data.dispatched
            ? `${code} diterima → rendered & worker dipicu.`
            : `${code} diterima → rendered (menunggu jadwal worker).`
        );
        await renderModeration(root, ctx);
      } catch (err) {
        setCardBusy(card, false);
        showToast(err?.message || "Gagal menyetujui kiriman.", { error: true });
      }
    });

    card.querySelectorAll("[data-direct-publish]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const via = btn.dataset.directPublish;
        if (via === "instagrapi" && item.isCarousel) {
          showToast(
            "Carousel tidak diizinkan via Instagrapi. Gunakan Terima ke antrean worker (API Resmi) atau Publish via Graph API.",
            { error: true }
          );
          return;
        }
        const confirmed = await openConfirmDialog({
          title: `Publish Langsung ${code}?`,
          description: `Kiriman akan disetujui dan langsung diterbitkan ke Instagram via ${via}.`,
          confirmLabel: "Ya, Publish Sekarang",
        });
        if (!confirmed) return;
        setCardBusy(card, true);
        try {
          const res = await apiJson(`/api/moderation/${encodeURIComponent(code)}/publish`, {
            method: "POST",
            body: { via },
            timeoutMs: 20000,
          });
          if (!res.ok) {
            setCardBusy(card, false);
            showToast(res.data.error || "Gagal memulai publish langsung.", { error: true });
            if (res.status === 409) void renderModeration(root, ctx);
            return;
          }
          showToast(`Publish ${code} dimulai via ${via}…`);
          await pollJobUntilDone(res.data.jobId, async () => {
            await renderModeration(root, ctx);
          }, () => setCardBusy(card, false));
        } catch (err) {
          setCardBusy(card, false);
          showToast(err?.message || "Gagal memulai publish langsung.", { error: true });
        }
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
    <div class="mod-sources">
      <span class="field-label">Sumber Pinterest:</span>
      ${sources.map((s, i) => {
        const pinHref = safeUrl(s.url);
        const originHref = safeUrl(s.imageUrl);
        return `
          <span class="mod-source-item">
            Pin #${i + 1} (${escapeHtml(s.label)}):
            ${pinHref ? `<a class="link-btn" href="${escapeHtml(pinHref)}" target="_blank" rel="noopener noreferrer">Pin</a> · ` : ""}
            ${originHref ? `<a class="link-btn" href="${escapeHtml(originHref)}" target="_blank" rel="noopener noreferrer">Asal</a>` : ""}
          </span>`;
      }).join("")}
    </div>
  `;
}

function renderModCard(item, { canReview = true, canPublish = true } = {}) {
  const safeCode = escapeHtml(item.code);
  const isCarousel = Boolean(item.isCarousel);
  const slideCount = item.slideCount || (item.imageUrls?.length || 1);
  const instagrapiDisabled = isCarousel || !item.imageUrls.length;
  const metaParts = [
    escapeHtml(item.template),
    `${slideCount} slide`,
    item.from ? `Dari ${escapeHtml(item.from)}` : "",
    item.to ? `Untuk ${escapeHtml(item.to)}` : "",
  ].filter(Boolean);

  return `
    <article class="queue-card wait-card" data-mod-card data-code="${safeCode}">
      ${mediaPreviewColumn(item.code, item.imageUrls, "Gambar hasil render belum tersedia pada row ini.")}

      <div class="wait-body">
        <div class="wait-head">
          <code class="code-tag">${safeCode}</code>
          <span class="badge-chip ${isCarousel ? "is-warn" : "is-ok"}">
            ${isCarousel ? `Carousel (${slideCount} slide)` : "Single"}
          </span>
          <span class="meta-text">${metaParts.join(" · ")}</span>
          <span class="meta-text">Masuk ${escapeHtml(formatWib(item.queuedAt || item.createdAt))}</span>
        </div>

        ${renderSources(item.pinterestSources)}

        <div class="field">
          <div class="toolbar">
            <span class="field-label">Caption Instagram</span>
            <button type="button" class="btn-ghost btn-xs" data-copy-caption>${icon("copy")}Salin</button>
          </div>
          <pre class="caption-box is-compact" tabindex="0">${escapeHtml(item.caption)}</pre>
        </div>

        ${(canReview || canPublish) ? `
          <div class="wait-dock">
            <div class="wait-dock-bar">
              <div class="tablist wait-tabs" role="tablist" aria-label="Tindakan moderasi ${safeCode}" data-mod-tabs>
                ${canReview ? `<button type="button" role="tab" id="mt-wrk-${safeCode}" aria-selected="true" tabindex="0" class="tab-btn" data-tab="worker">Review &amp; Worker</button>` : ""}
                ${canPublish ? `<button type="button" role="tab" id="mt-dir-${safeCode}" aria-selected="${canReview ? "false" : "true"}" tabindex="${canReview ? "-1" : "0"}" class="tab-btn" data-tab="direct">Publish Langsung</button>` : ""}
              </div>
              ${canReview ? `
                <div class="wait-secondary">
                  <button type="button" class="btn-ghost is-danger" data-decline>${icon("x")}Tolak…</button>
                </div>
              ` : ""}
            </div>

            ${canReview ? `
              <div id="mp-wrk-${safeCode}" role="tabpanel" aria-labelledby="mt-wrk-${safeCode}" class="wait-panel" data-mod-panel="worker" tabindex="0">
                <div class="action-row">
                  <button type="button" class="btn btn-primary" data-accept>${icon("check")}Terima ke antrean worker</button>
                </div>
              </div>
            ` : ""}

            ${canPublish ? `
              <div id="mp-dir-${safeCode}" role="tabpanel" aria-labelledby="mt-dir-${safeCode}" class="wait-panel" data-mod-panel="direct" ${canReview ? "hidden" : 'tabindex="0"'}>
                <div class="stack-xs">
                  <div class="action-row">
                    <button
                      type="button"
                      class="btn"
                      data-direct-publish="instagrapi"
                      ${instagrapiDisabled ? "disabled" : ""}
                      ${isCarousel ? 'title="Carousel dinonaktifkan via Instagrapi demi keamanan sesi. Gunakan Terima ke antrean worker atau Graph API."' : ""}
                    >${icon("zap")}Publish via Instagrapi</button>
                    <button type="button" class="btn btn-accent" data-direct-publish="graph" ${item.imageUrls.length ? "" : "disabled"}>${icon("zap")}Publish via Graph API</button>
                  </div>
                  ${isCarousel ? `<span class="meta-text">Carousel dinonaktifkan via Instagrapi untuk menghindari logout/checkpoint. Gunakan <b>Terima ke antrean worker</b> (diprioritaskan API Resmi) atau <b>Publish via Graph API</b>.</span>` : ""}
                </div>
              </div>
            ` : ""}
          </div>
        ` : ""}
      </div>
    </article>
  `;
}

export async function pollJobUntilDone(jobId, onDone, onFail) {
  let lastNotice = "";
  let misses = 0;
  for (let i = 0; i < 160; i++) {
    await new Promise((r) => setTimeout(r, 1500));
    const res = await apiJson(`/api/jobs/${encodeURIComponent(jobId)}`, { timeoutMs: 15000 });
    if (!res.ok) {
      misses += 1;
      if (res.status === 404 || misses >= 5) {
        showToast(
          "Job publish tidak bisa dipantau (server mungkin restart). Muat ulang halaman untuk cek status.",
          { error: true }
        );
        onFail({});
        return;
      }
      continue;
    }
    misses = 0;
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
