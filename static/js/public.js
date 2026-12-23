import { apiFetch, escapeHtml, formatDate, showToast } from "/static/js/common.js";
import { getTurnstileToken, isTurnstileActive, renderTurnstile, resetTurnstile } from "/static/js/turnstile.js";

let allCourses = [];
let whatsappNumber = "919800000001";

function renderCourses(category = "All") {
  const grid = document.getElementById("courses-grid");
  const filtered = category === "All" ? allCourses : allCourses.filter((c) => c.category === category);
  if (!filtered.length) {
    grid.innerHTML = `<div class="card"><p style="color:var(--muted);">No batches listed in this category yet.</p></div>`;
    return;
  }
  grid.innerHTML = filtered
    .map(
      (c) => `
      <article class="card">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:0.5rem;">
          <span class="badge badge-indigo">${escapeHtml(c.category)}</span>
          ${c.badge ? `<span class="badge badge-amber">${escapeHtml(c.badge)}</span>` : ""}
        </div>
        <h3>${escapeHtml(c.title)}</h3>
        <p style="font-size:0.88rem;color:var(--muted);">
          <strong>For:</strong> ${escapeHtml(c.target_audience)}<br/>
          <strong>Duration:</strong> ${escapeHtml(c.duration)} &bull; <strong>Mode:</strong> ${escapeHtml(c.mode)}<br/>
          <strong>Timing:</strong> ${escapeHtml(c.timing)}
        </p>
        <ul class="check-list">
          ${(c.highlights || []).map((h) => `<li>${escapeHtml(h)}</li>`).join("")}
        </ul>
        <div style="margin-top:auto;padding-top:0.5rem;">
          <button class="btn btn-primary btn-sm enquire-btn" data-course="${escapeHtml(c.title)}">Enquire for Batch</button>
        </div>
      </article>
    `
    )
    .join("");

  grid.querySelectorAll(".enquire-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const sel = document.getElementById("enq-program");
      const courseTitle = btn.getAttribute("data-course");
      if (sel && courseTitle) {
        const match = Array.from(sel.options).find((o) => o.value === courseTitle);
        if (match) sel.value = courseTitle;
      }
      document.getElementById("enquiry")?.scrollIntoView({ behavior: "smooth" });
    });
  });
}

function renderPublicNotices(notices) {
  const box = document.getElementById("public-notices");
  if (!notices || !notices.length) {
    box.innerHTML = `<div class="notice-preview-item"><strong>No public notices right now.</strong></div>`;
    return;
  }
  box.innerHTML = notices
    .slice(0, 3)
    .map(
      (n) => `
      <div class="notice-preview-item">
        <div style="display:flex;justify-content:space-between;gap:0.5rem;align-items:center;margin-bottom:0.2rem;">
          <strong>${escapeHtml(n.title)}</strong>
          ${n.priority === "urgent" ? `<span class="badge badge-red">Urgent</span>` : ""}
        </div>
        <p>${escapeHtml(n.body)}</p>
        <small style="color:#94a3b8;font-size:0.75rem;">${escapeHtml(formatDate(n.created_at))}</small>
      </div>
    `
    )
    .join("");
}

function renderCourseTabsAndEnquiryOptions(courses) {
  const tabsEl = document.getElementById("course-tabs");
  const categories = ["All", ...new Set(courses.map((c) => c.category).filter(Boolean))];
  if (tabsEl) {
    tabsEl.innerHTML = categories
      .map(
        (cat, idx) =>
          `<button class="tab-btn ${idx === 0 ? "active" : ""}" data-category="${escapeHtml(cat)}">${
            cat === "All" ? "All Batches" : escapeHtml(cat)
          }</button>`
      )
      .join("");
    tabsEl.querySelectorAll(".tab-btn").forEach((tab) => {
      tab.addEventListener("click", () => {
        tabsEl.querySelectorAll(".tab-btn").forEach((t) => t.classList.remove("active"));
        tab.classList.add("active");
        renderCourses(tab.getAttribute("data-category") || "All");
      });
    });
  }

  const sel = document.getElementById("enq-program");
  if (sel && courses.length) {
    sel.innerHTML = courses
      .map((c) => `<option value="${escapeHtml(c.title)}">${escapeHtml(c.title)} (${escapeHtml(c.timing)})</option>`)
      .join("");
  }
}

function renderTeacherBio(t) {
  const box = document.getElementById("teacher-bio-card");
  if (!box || !t) return;
  const initials = (t.name || "SM")
    .split(/\s+/)
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase() || "")
    .join("");
  const avatarHtml = t.has_photo
    ? `<img src="/api/public/teacher-photo?t=${Date.now()}" alt="${escapeHtml(t.name)}" style="width:128px;height:128px;border-radius:18px;object-fit:cover;border:3px solid var(--amber);flex-shrink:0;" />`
    : `<div style="width:128px;height:128px;border-radius:18px;background:linear-gradient(135deg,var(--indigo),var(--navy));color:var(--amber);display:grid;place-items:center;font-family:'Outfit',sans-serif;font-size:2.4rem;font-weight:800;flex-shrink:0;border:3px solid var(--amber);">${escapeHtml(initials)}</div>`;

  const achievements = Array.isArray(t.achievements) ? t.achievements : [];
  box.innerHTML = `
    <div class="teacher-bio-wrap" style="display:flex;flex-wrap:wrap;gap:1.5rem;align-items:flex-start;">
      ${avatarHtml}
      <div style="flex:1 1 240px;min-width:0;display:grid;gap:0.75rem;">
        <div>
          <span class="badge badge-amber">${escapeHtml(t.title)}</span>
          <h3 style="font-size:1.65rem;margin-top:0.35rem;">${escapeHtml(t.name)}</h3>
          <p style="color:var(--indigo);font-weight:600;font-size:0.94rem;">
            ${escapeHtml(t.qualification)}${t.qualification && t.experience ? " &bull; " : ""}${escapeHtml(t.experience)}
          </p>
        </div>
        <p style="color:var(--muted);white-space:pre-line;">${escapeHtml(t.bio)}</p>
        ${
          achievements.length
            ? `<div>
                 <strong style="font-size:0.86rem;text-transform:uppercase;color:var(--navy);letter-spacing:0.03em;">Key Achievements</strong>
                 <ul class="check-list" style="margin-top:0.45rem;grid-template-columns:repeat(auto-fit,minmax(min(220px,100%),1fr));gap:0.5rem 1.25rem;">
                   ${achievements.map((a) => `<li>${escapeHtml(a)}</li>`).join("")}
                 </ul>
               </div>`
            : ""
        }
      </div>
    </div>
  `;
}

function renderMentors(mentors) {
  const section = document.getElementById("faculty");
  const grid = document.getElementById("faculty-grid");
  if (!grid) return;
  if (!mentors || !mentors.length) {
    section?.classList.add("hidden");
    return;
  }
  section?.classList.remove("hidden");
  grid.innerHTML = mentors
    .map(
      (m, idx) => `
      <article class="card">
        <span class="badge ${idx % 3 === 0 ? "badge-indigo" : idx % 3 === 1 ? "badge-amber" : "badge-green"}">${escapeHtml(m.role_badge)}</span>
        <h3>${escapeHtml(m.name)}</h3>
        <p style="color:var(--muted);"><strong>${escapeHtml(m.qualification)}</strong></p>
        <p style="color:var(--muted);font-size:0.92rem;">${escapeHtml(m.bio)}</p>
      </article>
    `
    )
    .join("");
}

function renderTrackRecords(records) {
  const section = document.getElementById("results");
  const grid = document.getElementById("results-grid");
  if (!grid) return;
  if (!records || !records.length) {
    section?.classList.add("hidden");
    return;
  }
  section?.classList.remove("hidden");
  grid.innerHTML = records
    .map(
      (r, idx) => `
      <article class="card">
        <span class="badge ${idx % 3 === 0 ? "badge-green" : idx % 3 === 1 ? "badge-amber" : "badge-indigo"}">${escapeHtml(r.badge)}</span>
        <h3>${escapeHtml(r.title_name)}</h3>
        <p style="color:var(--muted);font-size:0.92rem;">&ldquo;${escapeHtml(r.description)}&rdquo;</p>
      </article>
    `
    )
    .join("");
}

async function init() {
  // Mobile nav toggle (close automatically after tapping any nav link)
  const toggleBtn = document.getElementById("mobile-toggle");
  const navLinks = document.getElementById("nav-links");
  toggleBtn?.addEventListener("click", () => navLinks?.classList.toggle("open"));
  navLinks?.querySelectorAll("a").forEach((link) => {
    link.addEventListener("click", () => navLinks.classList.remove("open"));
  });

  // FAQ accordion
  document.querySelectorAll(".faq-q").forEach((btn) => {
    btn.addEventListener("click", () => {
      btn.parentElement?.classList.toggle("open");
    });
  });

  // Load live data
  try {
    const data = await apiFetch("/api/public/overview");
    allCourses = data.courses || [];
    renderCourseTabsAndEnquiryOptions(allCourses);
    renderCourses("All");
    renderPublicNotices(data.public_notices || []);
    renderTeacherBio(data.teacher_profile);
    renderMentors(data.mentors || []);
    renderTrackRecords(data.track_records || []);

    if (data.institute) {
      whatsappNumber = String(data.institute.whatsapp || whatsappNumber).replace(/\D/g, "") || "919800000001";
      if (data.institute.announcement_text) {
        const ann = document.getElementById("announcement-text");
        if (ann) ann.textContent = data.institute.announcement_text;
      }
      document.getElementById("contact-address").textContent = data.institute.address;
      document.getElementById("contact-timings").textContent = data.institute.timings;
      document.getElementById("contact-phone").textContent = `${data.institute.phone} | ${data.institute.email}`;
      document.getElementById("wa-float").href = `https://wa.me/${whatsappNumber}?text=${encodeURIComponent(
        "Hello Student Mission 2.0, I want details about batches and demo classes."
      )}`;
    }
    if (data.stats) {
      document.getElementById("stat-students").textContent = `${data.stats.students}+`;
      document.getElementById("stat-quizzes").textContent = `${data.stats.quizzes}+`;
      document.getElementById("stat-mocks").textContent = `${data.stats.mock_tests}+`;
    }
  } catch (err) {
    showToast(err.message, "error");
  }

  // Render Turnstile on Demo/Admission Enquiry form
  renderTurnstile("ts-enquiry", "enquiry");

  // Enquiry submission
  const form = document.getElementById("enquiry-form");
  form?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = document.getElementById("enq-name").value.trim();
    const phone = document.getElementById("enq-phone").value.trim();
    const target_program = document.getElementById("enq-program").value;
    const mode = document.getElementById("enq-mode").value;
    const message = document.getElementById("enq-msg").value.trim();

    if (phone.replace(/\D/g, "").length < 10) {
      showToast("Please enter a valid 10-digit phone number.", "error");
      return;
    }

    const tsActive = await isTurnstileActive();
    const tsToken = getTurnstileToken("ts-enquiry");
    if (tsActive && !tsToken) {
      showToast("Please complete the Cloudflare verification check.", "error");
      return;
    }

    try {
      const res = await apiFetch("/api/public/enquiries", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, phone, target_program, mode, message, "cf-turnstile-response": tsToken }),
      });
      const box = document.getElementById("enq-success");
      const text = document.getElementById("enq-success-text");
      const waLink = document.getElementById("enq-wa-link");
      text.textContent = res.message;
      const waMsg = `Hello Student Mission 2.0, I am ${name} (${phone}). I enquired for ${target_program} (${mode} mode). ${message}`;
      waLink.href = `https://wa.me/${whatsappNumber}?text=${encodeURIComponent(waMsg)}`;
      box.classList.remove("hidden");
      form.reset();
      showToast("Enquiry saved!", "success");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      resetTurnstile("ts-enquiry");
    }
  });
}

init();
