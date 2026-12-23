import { apiFetch, escapeHtml, formatDate } from "/static/js/common.js";

let countdownTimer = null;

function startCountdown(isoDate) {
  if (countdownTimer) clearInterval(countdownTimer);
  const targetMs = new Date(isoDate).getTime();
  const update = () => {
    const diff = Math.max(0, targetMs - Date.now());
    const d = Math.floor(diff / (1000 * 60 * 60 * 24));
    const h = Math.floor((diff / (1000 * 60 * 60)) % 24);
    const m = Math.floor((diff / (1000 * 60)) % 60);
    const s = Math.floor((diff / 1000) % 60);
    document.getElementById("cd-days").textContent = String(d).padStart(2, "0");
    document.getElementById("cd-hours").textContent = String(h).padStart(2, "0");
    document.getElementById("cd-mins").textContent = String(m).padStart(2, "0");
    document.getElementById("cd-secs").textContent = String(s).padStart(2, "0");
  };
  update();
  countdownTimer = setInterval(update, 1000);
}

async function init() {
  try {
    const data = await apiFetch("/api/public/scholarship");
    const c = data.campaign;
    const inst = data.institute || {};
    if (inst.phone) {
      document.getElementById("sch-footer-contact").textContent = `${inst.institute_name || "Student Mission 2.0"} • Helpline: ${inst.phone}`;
    }
    if (!c) return;

    document.getElementById("sch-badge").textContent = c.badge_text || "OPEN SCHOLARSHIP TEST";
    document.getElementById("sch-title").textContent = c.title || "Mega Scholarship Test";
    document.getElementById("sch-subtitle").textContent = c.subtitle || "";
    document.getElementById("sch-meta").textContent = `Exam Date: ${formatDate(c.exam_date_iso)} • Duration: ${c.duration_minutes} Minutes • ${c.mode}`;
    document.getElementById("sch-closed-banner").classList.toggle("hidden", Boolean(c.is_active));

    const syl = Array.isArray(c.syllabus_items) ? c.syllabus_items : [];
    document.getElementById("sch-syllabus").innerHTML = syl
      .map((item) => `<li style="background:#f8fafc;border:1px solid var(--border);border-radius:8px;padding:0.65rem 0.85rem;">✓ ${escapeHtml(item)}</li>`)
      .join("");

    const prz = Array.isArray(c.prizes) ? c.prizes : [];
    document.getElementById("sch-prizes").innerHTML = prz
      .map((item) => `<li style="background:#fffbeb;border:1px solid #fde68a;border-radius:8px;padding:0.65rem 0.85rem;">★ ${escapeHtml(item)}</li>`)
      .join("");

    const hintEl = document.getElementById("sch-coupon-hint");
    hintEl.textContent = c.reward_coupon_hint || "";
    hintEl.classList.toggle("hidden", !c.reward_coupon_hint);
    document.getElementById("sch-reg-note").textContent = c.registration_note || "";

    const shareUrl = `${window.location.origin}/scholarship`;
    const waMsg = encodeURIComponent(
      `Register FREE for ${c.title} by ${inst.institute_name || "Student Mission 2.0"}!\n` +
      `Date: ${formatDate(c.exam_date_iso)} (${c.duration_minutes} min)\n` +
      `Win up to 100% Mock Test Scholarships & Verified Certificates!\n` +
      `Link: ${shareUrl}`
    );
    document.getElementById("sch-wa-share").href = `https://wa.me/?text=${waMsg}`;

    if (c.exam_date_iso) startCountdown(c.exam_date_iso);
  } catch {
    document.getElementById("sch-subtitle").textContent = "Unable to load scholarship details right now. Please refresh.";
  }
}

init();
