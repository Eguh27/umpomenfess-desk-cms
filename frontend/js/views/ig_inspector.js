/** Modal inspector postingan IG (detail, edit caption, komentar, insights, & takedown). */
import { apiJson, escapeHtml, formatWib, safeUrl } from "../api.js";
import { icon } from "../icons.js";
import { bindTablist, openConfirmDialog, openTakedownDialog, showToast } from "../ui.js";
import { errorBanner, loadingState, setButtonBusy } from "./shared.js";

const inspectorDialog = document.getElementById("inspectorDialog");
const inspectorTitle = document.getElementById("inspectorTitle");
const inspectorBody = document.getElementById("inspectorBody");

inspectorDialog?.addEventListener("close", () => {
  inspectorBody?.querySelectorAll("video").forEach((v) => v.pause());
});

const MEDIA_LABELS = {
  CAROUSEL_ALBUM: "Carousel",
  IMAGE: "Foto",
  VIDEO: "Video",
};

export function mediaTypeLabel(itemOrType) {
  if (itemOrType && typeof itemOrType === "object") {
    if (itemOrType.isReel || itemOrType.mediaProductType === "REELS") return "Reels";
    return MEDIA_LABELS[itemOrType.mediaType] || itemOrType.mediaType || "Foto";
  }
  return MEDIA_LABELS[itemOrType] || itemOrType || "Foto";
}

export function promptDeleteContent(item, onDeleted) {
  const code = item.menfess?.submissionCode;
  openTakedownDialog({
    description: code
      ? `Postingan menfess ${code} (ID: ${item.id}) akan dihapus dari Instagram.`
      : `Postingan Instagram ID ${item.id} akan dihapus permanen.`,
    hasLinkedMenfess: Boolean(code),
    onConfirm: async ({ method, reason, syncDb }) => {
      const res = await apiJson(`/api/ig/media/${encodeURIComponent(item.id)}`, {
        method: "DELETE",
        body: {
          method,
          reason,
          sync_db: syncDb,
          permalink: item.permalink || null,
          code: code || null,
        },
      });
      if (!res.ok) return res.data?.error || "Gagal menghapus konten.";
      if (inspectorDialog?.open) inspectorDialog.close("deleted");
      showToast(
        res.data.dbSynced
          ? `Konten dihapus via ${res.data.deletedVia} & status ${res.data.takedownCode} disinkronkan ke failed.`
          : `Konten dihapus dari Instagram via ${res.data.deletedVia}.`
      );
      await onDeleted();
      return null;
    },
  });
}

export function openPostInspector(item, onChanged, ctx = null) {
  if (!inspectorDialog || !inspectorBody) return;
  const canDelete = ctx ? ctx.can("ig:delete") : true;
  const canEdit = ctx ? ctx.can("ig:edit") : true;
  const canComment = ctx ? ctx.can("ig:comment") : true;
  const code = item.menfess?.submissionCode;
  inspectorTitle.textContent = code ? `Kelola Post Menfess ${code}` : `Kelola Media ${item.id}`;
  const slideUrl = safeUrl(item.mediaUrl || item.slides?.[0] || "");
  const videoUrl = safeUrl(item.videoUrl || "");
  const permalink = safeUrl(item.permalink || "");
  const previewMedia = videoUrl
    ? `<video controls playsinline preload="metadata" ${slideUrl ? `poster="${escapeHtml(slideUrl)}"` : ""} src="${escapeHtml(videoUrl)}"></video>`
    : (slideUrl ? `<img src="${escapeHtml(slideUrl)}" alt="Preview konten IG" />` : "");

  inspectorBody.innerHTML = `
    <div class="inspector-grid">
      <div class="stack-xs">
        <div class="media-thumb is-framed">
          ${previewMedia}
        </div>
        ${permalink ? `<a class="btn btn-sm" href="${escapeHtml(permalink)}" target="_blank" rel="noopener noreferrer">${icon("external")}Buka di Instagram</a>` : ""}
        ${canDelete ? `<button type="button" class="btn btn-danger" id="inspDeleteBtn">${icon("trash")}Delete Content (Hapus IG)</button>` : ""}
      </div>

      <div>
        <div id="inspTablist" class="tablist" role="tablist" aria-label="Menu detail postingan">
          <button type="button" role="tab" id="tab-detail" aria-selected="true" tabindex="0" class="tab-btn" data-tab="detail">Detail &amp; Aksi</button>
          <button type="button" role="tab" id="tab-comments" aria-selected="false" tabindex="-1" class="tab-btn" data-tab="comments">Komentar (${item.commentsCount ?? 0})</button>
          <button type="button" role="tab" id="tab-insights" aria-selected="false" tabindex="-1" class="tab-btn" data-tab="insights">Insights</button>
        </div>

        <div id="panel-detail" role="tabpanel" aria-labelledby="tab-detail" class="tabpanel" tabindex="0">
          <div class="stack">
            <div class="card-meta">
              ${code ? `<code class="code-tag">${escapeHtml(code)}</code>` : ""}
              <span class="meta-text">${escapeHtml(mediaTypeLabel(item))}</span>
              <span class="meta-text">${escapeHtml(formatWib(item.timestamp))}</span>
            </div>

            <div class="field">
              <label class="field-label" for="inspCaptionInput">${canEdit ? "Edit caption (via Instagrapi)" : "Caption"}</label>
              <textarea id="inspCaptionInput" class="textarea" ${canEdit ? "" : "readonly"}>${escapeHtml(item.caption || "")}</textarea>
            </div>
            <div id="inspActionError" class="banner is-error" role="alert" hidden></div>
            <div id="inspActionStatus" class="banner is-info" role="status" hidden></div>
            ${canEdit ? `
              <div class="action-row">
                <button type="button" class="btn btn-primary btn-sm" id="inspSaveCaption">${icon("check")}Simpan Caption</button>
                <button type="button" class="btn-ghost btn-sm" id="inspPinBtn">${icon("pin")}Pin di Profil</button>
                <button type="button" class="btn-ghost btn-sm" id="inspArchiveBtn">${icon("archive")}Arsipkan</button>
                <button type="button" class="btn-ghost btn-sm" id="inspStoryBtn">${icon("share")}Bagikan ke Story</button>
              </div>
            ` : ""}
          </div>
        </div>

        <div id="panel-comments" role="tabpanel" aria-labelledby="tab-comments" class="tabpanel" hidden>
          <div id="inspCommentsRoot">${loadingState("Memuat komentar…")}</div>
        </div>

        <div id="panel-insights" role="tabpanel" aria-labelledby="tab-insights" class="tabpanel" hidden>
          <div id="inspInsightsRoot">${loadingState("Memuat insights…")}</div>
        </div>
      </div>
    </div>
  `;

  const panels = {
    detail: inspectorBody.querySelector("#panel-detail"),
    comments: inspectorBody.querySelector("#panel-comments"),
    insights: inspectorBody.querySelector("#panel-insights"),
  };

  let commentsLoaded = false;
  let insightsLoaded = false;

  bindTablist(inspectorBody.querySelector("#inspTablist"), (tabName) => {
    Object.entries(panels).forEach(([key, el]) => {
      const active = key === tabName;
      el.hidden = !active;
      if (active) el.tabIndex = 0;
      else el.removeAttribute("tabindex");
    });
    if (tabName === "comments" && !commentsLoaded) {
      commentsLoaded = true;
      void loadComments(item, inspectorBody.querySelector("#inspCommentsRoot"), { canComment });
    }
    if (tabName === "insights" && !insightsLoaded) {
      insightsLoaded = true;
      void loadInsights(item, inspectorBody.querySelector("#inspInsightsRoot"));
    }
  });

  const actionErr = inspectorBody.querySelector("#inspActionError");
  const actionStatus = inspectorBody.querySelector("#inspActionStatus");
  const setActionFeedback = ({ error = "", info = "" } = {}) => {
    actionErr.textContent = error;
    actionErr.hidden = !error;
    actionStatus.textContent = info;
    actionStatus.hidden = !info;
  };

  async function runInspectorAction(btn, fn) {
    setActionFeedback();
    setButtonBusy(btn, true);
    try {
      await fn();
    } finally {
      setButtonBusy(btn, false);
    }
  }

  inspectorBody.querySelector("#inspSaveCaption")?.addEventListener("click", (e) => {
    void runInspectorAction(e.currentTarget, async () => {
      const caption = inspectorBody.querySelector("#inspCaptionInput").value.trim();
      const res = await apiJson(`/api/ig/media/${encodeURIComponent(item.id)}/caption`, {
        method: "PATCH",
        body: { caption },
      });
      if (!res.ok) return setActionFeedback({ error: res.data?.error || "Gagal menyimpan caption." });
      item.caption = caption;
      setActionFeedback({ info: "Caption berhasil diperbarui." });
      await onChanged();
    });
  });

  inspectorBody.querySelector("#inspPinBtn")?.addEventListener("click", (e) => {
    void runInspectorAction(e.currentTarget, async () => {
      const res = await apiJson(`/api/ig/media/${encodeURIComponent(item.pk || item.id)}/pin`, {
        method: "POST",
        body: { revert: false },
      });
      if (!res.ok) return setActionFeedback({ error: res.data?.error || "Gagal pin postingan." });
      setActionFeedback({ info: "Postingan disematkan di profil." });
    });
  });

  inspectorBody.querySelector("#inspArchiveBtn")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    const confirmed = await openConfirmDialog({
      title: "Arsipkan Postingan?",
      description: "Postingan ini akan disembunyikan dari feed profil Instagram.",
      confirmLabel: "Ya, Arsipkan",
    });
    if (!confirmed) return;
    void runInspectorAction(btn, async () => {
      const res = await apiJson(`/api/ig/media/${encodeURIComponent(item.id)}/archive`, {
        method: "POST",
        body: { revert: false },
      });
      if (!res.ok) return setActionFeedback({ error: res.data?.error || "Gagal mengarsipkan postingan." });
      inspectorDialog.close("archived");
      showToast("Postingan diarsipkan dari feed.");
      await onChanged();
    });
  });

  inspectorBody.querySelector("#inspStoryBtn")?.addEventListener("click", (e) => {
    void runInspectorAction(e.currentTarget, async () => {
      const res = await apiJson(`/api/ig/media/${encodeURIComponent(item.id)}/story`, { method: "POST" });
      if (!res.ok) return setActionFeedback({ error: res.data?.error || "Gagal bagikan ke story." });
      setActionFeedback({ info: "Postingan dibagikan ke Instagram Story." });
    });
  });

  inspectorBody.querySelector("#inspDeleteBtn")?.addEventListener("click", () => {
    promptDeleteContent(item, onChanged);
  });

  inspectorDialog.showModal();
}

async function loadComments(item, container, { canComment = true } = {}) {
  container.innerHTML = loadingState("Memuat komentar…");
  const res = await apiJson(`/api/ig/media/${encodeURIComponent(item.id)}/comments`);
  if (!res.ok) {
    container.innerHTML = errorBanner(res.data?.error || "Gagal memuat komentar.");
    return;
  }
  const comments = res.data.comments || [];
  container.innerHTML = `
    <div class="stack">
      ${canComment ? `
        <div class="action-split">
          <div class="field grow">
            <label class="field-label" for="newCommentInput">Tulis komentar baru</label>
            <input id="newCommentInput" class="input" type="text" placeholder="Komentar sebagai @umpomenfess…" />
          </div>
          <button type="button" class="btn btn-primary btn-sm" id="sendCommentBtn">Kirim</button>
        </div>
      ` : ""}
      <div id="commentErr" class="banner is-error" role="alert" hidden></div>
      <div class="comment-list">
        ${comments.length ? comments.map((c) => `
          <div class="comment-item ${c.hidden ? "is-hidden" : ""}">
            <div class="toolbar">
              <strong>@${escapeHtml(c.username)}</strong>
              ${canComment ? `
                <div class="action-row">
                  <button type="button" class="btn-ghost btn-xs" data-hide-comment="${escapeHtml(c.id)}" data-hidden="${c.hidden ? "1" : "0"}">
                    ${c.hidden ? "Tampilkan" : "Sembunyikan"}
                  </button>
                  <button type="button" class="btn-ghost btn-xs is-danger" data-del-comment="${escapeHtml(c.id)}">Hapus</button>
                </div>
              ` : ""}
            </div>
            <div>${escapeHtml(c.text)}</div>
          </div>
        `).join("") : `<p class="text-sm muted">Belum ada komentar.</p>`}
      </div>
    </div>
  `;

  const errEl = container.querySelector("#commentErr");
  const showErr = (msg) => {
    errEl.textContent = msg;
    errEl.hidden = !msg;
  };

  container.querySelector("#sendCommentBtn")?.addEventListener("click", async (e) => {
    const msg = container.querySelector("#newCommentInput").value.trim();
    if (!msg) return;
    const btn = e.currentTarget;
    setButtonBusy(btn, true);
    showErr("");
    try {
      const postRes = await apiJson(`/api/ig/media/${encodeURIComponent(item.id)}/comments`, {
        method: "POST",
        body: { message: msg },
      });
      if (!postRes.ok) return showErr(postRes.data?.error || "Gagal mengirim komentar.");
      await loadComments(item, container);
    } finally {
      setButtonBusy(btn, false);
    }
  });

  container.querySelectorAll("[data-hide-comment]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const hide = btn.dataset.hidden !== "1";
      setButtonBusy(btn, true);
      showErr("");
      try {
        const hideRes = await apiJson(`/api/ig/comments/${encodeURIComponent(btn.dataset.hideComment)}/hide`, {
          method: "POST",
          body: { hide },
        });
        if (!hideRes.ok) return showErr(hideRes.data?.error || "Gagal mengubah visibilitas komentar.");
        await loadComments(item, container);
      } finally {
        setButtonBusy(btn, false);
      }
    });
  });

  container.querySelectorAll("[data-del-comment]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      setButtonBusy(btn, true);
      showErr("");
      try {
        const delRes = await apiJson(
          `/api/ig/comments/${encodeURIComponent(btn.dataset.delComment)}?media_id=${encodeURIComponent(item.id)}`,
          { method: "DELETE" }
        );
        if (!delRes.ok) return showErr(delRes.data?.error || "Gagal menghapus komentar.");
        await loadComments(item, container);
      } finally {
        setButtonBusy(btn, false);
      }
    });
  });
}

async function loadInsights(item, container) {
  container.innerHTML = loadingState("Mengambil metrik insights…");
  const res = await apiJson(`/api/ig/media/${encodeURIComponent(item.id)}/insights?media_type=${encodeURIComponent(item.mediaType || "IMAGE")}`);
  if (!res.ok) {
    container.innerHTML = `<div class="banner is-warn">${escapeHtml(res.data?.error || "Insights tidak tersedia untuk media ini.")}</div>`;
    return;
  }
  const entries = Object.entries(res.data.metrics || {});
  if (!entries.length) {
    container.innerHTML = `<p class="text-sm muted">Belum ada metrik insights yang tercatat.</p>`;
    return;
  }
  const formatMetric = (v) => {
    if (typeof v === "object" && v !== null) return JSON.stringify(v);
    const n = Number(v);
    return Number.isFinite(n) ? new Intl.NumberFormat("id-ID").format(n) : String(v);
  };
  container.innerHTML = `
    <div class="ig-metrics">
      ${entries.map(([k, v]) => `
        <div class="ig-metric">
          <span class="ig-metric-label">${escapeHtml(k)}</span>
          <span class="ig-metric-value">${escapeHtml(formatMetric(v))}</span>
        </div>
      `).join("")}
    </div>
  `;
}
