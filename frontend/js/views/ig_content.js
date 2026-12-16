/** Dashboard Konten Instagram penuh: Profil, Insights, Feed, Reels, Komentar, & Delete Content. */
import { apiJson, escapeHtml, formatWib, safeUrl } from "../api.js";
import { icon } from "../icons.js";
import { mediaTypeLabel, openPostInspector, promptDeleteContent } from "./ig_inspector.js";
import { emptyState, errorBanner, loadingState, setButtonBusy } from "./shared.js";
import { showToast } from "../ui.js";

const FILTERS = [
  ["all", "Semua"],
  ["menfess", "Menfess DB"],
  ["carousel", "Carousel"],
  ["image", "Foto"],
  ["video", "Video (Reels)"],
];

const PERIOD_LABELS = {
  day: "Hari ini",
  week: "7 hari terakhir",
  days_28: "28 hari terakhir",
};

function fmtNum(val) {
  if (val === null || val === undefined || val === "") return "—";
  const n = Number(val);
  return Number.isFinite(n) ? new Intl.NumberFormat("id-ID").format(n) : String(val);
}

export async function renderIgContent(root, ctx) {
  root.innerHTML = loadingState("Memuat dashboard konten Instagram…");

  const state = {
    items: [],
    nextCursor: null,
    reelsItems: [],
    reelsLoaded: false,
    reelsLoading: false,
    reelsError: "",
    reelsSource: null,
    reelsNote: "",
    source: "auto",
    filter: "all",
    search: "",
    period: "day",
  };

  const [profileRes, quotaRes, insightsRes, mediaRes] = await Promise.all([
    apiJson("/api/ig/profile"),
    apiJson("/api/ig/quota"),
    apiJson(`/api/ig/insights?period=${state.period}`),
    apiJson(`/api/ig/media?source=${state.source}&limit=24`),
  ]);

  state.items = mediaRes.ok ? (mediaRes.data.items || []) : [];
  state.nextCursor = mediaRes.ok ? mediaRes.data.nextCursor : null;

  const profile = profileRes.data?.profile;
  const avatarUrl = safeUrl(profile?.profile_picture_url || "");
  const profileMeta = profile
    ? [profile.name, `${fmtNum(profile.followers_count)} pengikut`, `${fmtNum(profile.media_count)} media`]
        .filter(Boolean)
        .join(" · ")
    : "Hubungkan Graph API atau login Instagrapi di Pengaturan &amp; Sesi.";

  const quotaGraph = quotaRes.data?.graph;
  const quotaPct = quotaGraph
    ? Math.round((quotaGraph.quotaUsage / Math.max(1, quotaGraph.effectiveCeiling)) * 100)
    : 0;
  const quotaTone = quotaPct >= 90 ? "is-danger" : quotaPct >= 70 ? "is-warn" : "is-ok";
  const insights = insightsRes.data;

  root.innerHTML = `
    <section class="ig-masthead" aria-label="Ringkasan akun Instagram">
      <div class="toolbar">
        <div class="profile">
          ${avatarUrl
            ? `<img class="avatar" src="${escapeHtml(avatarUrl)}" alt="Foto profil akun Instagram" width="52" height="52" />`
            : `<span class="avatar">${icon("instagram")}</span>`}
          <div>
            <h2 class="section-title">${escapeHtml(profile?.username ? `@${profile.username}` : "@umpomenfess")}</h2>
            <p class="text-sm muted">${escapeHtml(profileMeta)}</p>
          </div>
        </div>
        <div class="ig-masthead-meta">
          ${quotaGraph ? `
            <span class="status-item ${quotaTone}">
              <span class="status-key">Kuota 24h</span>
              <span class="status-val">${quotaGraph.quotaUsage}/${quotaGraph.effectiveCeiling} (sisa ${quotaGraph.remaining})</span>
            </span>
          ` : ""}
          <span class="meta-text" id="igFeedSourcePill">Sumber: ${escapeHtml(mediaRes.data?.source || "—")}</span>
        </div>
      </div>

      ${insights?.available && insights.metrics?.length ? `
        <div class="ig-metrics-wrap">
          <div class="ig-metrics-head">
            <span class="field-label">Insights akun</span>
            <span class="meta-text">${escapeHtml(PERIOD_LABELS[insights.period] || insights.period)}</span>
          </div>
          <div class="ig-metrics" aria-label="Insights akun Instagram">
            ${insights.metrics.map((m) => `
              <div class="ig-metric">
                <span class="ig-metric-label">${escapeHtml(m.title || m.name)}</span>
                <span class="ig-metric-value">${escapeHtml(fmtNum(m.value))}</span>
              </div>
            `).join("")}
          </div>
        </div>
      ` : (insights?.reason ? `<div class="meta-text">Insights akun: ${escapeHtml(insights.reason)}</div>` : "")}
    </section>

    <section class="stack" aria-label="Galeri konten Instagram">
      <div class="ig-gallery-bar">
        <div class="segmented" role="group" aria-label="Filter tipe konten">
          ${FILTERS.map(([val, label]) => `
            <button type="button" class="segmented-btn" aria-pressed="${state.filter === val ? "true" : "false"}" data-filter="${val}">
              ${label}
            </button>
          `).join("")}
        </div>
        <div class="ig-gallery-tools">
          <span class="meta-text" id="igResultCount"></span>
          <div class="search-field">
            ${icon("search")}
            <label class="sr-only" for="igSearchInput">Cari caption atau kode menfess</label>
            <input id="igSearchInput" class="input" type="search" value="${escapeHtml(state.search)}" placeholder="Cari caption atau kode…" />
          </div>
        </div>
      </div>

      ${!mediaRes.ok ? errorBanner(mediaRes.data?.error || "Gagal memuat media IG.") : ""}
      ${mediaRes.data?.note ? `<div class="banner is-warn">${escapeHtml(mediaRes.data.note)}</div>` : ""}

      <div id="igMediaRegion" class="stack"></div>
    </section>
  `;

  const mediaRegion = root.querySelector("#igMediaRegion");
  const sourcePill = root.querySelector("#igFeedSourcePill");
  const resultCount = root.querySelector("#igResultCount");

  async function ensureReelsLoaded() {
    if (state.reelsLoaded || state.reelsLoading) return;
    state.reelsLoading = true;
    state.reelsError = "";
    renderFeed();
    try {
      const res = await apiJson(`/api/ig/media?kind=reels&source=${state.source}&limit=24`);
      if (res.ok) {
        state.reelsItems = res.data.items || [];
        state.reelsSource = res.data.source || null;
        state.reelsNote = res.data.note || "";
        state.reelsLoaded = true;
      } else {
        state.reelsError = res.data?.error || "Gagal memuat daftar Reels.";
      }
    } catch {
      state.reelsError = "Gagal menghubungi server saat memuat Reels.";
    } finally {
      state.reelsLoading = false;
      if (state.filter === "video") renderFeed();
    }
  }

  function renderFeed() {
    root.querySelectorAll("[data-filter]").forEach((btn) => {
      btn.setAttribute("aria-pressed", btn.dataset.filter === state.filter ? "true" : "false");
    });

    const isReelsTab = state.filter === "video";
    if (sourcePill) {
      const feedSource = isReelsTab
        ? (state.reelsSource || mediaRes.data?.source || "—")
        : (mediaRes.data?.source || "—");
      sourcePill.textContent = `Sumber: ${feedSource}`;
    }

    if (isReelsTab && state.reelsLoading) {
      if (resultCount) resultCount.textContent = "";
      mediaRegion.innerHTML = loadingState("Mengambil daftar Reels Instagram…");
      return;
    }

    const baseItems = isReelsTab ? state.reelsItems : state.items;
    const filtered = baseItems.filter((item) => {
      if (state.filter === "menfess" && !item.menfess) return false;
      if (state.filter === "carousel" && item.mediaType !== "CAROUSEL_ALBUM") return false;
      if (state.filter === "image" && item.mediaType !== "IMAGE") return false;
      if (state.search) {
        const q = state.search.toLowerCase();
        const hay = `${item.caption || ""} ${item.menfess?.submissionCode || ""} ${item.id}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    if (resultCount) {
      resultCount.textContent = `${filtered.length} ${isReelsTab ? "Reels" : "item"}`;
    }

    const notices = isReelsTab
      ? `
        ${state.reelsError ? errorBanner(state.reelsError) : ""}
        ${state.reelsNote ? `<div class="banner is-warn">${escapeHtml(state.reelsNote)}</div>` : ""}
      `
      : "";

    mediaRegion.innerHTML = `
      ${notices}
      ${filtered.length
        ? `<div class="media-grid">${filtered.map((item) => renderMediaCard(item, { canDelete: ctx.can("ig:delete") })).join("")}</div>`
        : emptyState({
            iconName: "instagram",
            title: isReelsTab ? "Belum ada Reels yang cocok" : "Belum ada konten yang cocok",
            desc: isReelsTab
              ? "Tidak ditemukan video Reels yang sesuai dengan pencarian saat ini."
              : "Coba ubah filter tipe konten atau kata kunci pencarian.",
          })}
      ${!isReelsTab && state.nextCursor ? `
        <div class="center-row">
          <button type="button" class="btn" id="btnLoadMoreMedia">Muat Lebih Banyak</button>
        </div>
      ` : ""}
    `;

    mediaRegion.querySelectorAll("[data-inspect]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = baseItems.find((m) => m.id === btn.dataset.inspect);
        if (item) openPostInspector(item, () => renderIgContent(root, ctx), ctx);
      });
    });

    mediaRegion.querySelectorAll("[data-quick-delete]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = baseItems.find((m) => m.id === btn.dataset.quickDelete);
        if (item) promptDeleteContent(item, () => renderIgContent(root, ctx));
      });
    });

    mediaRegion.querySelector("#btnLoadMoreMedia")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      setButtonBusy(btn, true);
      try {
        const more = await apiJson(`/api/ig/media?source=${state.source}&limit=24&after=${encodeURIComponent(state.nextCursor)}`);
        if (more.ok) {
          state.items = [...state.items, ...(more.data.items || [])];
          state.nextCursor = more.data.nextCursor || null;
          renderFeed();
        } else {
          showToast(more.data?.error || "Gagal memuat halaman berikutnya.", { error: true });
          setButtonBusy(btn, false);
        }
      } catch {
        setButtonBusy(btn, false);
      }
    });
  }

  root.querySelectorAll("[data-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.filter = btn.dataset.filter;
      if (state.filter === "video") {
        void ensureReelsLoaded();
      }
      renderFeed();
    });
  });

  root.querySelector("#igSearchInput")?.addEventListener("input", (e) => {
    state.search = e.target.value;
    renderFeed();
  });

  renderFeed();
}

function renderMediaCard(item, { canDelete = true } = {}) {
  const thumb = safeUrl(item.mediaUrl || item.slides?.[0] || "");
  const code = item.menfess?.submissionCode;
  const safeId = escapeHtml(item.id);
  const showTypeTag = item.isReel || item.mediaType !== "IMAGE";

  return `
    <article class="media-card">
      <button type="button" class="media-thumb-btn" data-inspect="${safeId}" aria-label="Kelola postingan ${escapeHtml(code || item.id)}">
        <div class="media-thumb">
          ${thumb ? `<img src="${escapeHtml(thumb)}" alt="Thumbnail postingan IG ${escapeHtml(code || item.id)}" loading="lazy" />` : ""}
          ${showTypeTag ? `<span class="thumb-tag">${escapeHtml(mediaTypeLabel(item))}</span>` : ""}
        </div>
      </button>
      <div class="media-body">
        <div class="card-meta">
          ${code ? `<span class="media-code">${escapeHtml(code)}</span>` : `<span class="meta-text">Non-DB</span>`}
          <span class="meta-text">${escapeHtml(formatWib(item.timestamp))}</span>
        </div>
        <p class="media-caption">${escapeHtml(item.caption || "(tanpa caption)")}</p>
      </div>
      <div class="media-foot">
        <div class="media-stats">
          <span aria-label="Jumlah suka">${icon("heart")} ${fmtNum(item.likeCount ?? 0)}</span>
          <span aria-label="Jumlah komentar">${icon("comment")} ${fmtNum(item.commentsCount ?? 0)}</span>
        </div>
        <div class="media-actions">
          <button type="button" class="btn-ghost btn-xs" data-inspect="${safeId}">Kelola</button>
          ${canDelete ? `<button type="button" class="btn-ghost btn-xs is-danger" data-quick-delete="${safeId}" aria-label="Hapus konten ${escapeHtml(code || item.id)}">${icon("trash")}</button>` : ""}
        </div>
      </div>
    </article>
  `;
}
