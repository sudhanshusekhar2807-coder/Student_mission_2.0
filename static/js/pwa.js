/* CSP-safe PWA registration and install prompt handler */
let deferredInstallPrompt = null;

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  });
}

window.addEventListener("beforeinstallprompt", (event) => {
  event.preventDefault();
  deferredInstallPrompt = event;
  document.querySelectorAll(".pwa-install-btn").forEach((btn) => {
    btn.classList.remove("hidden");
  });
});

window.addEventListener("appinstalled", () => {
  deferredInstallPrompt = null;
  document.querySelectorAll(".pwa-install-btn").forEach((btn) => {
    btn.classList.add("hidden");
  });
});

document.addEventListener("click", async (event) => {
  const btn = event.target.closest?.(".pwa-install-btn");
  if (!btn || !deferredInstallPrompt) return;
  deferredInstallPrompt.prompt();
  try {
    await deferredInstallPrompt.userChoice;
  } catch {
    // Ignore cancel
  }
  deferredInstallPrompt = null;
  document.querySelectorAll(".pwa-install-btn").forEach((b) => b.classList.add("hidden"));
});
