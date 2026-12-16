/** Router utama SPA umpomenfess-desk-cms + RBAC UI guard, akun, & sinkronisasi status pill. */
import { apiJson, setUnauthorizedHandler } from "./api.js";
import { hydrateIcons, icon } from "./icons.js";
import { installDialogBehavior, showToast } from "./ui.js";
import { renderOverview } from "./views/overview.js";
import { renderModeration } from "./views/moderation.js";
import { renderWaiting } from "./views/waiting.js";
import { renderIgContent } from "./views/ig_content.js";
import { renderSettings } from "./views/settings.js";
import { renderAdminRbac } from "./views/admin_rbac.js";
import { renderAuditLogs } from "./views/audit_logs.js";

const VIEWS = {
  overview: {
    title: "Ringkasan Operasional",
    desc: "Pantau antrean teks-only otomatis, moderasi gambar Pinterest, waiting list, dan kuota IG.",
    anyPerms: ["overview:read"],
    render: renderOverview,
  },
  moderation: {
    title: "Moderasi Gambar Pinterest",
    desc: "Tinjau kiriman yang menyertakan gambar Pinterest. Teks biasa tetap tayang otomatis tanpa moderasi.",
    anyPerms: ["moderation:read"],
    render: renderModeration,
  },
  waiting: {
    title: "Waiting List Manual",
    desc: "Publish ulang lewat Instagrapi atau Graph API, tandai selesai manual, atau kembalikan ke worker.",
    anyPerms: ["waiting:read"],
    render: renderWaiting,
  },
  content: {
    title: "Dashboard Konten IG",
    desc: "Kelola feed @umpomenfess, komentar, insights, dan Delete Content dengan sinkronisasi papan.",
    anyPerms: ["ig:read"],
    render: renderIgContent,
  },
  settings: {
    title: "Pengaturan & Sesi",
    desc: "Kelola login Instagrapi dan periksa kapabilitas Instagram Login Graph API.",
    anyPerms: ["ig:auth"],
    render: renderSettings,
  },
  admin: {
    title: "User & Role",
    desc: "Kelola akun pengelola Desk CMS, buat role baru, atur hak akses, dan reset password.",
    anyPerms: ["users:manage", "roles:manage"],
    render: renderAdminRbac,
  },
  audit: {
    title: "Log Aktivitas",
    desc: "Pantau riwayat aktivitas Menfess, Waiting List Manual, dan Aktivitas Admin.",
    anyPerms: ["audit:read"],
    render: renderAuditLogs,
  },
};

const VIEW_ORDER = ["overview", "moderation", "waiting", "content", "settings", "admin", "audit"];

const viewRoot = document.getElementById("viewRoot");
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

const sidebarAccount = document.getElementById("sidebarAccount");
const accountDisplayName = document.getElementById("accountDisplayName");
const accountRoleBadge = document.getElementById("accountRoleBadge");
const accountUsername = document.getElementById("accountUsername");
const btnChangePassword = document.getElementById("btnChangePassword");
const passwordWarnBanner = document.getElementById("passwordWarnBanner");
const btnWarnChangePassword = document.getElementById("btnWarnChangePassword");

const changePasswordDialog = document.getElementById("changePasswordDialog");
const changePasswordForm = document.getElementById("changePasswordForm");
const cpCurrentInput = document.getElementById("cpCurrentInput");
const cpNewInput = document.getElementById("cpNewInput");
const cpConfirmInput = document.getElementById("cpConfirmInput");
const changePasswordError = document.getElementById("changePasswordError");
const cpCancelBtn = document.getElementById("cpCancelBtn");
const cpSubmitBtn = document.getElementById("cpSubmitBtn");

const pillDb = document.getElementById("pillDb");
const pillGraph = document.getElementById("pillGraph");
const pillPrivate = document.getElementById("pillPrivate");
const navOverviewBadge = document.getElementById("navOverviewBadge");
const navModBadge = document.getElementById("navModBadge");
const navWaitBadge = document.getElementById("navWaitBadge");

let currentView = "overview";
let authenticated = false;
let currentUser = null;

function can(permission) {
  if (!currentUser || !Array.isArray(currentUser.permissions)) return false;
  return currentUser.permissions.includes(permission);
}

function canAny(...permissions) {
  return permissions.some((p) => can(p));
}

function canAccessView(viewKey) {
  const meta = VIEWS[viewKey];
  if (!meta) return false;
  if (!meta.anyPerms || !meta.anyPerms.length) return true;
  return canAny(...meta.anyPerms);
}

function firstAllowedView() {
  return VIEW_ORDER.find((key) => canAccessView(key)) || null;
}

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

function syncAccountUi() {
  const user = currentUser;
  if (!user) {
    if (sidebarAccount) sidebarAccount.hidden = true;
    if (passwordWarnBanner) passwordWarnBanner.hidden = true;
    return;
  }
  if (sidebarAccount) sidebarAccount.hidden = false;
  if (accountDisplayName) accountDisplayName.textContent = user.displayName || user.username;
  if (accountRoleBadge) accountRoleBadge.textContent = user.roleName || user.role;
  if (accountUsername) accountUsername.textContent = user.username;
  if (btnChangePassword) btnChangePassword.hidden = user.source !== "db";
  if (passwordWarnBanner) {
    passwordWarnBanner.hidden = !(user.source === "db" && user.mustChangePassword);
  }
}

function syncNavigationVisibility() {
  document.querySelectorAll("[data-nav]").forEach((btn) => {
    const key = btn.dataset.nav;
    btn.hidden = !canAccessView(key);
  });
}

async function refreshSessionUser() {
  const res = await apiJson("/api/auth/session");
  if (res.ok && res.data?.authenticated && res.data.user) {
    currentUser = res.data.user;
    syncAccountUi();
    syncNavigationVisibility();
  }
}

async function refreshStatusPills() {
  const calls = [apiJson("/api/status")];
  const wantOverview = can("overview:read");
  if (wantOverview) calls.push(apiJson("/api/overview"));

  const [healthRes, overviewRes] = await Promise.all(calls);
  const h = healthRes?.data || {};
  setStatus(
    pillDb,
    h.db ? "Terhubung" : (h.dbConfigured ? "Error" : "Belum diset"),
    h.db ? "is-ok" : (h.dbConfigured ? "is-danger" : "is-warn")
  );
  setStatus(pillGraph, h.graphConfigured ? "Siap" : "Kosong", h.graphConfigured ? "is-ok" : "is-warn");
  setStatus(pillPrivate, h.privateReady ? (h.privateSource || "Aktif") : "Offline", h.privateReady ? "is-ok" : "is-warn");

  const counts = overviewRes?.data?.db?.counts;
  if (counts) {
    updateBadges({
      moderation: counts.pending_image_review ?? 0,
      waiting: counts.waiting_manual ?? 0,
      overviewTotal: (counts.pending_image_review ?? 0) + (counts.waiting_manual ?? 0),
    });
  }
}

async function navigate(name) {
  let key = VIEWS[name] && canAccessView(name) ? name : firstAllowedView();
  if (!key) {
    viewTitle.textContent = "Akses Terbatas";
    viewDesc.textContent = "Role akun Anda belum memiliki izin tampilan apa pun. Hubungi Super Admin.";
    viewRoot.innerHTML = `<div class="banner is-warn">Belum ada permission aktif pada role akun Anda.</div>`;
    return;
  }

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
  viewTitle.textContent = meta.title;
  viewDesc.textContent = meta.desc;
  await meta.render(viewRoot, ctx);
}

const ctx = {
  navigate,
  updateBadges,
  refreshStatusPills,
  refreshSessionUser,
  can,
  canAny,
  getUser: () => currentUser,
};

function showLoginGate(message = "", { unconfigured = false } = {}) {
  authenticated = false;
  currentUser = null;
  syncAccountUi();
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

function enterApp(user) {
  authenticated = true;
  currentUser = user || null;
  syncAccountUi();
  syncNavigationVisibility();
  if (loginGate) loginGate.hidden = true;
  if (loginError) {
    loginError.textContent = "";
    loginError.hidden = true;
  }
  if (deskShell) deskShell.hidden = false;
  void refreshStatusPills();
  void navigate(window.location.hash.replace("#", "") || firstAllowedView() || "overview");
}

function openChangePasswordDialog() {
  if (!changePasswordDialog) return;
  if (cpCurrentInput) cpCurrentInput.value = "";
  if (cpNewInput) cpNewInput.value = "";
  if (cpConfirmInput) cpConfirmInput.value = "";
  if (changePasswordError) {
    changePasswordError.textContent = "";
    changePasswordError.hidden = true;
  }
  changePasswordDialog.showModal();
  cpCurrentInput?.focus();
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
    enterApp(res.data?.user || null);
  } finally {
    loginSubmitBtn.disabled = false;
    loginSubmitBtn.removeAttribute("aria-busy");
  }
});

btnChangePassword?.addEventListener("click", openChangePasswordDialog);
btnWarnChangePassword?.addEventListener("click", openChangePasswordDialog);
cpCancelBtn?.addEventListener("click", () => changePasswordDialog?.close("cancel"));

changePasswordForm?.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!cpSubmitBtn) return;
  const current_password = cpCurrentInput?.value || "";
  const new_password = cpNewInput?.value || "";
  const confirm = cpConfirmInput?.value || "";

  if (new_password.length < 8) {
    if (changePasswordError) {
      changePasswordError.textContent = "Password baru minimal 8 karakter.";
      changePasswordError.hidden = false;
    }
    return;
  }
  if (new_password !== confirm) {
    if (changePasswordError) {
      changePasswordError.textContent = "Konfirmasi password baru tidak cocok.";
      changePasswordError.hidden = false;
    }
    return;
  }

  cpSubmitBtn.disabled = true;
  cpSubmitBtn.setAttribute("aria-busy", "true");
  if (changePasswordError) {
    changePasswordError.textContent = "";
    changePasswordError.hidden = true;
  }
  try {
    const res = await apiJson("/api/auth/change-password", {
      method: "POST",
      body: { current_password, new_password },
    });
    if (!res.ok) {
      if (changePasswordError) {
        changePasswordError.textContent = res.data?.error || "Gagal mengganti password.";
        changePasswordError.hidden = false;
      }
      return;
    }
    if (res.data?.user) {
      currentUser = res.data.user;
      syncAccountUi();
    }
    changePasswordDialog?.close("saved");
    showToast("Password berhasil diperbarui.");
  } finally {
    cpSubmitBtn.disabled = false;
    cpSubmitBtn.removeAttribute("aria-busy");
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
  const next = window.location.hash.replace("#", "") || firstAllowedView() || "overview";
  if (next !== currentView) void navigate(next);
});

document.getElementById("btnRefreshAll")?.addEventListener("click", async (e) => {
  if (!authenticated) return;
  const btn = e.currentTarget;
  btn.disabled = true;
  btn.setAttribute("aria-busy", "true");
  try {
    await refreshSessionUser();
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
    enterApp(sessionRes.data?.user || null);
    return;
  }
  if (!sessionRes.data?.authConfigured) {
    showLoginGate("ADMIN_PASSWORD atau DATABASE_URL belum diatur di environment server.", { unconfigured: true });
    return;
  }
  showLoginGate();
}

hydrateIcons();
installDialogBehavior();
void boot();
