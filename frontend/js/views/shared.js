/** Potongan markup yang dipakai bersama oleh beberapa view. */
import { escapeHtml, safeUrl } from "../api.js";
import { icon } from "../icons.js";

export function loadingState(message) {
  return `<div class="surface is-loading" aria-busy="true">${escapeHtml(message)}</div>`;
}

export function errorBanner(message) {
  return `<div class="banner is-error" role="alert">${escapeHtml(message)}</div>`;
}

export function emptyState({ title, desc, iconName = "inbox" }) {
  return `
    <div class="empty-state">
      <span class="empty-icon" aria-hidden="true">${icon(iconName)}</span>
      <div class="empty-copy">
        ${title ? `<h2 class="empty-title">${escapeHtml(title)}</h2>` : ""}
        <p class="empty-desc">${escapeHtml(desc)}</p>
      </div>
    </div>
  `;
}

/** Kolom preview slide 2-kolom untuk kartu moderasi & waiting list (`data-zoom`). */
export function mediaPreviewColumn(code, urls, emptyMessage, extraHtml = "") {
  const list = urls || [];
  if (!list.length) {
    return `
      <div class="wait-media">
        <div class="wait-empty-media">${escapeHtml(emptyMessage)}</div>
      </div>
    `;
  }
  const safeCode = escapeHtml(code);
  const cover = `
    <button type="button" class="slide-thumb wait-cover" data-zoom="0" aria-label="Perbesar ${safeCode} slide 1">
      <img src="${escapeHtml(safeUrl(list[0]))}" alt="Preview ${safeCode} slide 1" decoding="async" />
      ${list.length > 1 ? `<span class="thumb-tag">1/${list.length}</span>` : ""}
    </button>
  `;
  const thumbs = list.length > 1
    ? `<div class="wait-thumbs">${list.map((url, idx) => `
        <button type="button" class="slide-thumb" data-zoom="${idx}" aria-label="Perbesar ${safeCode} slide ${idx + 1}">
          <img src="${escapeHtml(safeUrl(url))}" alt="Preview ${safeCode} slide ${idx + 1}" loading="lazy" />
        </button>`).join("")}</div>`
    : "";

  return `
    <div class="wait-media">
      ${cover}
      ${thumbs || extraHtml ? `<div class="stack-xs">${thumbs}${extraHtml}</div>` : ""}
    </div>
  `;
}

export function setCardBusy(card, busy) {
  card.classList.toggle("is-busy", busy);
  card.querySelectorAll("button, input").forEach((el) => {
    el.disabled = busy;
  });
}

export function setButtonBusy(btn, busy) {
  if (!btn) return;
  btn.disabled = busy;
  if (busy) btn.setAttribute("aria-busy", "true");
  else btn.removeAttribute("aria-busy");
}
