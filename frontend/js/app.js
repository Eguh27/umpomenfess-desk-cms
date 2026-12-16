/** Router utama SPA umpomenfess-desk-cms + sinkronisasi badge dan status pill. */
import { apiJson, setUnauthorizedHandler } from "./api.js";
import { hydrateIcons, icon } from "./icons.js";
import { installDialogBehavior } from "./ui.js";
import { renderOverview } from "./views/overview.js";
import { renderModeration } from "./views/moderation.js";
import { renderWaiting } from "./views/waiting.js";
import { renderIgContent } from "./views/ig_content.js";
import { renderSettings } from "./views/settings.js";

const VIEWS = {
  overview: {
    kicker: "umpomenfess-desk-cms",
    title: "Ringkasan Operasional",
    desc: "Pantau antrean teks-only otomatis, moderasi gambar Pinterest, waiting list, dan kuota IG.",
    render: renderOverview,
  },
  moderation: {
    kicker: "pending_image_review",
    title: "Moderasi Gambar Pinterest",
    desc: "Tinjau kiriman yang menyertakan gambar Pinterest. Teks biasa tetap tayang otomatis tanpa moderasi.",
    render: renderModeration,
  },
  waiting: {
    kicker: "waiting_manual",
    title: "Waiting List Manual",
    desc: "Publish ulang lewat Instagrapi atau Graph API, tandai selesai manual, atau kembalikan ke worker.",
    render: renderWaiting,
  },
  content: {
    kicker: "Instagram API + Instagrapi",
    title: "Dashboard Konten IG",
    desc: "Kelola feed @umpomenfess, komentar, insights, dan Delete Content dengan sinkronisasi papan.",
    render: renderIgContent,
  },
  settings: {
    kicker: "Auth & Diagnostik",
    title: "Pengaturan & Sesi",
    desc: "Kelola login Instagrapi lokal dan periksa kapabilitas Instagram Login Graph API.",
    render: renderSettings,
  },
};

const viewRoot = document.getElementById("viewRoot");
const viewKicker = document.getElementById("viewKicker");
const viewTitle = document.getElementById("viewTitle");
const viewDesc = document.getElementById("viewDesc");

const deskShell = document.getElementById("deskShell");
const loginGate = document.getElementById("loginGate");
const loginForm = document.getElementById("loginForm");
const loginUsername = document.getElementById("loginUsername");
const loginPassword = document.getElementById("loginPassword");
const btnTogglePassword = document.getElementById("btnTogglePassword");
const loginError = document.getElementById("loginError");
const loginSubmitBtn = document.getElementById("loginSubmitBtn");

const pillDb = document.getElementById("pillDb");
const pillGraph = document.getElementById("pillGraph");
const pillPrivate = document.getElementById("pillPrivate");
const navOverviewBadge = document.getElementById("navOverviewBadge");
const navModBadge = document.getElementById("navModBadge");
const navWaitBadge = document.getElementById("navWaitBadge");

let currentView = "overview";
let authenticated = false;

function setBadge(el, count) {
  if (!el || typeof count !== "number") return;
  el.textContent = String(count);
  el.classList.toggle("is-nonzero", count > 0);
}

function updateBadges({ moderation, waiting, overviewTotal } = {}) {
  setBadge(navModBadge, moderation);
  setBadge(navWaitBadge, waiting);
  setBadge(navOverviewBadge, overviewTotal);
}

function setStatus(el, value, tone) {
  if (!el) return;
  const valEl = el.querySelector(".status-val");
  if (valEl) valEl.textContent = value;
  el.className = `status-item ${tone}`;
}

async function refreshStatusPills() {
  const [healthRes, overviewRes] = await Promise.all([
    apiJson("/api/status"),
    apiJson("/api/overview"),
  ]);
  const h = healthRes.data || {};
  setStatus(pillDb, h.db ? "Terhubung" : (h.dbConfigured ? "Error" : "Belum diset"), h.db ? "is-ok" : (h.dbConfigured ? "is-danger" : "is-warn"));
  setStatus(pillGraph, h.graphConfigured ? "Siap" : "Kosong", h.graphConfigured ? "is-ok" : "is-warn");
  setStatus(pillPrivate, h.privateReady ? (h.privateSource || "Aktif") : "Offline", h.privateReady ? "is-ok" : "is-warn");

  const counts = overviewRes.data?.db?.counts;
  if (counts) {
    updateBadges({
      moderation: counts.pending_image_review ?? 0,
      waiting: counts.waiting_manual ?? 0,
      overviewTotal: (counts.pending_image_review ?? 0) + (counts.waiting_manual ?? 0),
    });
  }
}

async function navigate(name) {
  const key = VIEWS[name] ? name : "overview";
  currentView = key;
  if (window.location.hash !== `#${key}`) {
    history.replaceState(null, "", `#${key}`);
  }
  const meta = VIEWS[key];
  document.querySelectorAll("[data-nav]").forEach((btn) => {
    const active = btn.dataset.nav === key;
    if (active) {
      btn.setAttribute("aria-current", "page");
      btn.scrollIntoView?.({ block: "nearest", inline: "nearest" });
    } else {
      btn.removeAttribute("aria-current");
    }
  });
  viewKicker.textContent = meta.kicker;
  viewTitle.textContent = meta.title;
  viewDesc.textContent = meta.desc;
  await meta.render(viewRoot, ctx);
}

const ctx = { navigate, updateBadges, refreshStatusPills };

function showLoginGate(message = "", { unconfigured = false } = {}) {
  authenticated = false;
  document.querySelectorAll("dialog[open]").forEach((dlg) => dlg.close());
  if (deskShell) deskShell.hidden = true;
  if (viewRoot) viewRoot.innerHTML = "";
  if (loginGate) loginGate.hidden = false;
  if (loginError) {
    loginError.textContent = message;
    loginError.hidden = !message;
    loginError.className = unconfigured ? "banner is-warn" : "banner is-error";
  }
  if (loginSubmitBtn) loginSubmitBtn.disabled = unconfigured;
  loginUsername?.focus();
}

function enterApp() {
  authenticated = true;
  if (loginGate) loginGate.hidden = true;
  if (loginError) {
    loginError.textContent = "";
    loginError.hidden = true;
  }
  if (deskShell) deskShell.hidden = false;
  void refreshStatusPills();
  void navigate(window.location.hash.replace("#", "") || "overview");
}

setUnauthorizedHandler((msg) => {
  if (authenticated) showLoginGate(msg);
});

btnTogglePassword?.addEventListener("click", () => {
  if (!loginPassword) return;
  const visible = loginPassword.type === "text";
  loginPassword.type = visible ? "password" : "text";
  btnTogglePassword.setAttribute("aria-pressed", visible ? "false" : "true");
  btnTogglePassword.setAttribute("aria-label", visible ? "Tampilkan password" : "Sembunyikan password");
  btnTogglePassword.innerHTML = icon(visible ? "eye" : "eyeOff");
});

loginForm?.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!loginSubmitBtn) return;
  loginSubmitBtn.disabled = true;
  loginSubmitBtn.setAttribute("aria-busy", "true");
  if (loginError) {
    loginError.textContent = "";
    loginError.hidden = true;
  }
  try {
    const res = await apiJson("/api/auth/login", {
      method: "POST",
      body: {
        username: loginUsername?.value.trim() || "",
        password: loginPassword?.value || "",
      },
    });
    if (!res.ok) {
      if (loginError) {
        loginError.textContent = res.data?.error || "Gagal masuk.";
        loginError.className = "banner is-error";
        loginError.hidden = false;
      }
      return;
    }
    if (loginPassword) loginPassword.value = "";
    enterApp();
  } finally {
    loginSubmitBtn.disabled = false;
    loginSubmitBtn.removeAttribute("aria-busy");
  }
});

document.getElementById("btnLogoutCms")?.addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  btn.disabled = true;
  try {
    await apiJson("/api/auth/logout", { method: "POST" });
  } finally {
    btn.disabled = false;
    showLoginGate();
  }
});

document.querySelectorAll("[data-nav]").forEach((btn) => {
  btn.addEventListener("click", () => {
    if (authenticated) void navigate(btn.dataset.nav);
  });
});

window.addEventListener("hashchange", () => {
  if (!authenticated) return;
  const next = window.location.hash.replace("#", "") || "overview";
  if (next !== currentView) void navigate(next);
});

document.getElementById("btnRefreshAll")?.addEventListener("click", async (e) => {
  if (!authenticated) return;
  const btn = e.currentTarget;
  btn.disabled = true;
  btn.setAttribute("aria-busy", "true");
  try {
    await refreshStatusPills();
    await navigate(currentView);
  } finally {
    btn.disabled = false;
    btn.removeAttribute("aria-busy");
  }
});

async function boot() {
  const sessionRes = await apiJson("/api/auth/session");
  if (!sessionRes.ok) {
    showLoginGate(sessionRes.data?.error || "Server belum siap.", { unconfigured: sessionRes.status === 503 });
    return;
  }
  if (sessionRes.data?.authenticated) {
    enterApp();
    return;
  }
  if (!sessionRes.data?.authConfigured) {
    showLoginGate("ADMIN_PASSWORD belum diatur di environment server.", { unconfigured: true });
    return;
  }
  showLoginGate();
}

hydrateIcons();
installDialogBehavior();
void boot();
