/** View Waiting List Manual (waiting_manual): alur posting manual penuh + publish API + kelola antrean. */
import { apiJson, copyText, escapeHtml, formatWib, safeUrl } from "../api.js";
import { icon } from "../icons.js";
import { bindTablist, openDeclineDialog, openLightbox, showToast } from "../ui.js";
import { pollJobUntilDone } from "./moderation.js";
import { emptyState, errorBanner, loadingState, setCardBusy } from "./shared.js";

export async function renderWaiting(root, ctx) {
  root.innerHTML = loadingState("Memuat antrean waiting list manual…");
  const { ok, data } = await apiJson("/api/waiting");

  if (!ok && data.dbError) {
    root.innerHTML = errorBanner(data.dbError);
    return;
  }

  const items = data.items || [];
  const igRule = data.instagrapiRule || {
    minGapSeconds: 60,
    maxGapSeconds: 90,
    throttleBackoffSeconds: 300,
    cooldownRemaining: 0,
  };
  ctx.updateBadges({ waiting: items.length });

  if (!items.length) {
    root.innerHTML = emptyState({
      iconName: "clock",
      title: "Waiting list kosong",
      desc: "Antrean otomatis aktif — tidak ada kiriman yang tertahan karena kuota penuh, TTL, atau gagal publish 3×.",
    });
    return;
  }

  root.innerHTML = `<div class="queue-list">${items.map((item) => renderWaitingCard(item, igRule)).join("")}</div>`;

  root.querySelectorAll("[data-wait-card]").forEach((card) => {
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
      if (!confirm(`Kembalikan ${code} ke antrean worker otomatis?`)) return;
      setCardBusy(card, true);
      const res = await apiJson(`/api/waiting/${encodeURIComponent(code)}/requeue`, { method: "POST" });
      if (!res.ok) {
        setCardBusy(card, false);
        showToast(res.data.error || "Gagal requeue.", { error: true });
        return;
      }
      showToast(`${code} dikembalikan ke antrean worker.`);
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
  const urls = item.imageUrls || [];
  const safeCode = escapeHtml(item.code);

  if (!urls.length) {
    return `
      <div class="wait-media">
        <div class="wait-empty-media">Gambar belum tersedia</div>
      </div>
    `;
  }

  const cover = `
    <button type="button" class="slide-thumb wait-cover" data-zoom="0" aria-label="Perbesar ${safeCode} slide 1">
      <img src="${escapeHtml(safeUrl(urls[0]))}" alt="Preview ${safeCode} slide 1" decoding="async" />
      ${urls.length > 1 ? `<span class="thumb-tag">1/${urls.length}</span>` : ""}
    </button>
  `;

  const thumbs = urls.length > 1
    ? `<div class="wait-thumbs">${urls.map((url, idx) => `
        <button type="button" class="slide-thumb" data-zoom="${idx}" aria-label="Perbesar ${safeCode} slide ${idx + 1}">
          <img src="${escapeHtml(safeUrl(url))}" alt="Preview ${safeCode} slide ${idx + 1}" loading="lazy" />
        </button>`).join("")}</div>`
    : "";

  return `
    <div class="wait-media">
      ${cover}
      <div class="stack-xs">
        ${thumbs}
        ${renderManualDownloadControls(item)}
      </div>
    </div>
  `;
}

function renderWaitingCard(item, igRule) {
  const safeCode = escapeHtml(item.code);
  const toneClass = item.cause?.tone === "quota" || item.cause?.tone === "attempt" ? "is-danger" : "is-warn";
  const attemptsMeta = item.attempts > 0 ? ` · ${item.attempts}× coba` : "";
  const remaining = Math.ceil(igRule?.cooldownRemaining || 0);
  const backoffMin = Math.round((igRule?.throttleBackoffSeconds || 300) / 60);
  const ruleNote = `Jeda aman Instagrapi: ${igRule?.minGapSeconds ?? 60}–${igRule?.maxGapSeconds ?? 90} dtk acak antar post (backoff ${backoffMin} mnt bila terkena limit).${remaining > 0 ? ` Sisa jeda: ${remaining} dtk.` : ""}`;

  return `
    <article class="queue-card wait-card" data-wait-card data-code="${safeCode}">
      ${renderMediaColumn(item)}

      <div class="wait-body">
        <div class="wait-head">
          <code class="code-tag">${safeCode}</code>
          <span class="status-item ${toneClass}">
            <span class="status-val">${escapeHtml(item.cause?.label || "Waiting Manual")}</span>
          </span>
          <span class="meta-text">${escapeHtml(formatWib(item.queuedAt || item.createdAt))} · ${item.slideCount} slide${attemptsMeta}</span>
        </div>

        ${item.lastError ? `<p class="wait-error">${escapeHtml(item.lastError)}</p>` : ""}

        <div class="field">
          <div class="toolbar">
            <span class="field-label">Caption</span>
            <button type="button" class="btn-ghost btn-xs" data-copy>${icon("copy")}Salin</button>
          </div>
          <pre class="caption-box is-compact" tabindex="0">${escapeHtml(item.caption)}</pre>
        </div>

        <div class="wait-dock">
          <div class="wait-dock-bar">
            <div class="tablist wait-tabs" role="tablist" aria-label="Metode publish ${safeCode}" data-wait-tabs>
              <button type="button" role="tab" id="wt-man-${safeCode}" aria-selected="true" tabindex="0" class="tab-btn" data-tab="manual">Posting manual</button>
              <button type="button" role="tab" id="wt-api-${safeCode}" aria-selected="false" tabindex="-1" class="tab-btn" data-tab="api">Publish API</button>
            </div>
            <div class="wait-secondary">
              <button type="button" class="btn-ghost" data-requeue>${icon("undo")}Ke worker</button>
              <button type="button" class="btn-ghost is-danger" data-fail>${icon("x")}Failed</button>
            </div>
          </div>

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

          <div id="wp-api-${safeCode}" role="tabpanel" aria-labelledby="wt-api-${safeCode}" class="wait-panel" data-wait-panel="api" hidden>
            <div class="stack-xs">
              <div class="action-row">
                <button type="button" class="btn" data-publish-via="instagrapi" ${item.imageUrls.length ? "" : "disabled"}>
                  ${icon("zap")}Publish via Instagrapi
                </button>
                <button type="button" class="btn btn-accent" data-publish-via="graph" ${item.imageUrls.length ? "" : "disabled"}>
                  ${icon("zap")}Publish via Graph API
                </button>
              </div>
              <span class="meta-text">${escapeHtml(ruleNote)}</span>
            </div>
          </div>
        </div>
      </div>
    </article>
  `;
}
