/* Populate dynamic institute contact/grievance details on /privacy and /terms (CSP-safe external module). */
import { apiFetch } from "/static/js/common.js";

async function initLegal() {
  try {
    const data = await apiFetch("/api/public/overview");
    const inst = data.institute || {};
    const setAll = (selector, text) => {
      if (!text) return;
      document.querySelectorAll(selector).forEach((el) => {
        el.textContent = text;
      });
    };
    setAll(".js-inst-name", inst.name || "Student Mission 2.0");
    setAll(".js-inst-email", inst.email || "admissions@studentmission.in");
    setAll(".js-inst-phone", inst.phone || "+91 98000 00001");
    setAll(".js-inst-address", inst.address || "2nd Floor, Mission Knowledge Tower, Main Market Road");
    document.querySelectorAll(".js-inst-mailto").forEach((el) => {
      if (inst.email) el.setAttribute("href", `mailto:${inst.email}`);
    });
  } catch {
    // Keep sensible static fallback text if API is unavailable
  }
}

initLegal();
