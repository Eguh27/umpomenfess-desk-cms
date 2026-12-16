/** View Manajemen User & Role (RBAC Dinamis). */
import { apiJson, escapeHtml, formatWib } from "../api.js";
import { icon } from "../icons.js";
import { bindTablist, openConfirmDialog, showToast } from "../ui.js";
import { errorBanner, loadingState, setButtonBusy } from "./shared.js";

function groupPermissions(catalog) {
  const map = new Map();
  for (const item of catalog) {
    if (!map.has(item.group)) map.set(item.group, []);
    map.get(item.group).push(item);
  }
  return Array.from(map.entries());
}

function renderPermissionCheckboxes(groups, selectedSet, { lockedKeys = new Set(), prefix = "perm" } = {}) {
  return `
    <div class="perm-groups">
      ${groups.map(([groupName, items]) => `
        <div class="perm-group">
          <div class="perm-group-title">${escapeHtml(groupName)}</div>
          ${items.map((p) => {
            const checked = selectedSet.has(p.key);
            const locked = lockedKeys.has(p.key);
            const id = `${prefix}-${p.key.replace(/[^a-z0-9]/gi, "_")}`;
            return `
              <label class="perm-check" for="${id}">
                <input
                  id="${id}"
                  type="checkbox"
                  name="perm"
                  value="${escapeHtml(p.key)}"
                  ${checked ? "checked" : ""}
                  ${locked ? "disabled" : ""}
                />
                <span class="perm-check-label">
                  <strong>${escapeHtml(p.label)}${locked ? " (Terkunci)" : ""}</strong>
                  <code>${escapeHtml(p.key)}</code>
                </span>
              </label>
            `;
          }).join("")}
        </div>
      `).join("")}
    </div>
  `;
}

function collectSelectedPerms(container, lockedKeys = new Set()) {
  const perms = new Set(lockedKeys);
  container.querySelectorAll('input[name="perm"]:checked').forEach((el) => {
    perms.add(el.value);
  });
  return Array.from(perms);
}

export async function renderAdminRbac(root, ctx, activeTab = null) {
  const canUsers = ctx.can("users:manage");
  const canRoles = ctx.can("roles:manage");
  if (!canUsers && !canRoles) {
    root.innerHTML = errorBanner("Anda tidak memiliki izin untuk mengelola pengguna atau role.");
    return;
  }

  root.innerHTML = loadingState("Memuat data pengguna, role, dan katalog hak akses…");

  const calls = [
    apiJson("/api/admin/permissions"),
    apiJson("/api/admin/roles"),
    canUsers ? apiJson("/api/admin/users") : Promise.resolve({ ok: true, data: { users: [] } }),
  ];
  const [permRes, rolesRes, usersRes] = await Promise.all(calls);
  if (!permRes.ok || !rolesRes.ok || (canUsers && !usersRes.ok)) {
    const err = permRes.data?.error || rolesRes.data?.error || usersRes.data?.error || "Gagal memuat data RBAC.";
    root.innerHTML = errorBanner(err);
    return;
  }

  const catalog = permRes.data.permissions || [];
  const superAdminLocked = new Set(permRes.data.superAdminLocked || []);
  const roles = rolesRes.data.roles || [];
  const users = usersRes.data.users || [];
  const groups = groupPermissions(catalog);
  const currentUser = ctx.getUser();

  let tab = activeTab;
  if (tab === "roles" && !canRoles) tab = "users";
  if (tab === "users" && !canUsers) tab = "roles";
  if (!tab) tab = canUsers ? "users" : "roles";

  root.innerHTML = `
    <div id="adminTablist" class="tablist" role="tablist" aria-label="Administrasi RBAC">
      ${canUsers ? `<button type="button" role="tab" id="adm-tab-users" aria-selected="${tab === "users"}" tabindex="${tab === "users" ? 0 : -1}" class="tab-btn" data-tab="users">Pengguna (${users.length})</button>` : ""}
      ${canRoles ? `<button type="button" role="tab" id="adm-tab-roles" aria-selected="${tab === "roles"}" tabindex="${tab === "roles" ? 0 : -1}" class="tab-btn" data-tab="roles">Role &amp; Hak Akses (${roles.length})</button>` : ""}
    </div>

    ${canUsers ? `
      <div id="adm-panel-users" role="tabpanel" aria-labelledby="adm-tab-users" class="tabpanel stack" ${tab === "users" ? 'tabindex="0"' : "hidden"}>
        <section class="surface stack">
          <div class="section-head">
            <div>
              <h2 class="section-title">Tambah Pengguna Baru</h2>
              <p class="section-desc">Pengguna baru akan diminta (banner non-blocking) mengganti password setelah login pertama.</p>
            </div>
          </div>
          <form id="createUserForm" class="stack">
            <div class="form-grid">
              <div class="field">
                <label class="field-label" for="newUsername">Username</label>
                <input id="newUsername" class="input" type="text" placeholder="mis. operator1@umpomenfess" autocomplete="off" required />
              </div>
              <div class="field">
                <label class="field-label" for="newDisplayName">Nama tampilan</label>
                <input id="newDisplayName" class="input" type="text" placeholder="mis. Admin Shift Pagi" />
              </div>
              <div class="field">
                <label class="field-label" for="newUserRole">Role</label>
                <select id="newUserRole" class="select" required>
                  ${roles.map((r) => `<option value="${r.id}" ${r.slug === "operator" ? "selected" : ""}>${escapeHtml(r.name)} (${escapeHtml(r.slug)})</option>`).join("")}
                </select>
              </div>
              <div class="field">
                <label class="field-label" for="newUserPassword">Password awal (min. 8 karakter)</label>
                <input id="newUserPassword" class="input" type="password" minlength="8" autocomplete="new-password" required />
              </div>
            </div>
            <div id="createUserError" class="banner is-error" role="alert" hidden></div>
            <div>
              <button type="submit" class="btn btn-primary" id="btnCreateUser">${icon("plus")}Buat Pengguna</button>
            </div>
          </form>
        </section>

        <section class="surface stack">
          <div class="section-head">
            <div>
              <h2 class="section-title">Daftar Pengguna</h2>
              <p class="section-desc">Nonaktifkan akun untuk mencabut sesi seketika sambil menjaga riwayat audit tetap utuh.</p>
            </div>
          </div>
          <div class="table-wrap">
            <table class="cap-table">
              <thead>
                <tr>
                  <th scope="col">Pengguna</th>
                  <th scope="col">Role</th>
                  <th scope="col">Status</th>
                  <th scope="col">Login Terakhir</th>
                  <th scope="col">Aksi</th>
                </tr>
              </thead>
              <tbody>
                ${users.map((u) => {
                  const isSelf = currentUser && currentUser.source === "db" && currentUser.id === u.id;
                  return `
                    <tr data-user-row="${u.id}">
                      <td>
                        <strong>${escapeHtml(u.displayName || u.username)}</strong>${isSelf ? ' <span class="badge-chip">Anda</span>' : ""}
                        <div><code>${escapeHtml(u.username)}</code></div>
                      </td>
                      <td>
                        <div class="action-row">
                          <select class="select" data-user-role="${u.id}" aria-label="Role untuk ${escapeHtml(u.username)}">
                            ${roles.map((r) => `<option value="${r.id}" ${r.id === u.roleId ? "selected" : ""}>${escapeHtml(r.name)}</option>`).join("")}
                          </select>
                          <button type="button" class="btn-ghost btn-xs" data-save-user-role="${u.id}">${icon("check")}Simpan</button>
                        </div>
                      </td>
                      <td>
                        <div class="action-row">
                          <span class="badge-chip ${u.isActive ? "is-ok" : "is-danger"}">${u.isActive ? "Aktif" : "Nonaktif"}</span>
                          ${u.mustChangePassword ? '<span class="badge-chip is-warn">Perlu ganti password</span>' : ""}
                        </div>
                      </td>
                      <td><span class="meta-text">${escapeHtml(formatWib(u.lastLoginAt))}</span></td>
                      <td>
                        <div class="action-row">
                          <button type="button" class="btn-ghost btn-xs" data-reset-pass="${u.id}" data-username="${escapeHtml(u.username)}">${icon("key")}Reset Password</button>
                          <button
                            type="button"
                            class="btn-ghost btn-xs ${u.isActive ? "is-danger" : ""}"
                            data-toggle-active="${u.id}"
                            data-next-active="${u.isActive ? "0" : "1"}"
                            data-username="${escapeHtml(u.username)}"
                            ${isSelf && u.isActive ? "disabled" : ""}
                          >${u.isActive ? "Nonaktifkan" : "Aktifkan"}</button>
                        </div>
                      </td>
                    </tr>
                  `;
                }).join("")}
              </tbody>
            </table>
          </div>
        </section>
      </div>
    ` : ""}

    ${canRoles ? `
      <div id="adm-panel-roles" role="tabpanel" aria-labelledby="adm-tab-roles" class="tabpanel stack" ${tab === "roles" ? 'tabindex="0"' : "hidden"}>
        <section class="surface stack">
          <div class="section-head">
            <div>
              <h2 class="section-title">Buat Role Baru</h2>
              <p class="section-desc">Pilih kombinasi hak akses untuk role kustom baru. Perubahan permission langsung berlaku pada request berikutnya.</p>
            </div>
          </div>
          <form id="createRoleForm" class="stack">
            <div class="form-grid">
              <div class="field">
                <label class="field-label" for="newRoleSlug">Slug role</label>
                <input id="newRoleSlug" class="input" type="text" placeholder="mis. moderator_gambar" required />
              </div>
              <div class="field">
                <label class="field-label" for="newRoleName">Nama role</label>
                <input id="newRoleName" class="input" type="text" placeholder="mis. Moderator Gambar" required />
              </div>
              <div class="field">
                <label class="field-label" for="newRoleDesc">Deskripsi singkat</label>
                <input id="newRoleDesc" class="input" type="text" placeholder="Opsional" />
              </div>
            </div>
            ${renderPermissionCheckboxes(groups, new Set(["overview:read"]), { prefix: "newrole" })}
            <div id="createRoleError" class="banner is-error" role="alert" hidden></div>
            <div>
              <button type="submit" class="btn btn-primary" id="btnCreateRole">${icon("plus")}Simpan Role Baru</button>
            </div>
          </form>
        </section>

        <section class="stack">
          ${roles.map((r) => {
            const locked = r.slug === "super_admin" ? superAdminLocked : new Set();
            return `
              <article class="role-card" data-role-card="${r.id}" data-role-slug="${escapeHtml(r.slug)}">
                <div class="section-head">
                  <div>
                    <h3 class="section-title">
                      ${escapeHtml(r.name)}
                      <code>${escapeHtml(r.slug)}</code>
                      ${r.isSystem ? '<span class="badge-chip">Sistem</span>' : '<span class="badge-chip is-ok">Kustom</span>'}
                      <span class="badge-chip">${r.userCount} pengguna</span>
                    </h3>
                    <p class="section-desc">${escapeHtml(r.description || "Tanpa deskripsi.")}</p>
                  </div>
                  <div class="action-row">
                    <button type="button" class="btn btn-primary btn-sm" data-save-role="${r.id}">${icon("check")}Simpan Hak Akses</button>
                    ${!r.isSystem ? `<button type="button" class="btn-ghost btn-sm is-danger" data-delete-role="${r.id}" data-role-name="${escapeHtml(r.name)}">${icon("trash")}Hapus Role</button>` : ""}
                  </div>
                </div>
                <div class="form-grid">
                  <div class="field">
                    <label class="field-label" for="role-name-${r.id}">Nama role</label>
                    <input id="role-name-${r.id}" class="input" type="text" data-role-name-input value="${escapeHtml(r.name)}" />
                  </div>
                  <div class="field">
                    <label class="field-label" for="role-desc-${r.id}">Deskripsi</label>
                    <input id="role-desc-${r.id}" class="input" type="text" data-role-desc-input value="${escapeHtml(r.description)}" />
                  </div>
                </div>
                ${renderPermissionCheckboxes(groups, new Set(r.permissions || []), { lockedKeys: locked, prefix: `role-${r.id}` })}
              </article>
            `;
          }).join("")}
        </section>
      </div>
    ` : ""}
  `;

  const tablist = root.querySelector("#adminTablist");
  if (tablist && canUsers && canRoles) {
    const panels = {
      users: root.querySelector("#adm-panel-users"),
      roles: root.querySelector("#adm-panel-roles"),
    };
    bindTablist(tablist, (nextTab) => {
      tab = nextTab;
      Object.entries(panels).forEach(([key, el]) => {
        if (!el) return;
        const active = key === nextTab;
        el.hidden = !active;
        if (active) el.tabIndex = 0;
        else el.removeAttribute("tabindex");
      });
    });
  }

  // Create user
  root.querySelector("#createUserForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = root.querySelector("#btnCreateUser");
    const errEl = root.querySelector("#createUserError");
    if (errEl) { errEl.textContent = ""; errEl.hidden = true; }
    setButtonBusy(btn, true);
    try {
      const res = await apiJson("/api/admin/users", {
        method: "POST",
        body: {
          username: root.querySelector("#newUsername").value.trim(),
          display_name: root.querySelector("#newDisplayName").value.trim(),
          role_id: Number(root.querySelector("#newUserRole").value),
          password: root.querySelector("#newUserPassword").value,
        },
      });
      if (!res.ok) {
        if (errEl) { errEl.textContent = res.data?.error || "Gagal membuat pengguna."; errEl.hidden = false; }
        return;
      }
      showToast(`Pengguna ${res.data.user.username} berhasil dibuat.`);
      await renderAdminRbac(root, ctx, "users");
    } finally {
      setButtonBusy(btn, false);
    }
  });

  // Update user role
  root.querySelectorAll("[data-save-user-role]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const uid = Number(btn.dataset.saveUserRole);
      const select = root.querySelector(`[data-user-role="${uid}"]`);
      if (!select) return;
      setButtonBusy(btn, true);
      try {
        const res = await apiJson(`/api/admin/users/${uid}`, {
          method: "PATCH",
          body: { role_id: Number(select.value) },
        });
        if (!res.ok) {
          showToast(res.data?.error || "Gagal mengubah role pengguna.", { error: true });
          return;
        }
        showToast(`Role ${res.data.user.username} diperbarui ke ${res.data.user.roleName}.`);
        await ctx.refreshSessionUser();
        await renderAdminRbac(root, ctx, "users");
      } finally {
        setButtonBusy(btn, false);
      }
    });
  });

  // Toggle user active
  root.querySelectorAll("[data-toggle-active]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const uid = Number(btn.dataset.toggleActive);
      const nextActive = btn.dataset.nextActive === "1";
      const uname = btn.dataset.username;
      const confirmed = await openConfirmDialog({
        title: nextActive ? `Aktifkan ${uname}?` : `Nonaktifkan ${uname}?`,
        description: nextActive
          ? "Akun ini akan dapat login kembali ke Desk CMS."
          : "Sesi aktif akun ini akan langsung dicabut dan akun tidak bisa login sampai diaktifkan lagi.",
        confirmLabel: nextActive ? "Ya, Aktifkan" : "Ya, Nonaktifkan",
      });
      if (!confirmed) return;
      setButtonBusy(btn, true);
      try {
        const res = await apiJson(`/api/admin/users/${uid}`, {
          method: "PATCH",
          body: { is_active: nextActive },
        });
        if (!res.ok) {
          showToast(res.data?.error || "Gagal mengubah status pengguna.", { error: true });
          return;
        }
        showToast(`${uname} kini ${nextActive ? "aktif" : "nonaktif"}.`);
        await renderAdminRbac(root, ctx, "users");
      } finally {
        setButtonBusy(btn, false);
      }
    });
  });

  // Reset user password
  root.querySelectorAll("[data-reset-pass]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const uid = Number(btn.dataset.resetPass);
      const uname = btn.dataset.username;
      const newPassword = window.prompt(`Masukkan password baru untuk ${uname} (minimal 8 karakter):`);
      if (newPassword === null) return;
      if (newPassword.length < 8) {
        showToast("Password baru minimal 8 karakter.", { error: true });
        return;
      }
      setButtonBusy(btn, true);
      try {
        const res = await apiJson(`/api/admin/users/${uid}/reset-password`, {
          method: "POST",
          body: { new_password: newPassword },
        });
        if (!res.ok) {
          showToast(res.data?.error || "Gagal mereset password.", { error: true });
          return;
        }
        showToast(`Password ${uname} berhasil di-reset dan sesi lama dicabut.`);
        await renderAdminRbac(root, ctx, "users");
      } finally {
        setButtonBusy(btn, false);
      }
    });
  });

  // Create role
  root.querySelector("#createRoleForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.currentTarget;
    const btn = root.querySelector("#btnCreateRole");
    const errEl = root.querySelector("#createRoleError");
    if (errEl) { errEl.textContent = ""; errEl.hidden = true; }
    setButtonBusy(btn, true);
    try {
      const res = await apiJson("/api/admin/roles", {
        method: "POST",
        body: {
          slug: root.querySelector("#newRoleSlug").value.trim(),
          name: root.querySelector("#newRoleName").value.trim(),
          description: root.querySelector("#newRoleDesc").value.trim(),
          permissions: collectSelectedPerms(form),
        },
      });
      if (!res.ok) {
        if (errEl) { errEl.textContent = res.data?.error || "Gagal membuat role."; errEl.hidden = false; }
        return;
      }
      showToast(`Role '${res.data.role.name}' berhasil dibuat.`);
      await renderAdminRbac(root, ctx, "roles");
    } finally {
      setButtonBusy(btn, false);
    }
  });

  // Save existing role
  root.querySelectorAll("[data-save-role]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const roleId = Number(btn.dataset.saveRole);
      const card = root.querySelector(`[data-role-card="${roleId}"]`);
      if (!card) return;
      const slug = card.dataset.roleSlug;
      const locked = slug === "super_admin" ? superAdminLocked : new Set();
      setButtonBusy(btn, true);
      try {
        const res = await apiJson(`/api/admin/roles/${roleId}`, {
          method: "PATCH",
          body: {
            name: card.querySelector("[data-role-name-input]").value.trim(),
            description: card.querySelector("[data-role-desc-input]").value.trim(),
            permissions: collectSelectedPerms(card, locked),
          },
        });
        if (!res.ok) {
          showToast(res.data?.error || "Gagal menyimpan hak akses role.", { error: true });
          return;
        }
        showToast(`Hak akses role '${res.data.role.name}' diperbarui.`);
        await ctx.refreshSessionUser();
        await renderAdminRbac(root, ctx, "roles");
      } finally {
        setButtonBusy(btn, false);
      }
    });
  });

  // Delete custom role
  root.querySelectorAll("[data-delete-role]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const roleId = Number(btn.dataset.deleteRole);
      const roleName = btn.dataset.roleName;
      const confirmed = await openConfirmDialog({
        title: `Hapus Role "${roleName}"?`,
        description: "Role kustom ini akan dihapus permanen. Pastikan tidak ada pengguna yang masih memakai role ini.",
        confirmLabel: "Ya, Hapus Role",
      });
      if (!confirmed) return;
      setButtonBusy(btn, true);
      try {
        const res = await apiJson(`/api/admin/roles/${roleId}`, { method: "DELETE" });
        if (!res.ok) {
          showToast(res.data?.error || "Gagal menghapus role.", { error: true });
          return;
        }
        showToast(`Role '${roleName}' dihapus.`);
        await renderAdminRbac(root, ctx, "roles");
      } finally {
        setButtonBusy(btn, false);
      }
    });
  });
}
