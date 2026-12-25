/** View Waiting List Manual (waiting_manual): alur posting manual penuh + auto-queue Instagrapi + kelola antrean. */
import { apiJson, copyText, escapeHtml, formatWib } from "../api.js";
import { icon } from "../icons.js";
import { bindTablist, openConfirmDialog, openDeclineDialog, openLightbox, showToast } from "../ui.js";
import { pollJobUntilDone } from "./moderation.js";
import { emptyState, errorBanner, loadingState, mediaPreviewColumn, setCardBusy } from "./shared.js";
import { renderQueueMonitorHtml, updateCooldownDisplay } from "./waiting_queue_panel.js";

const CAROUSEL_INSTAGRAPI_WARN =
  "Carousel berisiko memicu logout sesi & checkpoint bila dipublish lewat Instagrapi. Gunakan Requeue ke API Resmi saat kuota pulih, atau Upload Manual (HP/Web).";

let activeCleanup = null;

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
        <span>Kuota API resmi masih tersedia (mode normal / cadangan carousel). <strong>Carousel</strong> aman di-requeue; <strong>single post</strong> dapat dipost manual atau dimasukkan ke Auto-Queue Instagrapi.</span>
      </div>
    `;
  }
  return "";
}

function renderPublishBusyBanner(active, queueRunning) {
  if (!active || queueRunning) return "";
  const secs = Math.max(0, Math.round(Number(active.elapsedSeconds) || 0));
  return `
    <div class="banner is-info" role="status" data-publish-busy>
      <span>
        <strong>Publish sedang berjalan:</strong> ${escapeHtml(active.code)} via ${escapeHtml(active.via)}
        (${secs} dtk). Anda tetap bisa memilih postingan lain ke Auto-Queue Instagrapi.
      </span>
    </div>
  `;
}

function getQueuePosition(queueState, code) {
  if (!queueState) return { running: false, position: 0 };
  if (queueState.current?.code === code) return { running: true, position: 0 };
  const idx = (queueState.queuedCodes || []).indexOf(code);
  return { running: false, position: idx >= 0 ? idx + 1 : 0 };
}

function queueButtonContent(status) {
  if (status.running) return `${icon("clock")}Sedang Dipost…`;
  if (status.position > 0) return `${icon("check")}Antrean #${status.position} · Batal`;
  return `${icon("listPlus")}Tambah ke Antrean (Instagrapi)`;
}

export async function renderWaiting(root, ctx) {
  if (typeof activeCleanup === "function") {
    activeCleanup();
    activeCleanup = null;
  }

  root.innerHTML = loadingState("Memuat antrean waiting list manual…");
  const { ok, data } = await apiJson("/api/waiting");

  if (!ok) {
    root.innerHTML = errorBanner(data.dbError || data.error || "Gagal memuat waiting list.");
    return;
  }

  let items = [...(data.items || [])];
  let activePublish = data.activePublish || null;
  let publishBusy = Boolean(data.publishBusy || activePublish);
  const quotaBlockedUntil = data.quotaBlockedUntil || null;
  const blockedRemaining = formatRemainingDuration(quotaBlockedUntil);
  const isRedZone = Boolean(blockedRemaining);
  let igRule = data.instagrapiRule || {
    minGapSeconds: 60,
    maxGapSeconds: 90,
    throttleBackoffSeconds: 300,
    cooldownRemaining: 0,
  };
  let queueState = data.instagrapiQueue || {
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
    rule: igRule,
    current: null,
    queue: [],
    queuedCodes: [],
    history: [],
  };
  let cooldownSec = Math.max(0, Number(queueState.rule?.cooldownRemaining ?? igRule.cooldownRemaining ?? 0));
  const seenHistoryKeys = new Set((queueState.history || []).map((h) => `${h.code}:${h.finishedAt}`));

  ctx.updateBadges({ waiting: items.length });

  const canManage = ctx.can("waiting:manage");
  const canPublish = ctx.can("waiting:publish");

  const state = {
    filter: "all", // all | single | carousel
    sort: "single_first", // single_first | oldest
  };

  root.innerHTML = `
    <div id="waitQuotaRegion">${renderQuotaStatusBanner(quotaBlockedUntil, items.length > 0)}</div>
    <div id="waitBusyRegion">${renderPublishBusyBanner(activePublish, queueState.running)}</div>
    <div id="waitQueueMonitor"></div>
    <div id="waitToolbarRegion"></div>
    <div id="waitListRegion"></div>
  `;

  const quotaRegion = root.querySelector("#waitQuotaRegion");
  const busyRegion = root.querySelector("#waitBusyRegion");
  const monitorRegion = root.querySelector("#waitQueueMonitor");
  const toolbarRegion = root.querySelector("#waitToolbarRegion");
  const listRegion = root.querySelector("#waitListRegion");

  let pollTimer = null;
  let tickTimer = null;
  let pollingInFlight = false;

  function stopTimers() {
    if (pollTimer) {
      window.clearInterval(pollTimer);
      pollTimer = null;
    }
    if (tickTimer) {
      window.clearInterval(tickTimer);
      tickTimer = null;
    }
  }
  activeCleanup = stopTimers;

  function renderToolbar() {
    if (!items.length) {
      toolbarRegion.innerHTML = "";
      return;
    }
    const singleCount = items.filter((it) => !it.isCarousel).length;
    const carouselCount = items.length - singleCount;
    toolbarRegion.innerHTML = `
      <div class="toolbar">
        <div class="action-row" role="group" aria-label="Filter jenis post waiting list">
          <button type="button" class="${state.filter === "all" ? "btn btn-sm" : "btn-ghost btn-sm"}" data-wait-filter="all" aria-pressed="${state.filter === "all"}">Semua (${items.length})</button>
          <button type="button" class="${state.filter === "single" ? "btn btn-sm" : "btn-ghost btn-sm"}" data-wait-filter="single" aria-pressed="${state.filter === "single"}">Single (${singleCount})</button>
          <button type="button" class="${state.filter === "carousel" ? "btn btn-sm" : "btn-ghost btn-sm"}" data-wait-filter="carousel" aria-pressed="${state.filter === "carousel"}">Carousel (${carouselCount})</button>
        </div>
        <div class="action-row">
          <label class="meta-text" for="waitSortSelect">Urutkan:</label>
          <select id="waitSortSelect" class="select">
            <option value="single_first" ${state.sort === "single_first" ? "selected" : ""}>Single dulu (siap diproses)</option>
            <option value="oldest" ${state.sort === "oldest" ? "selected" : ""}>Terlama dulu (FIFO)</option>
          </select>
        </div>
      </div>
    `;

    toolbarRegion.querySelectorAll("[data-wait-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.filter = btn.dataset.waitFilter;
        renderToolbar();
        renderList();
      });
    });

    toolbarRegion.querySelector("#waitSortSelect")?.addEventListener("change", (e) => {
      state.sort = e.target.value;
      renderList();
    });
  }

  function renderMonitor() {
    const historyOpen = Boolean(monitorRegion.querySelector("[data-igq-history]")?.open);
    monitorRegion.innerHTML = renderQueueMonitorHtml(queueState, {
      canPublish,
      cooldownSec,
      historyOpen,
    });
    busyRegion.innerHTML = renderPublishBusyBanner(activePublish, queueState.running);
    bindMonitorActions();
  }

  function syncCardStatesInPlace() {
    listRegion.querySelectorAll("[data-wait-card]").forEach((card) => {
      const code = card.dataset.code;
      const item = items.find((i) => i.code === code);
      if (!item) return;
      const qStatus = getQueuePosition(queueState, code);
      const isQueued = qStatus.running || qStatus.position > 0;
      card.classList.toggle("is-queued", isQueued);

      card.querySelectorAll("[data-queue-toggle]").forEach((btn) => {
        btn.disabled = qStatus.running || item.isCarousel || !item.imageUrls.length;
        if (qStatus.running) btn.setAttribute("aria-busy", "true");
        else btn.removeAttribute("aria-busy");
        btn.className = qStatus.position > 0 ? "btn btn-sm btn-queued" : "btn btn-sm";
        btn.innerHTML = queueButtonContent(qStatus);
      });

      card.querySelectorAll("[data-publish-via]").forEach((btn) => {
        const via = btn.dataset.publishVia;
        const disabled =
          !item.imageUrls.length ||
          publishBusy ||
          qStatus.running ||
          (via === "instagrapi" && item.isCarousel);
        btn.disabled = disabled;
      });
    });
  }

  function removeItemInPlace(code) {
    const before = items.length;
    items = items.filter((it) => it.code !== code);
    if (items.length === before) return;
    ctx.updateBadges({ waiting: items.length });
    quotaRegion.innerHTML = renderQuotaStatusBanner(quotaBlockedUntil, items.length > 0);
    const card = listRegion.querySelector(`[data-wait-card][data-code="${CSS.escape(code)}"]`);
    card?.remove();
    renderToolbar();
    if (!items.length) {
      listRegion.innerHTML = emptyState({
        iconName: "clock",
        title: "Waiting list kosong",
        desc: "Semua kiriman waiting list telah diproses.",
      });
    } else if (!listRegion.querySelector("[data-wait-card]")) {
      renderList();
    }
  }

  function applyQueueSnapshot(nextQueue, { nextPublishBusy, nextActivePublish, nextRule } = {}) {
    if (nextQueue) queueState = nextQueue;
    if (typeof nextPublishBusy === "boolean") publishBusy = nextPublishBusy;
    if (nextActivePublish !== undefined) activePublish = nextActivePublish;
    if (nextRule) igRule = nextRule;
    cooldownSec = Math.max(0, Number(queueState.rule?.cooldownRemaining ?? igRule.cooldownRemaining ?? 0));

    for (const h of queueState.history || []) {
      const key = `${h.code}:${h.finishedAt}`;
      if (seenHistoryKeys.has(key)) continue;
      seenHistoryKeys.add(key);
      if (h.state === "ok") {
        showToast(`${h.code} berhasil dipost via Auto-Queue Instagrapi.`);
        removeItemInPlace(h.code);
      } else if (h.state === "skipped") {
        removeItemInPlace(h.code);
      } else if (h.state === "failed") {
        showToast(`Auto-Queue ${h.code} gagal: ${h.message || "Terjadi kesalahan."}`, { error: true, duration: 7000 });
      }
    }

    renderMonitor();
    syncCardStatesInPlace();
    ensureTimers();
  }

  async function syncQueueFromServer() {
    if (!root.isConnected || !monitorRegion.isConnected) {
      stopTimers();
      return;
    }
    if (pollingInFlight) return;
    pollingInFlight = true;
    try {
      const res = await apiJson("/api/waiting/queue", { timeoutMs: 15000 });
      if (!res.ok || !root.isConnected) return;
      applyQueueSnapshot(res.data.queue, {
        nextPublishBusy: Boolean(res.data.publishBusy || res.data.activePublish),
        nextActivePublish: res.data.activePublish || null,
        nextRule: res.data.instagrapiRule || res.data.queue?.rule,
      });
    } finally {
      pollingInFlight = false;
    }
  }

  function ensureTimers() {
    const needLive = Boolean(queueState.active || publishBusy || cooldownSec > 0);
    if (!needLive) {
      stopTimers();
      return;
    }
    if (!pollTimer) {
      pollTimer = window.setInterval(() => {
        void syncQueueFromServer();
      }, 2500);
    }
    if (!tickTimer) {
      tickTimer = window.setInterval(() => {
        if (!root.isConnected) {
          stopTimers();
          return;
        }
        if (cooldownSec > 0) {
          cooldownSec = Math.max(0, cooldownSec - 1);
          updateCooldownDisplay(monitorRegion, cooldownSec);
        }
      }, 1000);
    }
  }

  function bindMonitorActions() {
    monitorRegion.querySelectorAll("[data-igq-remove]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const code = btn.dataset.igqRemove;
        btn.disabled = true;
        const res = await apiJson(`/api/waiting/queue/${encodeURIComponent(code)}`, { method: "DELETE" });
        if (!res.ok) {
          btn.disabled = false;
          showToast(res.data.error || `Gagal menghapus ${code} dari antrean.`, { error: true });
          return;
        }
        showToast(`${code} dikeluarkan dari antrean Instagrapi.`);
        applyQueueSnapshot(res.data.queue);
      });
    });

    monitorRegion.querySelectorAll("[data-igq-action]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const action = btn.dataset.igqAction;
        if (action === "clear") {
          const confirmed = await openConfirmDialog({
            title: `Kosongkan ${queueState.pendingCount} item antrean?`,
            description:
              "Semua postingan yang masih menunggu akan dikeluarkan dari Auto-Queue Instagrapi (tetap aman di Waiting List). Postingan yang sedang diproses tetap diselesaikan.",
            confirmLabel: `Kosongkan ${queueState.pendingCount} Antrean`,
            danger: true,
          });
          if (!confirmed) return;
        }

        btn.disabled = true;
        btn.setAttribute("aria-busy", "true");
        const path =
          action === "pause"
            ? "/api/waiting/queue/pause"
            : action === "resume"
              ? "/api/waiting/queue/resume"
              : action === "clear"
                ? "/api/waiting/queue/clear"
                : "/api/waiting/queue/clear-history";
        const res = await apiJson(path, { method: "POST" });
        if (!res.ok) {
          btn.disabled = false;
          btn.removeAttribute("aria-busy");
          showToast(res.data.error || "Gagal memperbarui antrean Instagrapi.", { error: true });
          return;
        }
        if (action === "pause") showToast("Auto-Queue Instagrapi dijeda.");
        else if (action === "resume") showToast("Auto-Queue Instagrapi dilanjutkan.");
        else if (action === "clear") showToast(`${res.data.removed ?? 0} item dikeluarkan dari antrean.`);
        else showToast("Riwayat sesi Auto-Queue dibersihkan.");
        applyQueueSnapshot(res.data.queue);
      });
    });
  }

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
    if (!items.length) {
      listRegion.innerHTML = emptyState({
        iconName: "clock",
        title: "Waiting list kosong",
        desc: "Antrean otomatis aktif — tidak ada kiriman yang tertahan karena cadangan carousel, kuota penuh, TTL, atau gagal publish 3×.",
      });
      return;
    }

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
      .map((item) =>
        renderWaitingCard(item, igRule, {
          canManage,
          canPublish,
          isRedZone,
          publishBusy,
          qStatus: getQueuePosition(queueState, item.code),
        })
      )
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

      card.querySelectorAll("[data-queue-toggle]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (item.isCarousel) {
            showToast(CAROUSEL_INSTAGRAPI_WARN, { error: true });
            return;
          }
          const qStatus = getQueuePosition(queueState, code);
          if (qStatus.running) return;

          btn.disabled = true;
          btn.setAttribute("aria-busy", "true");
          try {
            const isRemoving = qStatus.position > 0;
            const res = await apiJson(
              isRemoving ? `/api/waiting/queue/${encodeURIComponent(code)}` : `/api/waiting/${encodeURIComponent(code)}/queue`,
              { method: isRemoving ? "DELETE" : "POST", timeoutMs: 15000 }
            );
            if (!res.ok) {
              showToast(res.data.error || "Gagal memperbarui antrean Instagrapi.", { error: true });
              syncCardStatesInPlace();
              return;
            }
            showToast(
              isRemoving
                ? `${code} dikeluarkan dari antrean Instagrapi.`
                : `${code} ditambahkan ke Auto-Queue Instagrapi.`
            );
            applyQueueSnapshot(res.data.queue);
          } finally {
            btn.removeAttribute("aria-busy");
          }
        });
      });

      card.querySelectorAll("[data-publish-via]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const via = btn.dataset.publishVia;
          if (via === "instagrapi" && item.isCarousel) {
            showToast(CAROUSEL_INSTAGRAPI_WARN, { error: true });
            return;
          }
          setCardBusy(card, true);
          try {
            const res = await apiJson(`/api/waiting/${encodeURIComponent(code)}/publish`, {
              method: "POST",
              body: { via },
              timeoutMs: 20000,
            });
            if (!res.ok) {
              setCardBusy(card, false);
              showToast(res.data.error || "Gagal memulai publish.", { error: true });
              if (res.status === 409) {
                void syncQueueFromServer();
              }
              return;
            }
            showToast(`Publish ${code} via ${via} sedang berjalan…`);
            publishBusy = true;
            syncCardStatesInPlace();
            ensureTimers();
            await pollJobUntilDone(
              res.data.jobId,
              async () => {
                removeItemInPlace(code);
                await syncQueueFromServer();
              },
              () => {
                setCardBusy(card, false);
                void syncQueueFromServer();
              }
            );
          } catch (err) {
            setCardBusy(card, false);
            showToast(err?.message || "Gagal memulai publish.", { error: true });
          }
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
        removeItemInPlace(code);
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
        removeItemInPlace(code);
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
            removeItemInPlace(code);
            return null;
          },
        });
      });
    });
  }

  renderMonitor();
  renderToolbar();
  renderList();
  ensureTimers();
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

function renderWaitingCard(
  item,
  igRule,
  { canManage = true, canPublish = true, isRedZone = false, publishBusy = false, qStatus = { running: false, position: 0 } } = {}
) {
  const safeCode = escapeHtml(item.code);
  const isCarousel = Boolean(item.isCarousel);
  const slideCount = item.slideCount || (item.imageUrls?.length || 1);
  const toneClass = item.cause?.tone === "quota" || item.cause?.tone === "attempt" ? "is-danger" : "is-warn";
  const attemptsMeta = item.attempts > 0 ? ` · ${item.attempts}× coba` : "";
  const remaining = Math.ceil(igRule?.cooldownRemaining || 0);
  const backoffMin = Math.round((igRule?.throttleBackoffSeconds || 300) / 60);
  const ruleNote = `Jeda aman Instagrapi: ${igRule?.minGapSeconds ?? 60}–${igRule?.maxGapSeconds ?? 90} dtk acak antar post (backoff ${backoffMin} mnt bila terkena limit).${remaining > 0 ? ` Sisa jeda: ${remaining} dtk.` : ""}`;
  const instagrapiDisabled = isCarousel || !item.imageUrls.length || publishBusy || qStatus.running;
  const graphDisabled = !item.imageUrls.length || publishBusy || qStatus.running;
  const queueDisabled = isCarousel || !item.imageUrls.length || qStatus.running;
  const busytitle = publishBusy ? 'title="Masih ada publish lain yang sedang berjalan."' : "";
  const requeueBtnClass = isCarousel && !isRedZone ? "btn btn-sm" : "btn-ghost";
  const isQueued = qStatus.running || qStatus.position > 0;
  const queueBtnClass = qStatus.position > 0 ? "btn btn-sm btn-queued" : "btn btn-sm";

  return `
    <article class="queue-card wait-card${isQueued ? " is-queued" : ""}" data-wait-card data-code="${safeCode}">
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
              <div class="wait-secondary">
                ${canPublish && !isCarousel ? `
                  <button
                    type="button"
                    class="${queueBtnClass}"
                    data-queue-toggle
                    ${queueDisabled ? "disabled" : ""}
                    ${qStatus.running ? 'aria-busy="true"' : ""}
                  >
                    ${queueButtonContent(qStatus)}
                  </button>
                ` : ""}
                ${canManage ? `
                  <button type="button" class="${requeueBtnClass}" data-requeue>${icon("undo")}Requeue ke API Resmi</button>
                  <button type="button" class="btn-ghost is-danger" data-fail>${icon("x")}Failed</button>
                ` : ""}
              </div>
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
                      class="${queueBtnClass}"
                      data-queue-toggle
                      ${queueDisabled ? "disabled" : ""}
                      ${isCarousel ? `title="${escapeHtml(CAROUSEL_INSTAGRAPI_WARN)}"` : ""}
                      ${qStatus.running ? 'aria-busy="true"' : ""}
                    >
                      ${queueButtonContent(qStatus)}
                    </button>
                    <button
                      type="button"
                      class="btn"
                      data-publish-via="instagrapi"
                      ${instagrapiDisabled ? "disabled" : ""}
                      ${isCarousel ? `title="${escapeHtml(CAROUSEL_INSTAGRAPI_WARN)}"` : busytitle}
                    >
                      ${icon("zap")}Publish Langsung (Instagrapi)
                    </button>
                    <button type="button" class="btn btn-accent" data-publish-via="graph" ${graphDisabled ? "disabled" : ""} ${busytitle}>
                      ${icon("zap")}Publish via Graph API
                    </button>
                  </div>
                  <span class="meta-text">${escapeHtml(isCarousel ? "Publish & Auto-Queue Instagrapi dinonaktifkan untuk carousel demi keamanan sesi akun." : ruleNote)}</span>
                </div>
              </div>
            ` : ""}
          </div>
        ` : ""}
      </div>
    </article>
  `;
}
