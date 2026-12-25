/** UI primitives: popover="manual" toasts, dialog fallbacks, tabs keyboard nav, lightbox, modals. */
import { escapeHtml, safeUrl } from "./api.js";
import { icon } from "./icons.js";

const toastRegion = document.getElementById("toastRegion");
const srAnnounce = document.getElementById("srAnnounce");

const QUICK_DECLINE_REASONS = [
  "Gambar tidak pantas / vulgar / NSFW",
  "Mengandung SARA / ujaran kebencian",
  "Melanggar privasi / foto tanpa izin",
  "Spam / promosi / tidak relevan",
  "Gambar rusak / buram / tidak terbaca",
];

let popoverPolyfillLoaded = false;
async function ensurePopoverSupport() {
  if (Object.hasOwn(HTMLElement.prototype, "popover") || popoverPolyfillLoaded) return;
  popoverPolyfillLoaded = true;
  try {
    await import("https://unpkg.com/@oddbird/popover-polyfill@latest/dist/popover.min.js");
  } catch {
    // offline fallback: tetap tampil tanpa top-layer promotion
  }
}

function announce(message) {
  if (typeof document.ariaNotify === "function") {
    document.ariaNotify(message);
  } else if (srAnnounce) {
    srAnnounce.textContent = message;
  }
}

export async function showToast(message, { error = false, duration = 4200 } = {}) {
  if (!toastRegion) return;
  await ensurePopoverSupport();

  const card = document.createElement("div");
  const id = `toast-${Date.now()}-${Math.random().toString(16).slice(2, 6)}`;
  card.id = id;
  card.className = `toast-card${error ? " is-error" : ""}`;
  card.setAttribute("popover", "manual");

  const textSpan = document.createElement("span");
  textSpan.textContent = message;

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "toast-close";
  closeBtn.setAttribute("aria-label", "Tutup notifikasi");
  closeBtn.setAttribute("popovertarget", id);
  closeBtn.setAttribute("popovertargetaction", "hide");
  closeBtn.innerHTML = icon("x");

  card.append(textSpan, closeBtn);
  toastRegion.appendChild(card);

  try {
    card.showPopover?.();
  } catch {
    card.style.display = "flex";
  }
  announce(message);

  let timer = setTimeout(dismiss, duration);
  function dismiss() {
    clearTimeout(timer);
    try {
      card.hidePopover?.();
    } catch {}
    card.remove();
  }
  card.addEventListener("focusin", () => clearTimeout(timer));
  card.addEventListener("focusout", () => {
    if (!card.contains(document.activeElement)) {
      timer = setTimeout(dismiss, 1800);
    }
  });
  closeBtn.addEventListener("click", dismiss);
}

/** Fallback pointer-bounds untuk browser yang belum mendukung <dialog closedby="any">. */
export function installDialogBehavior() {
  for (const dlg of document.querySelectorAll("dialog")) {
    dlg.addEventListener("close", () => {
      queueMicrotask(() => {
        dlg.returnValue = "";
      });
    });
    if (dlg.getAttribute("closedby") === "any" && !("closedBy" in HTMLDialogElement.prototype)) {
      let downOutside = false;
      const isOutside = (e) => {
        const r = dlg.getBoundingClientRect();
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      };
      dlg.addEventListener("pointerdown", (e) => {
        downOutside = isOutside(e);
      });
      dlg.addEventListener("pointerup", (e) => {
        if (downOutside && isOutside(e)) dlg.close();
      });
    }
  }
}

/** Roving tabindex + Arrow/Home/End untuk ARIA tablist (bukan navigasi halaman). */
export function bindTablist(container, onSelect) {
  const tabs = Array.from(container.querySelectorAll('[role="tab"]'));
  if (!tabs.length) return;

  function activate(tab, focusTab = false) {
    tabs.forEach((t) => {
      const selected = t === tab;
      t.setAttribute("aria-selected", selected ? "true" : "false");
      t.tabIndex = selected ? 0 : -1;
    });
    if (focusTab) tab.focus();
    tab.scrollIntoView?.({ block: "nearest", inline: "nearest" });
    onSelect(tab.dataset.tab);
  }

  tabs.forEach((tab, idx) => {
    tab.addEventListener("click", () => activate(tab));
    tab.addEventListener("keydown", (e) => {
      let nextIdx = null;
      if (e.key === "ArrowRight") nextIdx = (idx + 1) % tabs.length;
      else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + tabs.length) % tabs.length;
      else if (e.key === "Home") nextIdx = 0;
      else if (e.key === "End") nextIdx = tabs.length - 1;
      if (nextIdx !== null) {
        e.preventDefault();
        activate(tabs[nextIdx], true);
      }
    });
  });
}

// ---------- Lightbox ----------
const lbDialog = document.getElementById("lightboxDialog");
const lbTitle = document.getElementById("lightboxTitle");
const lbStage = document.getElementById("lightboxStage");
const lbOpen = document.getElementById("lightboxOpenFull");
const lbPrev = document.getElementById("lightboxPrev");
const lbNext = document.getElementById("lightboxNext");

let lbUrls = [];
let lbIndex = 0;
let lbLabel = "";

function renderLightboxSlide() {
  const url = safeUrl(lbUrls[lbIndex]);
  if (lbStage) {
    if (url) {
      let img = lbStage.querySelector("img");
      if (!img) {
        img = document.createElement("img");
        lbStage.replaceChildren(img);
      }
      img.src = url;
      img.alt = `${lbLabel} slide ${lbIndex + 1} dari ${lbUrls.length}`;
    } else {
      lbStage.replaceChildren();
    }
  }
  lbTitle.textContent = `${lbLabel} — Slide ${lbIndex + 1}/${lbUrls.length}`;
  lbOpen.href = url || "#";
  lbPrev.disabled = lbIndex <= 0;
  lbNext.disabled = lbIndex >= lbUrls.length - 1;
}

lbPrev?.addEventListener("click", () => {
  if (lbIndex > 0) {
    lbIndex -= 1;
    renderLightboxSlide();
  }
});
lbNext?.addEventListener("click", () => {
  if (lbIndex < lbUrls.length - 1) {
    lbIndex += 1;
    renderLightboxSlide();
  }
});

export function openLightbox(urls, index = 0, label = "Preview") {
  lbUrls = (urls || []).filter(Boolean);
  if (!lbUrls.length || !lbDialog || lbDialog.open) return;
  lbIndex = Math.max(0, Math.min(index, lbUrls.length - 1));
  lbLabel = label;
  renderLightboxSlide();
  lbDialog.showModal();
}

lbDialog?.addEventListener("close", () => {
  lbStage?.replaceChildren();
});

// ---------- Confirmation Modal ----------
const confirmDialog = document.getElementById("confirmDialog");
const confirmTitle = document.getElementById("confirmTitle");
const confirmDesc = document.getElementById("confirmDesc");
const confirmOkBtn = document.getElementById("confirmOkBtn");

export function openConfirmDialog({
  title = "Konfirmasi",
  description = "",
  confirmLabel = "Lanjutkan",
  danger = false,
} = {}) {
  if (!confirmDialog || confirmDialog.open) return Promise.resolve(false);
  confirmTitle.textContent = title;
  confirmDesc.textContent = description;
  confirmOkBtn.textContent = confirmLabel;
  confirmOkBtn.className = danger ? "btn btn-danger" : "btn btn-primary";
  confirmDialog.returnValue = "";
  return new Promise((resolve) => {
    confirmDialog.addEventListener(
      "close",
      () => resolve(confirmDialog.returnValue === "confirm"),
      { once: true }
    );
    confirmDialog.showModal();
  });
}

// ---------- Decline Modal ----------
const declineDialog = document.getElementById("declineDialog");
const declineDesc = document.getElementById("declineDesc");
const declinePresets = document.getElementById("declinePresets");
const declineInput = document.getElementById("declineReasonInput");
const declineError = document.getElementById("declineError");
const declineConfirmBtn = document.getElementById("declineConfirmBtn");

let declineHandler = null;

if (declinePresets) {
  declinePresets.innerHTML = QUICK_DECLINE_REASONS.map(
    (r) => `<button type="button" class="chip" data-preset="${escapeHtml(r)}">${escapeHtml(r)}</button>`
  ).join("");
  declinePresets.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-preset]");
    if (!btn) return;
    declineInput.value = btn.dataset.preset || "";
    declineInput.focus();
  });
}

declineConfirmBtn?.addEventListener("click", async () => {
  if (!declineHandler) return;
  declineConfirmBtn.disabled = true;
  declineConfirmBtn.setAttribute("aria-busy", "true");
  declineError.hidden = true;
  try {
    const err = await declineHandler(declineInput.value.trim());
    if (err) {
      declineError.textContent = err;
      declineError.hidden = false;
    } else {
      declineDialog.close("confirmed");
    }
  } finally {
    declineConfirmBtn.disabled = false;
    declineConfirmBtn.removeAttribute("aria-busy");
  }
});

export function openDeclineDialog({ title, description, confirmLabel, onConfirm }) {
  if (!declineDialog || declineDialog.open) return;
  document.getElementById("declineTitle").textContent = title;
  declineDesc.textContent = description;
  declineConfirmBtn.textContent = confirmLabel || "Ya, Tolak & Tandai Failed";
  declineInput.value = "";
  declineError.hidden = true;
  declineHandler = onConfirm;
  declineDialog.showModal();
}

// ---------- Delete Content (Takedown) Modal ----------
const tdDialog = document.getElementById("takedownDialog");
const tdDesc = document.getElementById("takedownDesc");
const tdMethod = document.getElementById("takedownMethod");
const tdReason = document.getElementById("takedownReason");
const tdSyncDb = document.getElementById("takedownSyncDb");
const tdError = document.getElementById("takedownError");
const tdConfirmBtn = document.getElementById("takedownConfirmBtn");

let tdHandler = null;

tdConfirmBtn?.addEventListener("click", async () => {
  if (!tdHandler) return;
  tdConfirmBtn.disabled = true;
  tdConfirmBtn.setAttribute("aria-busy", "true");
  tdError.hidden = true;
  try {
    const err = await tdHandler({
      method: tdMethod.value,
      reason: tdReason.value.trim() || "dihapus admin dari Instagram",
      syncDb: tdSyncDb.checked,
    });
    if (err) {
      tdError.textContent = err;
      tdError.hidden = false;
    } else {
      tdDialog.close("deleted");
    }
  } finally {
    tdConfirmBtn.disabled = false;
    tdConfirmBtn.removeAttribute("aria-busy");
  }
});

export function openTakedownDialog({ description, hasLinkedMenfess, onConfirm }) {
  if (!tdDialog || tdDialog.open) return;
  tdDesc.textContent = description;
  tdMethod.value = "auto";
  tdReason.value = "dihapus admin dari Instagram";
  tdSyncDb.checked = Boolean(hasLinkedMenfess);
  tdError.hidden = true;
  tdHandler = onConfirm;
  tdDialog.showModal();
}
