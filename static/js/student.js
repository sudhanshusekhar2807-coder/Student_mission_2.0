import { apiFetch, escapeHtml, formatDate, safeHttpUrl, showToast } from "/static/js/common.js";
import { getTurnstileToken, isTurnstileActive, renderTurnstile, resetTurnstile } from "/static/js/turnstile.js";

let dashboardData = null;
let currentTab = "notices";
let activeAttempt = null;
let timerInterval = null;
let remainingSeconds = 0;
let selectedAnswers = {};
let autoSaveCounter = 0;

function showAuth(show) {
  document.getElementById("auth-screen").classList.toggle("hidden", !show);
  document.getElementById("portal-screen").classList.toggle("hidden", show);
}

function switchTab(tabName) {
  currentTab = tabName;
  document.querySelectorAll(".portal-nav button").forEach((btn) => {
    btn.classList.toggle("active", btn.getAttribute("data-tab") === tabName);
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("hidden", panel.id !== `tab-${tabName}`);
  });
}

function stopTimer() {
  if (timerInterval) {
    clearInterval(timerInterval);
    timerInterval = null;
  }
}

function formatCountdown(secs) {
  const s = Math.max(0, Math.floor(secs));
  const mins = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(mins).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
}

function renderNotices(notices) {
  const el = document.getElementById("notices-list");
  document.getElementById("cnt-notices").textContent = notices.length;
  if (!notices.length) {
    el.innerHTML = `<div class="card"><p style="color:var(--muted);">No notices posted for your batch yet.</p></div>`;
    return;
  }
  el.innerHTML = notices
    .map(
      (n) => `
      <article class="card">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:0.5rem;">
          <span class="badge ${n.priority === "urgent" ? "badge-red" : "badge-indigo"}">${n.priority === "urgent" ? "Urgent" : "Notice"}</span>
          <span class="badge badge-slate">${n.target_all ? "All Students" : "Your Batch Group"}</span>
        </div>
        <h3>${escapeHtml(n.title)}</h3>
        <p style="color:var(--muted);white-space:pre-line;">${escapeHtml(n.body)}</p>
        <small style="color:var(--muted);font-size:0.78rem;">Published ${escapeHtml(formatDate(n.created_at))}</small>
      </article>
    `
    )
    .join("");
}

function renderMaterials(materials) {
  const el = document.getElementById("materials-list");
  document.getElementById("cnt-materials").textContent = materials.length;
  if (!materials.length) {
    el.innerHTML = `<div class="card"><p style="color:var(--muted);">No study materials available for your batch yet.</p></div>`;
    return;
  }
  el.innerHTML = materials
    .map(
      (m) => `
      <article class="card">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:0.5rem;">
          <span class="badge badge-indigo">${escapeHtml(m.subject)}</span>
          <span class="badge badge-slate">${m.target_all ? "All Students" : "Group Material"}</span>
        </div>
        <h3>${escapeHtml(m.title)}</h3>
        <p style="color:var(--muted);font-size:0.9rem;">${escapeHtml(m.description || "Study resource shared by faculty.")}</p>
        <div style="display:flex;flex-wrap:wrap;gap:0.5rem;margin-top:auto;">
          ${m.file_path ? `<a href="/api/student/materials/${m.id}/download" class="btn btn-primary btn-sm">Download (${escapeHtml(m.original_filename || "File")})</a>` : ""}
          ${safeHttpUrl(m.external_url) ? `<a href="${escapeHtml(safeHttpUrl(m.external_url))}" target="_blank" rel="noopener noreferrer" class="btn btn-outline btn-sm">Open Resource Link</a>` : ""}
        </div>
      </article>
    `
    )
    .join("");
}

function renderAttemptHistory(attempts) {
  if (!attempts || !attempts.length) return "";
  const finished = attempts.filter((a) => a.status !== "in_progress");
  if (!finished.length) return "";
  return `
    <div style="border-top:1px solid var(--border);padding-top:0.75rem;display:grid;gap:0.4rem;">
      <strong style="font-size:0.82rem;color:var(--muted);">Your Attempts (${finished.length})</strong>
      ${finished
        .slice(0, 4)
        .map(
          (a, i) => `
        <div style="display:flex;justify-content:space-between;align-items:center;font-size:0.82rem;background:#f8fafc;padding:0.4rem 0.65rem;border-radius:8px;">
          <span>#${finished.length - i}: <strong>${a.score}/${a.total_marks}</strong> (${escapeHtml(a.status)})</span>
          <button class="btn btn-outline btn-sm view-attempt-btn" data-attempt-id="${a.id}" style="padding:0.25rem 0.55rem;font-size:0.76rem;">View Solution</button>
        </div>
      `
        )
        .join("")}
    </div>
  `;
}

function renderQuizzes(quizzes) {
  const el = document.getElementById("quizzes-list");
  document.getElementById("cnt-quizzes").textContent = quizzes.length;
  if (!quizzes.length) {
    el.innerHTML = `<div class="card"><p style="color:var(--muted);">No timed quizzes assigned to your group yet.</p></div>`;
    return;
  }
  el.innerHTML = quizzes
    .map(
      (q) => `
      <article class="card">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:0.5rem;flex-wrap:wrap;">
          <span class="badge badge-green">Timed Quiz &bull; ${q.time_limit_minutes} Min</span>
          <span class="badge badge-slate">${q.question_count} Questions</span>
        </div>
        <h3>${escapeHtml(q.title)}</h3>
        <p style="color:var(--muted);font-size:0.9rem;">${escapeHtml(q.description || "")}</p>
        <p style="font-size:0.82rem;color:var(--muted);">
          Negative Marking: <strong>${q.negative_marking > 0 ? `-${q.negative_marking}` : "None"}</strong> &bull;
          Retakes: <strong>${q.allow_retakes ? "Allowed" : "Single Attempt"}</strong>
          ${q.best_score !== null ? ` &bull; Best: <strong>${q.best_score}</strong>` : ""}
        </p>
        <div>
          <button class="btn btn-primary btn-sm start-assessment-btn" data-id="${q.id}" ${q.can_start ? "" : "disabled"}>
            ${q.in_progress_attempt_id ? "Resume Running Quiz" : q.can_start ? "Start Timed Quiz" : q.question_count === 0 ? "Questions Pending" : "Completed"}
          </button>
        </div>
        ${renderAttemptHistory(q.attempts)}
      </article>
    `
    )
    .join("");

  bindAssessmentButtons(el);
}

function renderMockTests(mocks) {
  const el = document.getElementById("mocks-list");
  document.getElementById("cnt-mocks").textContent = mocks.length;
  if (!mocks.length) {
    el.innerHTML = `<div class="card"><p style="color:var(--muted);">No paid mock tests published yet.</p></div>`;
    return;
  }
  el.innerHTML = mocks
    .map((m) => {
      let statusBadge = `<span class="badge badge-amber">Fee: ₹${m.price_inr}</span>`;
      let actionHtml = `<button class="btn btn-amber btn-sm unlock-mock-btn" data-id="${m.id}">Pay ₹${m.price_inr} via QR &amp; Unlock</button>`;

      if (m.payment_status === "pending") {
        statusBadge = `<span class="badge badge-indigo">Pending Admin Approval</span>`;
        actionHtml = `<button class="btn btn-outline btn-sm" disabled>Waiting Approval (UTR: ${escapeHtml(m.utr_number)})</button>`;
      } else if (m.payment_status === "rejected") {
        statusBadge = `<span class="badge badge-red">Payment Rejected</span>`;
        actionHtml = `
          <div>
            ${m.payment_note ? `<p style="font-size:0.82rem;color:var(--rose);margin-bottom:0.45rem;">Admin note: ${escapeHtml(m.payment_note)}</p>` : ""}
            <button class="btn btn-amber btn-sm unlock-mock-btn" data-id="${m.id}">Resubmit Payment Proof (₹${m.price_inr})</button>
          </div>
        `;
      } else if (m.is_unlocked) {
        statusBadge = `<span class="badge badge-green">Approved &bull; Unlimited Access</span>`;
        actionHtml = `
          <button class="btn btn-success btn-sm start-assessment-btn" data-id="${m.id}" ${m.can_start ? "" : "disabled"}>
            ${m.in_progress_attempt_id ? "Resume Mock Test" : m.completed_count > 0 ? "Retake Mock Test (Unlimited)" : "Start Mock Test"}
          </button>
        `;
      }

      return `
        <article class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:0.5rem;flex-wrap:wrap;">
            ${statusBadge}
            <span class="badge badge-slate">${m.time_limit_minutes} Min &bull; ${m.question_count} Qs</span>
          </div>
          <h3>${escapeHtml(m.title)}</h3>
          <p style="color:var(--muted);font-size:0.9rem;">${escapeHtml(m.description || "")}</p>
          <p style="font-size:0.82rem;color:var(--muted);">
            Negative Marking: <strong>${m.negative_marking > 0 ? `-${m.negative_marking}` : "None"}</strong>
            ${m.best_score !== null ? ` &bull; Best Score: <strong>${m.best_score}</strong>` : ""}
          </p>
          <div>${actionHtml}</div>
          ${renderAttemptHistory(m.attempts)}
        </article>
      `;
    })
    .join("");

  bindAssessmentButtons(el);
  el.querySelectorAll(".unlock-mock-btn").forEach((btn) => {
    btn.addEventListener("click", () => openPayModal(Number(btn.getAttribute("data-id"))));
  });
}

function bindAssessmentButtons(container) {
  container.querySelectorAll(".start-assessment-btn").forEach((btn) => {
    btn.addEventListener("click", () => startAssessment(Number(btn.getAttribute("data-id"))));
  });
  container.querySelectorAll(".view-attempt-btn").forEach((btn) => {
    btn.addEventListener("click", () => loadAttempt(Number(btn.getAttribute("data-attempt-id"))));
  });
}

function openPayModal(assessmentId) {
  const mock = (dashboardData?.mock_tests || []).find((m) => m.id === assessmentId);
  if (!mock) return;
  document.getElementById("pay-assessment-id").value = assessmentId;
  document.getElementById("pay-modal-title").textContent = `Unlock: ${mock.title}`;
  document.getElementById("pay-amount").textContent = `₹${mock.price_inr}`;
  const qrImg = document.getElementById("pay-qr-img");
  if (mock.has_qr) {
    qrImg.src = `/api/student/mock-tests/${assessmentId}/qr?t=${Date.now()}`;
    qrImg.classList.remove("hidden");
  } else {
    qrImg.classList.add("hidden");
  }
  document.getElementById("pay-upi-text").textContent = mock.upi_id ? `UPI ID: ${mock.upi_id}` : "Scan QR code above to pay";
  document.getElementById("pay-proof-form").reset();
  document.getElementById("pay-assessment-id").value = assessmentId;
  document.getElementById("pay-modal").classList.add("open");
}

async function startAssessment(assessmentId) {
  try {
    const payload = await apiFetch(`/api/student/assessments/${assessmentId}/start`, { method: "POST" });
    openRunner(payload);
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function loadAttempt(attemptId) {
  try {
    const payload = await apiFetch(`/api/student/attempts/${attemptId}`);
    openRunner(payload);
  } catch (err) {
    showToast(err.message, "error");
  }
}

function renderPalette() {
  if (!activeAttempt) return;
  const pal = document.getElementById("palette-grid");
  pal.innerHTML = activeAttempt.questions
    .map((q, idx) => {
      const answered = Boolean(selectedAnswers[q.id]);
      return `<button type="button" class="palette-dot ${answered ? "answered" : ""}" data-qid="${q.id}">${idx + 1}</button>`;
    })
    .join("");
  pal.querySelectorAll(".palette-dot").forEach((dot) => {
    dot.addEventListener("click", () => {
      document.getElementById(`q-card-${dot.getAttribute("data-qid")}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
    });
  });
}

function openRunner(payload) {
  stopTimer();
  activeAttempt = payload;
  const isFinished = payload.attempt.status !== "in_progress";
  selectedAnswers = {};
  payload.questions.forEach((q) => {
    if (q.selected_option) selectedAnswers[q.id] = q.selected_option;
  });

  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.add("hidden"));
  document.getElementById("tab-runner").classList.remove("hidden");

  document.getElementById("runner-type-badge").textContent =
    payload.assessment.type === "mock_test" ? "Paid Mock Test" : "Timed Quiz";
  document.getElementById("runner-title").textContent = payload.assessment.title;
  document.getElementById("runner-meta").textContent = `Time Limit: ${payload.assessment.time_limit_minutes} Min • Negative Marking: ${
    payload.assessment.negative_marking > 0 ? `-${payload.assessment.negative_marking}` : "None"
  }`;

  const timerEl = document.getElementById("runner-timer");
  const scorecardBox = document.getElementById("scorecard-box");
  const paletteBox = document.getElementById("palette-box");
  const qContainer = document.getElementById("questions-container");

  if (isFinished) {
    timerEl.textContent = payload.attempt.status === "timed_out" ? "Time Up" : "Submitted";
    timerEl.classList.remove("danger");
    paletteBox.classList.add("hidden");
    scorecardBox.classList.remove("hidden");
    const att = payload.attempt;
    scorecardBox.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:1rem;">
        <div>
          <span class="badge badge-green">Result Summary</span>
          <h2 style="margin-top:0.35rem;">Score: ${att.score} / ${att.total_marks}</h2>
          <p style="color:var(--muted);font-size:0.9rem;">
            Correct: <strong>${att.correct_count}</strong> &bull;
            Wrong: <strong>${att.wrong_count}</strong> &bull;
            Unanswered: <strong>${att.unanswered_count}</strong> &bull;
            Status: <strong>${escapeHtml(att.status)}</strong>
          </p>
        </div>
        ${
          payload.assessment.type === "mock_test"
            ? `<button id="retake-from-result" class="btn btn-success btn-sm">Retake Mock Test</button>`
            : ""
        }
      </div>
    `;
    document.getElementById("retake-from-result")?.addEventListener("click", () => startAssessment(payload.assessment.id));

    qContainer.innerHTML = payload.questions
      .map((q, idx) => {
        const opts = ["A", "B", "C", "D"]
          .map((letter) => {
            const text = q[`option_${letter.toLowerCase()}`];
            const isSelected = q.selected_option === letter;
            const isCorrectOpt = q.correct_option === letter;
            let border = "var(--border)";
            let bg = "#fff";
            if (isCorrectOpt) {
              border = "var(--emerald)";
              bg = "var(--emerald-soft)";
            } else if (isSelected && !isCorrectOpt) {
              border = "var(--rose)";
              bg = "var(--rose-soft)";
            }
            return `<div style="padding:0.6rem 0.85rem;border:1px solid ${border};background:${bg};border-radius:8px;font-size:0.9rem;">
              <strong>${letter}.</strong> ${escapeHtml(text)}
              ${isCorrectOpt ? " <strong>(Correct)</strong>" : ""}
              ${isSelected && !isCorrectOpt ? " <strong>(Your Choice)</strong>" : ""}
            </div>`;
          })
          .join("");

        return `
          <div class="card">
            <div style="display:flex;justify-content:space-between;gap:0.5rem;">
              <strong>Q${idx + 1}. ${escapeHtml(q.question_text)}</strong>
              <span class="badge ${q.is_correct ? "badge-green" : q.selected_option ? "badge-red" : "badge-slate"}">
                ${q.is_correct ? `+${q.marks}` : q.selected_option ? "Wrong" : "Skipped"}
              </span>
            </div>
            <div style="display:grid;gap:0.45rem;">${opts}</div>
            ${q.explanation ? `<p style="font-size:0.85rem;color:var(--indigo);background:var(--indigo-soft);padding:0.6rem;border-radius:8px;"><strong>Explanation:</strong> ${escapeHtml(q.explanation)}</p>` : ""}
          </div>
        `;
      })
      .join("");
    return;
  }

  // Active timed exam mode
  scorecardBox.classList.add("hidden");
  paletteBox.classList.remove("hidden");
  renderPalette();

  qContainer.innerHTML = payload.questions
    .map((q, idx) => {
      const opts = ["A", "B", "C", "D"]
        .map((letter) => {
          const text = q[`option_${letter.toLowerCase()}`];
          const checked = selectedAnswers[q.id] === letter ? "checked" : "";
          return `
            <label class="option-label">
              <input type="radio" name="q_${q.id}" value="${letter}" ${checked} />
              <span><strong>${letter}.</strong> ${escapeHtml(text)}</span>
            </label>
          `;
        })
        .join("");

      return `
        <div id="q-card-${q.id}" class="card">
          <div style="display:flex;justify-content:space-between;gap:0.5rem;">
            <strong>Q${idx + 1}. ${escapeHtml(q.question_text)}</strong>
            <span class="badge badge-slate">${q.marks} Marks</span>
          </div>
          <div style="display:grid;gap:0.5rem;">${opts}</div>
        </div>
      `;
    })
    .join("");

  qContainer.querySelectorAll('input[type="radio"]').forEach((input) => {
    input.addEventListener("change", (e) => {
      const qid = Number(e.target.name.replace("q_", ""));
      selectedAnswers[qid] = e.target.value;
      renderPalette();
      saveProgressQuietly();
    });
  });

  remainingSeconds = payload.remaining_seconds;
  autoSaveCounter = 0;
  const updateTimerUi = () => {
    timerEl.textContent = formatCountdown(remainingSeconds);
    timerEl.classList.toggle("danger", remainingSeconds <= 60);
  };
  updateTimerUi();

  timerInterval = setInterval(async () => {
    remainingSeconds -= 1;
    autoSaveCounter += 1;
    updateTimerUi();
    if (autoSaveCounter % 15 === 0) {
      saveProgressQuietly();
    }
    if (remainingSeconds <= 0) {
      stopTimer();
      showToast("Time is up! Auto-submitting your test...", "info");
      await submitActiveAttempt();
    }
  }, 1000);
}

async function saveProgressQuietly() {
  if (!activeAttempt || activeAttempt.attempt.status !== "in_progress") return;
  try {
    await apiFetch(`/api/student/attempts/${activeAttempt.attempt.id}/save`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ answers: selectedAnswers }),
    });
  } catch {
    // Ignore transient autosave errors
  }
}

async function submitActiveAttempt() {
  if (!activeAttempt) return;
  stopTimer();
  try {
    const res = await apiFetch(`/api/student/attempts/${activeAttempt.attempt.id}/submit`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ answers: selectedAnswers }),
    });
    showToast("Test submitted and graded!", "success");
    openRunner(res);
    await loadDashboard(false);
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function loadDashboard(switchView = true) {
  dashboardData = await apiFetch("/api/student/dashboard");
  const s = dashboardData.student;
  document.getElementById("student-greeting").textContent = `Hello, ${s.name}`;
  const grpBar = document.getElementById("student-groups-bar");
  grpBar.innerHTML = s.groups.length
    ? s.groups.map((g) => `<span class="badge badge-indigo">${escapeHtml(g.name)}</span>`).join("")
    : `<span class="badge badge-amber">No Batch Group Assigned Yet (Seeing All-Student Content)</span>`;

  renderNotices(dashboardData.notices || []);
  renderMaterials(dashboardData.materials || []);
  renderQuizzes(dashboardData.quizzes || []);
  renderMockTests(dashboardData.mock_tests || []);
  if (switchView) {
    switchTab(currentTab);
  }
}

async function init() {
  // Auth tabs
  const loginForm = document.getElementById("login-form");
  const regForm = document.getElementById("register-form");
  const forgotForm = document.getElementById("student-forgot-form");
  const regStep1 = document.getElementById("reg-step-1");
  const regStep2 = document.getElementById("reg-step-2");
  const fpStep1 = document.getElementById("stu-fp-step-1");
  const fpStep2 = document.getElementById("stu-fp-step-2");

  const startResendCooldown = (btn, seconds = 60) => {
    if (!btn) return;
    let left = seconds;
    btn.disabled = true;
    btn.textContent = `Resend OTP (${left}s)`;
    const iv = setInterval(() => {
      left -= 1;
      if (left <= 0) {
        clearInterval(iv);
        btn.disabled = false;
        btn.textContent = "Resend OTP";
      } else {
        btn.textContent = `Resend OTP (${left}s)`;
      }
    }, 1000);
  };

  document.getElementById("auth-tab-login").addEventListener("click", () => {
    document.getElementById("auth-tab-login").classList.add("active");
    document.getElementById("auth-tab-register").classList.remove("active");
    loginForm.classList.remove("hidden");
    regForm.classList.add("hidden");
    forgotForm.classList.add("hidden");
    renderTurnstile("ts-student-login", "student_login");
  });
  document.getElementById("auth-tab-register").addEventListener("click", () => {
    document.getElementById("auth-tab-register").classList.add("active");
    document.getElementById("auth-tab-login").classList.remove("active");
    regForm.classList.remove("hidden");
    loginForm.classList.add("hidden");
    forgotForm.classList.add("hidden");
    renderTurnstile("ts-register-otp", "register_otp");
  });

  document.getElementById("student-forgot-link").addEventListener("click", () => {
    loginForm.classList.add("hidden");
    regForm.classList.add("hidden");
    forgotForm.classList.remove("hidden");
    fpStep1.classList.remove("hidden");
    fpStep2.classList.add("hidden");
    document.getElementById("stu-fp-email").value = document.getElementById("login-email").value.trim();
    renderTurnstile("ts-student-forgot", "forgot_password_otp");
  });
  document.getElementById("stu-fp-back-btn").addEventListener("click", () => {
    forgotForm.classList.add("hidden");
    loginForm.classList.remove("hidden");
    renderTurnstile("ts-student-login", "student_login");
  });

  // Portal nav
  document.querySelectorAll(".portal-nav button").forEach((btn) => {
    btn.addEventListener("click", () => {
      stopTimer();
      switchTab(btn.getAttribute("data-tab"));
    });
  });

  document.getElementById("refresh-btn").addEventListener("click", () => loadDashboard(true));
  document.getElementById("runner-back-btn").addEventListener("click", () => {
    stopTimer();
    switchTab(currentTab);
    loadDashboard(true);
  });
  document.getElementById("submit-exam-btn").addEventListener("click", submitActiveAttempt);

  // Pay modal controls
  document.getElementById("pay-modal-close").addEventListener("click", () => {
    document.getElementById("pay-modal").classList.remove("open");
  });
  document.getElementById("pay-proof-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const assessmentId = document.getElementById("pay-assessment-id").value;
    const utr = document.getElementById("pay-utr").value.trim();
    const fileInput = document.getElementById("pay-screenshot");
    if (!fileInput.files.length) {
      showToast("Please attach payment screenshot.", "error");
      return;
    }
    const fd = new FormData();
    fd.append("utr_number", utr);
    fd.append("screenshot", fileInput.files[0]);
    try {
      const res = await apiFetch(`/api/student/mock-tests/${assessmentId}/pay`, {
        method: "POST",
        body: fd,
      });
      showToast(res.message, "success");
      document.getElementById("pay-modal").classList.remove("open");
      await loadDashboard(true);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  loginForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const tsActive = await isTurnstileActive();
    const tsToken = getTurnstileToken("ts-student-login");
    if (tsActive && !tsToken) {
      showToast("Please complete the Cloudflare verification check.", "error");
      return;
    }
    const loginBtn = loginForm.querySelector('button[type="submit"]');
    if (loginBtn) {
      if (loginBtn.disabled) return;
      loginBtn.disabled = true;
      loginBtn.textContent = "Signing in...";
    }
    try {
      const res = await apiFetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email: document.getElementById("login-email").value.trim(),
          password: document.getElementById("login-password").value,
          expected_role: "student",
          "cf-turnstile-response": tsToken,
        }),
      });
      if (res.user.role !== "student") {
        showToast("This is an Admin account. Please sign in at the Admin Panel instead.", "error");
        return;
      }
      showAuth(false);
      await loadDashboard(true);
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      resetTurnstile("ts-student-login");
      if (loginBtn) {
        loginBtn.disabled = false;
        loginBtn.textContent = "Sign In to Portal";
      }
    }
  });

  const sendRegOtp = async (triggerBtn) => {
    const name = document.getElementById("reg-name").value.trim();
    const email = document.getElementById("reg-email").value.trim();
    const phone = document.getElementById("reg-phone").value.trim();
    const password = document.getElementById("reg-password").value;
    const consent_accepted = document.getElementById("reg-consent").checked;
    const guardian_consent = document.getElementById("reg-guardian-consent").checked;
    if (name.length < 2 || !email || phone.replace(/\D/g, "").length < 10 || password.length < 8) {
      showToast("Fill name, valid email, 10-digit phone, and password (min 8 chars) first.", "error");
      return;
    }
    if (!consent_accepted) {
      showToast("Please accept the Terms & Conditions, Privacy Policy, and Data Usage Notice first.", "error");
      return;
    }
    const tsActive = await isTurnstileActive();
    const tsToken = getTurnstileToken("ts-register-otp");
    if (tsActive && !tsToken) {
      showToast("Please complete the Cloudflare verification check.", "error");
      return;
    }
    const prevText = triggerBtn ? triggerBtn.textContent : "";
    if (triggerBtn) {
      triggerBtn.disabled = true;
      triggerBtn.textContent = "Sending OTP...";
    }
    try {
      const res = await apiFetch("/api/auth/register/send-otp", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name, email, phone, password, consent_accepted, guardian_consent,
          "cf-turnstile-response": tsToken,
        }),
      });
      document.getElementById("reg-otp-notice").textContent = res.message;
      regStep1.classList.add("hidden");
      regStep2.classList.remove("hidden");
      document.getElementById("reg-otp-code").focus();
      startResendCooldown(document.getElementById("reg-resend-otp-btn"), 60);
      showToast("OTP sent to your email!", "success");
    } catch (err) {
      showToast(err.message, "error");
      if (triggerBtn) {
        triggerBtn.disabled = false;
        triggerBtn.textContent = prevText;
      }
    } finally {
      resetTurnstile("ts-register-otp");
    }
  };

  document.getElementById("reg-send-otp-btn").addEventListener("click", (e) => sendRegOtp(e.currentTarget));
  document.getElementById("reg-resend-otp-btn").addEventListener("click", (e) => sendRegOtp(e.currentTarget));
  document.getElementById("reg-edit-details-btn").addEventListener("click", () => {
    regStep2.classList.add("hidden");
    regStep1.classList.remove("hidden");
    const sendBtn = document.getElementById("reg-send-otp-btn");
    sendBtn.disabled = false;
    sendBtn.textContent = "Send Verification OTP";
  });

  regForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const otp_code = document.getElementById("reg-otp-code").value.trim();
    if (!/^\d{6}$/.test(otp_code)) {
      showToast("Enter the 6-digit OTP sent to your email.", "error");
      return;
    }
    const submitBtn = document.getElementById("reg-submit-btn");
    const originalText = submitBtn ? submitBtn.textContent : "";
    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.textContent = "Verifying...";
    }
    try {
      const res = await apiFetch("/api/auth/register", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: document.getElementById("reg-name").value.trim(),
          email: document.getElementById("reg-email").value.trim(),
          phone: document.getElementById("reg-phone").value.trim(),
          password: document.getElementById("reg-password").value,
          otp_code,
          consent_accepted: document.getElementById("reg-consent").checked,
          guardian_consent: document.getElementById("reg-guardian-consent").checked,
        }),
      });
      showToast(res.message, "success");
      showAuth(false);
      await loadDashboard(true);
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      if (submitBtn) {
        submitBtn.disabled = false;
        submitBtn.textContent = originalText;
      }
    }
  });

  const sendStudentForgotOtp = async (triggerBtn) => {
    const email = document.getElementById("stu-fp-email").value.trim();
    if (!email) {
      showToast("Enter your registered email address.", "error");
      return;
    }
    const tsActive = await isTurnstileActive();
    const tsToken = getTurnstileToken("ts-student-forgot");
    if (tsActive && !tsToken) {
      showToast("Please complete the Cloudflare verification check.", "error");
      return;
    }
    const prevText = triggerBtn ? triggerBtn.textContent : "";
    if (triggerBtn) {
      triggerBtn.disabled = true;
      triggerBtn.textContent = "Sending OTP...";
    }
    try {
      const res = await apiFetch("/api/auth/forgot-password/send-otp", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, expected_role: "student", "cf-turnstile-response": tsToken }),
      });
      document.getElementById("stu-fp-notice").textContent = res.message;
      fpStep1.classList.add("hidden");
      fpStep2.classList.remove("hidden");
      document.getElementById("stu-fp-otp").focus();
      startResendCooldown(document.getElementById("stu-fp-resend-btn"), 60);
      showToast("Reset OTP requested!", "success");
    } catch (err) {
      showToast(err.message, "error");
      if (triggerBtn) {
        triggerBtn.disabled = false;
        triggerBtn.textContent = prevText;
      }
    } finally {
      resetTurnstile("ts-student-forgot");
    }
  };

  document.getElementById("stu-fp-send-btn").addEventListener("click", (e) => sendStudentForgotOtp(e.currentTarget));
  document.getElementById("stu-fp-resend-btn").addEventListener("click", (e) => sendStudentForgotOtp(e.currentTarget));

  forgotForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const email = document.getElementById("stu-fp-email").value.trim();
    const otp_code = document.getElementById("stu-fp-otp").value.trim();
    const new_password = document.getElementById("stu-fp-new-pwd").value;
    if (!/^\d{6}$/.test(otp_code) || new_password.length < 8) {
      showToast("Enter the 6-digit OTP and a new password (min 8 chars).", "error");
      return;
    }
    const btn = document.getElementById("stu-fp-reset-btn");
    btn.disabled = true;
    btn.textContent = "Resetting...";
    try {
      const res = await apiFetch("/api/auth/forgot-password/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, otp_code, new_password, expected_role: "student" }),
      });
      showToast(res.message, "success");
      forgotForm.reset();
      forgotForm.classList.add("hidden");
      loginForm.classList.remove("hidden");
      document.getElementById("login-email").value = email;
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Reset Password";
    }
  });

  document.getElementById("logout-btn").addEventListener("click", async () => {
    stopTimer();
    await apiFetch("/api/auth/logout", { method: "POST" });
    showAuth(true);
    renderTurnstile("ts-student-login", "student_login");
  });

  // Check demo hint visibility (disabled in production)
  try {
    const cfg = await apiFetch("/api/auth/config");
    if (cfg.show_demo_hints) {
      document.getElementById("student-demo-hint")?.classList.remove("hidden");
    }
  } catch {
    // Ignore
  }

  // Check existing session
  try {
    const me = await apiFetch("/api/auth/me");
    if (me.user && me.user.role === "student") {
      showAuth(false);
      await loadDashboard(true);
    } else {
      showAuth(true);
      renderTurnstile("ts-student-login", "student_login");
    }
  } catch {
    showAuth(true);
    renderTurnstile("ts-student-login", "student_login");
  }
}

init();
