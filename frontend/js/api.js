/** Helper API, format tanggal WIB, sanitasi HTML, dan utilitas browser. */

const WIB = new Intl.DateTimeFormat("id-ID", {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: "Asia/Jakarta",
});

export function formatWib(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : `${WIB.format(d)} WIB`;
}

export function escapeHtml(raw) {
  return String(raw ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function safeUrl(raw) {
  if (typeof raw !== "string") return "";
  const trimmed = raw.trim();
  if (!trimmed) return "";
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === "https:" || parsed.protocol === "http:" ? parsed.href : "";
  } catch {
    return "";
  }
}

let onUnauthorized = null;

export function setUnauthorizedHandler(fn) {
  onUnauthorized = fn;
}

const DEFAULT_TIMEOUT_MS = 45000;

export async function apiJson(path, options = {}) {
  const { method = "GET", body, timeoutMs = DEFAULT_TIMEOUT_MS } = options;
  const init = {
    method,
    credentials: "same-origin",
    headers: {},
    signal: AbortSignal.timeout(timeoutMs),
  };
  if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch (err) {
    const timedOut = err?.name === "TimeoutError" || err?.name === "AbortError";
    return {
      ok: false,
      status: 0,
      data: {
        error: timedOut
          ? `Server tidak merespons dalam ${Math.round(timeoutMs / 1000)} detik. Coba lagi.`
          : "Tidak bisa menghubungi server. Periksa koneksi lalu coba lagi.",
        networkError: true,
      },
    };
  }
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && data?.authRequired && typeof onUnauthorized === "function") {
    onUnauthorized(data.error || "Sesi login berakhir. Silakan masuk kembali.");
  }
  return { ok: res.ok, status: res.status, data };
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.top = "-1000px";
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    return ok;
  }
}
