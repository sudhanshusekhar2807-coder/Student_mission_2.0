/* Explicit Cloudflare Turnstile helper (CSP-safe external module with per-surface reset). */
import { apiFetch } from "/static/js/common.js";

let configPromise = null;
let scriptPromise = null;
const widgetIds = new Map();

async function getConfig() {
  if (!configPromise) {
    configPromise = apiFetch("/api/auth/config").catch(() => ({
      turnstile_enabled: false,
      turnstile_sitekey: "",
    }));
  }
  return configPromise;
}

function loadTurnstileScript() {
  if (window.turnstile) return Promise.resolve();
  if (scriptPromise) return scriptPromise;
  scriptPromise = new Promise((resolve, reject) => {
    const existing = document.querySelector('script[src*="challenges.cloudflare.com/turnstile/v0/api.js"]');
    if (existing) {
      existing.addEventListener("load", () => resolve());
      existing.addEventListener("error", () => reject(new Error("Turnstile script failed to load")));
      return;
    }
    const script = document.createElement("script");
    script.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
    script.async = true;
    script.defer = true;
    script.onload = () => resolve();
    script.onerror = () => reject(new Error("Turnstile script failed to load"));
    document.head.appendChild(script);
  });
  return scriptPromise;
}

export async function isTurnstileActive() {
  const cfg = await getConfig();
  return Boolean(cfg.turnstile_enabled && cfg.turnstile_sitekey);
}

export async function renderTurnstile(containerId, action) {
  const el = document.getElementById(containerId);
  if (!el) return null;
  const cfg = await getConfig();
  if (!cfg.turnstile_enabled || !cfg.turnstile_sitekey) return null;
  if (widgetIds.has(containerId)) return widgetIds.get(containerId);

  try {
    await loadTurnstileScript();
    if (!window.turnstile) return null;
    const id = window.turnstile.render(el, {
      sitekey: cfg.turnstile_sitekey,
      action,
      theme: "light",
    });
    widgetIds.set(containerId, id);
    return id;
  } catch {
    return null;
  }
}

export function getTurnstileToken(containerId) {
  const id = widgetIds.get(containerId);
  if (id === undefined || !window.turnstile) return "";
  try {
    return window.turnstile.getResponse(id) || "";
  } catch {
    return "";
  }
}

export function resetTurnstile(containerId) {
  const id = widgetIds.get(containerId);
  if (id === undefined || !window.turnstile) return;
  try {
    window.turnstile.reset(id);
  } catch {
    // Ignore reset errors if container is hidden or detached
  }
}
