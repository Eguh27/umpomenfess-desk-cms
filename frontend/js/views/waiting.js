/** View Waiting List Manual (waiting_manual): alur posting manual penuh + publish API + kelola antrean. */
import { apiJson, copyText, escapeHtml, formatWib } from "../api.js";
import { icon } from "../icons.js";
import { bindTablist, openConfirmDialog, openDeclineDialog, openLightbox, showToast } from "../ui.js";
import { pollJobUntilDone } from "./moderation.js";
import { emptyState, errorBanner, loadingState, mediaPreviewColumn, setCardBusy } from "./shared.js";

const CAROUSEL_INSTAGRAPI_WARN =
  "Carousel berisiko memicu logout sesi & checkpoint bila dipublish lewat Instagrapi. Gunakan Requeue ke API Resmi saat kuota pulih, atau Upload Manual (HP/Web).";

function formatRemainingDuration(iso) {
  if (!iso) return null;
  const target = new Date(iso).getTime();
  if (Number.isNaN(target)) return null;
  const diffMs = target - Date.now();
  if (diffMs <= 0) return null;
  const totalMin = Math.ceil(diffMs / 60000);
  const hours = Math.floor(totalMin / 60);
  const mins = totalMin % 60;
  if (hours > 0 && mins > 0) return `${hours} jam ${mins} mnt lagi`;
  if (hours > 0) return `${hours} jam lagi`;
  return `${totalMin} mnt lagi`;
}

function renderQuotaStatusBanner(quotaBlockedUntil, hasItems) {
  const remaining = formatRemainingDuration(quotaBlockedUntil);
  if (remaining) {
    return `
      <div class="banner is-error" role="status">
        <span><strong>Kuota API resmi penuh hingga ${escapeHtml(formatWib(quotaBlockedUntil))}</strong> (${escapeHtml(remaining)}). Jangan requeue dulu.</span>
      </div>
    `;
  }
  if (hasItems) {
    return `
      <div class="banner is-info" role="status">
        <span>Kuota API resmi masih tersedia (mode normal / cadangan carousel). <strong>Carousel</strong> aman di-requeue; <strong>single post</strong> dapat dipost manual.</span>
      </div>
    `;
  }
  return "";
}

export async function renderWaiting(root, ctx) {
  root.innerHTML = loadingState("Memuat antrean waiting list manual…");
  const { ok, data } = await apiJson("/api/waiting");

  if (!ok) {
    root.innerHTML = errorBanner(data.dbError || data.error || "Gagal memuat waiting list.");
    return;
  }

  const items = data.items || [];
  const quotaBlockedUntil = data.quotaBlockedUntil || null;
  const blockedRemaining = formatRemainingDuration(quotaBlockedUntil);
  const isRedZone = Boolean(blockedRemaining);
  const igRule = data.instagrapiRule || {
    minGapSeconds: 60,
    maxGapSeconds: 90,
    throttleBackoffSeconds: 300,
    cooldownRemaining: 0,
  };
  ctx.updateBadges({ waiting: items.length });

  if (!items.length) {
    root.innerHTML = `
      ${renderQuotaStatusBanner(quotaBlockedUntil, false)}
      ${emptyState({
        iconName: "clock",
        title: "Waiting list kosong",
        desc: "Antrean otomatis aktif — tidak ada kiriman yang tertahan karena cadangan carousel, kuota penuh, TTL, atau gagal publish 3×.",
      })}
    `;
    return;
  }

  const canManage = ctx.can("waiting:manage");
  const canPublish = ctx.can("waiting:publish");
  const singleCount = items.filter((it) => !it.isCarousel).length;
  const carouselCount = items.length - singleCount;

  const state = {
    filter: "all", // all | single | carousel
    sort: "single_first", // single_first | oldest
  };

  root.innerHTML = `
    ${renderQuotaStatusBanner(quotaBlockedUntil, true)}
    <div class="toolbar">
      <div class="action-row" role="group" aria-label="Filter jenis post waiting list">
        <button type="button" class="btn btn-sm" data-wait-filter="all" aria-pressed="true">Semua (${items.length})</button>
        <button type="button" class="btn-ghost btn-sm" data-wait-filter="single" aria-pressed="false">Single (${singleCount})</button>
        <button type="button" class="btn-ghost btn-sm" data-wait-filter="carousel" aria-pressed="false">Carousel (${carouselCount})</button>
      </div>
      <div class="action-row">
        <label class="meta-text" for="waitSortSelect">Urutkan:</label>
        <select id="waitSortSelect" class="select">
          <option value="single_first" selected>Single dulu (siap diproses)</option>
          <option value="oldest">Terlama dulu (FIFO)</option>
        </select>
      </div>
    </div>
    <div id="waitListRegion"></div>
  `;

  const listRegion = root.querySelector("#waitListRegion");

  function getVisibleItems() {
    let list = items.filter((it) => {
      if (state.filter === "single") return !it.isCarousel;
      if (state.filter === "carousel") return Boolean(it.isCarousel);
      return true;
    });
    if (state.sort === "single_first") {
      list = [...list].sort((a, b) => Number(Boolean(a.isCarousel)) - Number(Boolean(b.isCarousel)));
    }
    return list;
  }

  function renderList() {
    root.querySelectorAll("[data-wait-filter]").forEach((btn) => {
      const active = btn.dataset.waitFilter === state.filter;
      btn.setAttribute("aria-pressed", active ? "true" : "false");
      btn.className = active ? "btn btn-sm" : "btn-ghost btn-sm";
    });

    const visible = getVisibleItems();
    if (!visible.length) {
      listRegion.innerHTML = emptyState({
        iconName: "clock",
        title: "Tidak ada item pada filter ini",
        desc: "Ubah filter jenis post untuk melihat item waiting list lainnya.",
      });
      return;
    }

    listRegion.innerHTML = `<div class="queue-list">${visible
      .map((item) => renderWaitingCard(item, igRule, { canManage, canPublish, isRedZone }))
      .join("")}</div>`;

    bindCardActions();
  }

  function bindCardActions() {
    listRegion.querySelectorAll("[data-wait-card]").forEach((card) => {
      const code = card.dataset.code;
      const item = items.find((i) => i.code === code);
      if (!item) return;

      const tabsEl = card.querySelector("[data-wait-tabs]");
      if (tabsEl) {
        const panels = {
          manual: card.querySelector('[data-wait-panel="manual"]'),
          api: card.querySelector('[data-wait-panel="api"]'),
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
        btn.addEventListener("click", () => openLightbox(item.imageUrls, Number(btn.dataset.zoom), `Waiting ${code}`));
      });

      card.querySelector("[data-copy]")?.addEventListener("click", async () => {
        const okCopy = await copyText(item.caption);
        showToast(okCopy ? "Caption tersalin ke clipboard." : "Gagal menyalin caption.", { error: !okCopy });
      });

      card.querySelectorAll("[data-publish-via]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const via = btn.dataset.publishVia;
          if (via === "instagrapi" && item.isCarousel) {
            showToast(CAROUSEL_INSTAGRAPI_WARN, { error: true });
            return;
          }
          setCardBusy(card, true);
          const res = await apiJson(`/api/waiting/${encodeURIComponent(code)}/publish`, {
            method: "POST",
            body: { via },
          });
          if (!res.ok) {
            setCardBusy(card, false);
            showToast(res.data.error || "Gagal memulai publish.", { error: true });
            return;
          }
          showToast(`Publish ${code} via ${via} sedang berjalan…`);
          await pollJobUntilDone(
            res.data.jobId,
            async () => renderWaiting(root, ctx),
            () => setCardBusy(card, false)
          );
        });
      });

      card.querySelector("[data-complete]")?.addEventListener("click", async () => {
        const permalinkInput = card.querySelector("[data-permalink]");
        const ig_permalink = permalinkInput ? permalinkInput.value.trim() : "";
        setCardBusy(card, true);
        const res = await apiJson(`/api/waiting/${encodeURIComponent(code)}/complete`, {
          method: "POST",
          body: ig_permalink ? { ig_permalink } : {},
        });
        if (!res.ok) {
          setCardBusy(card, false);
          showToast(res.data.error || "Gagal menandai published.", { error: true });
          return;
        }
        showToast(`${code} ditandai published manual.`);
        await renderWaiting(root, ctx);
      });

      card.querySelector("[data-requeue]")?.addEventListener("click", async () => {
        let description = "Kiriman akan dikembalikan ke status rendered agar langsung diklaim worker API resmi tanpa render ulang.";
        if (isRedZone) {
          description = `Kuota API resmi saat ini masih penuh hingga ${formatWib(quotaBlockedUntil)} (${blockedRemaining}). Yakin tetap ingin me-requeue ${code} sekarang?`;
        } else if (!item.isCarousel && item.cause?.tone === "reserve") {
          description = "Item ini adalah single post dari Zona Kuning (cadangan carousel). Jika kuota API masih di Zona Kuning, worker akan mengembalikannya ke Waiting List setelah 15 menit. Tetap lanjutkan requeue?";
        }
        const confirmed = await openConfirmDialog({
          title: `Requeue ${code} ke API Resmi?`,
          description,
          confirmLabel: "Ya, Requeue ke API Resmi",
        });
        if (!confirmed) return;
        setCardBusy(card, true);
        const res = await apiJson(`/api/waiting/${encodeURIComponent(code)}/requeue`, { method: "POST" });
        if (!res.ok) {
          setCardBusy(card, false);
          showToast(res.data.error || "Gagal requeue.", { error: true });
          return;
        }
        showToast(`${code} dikembalikan ke antrean rendered (API Resmi).`);
        await renderWaiting(root, ctx);
      });

      card.querySelector("[data-fail]")?.addEventListener("click", () => {
        openDeclineDialog({
          title: `Tolak Waiting List ${code}?`,
          description: "Item keluar dari Waiting List dengan status failed.",
          confirmLabel: "Ya, Tandai Failed",
          onConfirm: async (reason) => {
            const res = await apiJson(`/api/waiting/${encodeURIComponent(code)}/fail`, {
              method: "POST",
              body: { reason: reason || "ditolak admin" },
            });
            if (!res.ok) return res.data.error || "Gagal menandai failed.";
            showToast(`${code} ditandai failed.`);
            await renderWaiting(root, ctx);
            return null;
          },
        });
      });
    });
  }

  root.querySelectorAll("[data-wait-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.filter = btn.dataset.waitFilter;
      renderList();
    });
  });

  root.querySelector("#waitSortSelect")?.addEventListener("change", (e) => {
    state.sort = e.target.value;
    renderList();
  });

  renderList();
}

function renderManualDownloadControls(item) {
  const urls = item.imageUrls || [];
  if (!urls.length) return "";
  const encodedCode = encodeURIComponent(item.code);
  const safeCode = escapeHtml(item.code);

  if (urls.length === 1) {
    return `
      <div class="wait-downloads">
        <div class="wait-dl-pair">
          <a class="btn btn-sm" href="/api/waiting/${encodedCode}/download?format=jpg" download="menfess-${safeCode}.jpg">
            ${icon("download")}JPG
          </a>
          <a class="btn btn-sm" href="/api/waiting/${encodedCode}/download?format=zip" download="menfess-${safeCode}.zip">
            ${icon("download")}ZIP
          </a>
        </div>
      </div>
    `;
  }

  return `
    <div class="wait-downloads">
      <a class="btn btn-sm" href="/api/waiting/${encodedCode}/download?format=zip" download="menfess-${safeCode}.zip">
        ${icon("download")}Unduh ZIP (${urls.length})
      </a>
      <div class="wait-dl-slides">
        ${urls.map((_, idx) => `
          <a class="link-btn" href="/api/waiting/${encodedCode}/download?slide=${idx + 1}" download="menfess-${safeCode}-slide-${idx + 1}.jpg">
            Slide ${idx + 1}
          </a>
        `).join("")}
      </div>
    </div>
  `;
}

function renderMediaColumn(item) {
  return mediaPreviewColumn(
    item.code,
    item.imageUrls,
    "Gambar belum tersedia",
    renderManualDownloadControls(item)
  );
}

function renderWaitingCard(item, igRule, { canManage = true, canPublish = true, isRedZone = false } = {}) {
  const safeCode = escapeHtml(item.code);
  const isCarousel = Boolean(item.isCarousel);
  const slideCount = item.slideCount || (item.imageUrls?.length || 1);
  const toneClass = item.cause?.tone === "quota" || item.cause?.tone === "attempt" ? "is-danger" : "is-warn";
  const attemptsMeta = item.attempts > 0 ? ` · ${item.attempts}× coba` : "";
  const remaining = Math.ceil(igRule?.cooldownRemaining || 0);
  const backoffMin = Math.round((igRule?.throttleBackoffSeconds || 300) / 60);
  const ruleNote = `Jeda aman Instagrapi: ${igRule?.minGapSeconds ?? 60}–${igRule?.maxGapSeconds ?? 90} dtk acak antar post (backoff ${backoffMin} mnt bila terkena limit).${remaining > 0 ? ` Sisa jeda: ${remaining} dtk.` : ""}`;
  const instagrapiDisabled = isCarousel || !item.imageUrls.length;
  const requeueBtnClass = isCarousel && !isRedZone ? "btn btn-sm" : "btn-ghost";

  return `
    <article class="queue-card wait-card" data-wait-card data-code="${safeCode}">
      ${renderMediaColumn(item)}

      <div class="wait-body">
        <div class="wait-head">
          <code class="code-tag">${safeCode}</code>
          <span class="badge-chip ${isCarousel ? "is-warn" : "is-ok"}">
            ${isCarousel ? `Carousel (${slideCount} slide)` : "Single"}
          </span>
          <span class="status-item ${toneClass}">
            <span class="status-val">${escapeHtml(item.cause?.label || "Waiting Manual")}</span>
          </span>
          <span class="meta-text">${escapeHtml(formatWib(item.queuedAt || item.createdAt))}${attemptsMeta}</span>
        </div>

        ${item.lastError ? `<p class="wait-error">${escapeHtml(item.lastError)}</p>` : ""}

        ${isCarousel ? `
          <div class="banner is-warn" role="note">
            <span>${escapeHtml(CAROUSEL_INSTAGRAPI_WARN)}</span>
          </div>
        ` : ""}

        <div class="field">
          <div class="toolbar">
            <span class="field-label">Caption</span>
            <button type="button" class="btn-ghost btn-xs" data-copy>${icon("copy")}Salin</button>
          </div>
          <pre class="caption-box is-compact" tabindex="0">${escapeHtml(item.caption)}</pre>
        </div>

        ${(canManage || canPublish) ? `
          <div class="wait-dock">
            <div class="wait-dock-bar">
              <div class="tablist wait-tabs" role="tablist" aria-label="Metode publish ${safeCode}" data-wait-tabs>
                ${canManage ? `<button type="button" role="tab" id="wt-man-${safeCode}" aria-selected="true" tabindex="0" class="tab-btn" data-tab="manual">Upload Manual</button>` : ""}
                ${canPublish ? `<button type="button" role="tab" id="wt-api-${safeCode}" aria-selected="${canManage ? "false" : "true"}" tabindex="${canManage ? "-1" : "0"}" class="tab-btn" data-tab="api">Publish API</button>` : ""}
              </div>
              ${canManage ? `
                <div class="wait-secondary">
                  <button type="button" class="${requeueBtnClass}" data-requeue>${icon("undo")}Requeue ke API Resmi</button>
                  <button type="button" class="btn-ghost is-danger" data-fail>${icon("x")}Failed</button>
                </div>
              ` : ""}
            </div>

            ${canManage ? `
              <div id="wp-man-${safeCode}" role="tabpanel" aria-labelledby="wt-man-${safeCode}" class="wait-panel" data-wait-panel="manual" tabindex="0">
                <div class="action-split">
                  <div class="field grow">
                    <div class="toolbar">
                      <label class="field-label" for="perm-${safeCode}">URL post IG (opsional)</label>
                      <a class="link-btn text-sm" href="https://www.instagram.com/" target="_blank" rel="noopener noreferrer">Buka Instagram</a>
                    </div>
                    <input id="perm-${safeCode}" class="input" data-permalink type="url" placeholder="https://www.instagram.com/p/…" />
                  </div>
                  <button type="button" class="btn btn-primary" data-complete>${icon("check")}Tandai Published</button>
                </div>
              </div>
            ` : ""}

            ${canPublish ? `
              <div id="wp-api-${safeCode}" role="tabpanel" aria-labelledby="wt-api-${safeCode}" class="wait-panel" data-wait-panel="api" ${canManage ? "hidden" : 'tabindex="0"'}>
                <div class="stack-xs">
                  <div class="action-row">
                    <button
                      type="button"
                      class="btn"
                      data-publish-via="instagrapi"
                      ${instagrapiDisabled ? "disabled" : ""}
                      ${isCarousel ? `title="${escapeHtml(CAROUSEL_INSTAGRAPI_WARN)}"` : ""}
                    >
                      ${icon("zap")}Publish via Instagrapi
                    </button>
                    <button type="button" class="btn btn-accent" data-publish-via="graph" ${item.imageUrls.length ? "" : "disabled"}>
                      ${icon("zap")}Publish via Graph API
                    </button>
                  </div>
                  <span class="meta-text">${escapeHtml(isCarousel ? "Publish via Instagrapi dinonaktifkan untuk carousel demi keamanan sesi akun." : ruleNote)}</span>
                </div>
              </div>
            ` : ""}
          </div>
        ` : ""}
      </div>
    </article>
  `;
}
