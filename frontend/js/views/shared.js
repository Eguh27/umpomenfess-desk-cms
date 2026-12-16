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
      <span class="empty-icon">${icon(iconName)}</span>
      ${title ? `<h2 class="empty-title">${escapeHtml(title)}</h2>` : ""}
      <p class="empty-desc">${escapeHtml(desc)}</p>
    </div>
  `;
}

/** Grid thumbnail slide yang bisa diklik untuk membuka lightbox (`data-zoom`). */
export function slidesStrip(code, urls, missingMessage) {
  if (!urls.length) return `<div class="banner is-warn">${escapeHtml(missingMessage)}</div>`;
  const safeCode = escapeHtml(code);
  return `
    <div class="slides-strip">
      ${urls.map((url, idx) => `
        <button type="button" class="slide-thumb" data-zoom="${idx}" aria-label="Perbesar ${safeCode} slide ${idx + 1}">
          <img src="${escapeHtml(safeUrl(url))}" alt="Render ${safeCode} slide ${idx + 1}" loading="lazy" />
          <span class="thumb-tag">${idx + 1}/${urls.length}</span>
        </button>`).join("")}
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
