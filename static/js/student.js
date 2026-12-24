import { apiFetch, escapeHtml, formatDate, safeHttpUrl, showToast } from "/static/js/common.js";
import { applyTranslations, getLang, setLang } from "/static/js/i18n.js";
import { downloadCanvasPng, renderCertificateCanvas, renderFeeReceiptCanvas } from "/static/js/poster.js";
import { getTurnstileToken, isTurnstileActive, renderTurnstile, resetTurnstile } from "/static/js/turnstile.js";

let dashboardData = null;
let currentTab = "notices";
let activeAttempt = null;
let timerInterval = null;
let remainingSeconds = 0;
let selectedAnswers = {};
let autoSaveCounter = 0;
let currentRevFilter = "wrong";
let latestRevisionItems = [];
let analyticsLoaded = false;
let antiCheatBound = false;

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
  if (tabName === "analytics" && dashboardData) loadAnalytics();
  if (tabName === "revision" && dashboardData) loadRevisionBank();
  if (tabName === "flashcards" && dashboardData) loadStudentFlashcards();
  if (tabName === "fees" && dashboardData) loadStudentFees();
  if (tabName === "doubts" && dashboardData) loadStudentDoubts();
  if (tabName === "privacy" && dashboardData) loadPrivacyRequests();
}

function stopTimer() {
  if (timerInterval) {
    clearInterval(timerInterval);
    timerInterval = null;
  }
  detachAntiCheat();
}

function _handleVisibilityChange() {
  if (document.hidden && activeAttempt && activeAttempt.attempt.status === "in_progress" && activeAttempt.assessment.anti_cheat_enabled) {
    reportAntiCheatViolation("tab_switch");
  }
}

function _blockCopyEvent(e) {
  if (activeAttempt && activeAttempt.attempt.status === "in_progress" && activeAttempt.assessment.anti_cheat_enabled) {
    e.preventDefault();
  }
}

function attachAntiCheat() {
  if (antiCheatBound) return;
  document.addEventListener("visibilitychange", _handleVisibilityChange);
  document.getElementById("tab-runner")?.addEventListener("contextmenu", _blockCopyEvent);
  document.getElementById("tab-runner")?.addEventListener("copy", _blockCopyEvent);
  document.getElementById("tab-runner")?.addEventListener("paste", _blockCopyEvent);
  document.getElementById("tab-runner")?.classList.add("exam-locked");
  antiCheatBound = true;
}

function detachAntiCheat() {
  if (!antiCheatBound) return;
  document.removeEventListener("visibilitychange", _handleVisibilityChange);
  document.getElementById("tab-runner")?.removeEventListener("contextmenu", _blockCopyEvent);
  document.getElementById("tab-runner")?.removeEventListener("copy", _blockCopyEvent);
  document.getElementById("tab-runner")?.removeEventListener("paste", _blockCopyEvent);
  document.getElementById("tab-runner")?.classList.remove("exam-locked");
  antiCheatBound = false;
}

async function reportAntiCheatViolation(eventType) {
  if (!activeAttempt || activeAttempt.attempt.status !== "in_progress") return;
  try {
    const res = await apiFetch(`/api/student/attempts/${activeAttempt.attempt.id}/violation`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ event: eventType }),
    });
    const cntEl = document.getElementById("anticheat-count");
    if (cntEl) cntEl.textContent = `Tab Switches: ${res.tab_switches} / ${res.max_tab_switches}`;
    if (res.auto_submitted && res.attempt_payload) {
      stopTimer();
      showToast("Maximum tab switches reached! Exam auto-submitted.", "error");
      openRunner(res.attempt_payload);
      await loadDashboard(false);
    } else {
      showToast(`Warning: Tab switch detected (${res.tab_switches}/${res.max_tab_switches}).`, "error");
    }
  } catch {
    // Ignore transient network errors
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
  document.getElementById("pay-proof-form").classList.remove("hidden");
  document.getElementById("pay-qr-section").classList.remove("hidden");
  document.getElementById("pay-claim-free-btn").classList.add("hidden");
  document.getElementById("pay-coupon-input").value = "";
  document.getElementById("pay-coupon-applied").value = "";
  document.getElementById("pay-coupon-status").classList.add("hidden");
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
  const acBar = document.getElementById("anticheat-bar");
  const scorecardBox = document.getElementById("scorecard-box");
  const paletteBox = document.getElementById("palette-box");
  const qContainer = document.getElementById("questions-container");

  if (isFinished) {
    acBar?.classList.add("hidden");
    timerEl.textContent = payload.attempt.status === "timed_out" ? "Time Up" : "Submitted";
    timerEl.classList.remove("danger");
    paletteBox.classList.add("hidden");
    scorecardBox.classList.remove("hidden");
    const att = payload.attempt;
    const printStamp = document.getElementById("print-date-stamp");
    if (printStamp) {
      printStamp.textContent = `${payload.student_name || dashboardData?.student?.name || "Student"} • ${formatDate(att.submitted_at || new Date().toISOString())}`;
    }
    const pctVal = att.total_marks > 0 ? Math.round((att.score / att.total_marks) * 1000) / 10 : 0;
    const durMin = payload.duration_seconds ? `${Math.floor(payload.duration_seconds / 60)}m ${payload.duration_seconds % 60}s` : "";
    const bmSet = new Set(payload.bookmarked_qids || []);
    const waText = encodeURIComponent(
      `Student Mission 2.0 Scorecard\n` +
      `Student: ${payload.student_name || dashboardData?.student?.name || "Student"}\n` +
      `Test: ${payload.assessment.title}\n` +
      `Score: ${att.score}/${att.total_marks} (${pctVal}%)\n` +
      (payload.rank ? `Rank: #${payload.rank}/${payload.total_participants} (Percentile: ${payload.percentile}%)\n` : "") +
      `Correct: ${att.correct_count} | Wrong: ${att.wrong_count} | Unanswered: ${att.unanswered_count}`
    );
    scorecardBox.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:1rem;">
        <div>
          <span class="badge badge-green">Result Summary</span>
          <h2 style="margin-top:0.35rem;">Score: ${att.score} / ${att.total_marks} (${pctVal}%)</h2>
          <p style="color:var(--muted);font-size:0.9rem;">
            Correct: <strong>${att.correct_count}</strong> &bull;
            Wrong: <strong>${att.wrong_count}</strong> &bull;
            Unanswered: <strong>${att.unanswered_count}</strong>
            ${payload.rank ? ` &bull; Rank: <strong>#${payload.rank} / ${payload.total_participants}</strong>` : ""}
            ${payload.percentile !== null && payload.percentile !== undefined ? ` &bull; Percentile: <strong>${payload.percentile}%</strong>` : ""}
            ${durMin ? ` &bull; Time: <strong>${escapeHtml(durMin)}</strong>` : ""}
          </p>
        </div>
        <div style="display:flex;gap:0.5rem;flex-wrap:wrap;">
          ${(pctVal >= 75 || (payload.rank && payload.rank <= 3)) ? `<button id="claim-cert-btn" type="button" class="btn btn-amber btn-sm no-print">Certificate</button>` : ""}
          <a href="https://wa.me/?text=${waText}" target="_blank" rel="noopener noreferrer" class="btn btn-sm wa-link-btn no-print">Share on WhatsApp</a>
          <button id="print-scorecard-btn" type="button" class="btn btn-outline btn-sm">Print Scorecard</button>
          ${
            payload.assessment.type === "mock_test"
              ? `<button id="retake-from-result" class="btn btn-success btn-sm">Retake Mock Test</button>`
              : ""
          }
        </div>
      </div>
    `;
    document.getElementById("retake-from-result")?.addEventListener("click", () => startAssessment(payload.assessment.id));
    document.getElementById("print-scorecard-btn")?.addEventListener("click", () => window.print());
    document.getElementById("claim-cert-btn")?.addEventListener("click", async () => {
      try {
        const res = await apiFetch(`/api/student/attempts/${att.id}/certificate`, { method: "POST" });
        await openCertificateModal(res.certificate);
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    qContainer.innerHTML = payload.questions
      .map((q, idx) => {
        const isBm = bmSet.has(q.id);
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
            <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:0.5rem;flex-wrap:wrap;">
              <strong>Q${idx + 1}. ${escapeHtml(q.question_text)}</strong>
              <div style="display:flex;gap:0.4rem;align-items:center;">
                <button type="button" class="btn ${isBm ? "btn-amber" : "btn-outline"} btn-sm bm-toggle-btn" data-qid="${q.id}" data-bm="${isBm ? "1" : "0"}" style="padding:0.2rem 0.55rem;font-size:0.76rem;">
                  ${isBm ? "Bookmarked" : "Bookmark"}
                </button>
                <span class="badge ${q.is_correct ? "badge-green" : q.selected_option ? "badge-red" : "badge-slate"}">
                  ${q.is_correct ? `+${q.marks}` : q.selected_option ? "Wrong" : "Skipped"}
                </span>
              </div>
            </div>
            <div style="display:grid;gap:0.45rem;">${opts}</div>
            ${q.explanation ? `<p style="font-size:0.85rem;color:var(--indigo);background:var(--indigo-soft);padding:0.6rem;border-radius:8px;"><strong>Explanation:</strong> ${escapeHtml(q.explanation)}</p>` : ""}
          </div>
        `;
      })
      .join("");

    qContainer.querySelectorAll(".bm-toggle-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const qid = Number(btn.getAttribute("data-qid"));
        const nextBm = btn.getAttribute("data-bm") !== "1";
        try {
          await apiFetch(`/api/student/questions/${qid}/revision`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ bookmarked: nextBm }),
          });
          btn.setAttribute("data-bm", nextBm ? "1" : "0");
          btn.textContent = nextBm ? "Bookmarked" : "Bookmark";
          btn.classList.toggle("btn-amber", nextBm);
          btn.classList.toggle("btn-outline", !nextBm);
          showToast(nextBm ? "Saved to Revision Bank!" : "Bookmark removed.", "success");
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    });
    return;
  }

  // Active timed exam mode
  scorecardBox.classList.add("hidden");
  paletteBox.classList.remove("hidden");
  if (payload.assessment.anti_cheat_enabled) {
    acBar?.classList.remove("hidden");
    const cntEl = document.getElementById("anticheat-count");
    if (cntEl) cntEl.textContent = `Tab Switches: ${payload.attempt.tab_switches || 0} / ${payload.assessment.max_tab_switches || 3}`;
    attachAntiCheat();
  } else {
    acBar?.classList.add("hidden");
    detachAntiCheat();
  }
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

  const cntRev = document.getElementById("cnt-revision");
  if (cntRev) cntRev.textContent = dashboardData.revision_count || 0;
  const cntDbt = document.getElementById("cnt-doubts");
  if (cntDbt) cntDbt.textContent = dashboardData.open_doubts_count || 0;
  const gam = dashboardData.gamification;
  const streakEl = document.getElementById("student-streak-strip");
  if (streakEl && gam) {
    streakEl.innerHTML = `
      <span class="badge badge-amber">Streak: ${gam.current_streak}d</span>
      <span class="badge badge-indigo">Lv ${gam.level} &bull; ${gam.xp} XP</span>
      <span class="badge badge-green">Badges: ${gam.unlocked_count}/${(gam.badges || []).length}</span>
    `;
  }
  const prefLb = document.getElementById("pref-show-leaderboard");
  if (prefLb) prefLb.checked = Boolean(s.show_on_leaderboard !== false);

  const dbtGroupSel = document.getElementById("dbt-group");
  if (dbtGroupSel) {
    dbtGroupSel.innerHTML = `<option value="">General (All)</option>` +
      s.groups.map((g) => `<option value="${g.id}">${escapeHtml(g.name)}</option>`).join("");
  }

  if (switchView) {
    switchTab(currentTab);
  }
  loadQotd();
}

async function loadQotd() {
  const card = document.getElementById("qotd-card");
  if (!card) return;
  try {
    const data = await apiFetch("/api/student/qotd");
    const q = data.qotd;
    if (!q) {
      card.classList.add("hidden");
      return;
    }
    const hall = data.hall_of_fame || [];
    const hallHtml = hall.length
      ? `<div style="font-size:0.78rem;color:var(--muted);border-top:1px dashed #fbbf24;padding-top:0.5rem;">
          <strong>QOTD Hall of Fame:</strong> ${hall.slice(0, 5).map((h) => `#${h.rank} ${escapeHtml(h.display_name)} (${h.correct_count})`).join(" &bull; ")}
        </div>`
      : "";
    if (q.answered) {
      card.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.4rem;">
          <span class="badge badge-amber">Question of the Day &bull; ${escapeHtml(q.q_date)}</span>
          <span class="badge ${q.is_correct ? "badge-green" : "badge-red"}">${q.is_correct ? `Solved! +${q.bonus_xp} XP` : `Answer: ${escapeHtml(q.correct_option)}`}</span>
        </div>
        <strong style="font-size:0.95rem;">${escapeHtml(q.question_text)}</strong>
        ${q.explanation ? `<p style="font-size:0.84rem;color:var(--indigo);">${escapeHtml(q.explanation)}</p>` : ""}
        ${hallHtml}
      `;
    } else {
      card.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.4rem;">
          <span class="badge badge-amber">Question of the Day &bull; +${q.bonus_xp} Bonus XP</span>
          ${q.topic ? `<span class="badge badge-indigo">${escapeHtml(q.topic)}</span>` : ""}
        </div>
        <strong style="font-size:0.98rem;">${escapeHtml(q.question_text)}</strong>
        <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(min(210px,100%),1fr));gap:0.45rem;">
          ${["A", "B", "C", "D"]
            .map(
              (l) => `<button type="button" class="btn btn-outline btn-sm qotd-opt-btn" data-opt="${l}" style="justify-content:flex-start;text-align:left;">
                <strong>${l}.</strong> ${escapeHtml(q[`option_${l.toLowerCase()}`])}
              </button>`
            )
            .join("")}
        </div>
        ${hallHtml}
      `;
      card.querySelectorAll(".qotd-opt-btn").forEach((b) => {
        b.addEventListener("click", async () => {
          try {
            const res = await apiFetch("/api/student/qotd/answer", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ selected_option: b.getAttribute("data-opt") }),
            });
            showToast(res.message || "Answered!", res.is_correct ? "success" : "info");
            await loadQotd();
          } catch (err) {
            showToast(err.message, "error");
          }
        });
      });
    }
    card.classList.remove("hidden");
  } catch {
    card.classList.add("hidden");
  }
}

let fvDeck = null;
let fvIdx = 0;
let fvFlipped = false;

function renderFlashCardView() {
  if (!fvDeck || !fvDeck.cards?.length) return;
  const c = fvDeck.cards[fvIdx];
  document.getElementById("fv-title").textContent = fvDeck.title;
  document.getElementById("fv-counter").textContent = `${fvIdx + 1} / ${fvDeck.cards.length}`;
  document.getElementById("fv-side-badge").textContent = fvFlipped ? "ANSWER / FORMULA (Tap to Flip)" : "QUESTION (Tap to Flip)";
  document.getElementById("fv-text").textContent = fvFlipped ? c.back : c.front;
  document.getElementById("fv-stage").classList.toggle("flipped", fvFlipped);
  document.getElementById("fv-formulas").textContent = fvDeck.formula_sheet || "No formula notes provided.";
  document.getElementById("flash-viewer-card").classList.remove("hidden");
}

async function loadStudentFlashcards() {
  const el = document.getElementById("stu-decks-list");
  if (!el) return;
  try {
    const data = await apiFetch("/api/student/flashcards");
    const decks = data.decks || [];
    el.innerHTML = decks.length
      ? decks
          .map(
            (d) => `<div style="border:1px solid var(--border);border-radius:10px;padding:0.75rem;display:grid;gap:0.35rem;">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:0.4rem;flex-wrap:wrap;">
                <span class="badge ${d.owner_role === "admin" ? "badge-indigo" : "badge-amber"}">${d.owner_role === "admin" ? "Faculty Curated" : "My AI Deck"}</span>
                <span class="badge badge-slate">${(d.cards || []).length} cards</span>
              </div>
              <strong>${escapeHtml(d.title)}</strong>
              <small style="color:var(--muted);">${escapeHtml(d.subject || "General")}</small>
              <div style="display:flex;gap:0.4rem;flex-wrap:wrap;">
                <button type="button" class="btn btn-primary btn-sm open-deck-btn" data-id="${d.id}">Study Cards</button>
                ${d.owner_role === "student" ? `<button type="button" class="btn btn-danger btn-sm del-deck-btn" data-id="${d.id}">Delete</button>` : ""}
              </div>
            </div>`
          )
          .join("")
      : `<p style="color:var(--muted);font-size:0.88rem;">No decks yet. Generate your first AI Flashcard Deck!</p>`;

    el.querySelectorAll(".open-deck-btn").forEach((b) => {
      b.addEventListener("click", () => {
        fvDeck = decks.find((x) => x.id === Number(b.getAttribute("data-id"))) || null;
        fvIdx = 0;
        fvFlipped = false;
        renderFlashCardView();
        document.getElementById("flash-viewer-card")?.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });
    el.querySelectorAll(".del-deck-btn").forEach((b) => {
      b.addEventListener("click", async () => {
        try {
          await apiFetch(`/api/student/flashcards/${b.getAttribute("data-id")}`, { method: "DELETE" });
          showToast("Deck deleted.", "success");
          await loadStudentFlashcards();
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    });
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function loadStudentFees() {
  const tbody = document.getElementById("stu-fees-tbody");
  const kpi = document.getElementById("stu-fees-kpi");
  if (!tbody || !kpi) return;
  try {
    const data = await apiFetch("/api/student/fees");
    const sm = data.summary || {};
    kpi.innerHTML = `
      <div class="kpi-card"><small>Total Fees</small><strong>₹${sm.total_due || 0}</strong></div>
      <div class="kpi-card"><small>Paid</small><strong style="color:var(--emerald);">₹${sm.total_paid || 0}</strong></div>
      <div class="kpi-card"><small>Pending Balance</small><strong style="color:var(--rose);">₹${sm.total_pending || 0}</strong></div>
    `;
    const fees = data.fees || [];
    tbody.innerHTML = fees.length
      ? fees
          .map((f) => {
            const cls = f.status === "paid" ? "badge-green" : f.status === "partial" ? "badge-amber" : "badge-red";
            return `<tr>
              <td><strong>${escapeHtml(f.receipt_no)}</strong><br/><small>${escapeHtml(f.month_label)} &bull; ${escapeHtml(f.title)}</small></td>
              <td>Due: ₹${f.amount_due}<br/><small>Paid: ₹${f.amount_paid} | Bal: ₹${f.balance}</small></td>
              <td><span class="badge ${cls}">${escapeHtml(f.status)}</span></td>
              <td><button type="button" class="btn btn-outline btn-sm stu-view-rcpt" data-id="${f.id}">Receipt PNG</button></td>
            </tr>`;
          })
          .join("")
      : `<tr><td colspan="4" style="color:var(--muted);">No tuition fee records yet.</td></tr>`;

    tbody.querySelectorAll(".stu-view-rcpt").forEach((b) => {
      b.addEventListener("click", async () => {
        const fee = fees.find((x) => x.id === Number(b.getAttribute("data-id")));
        if (!fee) return;
        activeCertCode = fee.receipt_no;
        document.getElementById("cert-modal-title").textContent = `Fee Receipt: ${fee.receipt_no}`;
        document.getElementById("cert-verify-meta").textContent = `${fee.month_label} • Status: ${fee.status.toUpperCase()}`;
        document.getElementById("cert-verify-link").classList.add("hidden");
        await renderFeeReceiptCanvas(document.getElementById("cert-canvas"), fee);
        document.getElementById("cert-modal").classList.add("open");
      });
    });
  } catch (err) {
    showToast(err.message, "error");
  }
}

function renderTrendSvg(trend) {
  const wrap = document.getElementById("stu-trend-chart");
  if (!wrap) return;
  if (!trend || !trend.length) {
    wrap.innerHTML = `<p style="color:var(--muted);font-size:0.9rem;">Submit at least one quiz or mock test to see your score trend chart.</p>`;
    return;
  }
  const w = 640;
  const h = 210;
  const padL = 42;
  const padR = 20;
  const padT = 18;
  const padB = 34;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const pts = trend.map((item, i) => {
    const x = trend.length === 1 ? padL + plotW / 2 : padL + (i / (trend.length - 1)) * plotW;
    const clamped = Math.max(0, Math.min(100, Number(item.percentage) || 0));
    const y = padT + (1 - clamped / 100) * plotH;
    return { x, y, pct: clamped, title: item.title };
  });
  const polyline = pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
  const grid = [0, 25, 50, 75, 100]
    .map((val) => {
      const y = padT + (1 - val / 100) * plotH;
      return `<line x1="${padL}" y1="${y}" x2="${w - padR}" y2="${y}" stroke="#e2e8f0" stroke-width="1"/>
              <text x="${padL - 8}" y="${y + 4}" text-anchor="end" font-size="11" fill="#64748b">${val}%</text>`;
    })
    .join("");
  const dots = pts
    .map(
      (p, i) => `
      <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="5" fill="#1e3a8a" stroke="#fff" stroke-width="2">
        <title>${escapeHtml(p.title)}: ${p.pct}%</title>
      </circle>
      <text x="${p.x.toFixed(1)}" y="${(p.y - 10).toFixed(1)}" text-anchor="middle" font-size="10" font-weight="700" fill="#1e3a8a">${p.pct}%</text>
      <text x="${p.x.toFixed(1)}" y="${h - 10}" text-anchor="middle" font-size="10" fill="#64748b">#${i + 1}</text>
    `
    )
    .join("");
  wrap.innerHTML = `<svg class="trend-chart" viewBox="0 0 ${w} ${h}" role="img" aria-label="Score trend chart">
    ${grid}
    ${pts.length > 1 ? `<polyline fill="none" stroke="#1e3a8a" stroke-width="2.5" stroke-linejoin="round" points="${polyline}"/>` : ""}
    ${dots}
  </svg>`;
}

async function loadLeaderboard(assessmentId) {
  const tbody = document.getElementById("lb-tbody");
  const summary = document.getElementById("lb-my-summary");
  if (!assessmentId) {
    tbody.innerHTML = `<tr><td colspan="4" style="color:var(--muted);">No assessments available yet.</td></tr>`;
    summary.textContent = "";
    return;
  }
  try {
    const data = await apiFetch(`/api/student/assessments/${assessmentId}/leaderboard`);
    summary.textContent = data.my_rank
      ? `Your best rank: #${data.my_rank} of ${data.total_participants} • Percentile: ${data.my_percentile}%`
      : `Total participants: ${data.total_participants}. Attempt this test to appear on the leaderboard.`;
    tbody.innerHTML = data.entries.length
      ? data.entries
          .map(
            (e) => `
          <tr class="${e.is_me ? "lb-row-me" : ""}">
            <td><strong>#${e.rank}</strong></td>
            <td>${escapeHtml(e.display_name)} ${e.is_me ? `<span class="badge badge-indigo">You</span>` : ""}</td>
            <td><strong>${e.score}/${e.total_marks}</strong> (${e.percentage}%)</td>
            <td>${e.percentile}%</td>
          </tr>
        `
          )
          .join("")
      : `<tr><td colspan="4" style="color:var(--muted);">No completed attempts yet.</td></tr>`;
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function loadAnalytics() {
  try {
    const data = await apiFetch("/api/student/analytics");
    analyticsLoaded = true;
    const sm = data.summary;
    document.getElementById("stu-kpi-grid").innerHTML = `
      <div class="kpi-card"><small>Tests Taken</small><strong>${sm.tests_taken}</strong></div>
      <div class="kpi-card"><small>Average Score</small><strong>${sm.avg_percentage}%</strong></div>
      <div class="kpi-card"><small>Best Score</small><strong style="color:var(--emerald);">${sm.best_percentage}%</strong></div>
      <div class="kpi-card"><small>Accuracy</small><strong style="color:var(--indigo);">${sm.accuracy_pct}%</strong></div>
      <div class="kpi-card"><small>Correct / Wrong</small><strong>${sm.total_correct} / ${sm.total_wrong}</strong></div>
      <div class="kpi-card"><small>Avg Time / Test</small><strong>${sm.avg_time_minutes}m</strong></div>
    `;
    renderTrendSvg(data.trend || []);

    // Streaks, XP & Badges
    const gam = data.gamification;
    if (gam) {
      const xpSum = document.getElementById("stu-xp-summary");
      if (xpSum) xpSum.textContent = `Level ${gam.level} • ${gam.xp} XP • Streak ${gam.current_streak}d (Best ${gam.longest_streak}d)`;
      const xpFill = document.getElementById("stu-xp-fill");
      if (xpFill) xpFill.style.width = `${gam.xp_into_level || 0}%`;
      const bGrid = document.getElementById("stu-badges-grid");
      if (bGrid) {
        bGrid.innerHTML = (gam.badges || [])
          .map(
            (b) => `<div class="achieve-badge ${b.unlocked ? "unlocked" : ""}">
              <strong>${b.unlocked ? "★ " : ""}${escapeHtml(b.name)}</strong>
              <span style="color:var(--muted);font-size:0.76rem;">${escapeHtml(b.desc)}</span>
            </div>`
          )
          .join("");
      }
    }

    // Topic Mastery Radar
    const radarEl = document.getElementById("stu-topic-radar");
    const mastery = data.topic_mastery || [];
    if (radarEl) {
      radarEl.innerHTML = mastery.length
        ? mastery
            .map(
              (m) => `<div class="topic-row">
                <div style="display:flex;justify-content:space-between;font-size:0.84rem;">
                  <strong>${escapeHtml(m.topic)}</strong>
                  <span>${m.accuracy_pct}% (${m.correct}/${m.attempted}) &bull; <em style="text-transform:capitalize;">${escapeHtml(m.status)}</em></span>
                </div>
                <div class="topic-bar-track"><div class="topic-bar-fill ${escapeHtml(m.status)}" style="width:${Math.max(4, m.accuracy_pct)}%;"></div></div>
              </div>`
            )
            .join("")
        : `<p style="color:var(--muted);font-size:0.88rem;">Complete quizzes with topic-tagged questions to see your mastery chart.</p>`;
    }

    // Personalized 7-Day Focus Plan
    const planEl = document.getElementById("stu-focus-plan");
    const plan = data.focus_plan || [];
    if (planEl) {
      planEl.innerHTML = plan
        .map(
          (p) => `<div style="border:1px solid var(--border);border-radius:8px;padding:0.55rem 0.75rem;display:flex;justify-content:space-between;align-items:center;gap:0.5rem;flex-wrap:wrap;font-size:0.84rem;">
            <div>
              <strong>${escapeHtml(p.day)}: ${escapeHtml(p.topic)}</strong>
              <div style="color:var(--muted);font-size:0.78rem;">${escapeHtml(p.action)}</div>
            </div>
            ${
              p.material_id
                ? `<a href="/api/student/materials/${p.material_id}/download" class="btn btn-outline btn-sm" style="padding:0.2rem 0.55rem;font-size:0.74rem;">Notes</a>`
                : `<button type="button" class="btn btn-outline btn-sm jump-rev-btn" style="padding:0.2rem 0.55rem;font-size:0.74rem;">Revise</button>`
            }
          </div>`
        )
        .join("");
      planEl.querySelectorAll(".jump-rev-btn").forEach((b) => {
        b.addEventListener("click", () => switchTab("revision"));
      });
    }

    const sel = document.getElementById("lb-assessment-select");
    const list = data.assessments || [];
    const prev = sel.value;
    sel.innerHTML = list.length
      ? list.map((a) => `<option value="${a.id}">${escapeHtml(a.title)} (${a.participants})</option>`).join("")
      : `<option value="">No published tests</option>`;
    const chosen = list.some((a) => String(a.id) === prev) ? prev : list[0]?.id ? String(list[0].id) : "";
    if (chosen) {
      sel.value = chosen;
      await loadLeaderboard(chosen);
    } else {
      await loadLeaderboard("");
    }

    const histBody = document.getElementById("stu-history-tbody");
    const hist = [...(data.trend || [])].reverse();
    histBody.innerHTML = hist.length
      ? hist
          .map(
            (h) => `
          <tr>
            <td><strong>${escapeHtml(h.title)}</strong><br/><small style="color:var(--muted);">${escapeHtml(formatDate(h.submitted_at))}</small></td>
            <td><strong>${h.score}/${h.total_marks}</strong> (${h.percentage}%)</td>
            <td>${h.rank ? `#${h.rank}/${h.total_participants}` : "-"}</td>
            <td><button type="button" class="btn btn-outline btn-sm hist-open-btn" data-id="${h.attempt_id}">Scorecard</button></td>
          </tr>
        `
          )
          .join("")
      : `<tr><td colspan="4" style="color:var(--muted);">No test history yet.</td></tr>`;
    histBody.querySelectorAll(".hist-open-btn").forEach((b) => {
      b.addEventListener("click", () => loadAttempt(Number(b.getAttribute("data-id"))));
    });
    await loadMyCertificates();
  } catch (err) {
    showToast(err.message, "error");
  }
}

let activeCertCode = "";
async function openCertificateModal(cert) {
  activeCertCode = cert.code || "certificate";
  document.getElementById("cert-modal-title").textContent = `Certificate: ${cert.assessment_title}`;
  document.getElementById("cert-verify-meta").textContent = `ID: ${cert.code} • Public Verification Active`;
  document.getElementById("cert-verify-link").href = `/verify/${encodeURIComponent(cert.code)}`;
  await renderCertificateCanvas(document.getElementById("cert-canvas"), cert);
  document.getElementById("cert-modal").classList.add("open");
}

async function loadMyCertificates() {
  const el = document.getElementById("stu-certs-list");
  if (!el) return;
  try {
    const data = await apiFetch("/api/student/certificates");
    const certs = data.certificates || [];
    el.innerHTML = certs.length
      ? certs
          .map(
            (c) => `<div style="border:1px solid var(--border);border-radius:10px;padding:0.85rem;display:grid;gap:0.4rem;">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:0.4rem;flex-wrap:wrap;">
                <span class="badge badge-green">Verified</span>
                <small style="color:var(--muted);">${escapeHtml(c.code)}</small>
              </div>
              <strong>${escapeHtml(c.assessment_title)}</strong>
              <small style="color:var(--muted);">Score: ${c.score}/${c.total_marks} (${c.percentage}%)${c.rank ? ` • Rank #${c.rank}` : ""}</small>
              <div style="display:flex;gap:0.4rem;flex-wrap:wrap;">
                <button type="button" class="btn btn-primary btn-sm open-cert-btn" data-code="${escapeHtml(c.code)}">View / Download</button>
                <a href="/verify/${encodeURIComponent(c.code)}" target="_blank" rel="noopener" class="btn btn-outline btn-sm">Verify Link</a>
              </div>
            </div>`
          )
          .join("")
      : `<p style="color:var(--muted);font-size:0.88rem;">No certificates claimed yet. Open any qualifying scorecard (75%+ or Top 3) and click Certificate!</p>`;
    el.querySelectorAll(".open-cert-btn").forEach((b) => {
      b.addEventListener("click", () => {
        const found = certs.find((x) => x.code === b.getAttribute("data-code"));
        if (found) openCertificateModal(found);
      });
    });
  } catch {
    // Ignore
  }
}

async function loadRevisionBank() {
  try {
    const data = await apiFetch(`/api/student/revision-bank?filter=${encodeURIComponent(currentRevFilter)}`);
    const c = data.counts || {};
    document.getElementById("rev-cnt-wrong").textContent = c.wrong || 0;
    document.getElementById("rev-cnt-bm").textContent = c.bookmarked || 0;
    document.getElementById("rev-cnt-mastered").textContent = c.mastered || 0;
    document.getElementById("rev-cnt-all").textContent = c.all || 0;
    document.getElementById("cnt-revision").textContent = c.wrong || 0;
    latestRevisionItems = data.items || [];

    const el = document.getElementById("revision-list");
    if (!latestRevisionItems.length) {
      el.innerHTML = `<div class="card"><p style="color:var(--muted);">Nothing here yet! Wrong answers from quizzes and bookmarked questions appear here automatically.</p></div>`;
      return;
    }
    el.innerHTML = latestRevisionItems
      .map(
        (item) => `
        <article class="card">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:0.5rem;flex-wrap:wrap;">
            <div>
              <span class="badge badge-indigo">${escapeHtml(item.assessment_title)}</span>
              ${item.wrong_count > 0 ? `<span class="badge badge-red">Missed ${item.wrong_count}x</span>` : ""}
              ${item.mastered ? `<span class="badge badge-green">Mastered</span>` : ""}
            </div>
            <div style="display:flex;gap:0.4rem;flex-wrap:wrap;">
              <button type="button" class="btn btn-outline btn-sm rev-ai-btn" data-qid="${item.question_id}">AI Hint</button>
              <button type="button" class="btn ${item.bookmarked ? "btn-amber" : "btn-outline"} btn-sm rev-bm-btn" data-qid="${item.question_id}" data-val="${item.bookmarked ? "1" : "0"}">${item.bookmarked ? "Bookmarked" : "Bookmark"}</button>
              <button type="button" class="btn ${item.mastered ? "btn-outline" : "btn-success"} btn-sm rev-master-btn" data-qid="${item.question_id}" data-val="${item.mastered ? "1" : "0"}">${item.mastered ? "Unmark Mastered" : "Mark Mastered"}</button>
            </div>
          </div>
          <strong>${escapeHtml(item.question_text)}</strong>
          <div style="display:grid;gap:0.35rem;font-size:0.88rem;">
            ${["A", "B", "C", "D"]
              .map((l) => {
                const isC = item.correct_option === l;
                const isW = item.last_selected === l && !isC;
                return `<div style="padding:0.45rem 0.7rem;border-radius:8px;border:1px solid ${isC ? "var(--emerald)" : isW ? "var(--rose)" : "var(--border)"};background:${isC ? "var(--emerald-soft)" : isW ? "var(--rose-soft)" : "#fff"};">
                  <strong>${l}.</strong> ${escapeHtml(item[`option_${l.toLowerCase()}`])}
                  ${isC ? " <strong>(Correct)</strong>" : isW ? " <strong>(Last Wrong Choice)</strong>" : ""}
                </div>`;
              })
              .join("")}
          </div>
          ${item.explanation ? `<p style="font-size:0.85rem;color:var(--indigo);background:var(--indigo-soft);padding:0.6rem;border-radius:8px;"><strong>Explanation:</strong> ${escapeHtml(item.explanation)}</p>` : ""}
          <div id="rev-ai-box-${item.question_id}" class="ai-box ${item.ai_hint ? "" : "hidden"}">
            <span class="ai-badge">AI Tutor Hint</span>
            <span class="ai-hint-text">${escapeHtml(item.ai_hint || "")}</span>
          </div>
        </article>
      `
      )
      .join("");

    el.querySelectorAll(".rev-ai-btn").forEach((b) => {
      b.addEventListener("click", async () => {
        const qid = b.getAttribute("data-qid");
        const box = document.getElementById(`rev-ai-box-${qid}`);
        b.disabled = true;
        b.textContent = "Thinking...";
        try {
          const res = await apiFetch(`/api/student/questions/${qid}/ai-hint`, { method: "POST" });
          box.querySelector(".ai-hint-text").textContent = res.hint;
          box.classList.remove("hidden");
        } catch (err) {
          showToast(err.message, "error");
        } finally {
          b.disabled = false;
          b.textContent = "AI Hint";
        }
      });
    });
    el.querySelectorAll(".rev-bm-btn").forEach((b) => {
      b.addEventListener("click", async () => {
        const next = b.getAttribute("data-val") !== "1";
        try {
          await apiFetch(`/api/student/questions/${b.getAttribute("data-qid")}/revision`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ bookmarked: next }),
          });
          await loadRevisionBank();
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    });
    el.querySelectorAll(".rev-master-btn").forEach((b) => {
      b.addEventListener("click", async () => {
        const next = b.getAttribute("data-val") !== "1";
        try {
          await apiFetch(`/api/student/questions/${b.getAttribute("data-qid")}/revision`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ mastered: next }),
          });
          showToast(next ? "Marked as mastered!" : "Moved back to revision.", "success");
          await loadRevisionBank();
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    });
  } catch (err) {
    showToast(err.message, "error");
  }
}

function startQuickRePractice() {
  const box = document.getElementById("rev-practice-box");
  if (!latestRevisionItems.length) {
    showToast("No questions in this revision list to practice yet.", "error");
    return;
  }
  const pool = latestRevisionItems.slice(0, 10);
  let idx = 0;
  let right = 0;

  const renderStep = () => {
    if (idx >= pool.length) {
      box.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.75rem;">
          <div>
            <span class="badge badge-green">Re-Practice Complete!</span>
            <h3 style="margin-top:0.35rem;">You got ${right} / ${pool.length} right!</h3>
          </div>
          <button id="rev-close-practice" type="button" class="btn btn-outline btn-sm">Close</button>
        </div>
      `;
      document.getElementById("rev-close-practice")?.addEventListener("click", () => box.classList.add("hidden"));
      return;
    }
    const q = pool[idx];
    box.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:0.5rem;">
        <span class="badge badge-amber">Quick Re-Practice: Q${idx + 1} / ${pool.length}</span>
        <button id="rev-close-practice" type="button" class="btn btn-outline btn-sm">Exit</button>
      </div>
      <strong>${escapeHtml(q.question_text)}</strong>
      <div style="display:grid;gap:0.45rem;">
        ${["A", "B", "C", "D"]
          .map(
            (l) => `<button type="button" class="btn btn-outline rev-choice-btn" data-opt="${l}" style="justify-content:flex-start;text-align:left;">
              <strong>${l}.</strong> ${escapeHtml(q[`option_${l.toLowerCase()}`])}
            </button>`
          )
          .join("")}
      </div>
      <div id="rev-prac-feedback" class="hidden" style="font-size:0.88rem;"></div>
    `;
    document.getElementById("rev-close-practice")?.addEventListener("click", () => box.classList.add("hidden"));
    box.querySelectorAll(".rev-choice-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const picked = btn.getAttribute("data-opt");
        const ok = picked === q.correct_option;
        if (ok) right += 1;
        box.querySelectorAll(".rev-choice-btn").forEach((x) => (x.disabled = true));
        const fb = document.getElementById("rev-prac-feedback");
        fb.classList.remove("hidden");
        fb.innerHTML = `
          <p style="color:${ok ? "var(--emerald)" : "var(--rose)"};font-weight:700;">
            ${ok ? "Correct!" : `Wrong — correct answer is ${q.correct_option}.`}
          </p>
          ${q.explanation ? `<p style="color:var(--muted);margin-top:0.25rem;">${escapeHtml(q.explanation)}</p>` : ""}
          <button id="rev-next-q" type="button" class="btn btn-primary btn-sm" style="margin-top:0.6rem;">${idx + 1 < pool.length ? "Next Question →" : "See Final Score"}</button>
        `;
        document.getElementById("rev-next-q")?.addEventListener("click", () => {
          idx += 1;
          renderStep();
        });
      });
    });
  };

  box.classList.remove("hidden");
  renderStep();
  box.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function loadStudentDoubts() {
  const statusFilter = document.getElementById("dbt-filter")?.value || "";
  const q = document.getElementById("dbt-search")?.value.trim() || "";
  const params = new URLSearchParams();
  if (statusFilter) params.set("status_filter", statusFilter);
  if (q) params.set("q", q);
  try {
    const data = await apiFetch(`/api/student/doubts?${params.toString()}`);
    const list = data.doubts || [];
    const meId = dashboardData?.student?.id;
    const el = document.getElementById("student-doubts-list");
    el.innerHTML = list.length
      ? list
          .map(
            (d) => `
          <article class="doubt-card">
            <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.4rem;">
              <div style="display:flex;gap:0.35rem;flex-wrap:wrap;">
                <span class="badge ${d.status === "resolved" ? "badge-green" : "badge-amber"}">${escapeHtml(d.status)}</span>
                <span class="badge badge-indigo">${escapeHtml(d.subject)}</span>
                <span class="badge badge-slate">${escapeHtml(d.group_name || "General")}</span>
              </div>
              <div style="display:flex;gap:0.35rem;flex-wrap:wrap;">
                <button type="button" class="btn btn-outline btn-sm stu-ai-dbt" data-id="${d.id}" style="padding:0.2rem 0.55rem;font-size:0.76rem;">Get AI Hint</button>
                ${d.student_id === meId && d.status === "open" ? `<button type="button" class="btn btn-success btn-sm stu-resolve-dbt" data-id="${d.id}" style="padding:0.2rem 0.55rem;font-size:0.76rem;">Mark Resolved</button>` : ""}
              </div>
            </div>
            <strong>${escapeHtml(d.title)}</strong>
            <p style="font-size:0.88rem;color:var(--muted);white-space:pre-line;">${escapeHtml(d.body)}</p>
            ${d.has_image ? `<img class="doubt-img" src="/api/student/doubts/${d.id}/image" alt="Doubt attachment" />` : ""}
            <div id="dbt-ai-box-${d.id}" class="ai-box ${d.ai_hint ? "" : "hidden"}">
              <span class="ai-badge">AI Tutor Hint (Verify with Faculty)</span>
              <span class="ai-hint-text">${escapeHtml(d.ai_hint || "")}</span>
            </div>
            <small style="color:var(--muted);font-size:0.76rem;">Asked by ${escapeHtml(d.student_name)} &bull; ${escapeHtml(formatDate(d.created_at))}</small>
            ${
              d.replies.length
                ? `<div style="display:grid;gap:0.45rem;margin-top:0.25rem;">
                    ${d.replies
                      .map(
                        (r) => `<div class="doubt-reply ${r.author_role === "admin" ? "admin-reply" : ""}">
                          <strong>${escapeHtml(r.author_name)} ${r.author_role === "admin" ? `<span class="badge badge-indigo">Faculty</span>` : ""}</strong>
                          <p style="white-space:pre-line;">${escapeHtml(r.body)}</p>
                          ${r.has_image ? `<img class="doubt-img" src="/api/student/doubt-replies/${r.id}/image" alt="Reply attachment" />` : ""}
                          <small style="color:var(--muted);font-size:0.74rem;">${escapeHtml(formatDate(r.created_at))}</small>
                        </div>`
                      )
                      .join("")}
                  </div>`
                : ""
            }
            <form class="stu-reply-form" data-id="${d.id}" style="display:flex;gap:0.45rem;flex-wrap:wrap;margin-top:0.25rem;">
              <input name="body" required minlength="2" maxlength="2500" placeholder="Add a reply..." style="flex:1;min-width:160px;padding:0.45rem 0.65rem;border:1px solid var(--border);border-radius:8px;font-size:0.86rem;" />
              <button type="submit" class="btn btn-outline btn-sm">Reply</button>
            </form>
          </article>
        `
          )
          .join("")
      : `<p style="color:var(--muted);font-size:0.9rem;">No doubts posted yet. Ask your first question!</p>`;

    el.querySelectorAll(".stu-ai-dbt").forEach((b) => {
      b.addEventListener("click", async () => {
        const id = b.getAttribute("data-id");
        const box = document.getElementById(`dbt-ai-box-${id}`);
        b.disabled = true;
        b.textContent = "Thinking...";
        try {
          const res = await apiFetch(`/api/student/doubts/${id}/ai-hint`, { method: "POST" });
          box.querySelector(".ai-hint-text").textContent = res.hint;
          box.classList.remove("hidden");
        } catch (err) {
          showToast(err.message, "error");
        } finally {
          b.disabled = false;
          b.textContent = "Get AI Hint";
        }
      });
    });
    el.querySelectorAll(".stu-resolve-dbt").forEach((b) => {
      b.addEventListener("click", async () => {
        try {
          await apiFetch(`/api/student/doubts/${b.getAttribute("data-id")}/resolve`, { method: "PATCH" });
          showToast("Doubt marked as resolved.", "success");
          await loadStudentDoubts();
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    });
    el.querySelectorAll(".stu-reply-form").forEach((form) => {
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData();
        fd.append("body", form.body.value.trim());
        try {
          await apiFetch(`/api/student/doubts/${form.getAttribute("data-id")}/reply`, { method: "POST", body: fd });
          showToast("Reply posted!", "success");
          await loadStudentDoubts();
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    });
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function loadPrivacyRequests() {
  try {
    const data = await apiFetch("/api/student/privacy/requests");
    const list = data.requests || [];
    const el = document.getElementById("privacy-req-list");
    el.innerHTML = list.length
      ? list
          .map((r) => {
            const cls = r.status === "completed" ? "badge-green" : r.status === "rejected" ? "badge-red" : "badge-amber";
            return `<div style="border:1px solid var(--border);border-radius:8px;padding:0.65rem 0.8rem;font-size:0.84rem;display:grid;gap:0.25rem;">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:0.4rem;">
                <strong style="text-transform:capitalize;">${escapeHtml(r.request_type)}</strong>
                <span class="badge ${cls}">${escapeHtml(r.status)}</span>
              </div>
              ${r.details ? `<p style="color:var(--muted);">${escapeHtml(r.details)}</p>` : ""}
              ${r.admin_note ? `<p style="color:var(--indigo);"><strong>Officer note:</strong> ${escapeHtml(r.admin_note)}</p>` : ""}
              <small style="color:var(--muted);font-size:0.74rem;">${escapeHtml(formatDate(r.created_at))}</small>
            </div>`;
          })
          .join("")
      : `<p style="color:var(--muted);font-size:0.84rem;">No privacy requests submitted.</p>`;
  } catch (err) {
    showToast(err.message, "error");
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
  document.getElementById("fullscreen-exam-btn")?.addEventListener("click", () => {
    document.documentElement.requestFullscreen?.().catch(() => {});
  });
  document.getElementById("lang-toggle-btn")?.addEventListener("click", () => {
    const next = getLang() === "hi" ? "en" : "hi";
    setLang(next);
  });
  applyTranslations();

  // Coupon Apply & Free Claim inside Payment Modal
  document.getElementById("pay-apply-coupon-btn")?.addEventListener("click", async () => {
    const aid = document.getElementById("pay-assessment-id").value;
    const code = document.getElementById("pay-coupon-input").value.trim().toUpperCase();
    const stEl = document.getElementById("pay-coupon-status");
    if (!code) {
      showToast("Enter a coupon code first.", "error");
      return;
    }
    try {
      const res = await apiFetch(`/api/student/mock-tests/${aid}/apply-coupon`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code }),
      });
      document.getElementById("pay-coupon-applied").value = res.code;
      document.getElementById("pay-amount").textContent = res.is_free ? "FREE (₹0)" : `₹${res.final_price} (was ₹${res.original_price})`;
      stEl.textContent = res.message;
      stEl.style.color = "var(--emerald)";
      stEl.classList.remove("hidden");
      if (res.is_free) {
        document.getElementById("pay-qr-section").classList.add("hidden");
        document.getElementById("pay-proof-form").classList.add("hidden");
        document.getElementById("pay-claim-free-btn").classList.remove("hidden");
      } else {
        document.getElementById("pay-qr-section").classList.remove("hidden");
        document.getElementById("pay-proof-form").classList.remove("hidden");
        document.getElementById("pay-claim-free-btn").classList.add("hidden");
      }
      showToast(res.message, "success");
    } catch (err) {
      stEl.textContent = err.message;
      stEl.style.color = "var(--rose)";
      stEl.classList.remove("hidden");
      document.getElementById("pay-coupon-applied").value = "";
      showToast(err.message, "error");
    }
  });
  document.getElementById("pay-claim-free-btn")?.addEventListener("click", async () => {
    const aid = document.getElementById("pay-assessment-id").value;
    const code = document.getElementById("pay-coupon-applied").value.trim();
    if (!code) return;
    try {
      const res = await apiFetch(`/api/student/mock-tests/${aid}/claim-free`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code }),
      });
      showToast(res.message, "success");
      document.getElementById("pay-modal").classList.remove("open");
      await loadDashboard(true);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Analytics Leaderboard selector
  document.getElementById("lb-assessment-select")?.addEventListener("change", (e) => loadLeaderboard(e.target.value));

  // Revision Bank filters & Quick Re-Practice
  document.querySelectorAll(".rev-filter-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".rev-filter-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      currentRevFilter = btn.getAttribute("data-filter") || "wrong";
      loadRevisionBank();
    });
  });
  document.getElementById("rev-practice-btn")?.addEventListener("click", startQuickRePractice);

  // Doubt Desk form & filters
  document.getElementById("doubt-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData();
    fd.append("subject", document.getElementById("dbt-subject").value.trim());
    fd.append("group_id", document.getElementById("dbt-group").value);
    fd.append("title", document.getElementById("dbt-title").value.trim());
    fd.append("body", document.getElementById("dbt-body").value.trim());
    const imgInput = document.getElementById("dbt-image");
    if (imgInput.files.length) fd.append("image", imgInput.files[0]);
    try {
      const res = await apiFetch("/api/student/doubts", { method: "POST", body: fd });
      e.target.reset();
      showToast(res.message, "success");
      await loadStudentDoubts();
      await loadDashboard(false);
    } catch (err) {
      showToast(err.message, "error");
    }
  });
  document.getElementById("dbt-filter")?.addEventListener("change", loadStudentDoubts);
  document.getElementById("dbt-search")?.addEventListener("input", () => {
    clearTimeout(window.__dbtSearchTimer);
    window.__dbtSearchTimer = setTimeout(loadStudentDoubts, 250);
  });

  // DPDP Privacy Controls
  document.getElementById("pref-show-leaderboard")?.addEventListener("change", async (e) => {
    try {
      const res = await apiFetch("/api/student/privacy/preferences", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ show_on_leaderboard: e.target.checked }),
      });
      showToast(res.message, "success");
    } catch (err) {
      e.target.checked = !e.target.checked;
      showToast(err.message, "error");
    }
  });
  document.getElementById("privacy-req-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await apiFetch("/api/student/privacy/requests", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          request_type: document.getElementById("priv-req-type").value,
          details: document.getElementById("priv-req-details").value.trim(),
        }),
      });
      e.target.reset();
      showToast(res.message, "success");
      await loadPrivacyRequests();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Pay modal controls
  document.getElementById("pay-modal-close").addEventListener("click", () => {
    document.getElementById("pay-modal").classList.remove("open");
  });
  document.getElementById("cert-modal-close")?.addEventListener("click", () => {
    document.getElementById("cert-modal").classList.remove("open");
    document.getElementById("cert-verify-link")?.classList.remove("hidden");
  });
  document.getElementById("stu-flash-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = document.getElementById("sf-gen-btn");
    btn.disabled = true;
    btn.textContent = "Generating...";
    try {
      const res = await apiFetch("/api/student/flashcards/ai-generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          chapter: document.getElementById("sf-chapter").value.trim(),
          subject: document.getElementById("sf-subject").value.trim() || "General",
          card_count: Number(document.getElementById("sf-count").value || 6),
        }),
      });
      e.target.reset();
      showToast(res.message, "success");
      await loadStudentFlashcards();
      fvDeck = res.deck;
      fvIdx = 0;
      fvFlipped = false;
      renderFlashCardView();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Generate Deck with AI";
    }
  });
  const flipCard = () => { fvFlipped = !fvFlipped; renderFlashCardView(); };
  document.getElementById("fv-stage")?.addEventListener("click", flipCard);
  document.getElementById("fv-flip-btn")?.addEventListener("click", flipCard);
  document.getElementById("fv-prev-btn")?.addEventListener("click", () => {
    if (!fvDeck?.cards?.length) return;
    fvIdx = (fvIdx - 1 + fvDeck.cards.length) % fvDeck.cards.length;
    fvFlipped = false;
    renderFlashCardView();
  });
  document.getElementById("fv-next-btn")?.addEventListener("click", () => {
    if (!fvDeck?.cards?.length) return;
    fvIdx = (fvIdx + 1) % fvDeck.cards.length;
    fvFlipped = false;
    renderFlashCardView();
  });
  document.getElementById("fv-close-btn")?.addEventListener("click", () => {
    document.getElementById("flash-viewer-card")?.classList.add("hidden");
  });
  document.getElementById("cert-download-btn")?.addEventListener("click", () => {
    downloadCanvasPng(document.getElementById("cert-canvas"), `${activeCertCode || "certificate"}.png`);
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
    fd.append("coupon_code", document.getElementById("pay-coupon-applied")?.value || "");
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
