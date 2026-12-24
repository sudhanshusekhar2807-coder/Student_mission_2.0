import { apiFetch, escapeHtml, formatDate, safeHttpUrl, showToast } from "/static/js/common.js";
import { downloadCanvasPng, renderCertificateCanvas, renderFeeReceiptCanvas, renderSingleTopperPoster, renderTop3PodiumPoster } from "/static/js/poster.js";
import { getTurnstileToken, isTurnstileActive, renderTurnstile, resetTurnstile } from "/static/js/turnstile.js";

let allGroups = [];
let currentPayFilter = "";
let currentDoubtFilter = "";
let aiPreviewQuestions = [];
let aiEnabledFlag = false;
let currentPosterFilename = "student-mission-poster.png";
let currentPosterCaption = "";
let currentFeeFilter = "";

function showAuth(show) {
  document.getElementById("auth-screen").classList.toggle("hidden", !show);
  document.getElementById("portal-screen").classList.toggle("hidden", show);
}

function switchTab(tab) {
  document.querySelectorAll(".portal-nav button").forEach((b) => {
    b.classList.toggle("active", b.getAttribute("data-tab") === tab);
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("hidden", p.id !== `tab-${tab}`);
  });
  const titles = {
    overview: "Admin Dashboard",
    batches: "Batches & Timings",
    profile: "Teacher Bio & Campus Settings",
    showcase: "Mentors & Track Record",
    groups: "Groups & Students",
    notices: "Publish Notices",
    materials: "Study Material Publisher",
    quizzes: "Timed Quizzes Builder",
    mocks: "Paid Mock Tests & QR Setup",
    payments: "Payment Approvals Queue",
    fees: "Student Tuition Fee Ledger & Receipts",
    qotd: "Daily Question of the Day & AI Flashcards",
    coupons: "Scholarship & Discount Coupons",
    scholarship: "Scholarship Test Page & Certificates",
    doubts: "Student Doubt Desk",
    enquiries: "Demo & Admission Enquiries",
    privacy: "DPDP Privacy & Deletion Requests",
  };
  document.getElementById("admin-title").textContent = titles[tab] || "Admin Panel";
}

function renderGroupPicker(containerId) {
  const el = document.getElementById(containerId);
  if (!el) return;
  if (!allGroups.length) {
    el.innerHTML = `<span style="font-size:0.82rem;color:var(--muted);">Create a group first under Groups & Students.</span>`;
    return;
  }
  el.innerHTML = allGroups
    .map(
      (g) => `
      <label class="check-pill">
        <input type="checkbox" value="${g.id}" /> ${escapeHtml(g.name)}
      </label>
    `
    )
    .join("");
}

function bindTargetAllToggle(checkboxId, pickerId) {
  const cb = document.getElementById(checkboxId);
  const picker = document.getElementById(pickerId);
  cb?.addEventListener("change", () => {
    picker?.classList.toggle("hidden", cb.checked);
  });
}

function getSelectedGroupIds(pickerId) {
  return Array.from(document.querySelectorAll(`#${pickerId} input[type="checkbox"]:checked`)).map((c) => Number(c.value));
}

function audienceBadge(item) {
  if (item.target_all) return `<span class="badge badge-indigo">All Students</span>`;
  if (!item.groups || !item.groups.length) return `<span class="badge badge-slate">No Group</span>`;
  return item.groups.map((g) => `<span class="badge badge-amber">${escapeHtml(g.name)}</span>`).join(" ");
}

async function loadOverview() {
  const d = await apiFetch("/api/admin/dashboard");
  document.getElementById("nav-pending-badge").textContent = d.pending_payments;
  const dbBadge = document.getElementById("nav-doubts-badge");
  if (dbBadge) dbBadge.textContent = d.open_doubts || 0;
  const prBadge = document.getElementById("nav-privacy-badge");
  if (prBadge) prBadge.textContent = d.pending_privacy_requests || 0;
  aiEnabledFlag = Boolean(d.ai_enabled);
  const aiBadge = document.getElementById("ai-status-badge");
  if (aiBadge) {
    aiBadge.textContent = aiEnabledFlag ? `Ready (${d.ai_model || "Gemini"})` : "Add GEMINI_API_KEY in Vercel";
  }
  document.getElementById("kpi-grid").innerHTML = `
    <div class="kpi-card"><small>Students</small><strong>${d.students}</strong></div>
    <div class="kpi-card"><small>Active Batches</small><strong>${d.batches}</strong></div>
    <div class="kpi-card"><small>Batch Groups</small><strong>${d.groups}</strong></div>
    <div class="kpi-card"><small>Notices</small><strong>${d.notices}</strong></div>
    <div class="kpi-card"><small>Materials</small><strong>${d.materials}</strong></div>
    <div class="kpi-card"><small>Timed Quizzes</small><strong>${d.quizzes}</strong></div>
    <div class="kpi-card"><small>Paid Mock Tests</small><strong>${d.mock_tests}</strong></div>
    <div class="kpi-card"><small>Pending Approvals</small><strong style="color:var(--amber-dark);">${d.pending_payments}</strong></div>
    <div class="kpi-card"><small>Open Doubts</small><strong style="color:var(--indigo);">${d.open_doubts || 0}</strong></div>
    <div class="kpi-card"><small>Demo Enquiries</small><strong>${d.enquiries}</strong></div>
    <div class="kpi-card"><small>Privacy Requests</small><strong style="color:var(--rose);">${d.pending_privacy_requests || 0}</strong></div>
  `;
}

function resetBatchForm() {
  document.getElementById("batch-id").value = "";
  document.getElementById("batch-form").reset();
  document.getElementById("batch-active").checked = true;
  document.getElementById("batch-form-title").textContent = "Add New Batch";
  document.getElementById("batch-submit-btn").textContent = "Save Batch";
  document.getElementById("batch-cancel-edit").classList.add("hidden");
  document.getElementById("batch-sync-group-wrap").classList.remove("hidden");
}

function startEditBatch(batch) {
  document.getElementById("batch-id").value = batch.id;
  document.getElementById("batch-title").value = batch.title || "";
  document.getElementById("batch-category").value = batch.category || "";
  document.getElementById("batch-audience").value = batch.target_audience || "";
  document.getElementById("batch-timing").value = batch.timing || "";
  document.getElementById("batch-duration").value = batch.duration || "";
  document.getElementById("batch-mode").value = batch.mode || "Offline & Hybrid";
  document.getElementById("batch-badge").value = batch.badge || "";
  document.getElementById("batch-highlights").value = (batch.highlights || []).join("\n");
  document.getElementById("batch-active").checked = Boolean(batch.is_active);
  document.getElementById("batch-form-title").textContent = `Edit Batch: ${batch.title}`;
  document.getElementById("batch-submit-btn").textContent = "Update Batch";
  document.getElementById("batch-cancel-edit").classList.remove("hidden");
  document.getElementById("batch-sync-group-wrap").classList.add("hidden");
  document.getElementById("batch-title").focus();
}

async function loadBatches() {
  const data = await apiFetch("/api/admin/batches");
  const batches = data.batches || [];
  const el = document.getElementById("admin-batches-list");
  el.innerHTML = batches.length
    ? batches
        .map(
          (b) => `
        <div style="border:1px solid var(--border);border-radius:10px;padding:0.95rem;display:grid;gap:0.45rem;">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.4rem;">
            <div>
              <span class="badge ${b.is_active ? "badge-green" : "badge-slate"}">${b.is_active ? "Visible on Site" : "Hidden"}</span>
              <span class="badge badge-indigo">${escapeHtml(b.category)}</span>
              ${b.badge ? `<span class="badge badge-amber">${escapeHtml(b.badge)}</span>` : ""}
            </div>
            <div style="display:flex;gap:0.4rem;">
              <button class="btn btn-outline btn-sm edit-batch-btn" data-id="${b.id}">Edit</button>
              <button class="btn btn-danger btn-sm del-batch-btn" data-id="${b.id}">Delete</button>
            </div>
          </div>
          <strong>${escapeHtml(b.title)}</strong>
          <p style="font-size:0.85rem;color:var(--muted);">
            <strong>Timing:</strong> ${escapeHtml(b.timing)} &bull;
            <strong>Duration:</strong> ${escapeHtml(b.duration)} &bull;
            <strong>Mode:</strong> ${escapeHtml(b.mode)}<br/>
            <strong>For:</strong> ${escapeHtml(b.target_audience)}
          </p>
        </div>
      `
        )
        .join("")
    : `<p style="color:var(--muted);">No batches added yet.</p>`;

  el.querySelectorAll(".edit-batch-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = Number(btn.getAttribute("data-id"));
      const found = batches.find((x) => x.id === id);
      if (found) startEditBatch(found);
    });
  });

  el.querySelectorAll(".del-batch-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await apiFetch(`/api/admin/batches/${btn.getAttribute("data-id")}`, { method: "DELETE" });
        showToast("Batch deleted.", "success");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

async function loadGroupsAndStudents() {
  const [gData, sData] = await Promise.all([apiFetch("/api/admin/groups"), apiFetch("/api/admin/students")]);
  allGroups = gData.groups || [];
  ["not-groups-picker", "mat-groups-picker", "qz-groups-picker", "mk-groups-picker"].forEach(renderGroupPicker);

  const gList = document.getElementById("groups-list");
  gList.innerHTML = allGroups.length
    ? allGroups
        .map(
          (g) => `
        <div style="display:flex;justify-content:space-between;align-items:center;padding:0.65rem;border:1px solid var(--border);border-radius:10px;">
          <div>
            <strong>${escapeHtml(g.name)}</strong>
            <div style="font-size:0.8rem;color:var(--muted);">${escapeHtml(g.description)} &bull; ${g.student_count} student(s)</div>
          </div>
          <div style="display:flex;gap:0.4rem;">
            <button class="btn btn-outline btn-sm edit-group-btn" data-id="${g.id}">Edit</button>
            <button class="btn btn-danger btn-sm del-group-btn" data-id="${g.id}">Delete</button>
          </div>
        </div>
      `
        )
        .join("")
    : `<p style="color:var(--muted);">No groups yet.</p>`;

  gList.querySelectorAll(".edit-group-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const gid = Number(btn.getAttribute("data-id"));
      const grp = allGroups.find((x) => x.id === gid);
      if (!grp) return;
      const nextName = window.prompt("Edit Group Name:", grp.name);
      if (!nextName || !nextName.trim()) return;
      const nextDesc = window.prompt("Edit Group Description:", grp.description || "");
      try {
        await apiFetch(`/api/admin/groups/${gid}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name: nextName.trim(), description: (nextDesc ?? "").trim() }),
        });
        showToast("Group updated!", "success");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });

  gList.querySelectorAll(".del-group-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await apiFetch(`/api/admin/groups/${btn.getAttribute("data-id")}`, { method: "DELETE" });
        showToast("Group deleted.", "success");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });

  const tbody = document.getElementById("students-tbody");
  tbody.innerHTML = (sData.students || [])
    .map((s) => {
      const assignedIds = new Set((s.groups || []).map((g) => g.id));
      const phoneDigits = String(s.phone || "").replace(/\D/g, "");
      const waDigits = phoneDigits.length === 10 ? `91${phoneDigits}` : phoneDigits;
      const la = s.latest_attempt;
      const waMsg = encodeURIComponent(
        la
          ? `Hello! Progress update from Student Mission 2.0 for ${s.name}:\nTest: ${la.assessment_title}\nScore: ${la.score}/${la.total_marks}\nCorrect: ${la.correct_count}, Wrong: ${la.wrong_count}\nKeep up the great preparation!`
          : `Hello! Greetings from Student Mission 2.0 for ${s.name}. Log in to the Student Portal to access your batch notes and timed quizzes.`
      );
      return `
        <tr>
          <td>
            <strong>${escapeHtml(s.name)}</strong>
            <div><span class="badge ${s.is_active ? "badge-green" : "badge-red"}">${s.is_active ? "Active" : "Inactive"}</span></div>
          </td>
          <td style="font-size:0.84rem;">${escapeHtml(s.email)}<br/>${escapeHtml(s.phone)}</td>
          <td>
            <div class="checkbox-group" data-student-groups="${s.id}">
              ${allGroups
                .map(
                  (g) => `
                <label class="check-pill">
                  <input type="checkbox" value="${g.id}" ${assignedIds.has(g.id) ? "checked" : ""} /> ${escapeHtml(g.name)}
                </label>
              `
                )
                .join("")}
            </div>
          </td>
          <td style="display:flex;gap:0.4rem;flex-wrap:wrap;">
            <button class="btn btn-primary btn-sm save-stu-groups-btn" data-id="${s.id}">Save Groups</button>
            ${waDigits ? `<a href="https://wa.me/${waDigits}?text=${waMsg}" target="_blank" rel="noopener noreferrer" class="btn btn-sm wa-link-btn">WhatsApp Report</a>` : ""}
            <button class="btn btn-outline btn-sm toggle-stu-btn" data-id="${s.id}" data-active="${s.is_active ? 1 : 0}">
              ${s.is_active ? "Deactivate" : "Activate"}
            </button>
          </td>
        </tr>
      `;
    })
    .join("");

  tbody.querySelectorAll(".save-stu-groups-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const sid = btn.getAttribute("data-id");
      const ids = Array.from(
        tbody.querySelectorAll(`[data-student-groups="${sid}"] input[type="checkbox"]:checked`)
      ).map((c) => Number(c.value));
      try {
        await apiFetch(`/api/admin/students/${sid}/groups`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ group_ids: ids }),
        });
        showToast("Student batch groups saved!", "success");
        await loadGroupsAndStudents();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });

  tbody.querySelectorAll(".toggle-stu-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const sid = btn.getAttribute("data-id");
      const currentlyActive = btn.getAttribute("data-active") === "1";
      try {
        await apiFetch(`/api/admin/students/${sid}/status`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ is_active: !currentlyActive }),
        });
        showToast("Student status updated.", "success");
        await loadGroupsAndStudents();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

async function loadNotices() {
  const data = await apiFetch("/api/admin/notices");
  const el = document.getElementById("admin-notices-list");
  el.innerHTML = (data.notices || []).length
    ? data.notices
        .map(
          (n) => `
        <div style="border:1px solid var(--border);border-radius:10px;padding:0.9rem;display:grid;gap:0.4rem;">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.4rem;">
            <div>
              <span class="badge ${n.priority === "urgent" ? "badge-red" : "badge-slate"}">${escapeHtml(n.priority)}</span>
              ${audienceBadge(n)}
            </div>
            <button class="btn btn-danger btn-sm del-notice-btn" data-id="${n.id}">Delete</button>
          </div>
          <strong>${escapeHtml(n.title)}</strong>
          <p style="font-size:0.88rem;color:var(--muted);">${escapeHtml(n.body)}</p>
        </div>
      `
        )
        .join("")
    : `<p style="color:var(--muted);">No notices published yet.</p>`;

  el.querySelectorAll(".del-notice-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await apiFetch(`/api/admin/notices/${btn.getAttribute("data-id")}`, { method: "DELETE" });
        showToast("Notice deleted.", "success");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

async function loadMaterials() {
  const data = await apiFetch("/api/admin/materials");
  const el = document.getElementById("admin-materials-list");
  el.innerHTML = (data.materials || []).length
    ? data.materials
        .map(
          (m) => `
        <div style="border:1px solid var(--border);border-radius:10px;padding:0.9rem;display:grid;gap:0.4rem;">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.4rem;">
            <div>
              <span class="badge badge-indigo">${escapeHtml(m.subject)}</span>
              ${audienceBadge(m)}
            </div>
            <button class="btn btn-danger btn-sm del-mat-btn" data-id="${m.id}">Delete</button>
          </div>
          <strong>${escapeHtml(m.title)}</strong>
          <p style="font-size:0.86rem;color:var(--muted);">${escapeHtml(m.description)}</p>
          <div style="display:flex;gap:0.5rem;flex-wrap:wrap;">
            ${m.file_path ? `<a href="/api/admin/materials/${m.id}/file" class="btn btn-outline btn-sm">Download (${escapeHtml(m.original_filename)})</a>` : ""}
            ${safeHttpUrl(m.external_url) ? `<a href="${escapeHtml(safeHttpUrl(m.external_url))}" target="_blank" rel="noopener noreferrer" class="btn btn-outline btn-sm">External Link</a>` : ""}
          </div>
        </div>
      `
        )
        .join("")
    : `<p style="color:var(--muted);">No study materials published yet.</p>`;

  el.querySelectorAll(".del-mat-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await apiFetch(`/api/admin/materials/${btn.getAttribute("data-id")}`, { method: "DELETE" });
        showToast("Study material deleted.", "success");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

async function loadAssessments() {
  const data = await apiFetch("/api/admin/assessments");
  const items = data.assessments || [];
  const quizzes = items.filter((a) => a.type === "quiz");
  const mocks = items.filter((a) => a.type === "mock_test");

  const renderCard = (a) => `
    <div style="border:1px solid var(--border);border-radius:10px;padding:0.95rem;display:grid;gap:0.5rem;">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.4rem;">
        <div>
          <span class="badge ${a.is_published ? "badge-green" : "badge-slate"}">${a.is_published ? "Published" : "Draft"}</span>
          ${a.type === "mock_test" ? `<span class="badge badge-amber">Fee: ₹${a.price_inr}</span>` : ""}
          ${audienceBadge(a)}
        </div>
        <span style="font-size:0.8rem;color:var(--muted);">${a.time_limit_minutes} Min &bull; ${a.question_count} Qs &bull; ${a.attempt_count} Attempts</span>
      </div>
      <strong>${escapeHtml(a.title)}</strong>
      <p style="font-size:0.85rem;color:var(--muted);">${escapeHtml(a.description)}</p>
      <div style="display:flex;flex-wrap:wrap;gap:0.45rem;">
        <button class="btn btn-primary btn-sm manage-q-btn" data-id="${a.id}">Questions (${a.question_count})</button>
        <button class="btn btn-outline btn-sm toggle-pub-btn" data-id="${a.id}" data-pub="${a.is_published ? 1 : 0}">
          ${a.is_published ? "Unpublish" : "Publish"}
        </button>
        <button class="btn btn-outline btn-sm view-res-btn" data-id="${a.id}" data-title="${escapeHtml(a.title)}">Results</button>
        ${a.has_qr ? `<button class="btn btn-outline btn-sm view-qr-btn" data-id="${a.id}" data-title="${escapeHtml(a.title)}">View QR</button>` : ""}
        <button class="btn btn-danger btn-sm del-ass-btn" data-id="${a.id}">Delete</button>
      </div>
    </div>
  `;

  const qEl = document.getElementById("admin-quizzes-list");
  qEl.innerHTML = quizzes.length ? quizzes.map(renderCard).join("") : `<p style="color:var(--muted);">No quizzes created yet.</p>`;

  const mEl = document.getElementById("admin-mocks-list");
  mEl.innerHTML = mocks.length ? mocks.map(renderCard).join("") : `<p style="color:var(--muted);">No paid mock tests created yet.</p>`;

  const cpnSel = document.getElementById("cpn-assessment");
  if (cpnSel) {
    cpnSel.innerHTML = `<option value="">All Paid Mock Tests</option>` +
      mocks.map((m) => `<option value="${m.id}">${escapeHtml(m.title)} (₹${m.price_inr})</option>`).join("");
  }

  [qEl, mEl].forEach((container) => {
    container.querySelectorAll(".manage-q-btn").forEach((b) =>
      b.addEventListener("click", () => openQuestionModal(Number(b.getAttribute("data-id"))))
    );
    container.querySelectorAll(".toggle-pub-btn").forEach((b) =>
      b.addEventListener("click", async () => {
        try {
          const fd = new FormData();
          fd.append("is_published", b.getAttribute("data-pub") === "1" ? "false" : "true");
          await apiFetch(`/api/admin/assessments/${b.getAttribute("data-id")}`, { method: "PATCH", body: fd });
          showToast("Publish status updated.", "success");
          await loadAssessments();
        } catch (err) {
          showToast(err.message, "error");
        }
      })
    );
    container.querySelectorAll(".view-qr-btn").forEach((b) =>
      b.addEventListener("click", () => {
        const id = b.getAttribute("data-id");
        openInfoModal(
          `QR Code: ${b.getAttribute("data-title")}`,
          `<div style="text-align:center;"><img src="/api/admin/assessments/${id}/qr?t=${Date.now()}" alt="QR" style="max-width:260px;border:1px solid var(--border);border-radius:10px;padding:8px;"/></div>`
        );
      })
    );
    container.querySelectorAll(".view-res-btn").forEach((b) =>
      b.addEventListener("click", async () => {
        const aid = b.getAttribute("data-id");
        const title = b.getAttribute("data-title");
        try {
          const dataRes = await apiFetch(`/api/admin/assessments/${aid}/results`);
          const rows = dataRes.results || [];
          const actionBar = `<div style="margin-bottom:0.75rem;display:flex;justify-content:flex-end;gap:0.5rem;flex-wrap:wrap;">
            ${rows.length >= 1 ? `<button type="button" id="gen-top3-poster-btn" class="btn btn-amber btn-sm">Generate Top 3 Poster</button>` : ""}
            <a href="/api/admin/export/assessments/${aid}/results.csv" class="btn btn-outline btn-sm">Export Results CSV</a>
          </div>`;
          const html = rows.length
            ? `${actionBar}<div class="table-wrap"><table><thead><tr><th>Rank</th><th>Student</th><th>Score</th><th>Flags</th><th>Actions</th></tr></thead><tbody>${rows
                .map((r, i) => {
                  const digits = String(r.student_phone || "").replace(/\D/g, "");
                  const waDigits = digits.length === 10 ? `91${digits}` : digits;
                  const waText = encodeURIComponent(
                    `Student Mission 2.0 — Progress Report\n` +
                    `Student: ${r.student_name}\n` +
                    `Test: ${r.assessment_title || title}\n` +
                    `Score: ${r.score}/${r.total_marks}\n` +
                    `Rank: #${r.rank || i + 1}/${r.total_participants || rows.length} (Percentile: ${r.percentile ?? 0}%)\n` +
                    `Accuracy: ${r.accuracy_pct ?? 0}% | Correct: ${r.correct_count}, Wrong: ${r.wrong_count}\n` +
                    `Keep practicing consistently!`
                  );
                  const flags = Number(r.tab_switches || 0) > 0
                    ? `<span class="badge badge-red">${r.tab_switches} tab switch(es)</span>`
                    : `<span class="badge badge-green">Clean</span>`;
                  return `<tr>
                    <td>#${r.rank || i + 1}</td>
                    <td>${escapeHtml(r.student_name)}<br/><small>${escapeHtml(r.student_email)}</small></td>
                    <td><strong>${r.score}/${r.total_marks}</strong><br/><small>${escapeHtml(formatDate(r.submitted_at))}</small></td>
                    <td>${flags}<br/><small>${escapeHtml(r.status)}</small></td>
                    <td>
                      <div style="display:flex;gap:0.35rem;flex-wrap:wrap;">
                        <button type="button" class="btn btn-amber btn-sm gen-poster-btn" data-idx="${i}">Poster</button>
                        <button type="button" class="btn btn-primary btn-sm issue-cert-btn" data-att-id="${r.id}">Cert</button>
                        ${waDigits ? `<a href="https://wa.me/${waDigits}?text=${waText}" target="_blank" rel="noopener noreferrer" class="btn btn-sm wa-link-btn">WhatsApp</a>` : ""}
                      </div>
                    </td>
                  </tr>`;
                })
                .join("")}</tbody></table></div>`
            : `<p style="color:var(--muted);">No student attempts submitted yet.</p>`;
          openInfoModal(`Leaderboard: ${title}`, html);

          document.getElementById("gen-top3-poster-btn")?.addEventListener("click", async () => {
            currentPosterFilename = `top3-poster-${aid}.png`;
            currentPosterCaption = `Congratulations to our Top 3 Achievers in ${title} at Student Mission 2.0!\nJoin our next Free Scholarship Test: ${window.location.origin}/scholarship`;
            document.getElementById("poster-modal-title").textContent = "Top 3 Achievers Poster";
            await renderTop3PodiumPoster(document.getElementById("poster-canvas"), title, rows.slice(0, 3));
            document.getElementById("poster-modal").classList.add("open");
          });
          document.getElementById("info-modal-body").querySelectorAll(".gen-poster-btn").forEach((pb) => {
            pb.addEventListener("click", async () => {
              const row = rows[Number(pb.getAttribute("data-idx"))];
              if (!row) return;
              currentPosterFilename = `topper-rank${row.rank || 1}-${aid}.png`;
              currentPosterCaption = `Proud moment at Student Mission 2.0! Congratulations to ${row.student_name} for securing Rank #${row.rank || 1} (${row.score}/${row.total_marks}) in ${title}!`;
              document.getElementById("poster-modal-title").textContent = `Topper Poster: ${row.student_name}`;
              await renderSingleTopperPoster(document.getElementById("poster-canvas"), row);
              document.getElementById("poster-modal").classList.add("open");
            });
          });
          document.getElementById("info-modal-body").querySelectorAll(".issue-cert-btn").forEach((cb) => {
            cb.addEventListener("click", async () => {
              try {
                const res = await apiFetch(`/api/admin/attempts/${cb.getAttribute("data-att-id")}/certificate`, { method: "POST" });
                const cert = res.certificate;
                currentPosterFilename = `${cert.code}.png`;
                currentPosterCaption = `Verified Certificate (${cert.code}) issued to ${cert.student_name} for ${cert.assessment_title}. Verify online: ${window.location.origin}/verify/${cert.code}`;
                document.getElementById("poster-modal-title").textContent = `Certificate: ${cert.code}`;
                await renderCertificateCanvas(document.getElementById("poster-canvas"), cert);
                document.getElementById("poster-modal").classList.add("open");
                await loadAdminScholarshipAndCerts();
              } catch (err) {
                showToast(err.message, "error");
              }
            });
          });
        } catch (err) {
          showToast(err.message, "error");
        }
      })
    );
    container.querySelectorAll(".del-ass-btn").forEach((b) =>
      b.addEventListener("click", async () => {
        try {
          await apiFetch(`/api/admin/assessments/${b.getAttribute("data-id")}`, { method: "DELETE" });
          showToast("Assessment deleted.", "success");
          await refreshAll();
        } catch (err) {
          showToast(err.message, "error");
        }
      })
    );
  });
}

async function openQuestionModal(assessmentId) {
  const data = await apiFetch(`/api/admin/assessments/${assessmentId}`);
  const a = data.assessment;
  document.getElementById("q-assessment-id").value = assessmentId;
  document.getElementById("q-modal-title").textContent = `Questions: ${a.title}`;
  aiPreviewQuestions = [];
  document.getElementById("ai-preview-wrap")?.classList.add("hidden");
  const aiListReset = document.getElementById("ai-preview-list");
  if (aiListReset) aiListReset.innerHTML = "";
  const qs = a.questions || [];
  document.getElementById("q-existing-count").textContent = qs.length;
  const list = document.getElementById("q-existing-list");
  list.innerHTML = qs.length
    ? qs
        .map(
          (q, idx) => `
        <div style="border:1px solid var(--border);border-radius:10px;padding:0.75rem;font-size:0.88rem;">
          <div style="display:flex;justify-content:space-between;gap:0.5rem;">
            <strong>Q${idx + 1}. ${escapeHtml(q.question_text)}</strong>
            <button class="btn btn-danger btn-sm del-q-btn" data-qid="${q.id}" style="padding:0.2rem 0.5rem;">&times;</button>
          </div>
          <p style="color:var(--muted);margin-top:0.3rem;">
            A) ${escapeHtml(q.option_a)} &bull; B) ${escapeHtml(q.option_b)} &bull; C) ${escapeHtml(q.option_c)} &bull; D) ${escapeHtml(q.option_d)}
          </p>
          <p style="color:var(--emerald);font-weight:600;font-size:0.82rem;">Answer: ${escapeHtml(q.correct_option)} (${q.marks} Marks)</p>
        </div>
      `
        )
        .join("")
    : `<p style="color:var(--muted);">No questions added yet.</p>`;

  list.querySelectorAll(".del-q-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await apiFetch(`/api/admin/questions/${btn.getAttribute("data-qid")}`, { method: "DELETE" });
        showToast("Question removed.", "success");
        await openQuestionModal(assessmentId);
        await loadAssessments();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });

  document.getElementById("q-modal").classList.add("open");
}

function openInfoModal(title, bodyHtml) {
  document.getElementById("info-modal-title").textContent = title;
  document.getElementById("info-modal-body").innerHTML = bodyHtml;
  document.getElementById("info-modal").classList.add("open");
}

async function loadPayments() {
  const url = currentPayFilter
    ? `/api/admin/payments?status_filter=${encodeURIComponent(currentPayFilter)}`
    : "/api/admin/payments";
  const data = await apiFetch(url);
  const tbody = document.getElementById("payments-tbody");
  const rows = data.payments || [];
  tbody.innerHTML = rows.length
    ? rows
        .map((p) => {
          const badgeCls = p.status === "approved" ? "badge-green" : p.status === "rejected" ? "badge-red" : "badge-amber";
          return `
            <tr>
              <td><strong>${escapeHtml(p.student_name)}</strong><br/><small>${escapeHtml(p.student_email)}<br/>${escapeHtml(p.student_phone)}</small></td>
              <td><strong>${escapeHtml(p.mock_title)}</strong><br/><span class="badge badge-indigo">₹${p.amount_inr}</span></td>
              <td>
                <strong>UTR: ${escapeHtml(p.utr_number)}</strong><br/>
                <small style="color:var(--muted);">${escapeHtml(formatDate(p.created_at))}</small><br/>
                ${p.has_screenshot ? `<button class="btn btn-outline btn-sm view-shot-btn" data-id="${p.id}" style="margin-top:0.35rem;">View Screenshot</button>` : ""}
              </td>
              <td>
                <span class="badge ${badgeCls}">${escapeHtml(p.status)}</span>
                ${p.admin_note ? `<div style="font-size:0.78rem;color:var(--muted);margin-top:0.3rem;">${escapeHtml(p.admin_note)}</div>` : ""}
              </td>
              <td>
                <div style="display:flex;gap:0.4rem;flex-wrap:wrap;">
                  ${p.status !== "approved" ? `<button class="btn btn-success btn-sm review-pay-btn" data-id="${p.id}" data-action="approve">Approve</button>` : ""}
                  ${p.status !== "rejected" ? `<button class="btn btn-danger btn-sm review-pay-btn" data-id="${p.id}" data-action="reject">Reject</button>` : ""}
                </div>
              </td>
            </tr>
          `;
        })
        .join("")
    : `<tr><td colspan="5" style="color:var(--muted);">No payment requests found.</td></tr>`;

  tbody.querySelectorAll(".view-shot-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const pid = btn.getAttribute("data-id");
      openInfoModal(
        "Payment Screenshot Proof",
        `<div style="text-align:center;"><img src="/api/admin/payments/${pid}/screenshot?t=${Date.now()}" alt="Payment Proof" style="max-width:100%;max-height:70vh;border-radius:10px;border:1px solid var(--border);"/></div>`
      );
    });
  });

  tbody.querySelectorAll(".review-pay-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const pid = btn.getAttribute("data-id");
      const action = btn.getAttribute("data-action");
      let admin_note = "";
      if (action === "reject") {
        admin_note = window.prompt("Optional rejection reason for student:") || "";
      }
      try {
        const res = await apiFetch(`/api/admin/payments/${pid}/review`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action, admin_note }),
        });
        showToast(res.message, "success");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

async function loadEnquiries() {
  const statusFilter = document.getElementById("enq-status-filter")?.value || "";
  const url = statusFilter
    ? `/api/admin/enquiries?status_filter=${encodeURIComponent(statusFilter)}`
    : "/api/admin/enquiries";
  const data = await apiFetch(url);
  const tbody = document.getElementById("enquiries-tbody");
  const rows = data.enquiries || [];
  const statuses = ["new", "contacted", "demo_booked", "enrolled", "closed"];
  tbody.innerHTML = rows.length
    ? rows
        .map(
          (e) => `
        <tr>
          <td>
            <strong>${escapeHtml(e.name)}</strong><br/>
            <small>${escapeHtml(e.phone)}</small><br/>
            <small style="color:var(--muted);">${escapeHtml(formatDate(e.created_at))}</small>
          </td>
          <td>${escapeHtml(e.target_program)}<br/><span class="badge badge-slate">${escapeHtml(e.mode)}</span></td>
          <td style="max-width:220px;">${escapeHtml(e.message || "-")}</td>
          <td>
            <div style="display:grid;gap:0.35rem;min-width:170px;">
              <select class="enq-status-sel" data-id="${e.id}" style="padding:0.35rem 0.5rem;border:1px solid var(--border);border-radius:6px;font-size:0.82rem;">
                ${statuses.map((st) => `<option value="${st}" ${(e.status || "new") === st ? "selected" : ""}>${st.replace("_", " ")}</option>`).join("")}
              </select>
              <input class="enq-note-inp" data-id="${e.id}" value="${escapeHtml(e.admin_note || "")}" placeholder="Follow-up note..." style="padding:0.35rem 0.5rem;border:1px solid var(--border);border-radius:6px;font-size:0.82rem;" />
            </div>
          </td>
          <td>
            <div style="display:flex;gap:0.35rem;flex-wrap:wrap;">
              <button type="button" class="btn btn-primary btn-sm save-enq-btn" data-id="${e.id}">Save</button>
              <button type="button" class="btn btn-danger btn-sm del-enq-btn" data-id="${e.id}">Delete</button>
            </div>
          </td>
        </tr>
      `
        )
        .join("")
    : `<tr><td colspan="5" style="color:var(--muted);">No demo enquiries found.</td></tr>`;

  tbody.querySelectorAll(".save-enq-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.getAttribute("data-id");
      const statusVal = tbody.querySelector(`.enq-status-sel[data-id="${id}"]`).value;
      const noteVal = tbody.querySelector(`.enq-note-inp[data-id="${id}"]`).value.trim();
      try {
        await apiFetch(`/api/admin/enquiries/${id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: statusVal, admin_note: noteVal }),
        });
        showToast("Enquiry updated.", "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
  tbody.querySelectorAll(".del-enq-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await apiFetch(`/api/admin/enquiries/${btn.getAttribute("data-id")}`, { method: "DELETE" });
        showToast("Enquiry deleted.", "success");
        await refreshAll();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

async function loadAdminDoubts() {
  const url = currentDoubtFilter
    ? `/api/admin/doubts?status_filter=${encodeURIComponent(currentDoubtFilter)}`
    : "/api/admin/doubts";
  const data = await apiFetch(url);
  const list = data.doubts || [];
  const el = document.getElementById("admin-doubts-list");
  if (!el) return;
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
              <button type="button" class="btn btn-outline btn-sm adm-dbt-status" data-id="${d.id}" data-next="${d.status === "resolved" ? "open" : "resolved"}">
                ${d.status === "resolved" ? "Reopen" : "Mark Resolved"}
              </button>
              <button type="button" class="btn btn-danger btn-sm adm-dbt-del" data-id="${d.id}">Delete</button>
            </div>
          </div>
          <strong>${escapeHtml(d.title)}</strong>
          <p style="font-size:0.88rem;color:var(--muted);white-space:pre-line;">${escapeHtml(d.body)}</p>
          ${d.has_image ? `<img class="doubt-img" src="/api/admin/doubts/${d.id}/image" alt="Student doubt photo" />` : ""}
          <small style="color:var(--muted);font-size:0.78rem;">From <strong>${escapeHtml(d.student_name)}</strong> (${escapeHtml(d.student_email)}) &bull; ${escapeHtml(formatDate(d.created_at))}</small>
          ${
            d.replies.length
              ? `<div style="display:grid;gap:0.45rem;">
                  ${d.replies
                    .map(
                      (r) => `<div class="doubt-reply ${r.author_role === "admin" ? "admin-reply" : ""}">
                        <strong>${escapeHtml(r.author_name)} ${r.author_role === "admin" ? `<span class="badge badge-indigo">Faculty</span>` : ""}</strong>
                        <p style="white-space:pre-line;">${escapeHtml(r.body)}</p>
                        ${r.has_image ? `<img class="doubt-img" src="/api/admin/doubt-replies/${r.id}/image" alt="Reply photo" />` : ""}
                        <small style="color:var(--muted);font-size:0.74rem;">${escapeHtml(formatDate(r.created_at))}</small>
                      </div>`
                    )
                    .join("")}
                </div>`
              : ""
          }
          <form class="adm-reply-form" data-id="${d.id}" style="display:grid;gap:0.5rem;border-top:1px solid var(--border);padding-top:0.65rem;">
            <textarea name="body" rows="2" required minlength="2" maxlength="3000" placeholder="Write faculty solution / explanation..." style="width:100%;padding:0.5rem 0.65rem;border:1px solid var(--border);border-radius:8px;font-size:0.88rem;"></textarea>
            <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.5rem;">
              <div style="display:flex;gap:0.6rem;align-items:center;flex-wrap:wrap;">
                <input name="image" type="file" accept=".png,.jpg,.jpeg,.webp" style="font-size:0.78rem;max-width:210px;" />
                <label class="check-pill" style="padding:0.28rem 0.55rem;font-size:0.78rem;"><input name="mark_resolved" type="checkbox" checked /> Mark Resolved</label>
              </div>
              <button type="submit" class="btn btn-primary btn-sm">Send Reply</button>
            </div>
          </form>
        </article>
      `
        )
        .join("")
    : `<div class="card"><p style="color:var(--muted);">No student doubts in this view.</p></div>`;

  el.querySelectorAll(".adm-dbt-status").forEach((b) => {
    b.addEventListener("click", async () => {
      try {
        await apiFetch(`/api/admin/doubts/${b.getAttribute("data-id")}/status`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: b.getAttribute("data-next") }),
        });
        showToast("Doubt status updated.", "success");
        await loadAdminDoubts();
        await loadOverview();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
  el.querySelectorAll(".adm-dbt-del").forEach((b) => {
    b.addEventListener("click", async () => {
      try {
        await apiFetch(`/api/admin/doubts/${b.getAttribute("data-id")}`, { method: "DELETE" });
        showToast("Doubt deleted.", "success");
        await loadAdminDoubts();
        await loadOverview();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
  el.querySelectorAll(".adm-reply-form").forEach((form) => {
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData();
      fd.append("body", form.body.value.trim());
      fd.append("mark_resolved", form.mark_resolved.checked ? "true" : "false");
      if (form.image.files.length) fd.append("image", form.image.files[0]);
      try {
        await apiFetch(`/api/admin/doubts/${form.getAttribute("data-id")}/reply`, { method: "POST", body: fd });
        showToast("Faculty reply sent!", "success");
        await loadAdminDoubts();
        await loadOverview();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

async function loadAdminPrivacyRequests() {
  const data = await apiFetch("/api/admin/privacy-requests");
  const tbody = document.getElementById("admin-privacy-tbody");
  if (!tbody) return;
  const rows = data.requests || [];
  const statuses = ["pending", "in_review", "completed", "rejected"];
  tbody.innerHTML = rows.length
    ? rows
        .map(
          (r) => `
        <tr>
          <td>
            <strong>${escapeHtml(r.student_name)}</strong><br/>
            <small>${escapeHtml(r.student_email)}</small><br/>
            <small>${escapeHtml(r.student_phone)}</small>
          </td>
          <td>
            <span class="badge ${r.request_type === "deletion" ? "badge-red" : "badge-indigo"}" style="text-transform:capitalize;">${escapeHtml(r.request_type)}</span>
            <p style="font-size:0.84rem;color:var(--muted);margin-top:0.3rem;">${escapeHtml(r.details || "-")}</p>
            <small style="color:var(--muted);font-size:0.74rem;">${escapeHtml(formatDate(r.created_at))}</small>
          </td>
          <td>
            <div style="display:grid;gap:0.35rem;min-width:170px;">
              <select class="priv-status-sel" data-id="${r.id}" style="padding:0.35rem 0.5rem;border:1px solid var(--border);border-radius:6px;font-size:0.82rem;">
                ${statuses.map((st) => `<option value="${st}" ${r.status === st ? "selected" : ""}>${st.replace("_", " ")}</option>`).join("")}
              </select>
              <input class="priv-note-inp" data-id="${r.id}" value="${escapeHtml(r.admin_note || "")}" placeholder="Officer remark..." style="padding:0.35rem 0.5rem;border:1px solid var(--border);border-radius:6px;font-size:0.82rem;" />
            </div>
          </td>
          <td><button type="button" class="btn btn-primary btn-sm save-priv-btn" data-id="${r.id}">Update</button></td>
        </tr>
      `
        )
        .join("")
    : `<tr><td colspan="4" style="color:var(--muted);">No DPDP privacy requests yet.</td></tr>`;

  tbody.querySelectorAll(".save-priv-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.getAttribute("data-id");
      const statusVal = tbody.querySelector(`.priv-status-sel[data-id="${id}"]`).value;
      const noteVal = tbody.querySelector(`.priv-note-inp[data-id="${id}"]`).value.trim();
      try {
        await apiFetch(`/api/admin/privacy-requests/${id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: statusVal, admin_note: noteVal }),
        });
        showToast("Privacy request updated.", "success");
        await loadAdminPrivacyRequests();
        await loadOverview();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

async function loadSiteContent() {
  const data = await apiFetch("/api/admin/site-content");
  const s = data.settings || {};

  document.getElementById("adm-teacher-name").value = s.teacher_name || "";
  document.getElementById("adm-teacher-title").value = s.teacher_title || "";
  document.getElementById("adm-teacher-qual").value = s.teacher_qualification || "";
  document.getElementById("adm-teacher-exp").value = s.teacher_experience || "";
  document.getElementById("adm-teacher-bio").value = s.teacher_bio || "";
  document.getElementById("adm-teacher-achievements").value = (s.teacher_achievements || []).join("\n");
  const photoPreview = document.getElementById("adm-teacher-photo-preview");
  if (s.has_photo) {
    photoPreview.src = `/api/public/teacher-photo?t=${Date.now()}`;
    photoPreview.classList.remove("hidden");
  } else {
    photoPreview.classList.add("hidden");
  }

  document.getElementById("set-name").value = s.institute_name || "";
  document.getElementById("set-tagline").value = s.tagline || "";
  document.getElementById("set-announcement").value = s.announcement_text || "";
  document.getElementById("set-phone").value = s.phone || "";
  document.getElementById("set-whatsapp").value = s.whatsapp || "";
  document.getElementById("set-email").value = s.email || "";
  document.getElementById("set-address").value = s.address || "";
  document.getElementById("set-timings").value = s.timings || "";

  const mentors = data.mentors || [];
  const mList = document.getElementById("admin-mentors-list");
  mList.innerHTML = mentors.length
    ? mentors
        .map(
          (m) => `
        <div style="border:1px solid var(--border);border-radius:10px;padding:0.85rem;display:grid;gap:0.35rem;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:0.4rem;flex-wrap:wrap;">
            <div>
              <span class="badge ${m.is_active ? "badge-green" : "badge-slate"}">${m.is_active ? "Visible" : "Hidden"}</span>
              <span class="badge badge-indigo">${escapeHtml(m.role_badge)}</span>
            </div>
            <div style="display:flex;gap:0.4rem;">
              <button class="btn btn-outline btn-sm edit-mentor-btn" data-id="${m.id}">Edit</button>
              <button class="btn btn-danger btn-sm del-mentor-btn" data-id="${m.id}">Delete</button>
            </div>
          </div>
          <strong>${escapeHtml(m.name)}</strong>
          <small style="color:var(--muted);">${escapeHtml(m.qualification)}</small>
          <p style="font-size:0.86rem;color:var(--muted);">${escapeHtml(m.bio)}</p>
        </div>
      `
        )
        .join("")
    : `<p style="color:var(--muted);">No mentor cards added yet.</p>`;

  mList.querySelectorAll(".edit-mentor-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const m = mentors.find((x) => x.id === Number(btn.getAttribute("data-id")));
      if (!m) return;
      document.getElementById("mentor-id").value = m.id;
      document.getElementById("mentor-name").value = m.name;
      document.getElementById("mentor-role").value = m.role_badge;
      document.getElementById("mentor-qual").value = m.qualification;
      document.getElementById("mentor-bio").value = m.bio;
      document.getElementById("mentor-active").checked = Boolean(m.is_active);
      document.getElementById("mentor-form-title").textContent = `Edit Mentor: ${m.name}`;
      document.getElementById("mentor-submit-btn").textContent = "Update Mentor";
      document.getElementById("mentor-cancel-edit").classList.remove("hidden");
    });
  });

  mList.querySelectorAll(".del-mentor-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await apiFetch(`/api/admin/mentors/${btn.getAttribute("data-id")}`, { method: "DELETE" });
        showToast("Mentor deleted.", "success");
        await loadSiteContent();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });

  const tracks = data.track_records || [];
  const tList = document.getElementById("admin-tracks-list");
  tList.innerHTML = tracks.length
    ? tracks
        .map(
          (r) => `
        <div style="border:1px solid var(--border);border-radius:10px;padding:0.85rem;display:grid;gap:0.35rem;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:0.4rem;flex-wrap:wrap;">
            <div>
              <span class="badge ${r.is_active ? "badge-green" : "badge-slate"}">${r.is_active ? "Visible" : "Hidden"}</span>
              <span class="badge badge-amber">${escapeHtml(r.badge)}</span>
            </div>
            <div style="display:flex;gap:0.4rem;">
              <button class="btn btn-outline btn-sm edit-track-btn" data-id="${r.id}">Edit</button>
              <button class="btn btn-danger btn-sm del-track-btn" data-id="${r.id}">Delete</button>
            </div>
          </div>
          <strong>${escapeHtml(r.title_name)}</strong>
          <p style="font-size:0.86rem;color:var(--muted);">${escapeHtml(r.description)}</p>
        </div>
      `
        )
        .join("")
    : `<p style="color:var(--muted);">No track records added yet.</p>`;

  tList.querySelectorAll(".edit-track-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const r = tracks.find((x) => x.id === Number(btn.getAttribute("data-id")));
      if (!r) return;
      document.getElementById("track-id").value = r.id;
      document.getElementById("track-badge").value = r.badge;
      document.getElementById("track-name").value = r.title_name;
      document.getElementById("track-desc").value = r.description;
      document.getElementById("track-active").checked = Boolean(r.is_active);
      document.getElementById("track-form-title").textContent = `Edit Track Record: ${r.title_name}`;
      document.getElementById("track-submit-btn").textContent = "Update Track Record";
      document.getElementById("track-cancel-edit").classList.remove("hidden");
    });
  });

  tList.querySelectorAll(".del-track-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await apiFetch(`/api/admin/track-records/${btn.getAttribute("data-id")}`, { method: "DELETE" });
        showToast("Track record deleted.", "success");
        await loadSiteContent();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

function resetMentorForm() {
  document.getElementById("mentor-id").value = "";
  document.getElementById("mentor-form").reset();
  document.getElementById("mentor-active").checked = true;
  document.getElementById("mentor-form-title").textContent = "Add Mentor";
  document.getElementById("mentor-submit-btn").textContent = "Save Mentor";
  document.getElementById("mentor-cancel-edit").classList.add("hidden");
}

function resetTrackForm() {
  document.getElementById("track-id").value = "";
  document.getElementById("track-form").reset();
  document.getElementById("track-active").checked = true;
  document.getElementById("track-form-title").textContent = "Add Track Record / Review";
  document.getElementById("track-submit-btn").textContent = "Save Track Record";
  document.getElementById("track-cancel-edit").classList.add("hidden");
}

async function loadCoupons() {
  const el = document.getElementById("admin-coupons-list");
  if (!el) return;
  const data = await apiFetch("/api/admin/coupons");
  const rows = data.coupons || [];
  el.innerHTML = rows.length
    ? rows
        .map(
          (c) => `<div style="border:1px solid var(--border);border-radius:10px;padding:0.85rem;display:grid;gap:0.35rem;">
            <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.4rem;">
              <div>
                <strong style="font-size:1rem;">${escapeHtml(c.code)}</strong>
                <span class="badge ${c.discount_percent === 100 ? "badge-green" : "badge-amber"}">${c.discount_percent}% OFF</span>
                <span class="badge ${c.is_active ? "badge-indigo" : "badge-slate"}">${c.is_active ? "Active" : "Paused"}</span>
              </div>
              <div style="display:flex;gap:0.35rem;">
                <button type="button" class="btn btn-outline btn-sm toggle-cpn-btn" data-id="${c.id}" data-active="${c.is_active ? 1 : 0}">${c.is_active ? "Pause" : "Activate"}</button>
                <button type="button" class="btn btn-danger btn-sm del-cpn-btn" data-id="${c.id}">Delete</button>
              </div>
            </div>
            <small style="color:var(--muted);">
              Used: <strong>${c.used_count}</strong>${c.max_uses > 0 ? ` / ${c.max_uses}` : " (Unlimited)"} &bull;
              For: <strong>${escapeHtml(c.assessment_title || "All Paid Mock Tests")}</strong>
              ${c.expires_at ? ` &bull; Expires: <strong>${escapeHtml(c.expires_at)}</strong>` : ""}
            </small>
          </div>`
        )
        .join("")
    : `<p style="color:var(--muted);">No coupon codes created yet.</p>`;

  el.querySelectorAll(".toggle-cpn-btn").forEach((b) => {
    b.addEventListener("click", async () => {
      try {
        await apiFetch(`/api/admin/coupons/${b.getAttribute("data-id")}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ is_active: b.getAttribute("data-active") !== "1" }),
        });
        showToast("Coupon updated.", "success");
        await loadCoupons();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
  el.querySelectorAll(".del-cpn-btn").forEach((b) => {
    b.addEventListener("click", async () => {
      try {
        await apiFetch(`/api/admin/coupons/${b.getAttribute("data-id")}`, { method: "DELETE" });
        showToast("Coupon deleted.", "success");
        await loadCoupons();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

async function loadAdminScholarshipAndCerts() {
  const sData = await apiFetch("/api/admin/scholarship");
  const c = sData.campaign;
  if (c && document.getElementById("sch-f-title")) {
    document.getElementById("sch-f-active").checked = Boolean(c.is_active);
    document.getElementById("sch-f-badge").value = c.badge_text || "";
    document.getElementById("sch-f-title").value = c.title || "";
    document.getElementById("sch-f-subtitle").value = c.subtitle || "";
    document.getElementById("sch-f-date").value = c.exam_date_iso || "";
    document.getElementById("sch-f-duration").value = c.duration_minutes || 45;
    document.getElementById("sch-f-mode").value = c.mode || "";
    document.getElementById("sch-f-syllabus").value = (c.syllabus_items || []).join("\n");
    document.getElementById("sch-f-prizes").value = (c.prizes || []).join("\n");
    document.getElementById("sch-f-coupon-hint").value = c.reward_coupon_hint || "";
    document.getElementById("sch-f-note").value = c.registration_note || "";
  }
  const cList = document.getElementById("admin-certs-list");
  if (!cList) return;
  const certs = (await apiFetch("/api/admin/certificates")).certificates || [];
  cList.innerHTML = certs.length
    ? certs
        .map(
          (ct) => `<div style="border:1px solid var(--border);border-radius:10px;padding:0.75rem;display:grid;gap:0.3rem;font-size:0.84rem;">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:0.4rem;flex-wrap:wrap;">
              <strong>${escapeHtml(ct.code)}</strong>
              <span class="badge badge-green">${ct.percentage}%${ct.rank ? ` • #${ct.rank}` : ""}</span>
            </div>
            <div><strong>${escapeHtml(ct.student_name)}</strong> &mdash; ${escapeHtml(ct.assessment_title)}</div>
            <div style="display:flex;gap:0.35rem;flex-wrap:wrap;">
              <button type="button" class="btn btn-primary btn-sm adm-view-cert" data-code="${escapeHtml(ct.code)}">Preview PNG</button>
              <a href="/verify/${encodeURIComponent(ct.code)}" target="_blank" rel="noopener" class="btn btn-outline btn-sm">Verify Link</a>
              <button type="button" class="btn btn-danger btn-sm adm-revoke-cert" data-id="${ct.id}">Revoke</button>
            </div>
          </div>`
        )
        .join("")
    : `<p style="color:var(--muted);font-size:0.88rem;">No certificates issued yet. Issue one from any test's Results modal!</p>`;

  cList.querySelectorAll(".adm-view-cert").forEach((b) => {
    b.addEventListener("click", async () => {
      const ct = certs.find((x) => x.code === b.getAttribute("data-code"));
      if (!ct) return;
      currentPosterFilename = `${ct.code}.png`;
      currentPosterCaption = `Verified Certificate (${ct.code}) for ${ct.student_name}. Verify online: ${window.location.origin}/verify/${ct.code}`;
      document.getElementById("poster-modal-title").textContent = `Certificate: ${ct.code}`;
      await renderCertificateCanvas(document.getElementById("poster-canvas"), ct);
      document.getElementById("poster-modal").classList.add("open");
    });
  });
  cList.querySelectorAll(".adm-revoke-cert").forEach((b) => {
    b.addEventListener("click", async () => {
      try {
        await apiFetch(`/api/admin/certificates/${b.getAttribute("data-id")}`, { method: "DELETE" });
        showToast("Certificate revoked.", "success");
        await loadAdminScholarshipAndCerts();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

async function loadAdminFeesAndDropdowns() {
  const [fData, sData] = await Promise.all([
    apiFetch(currentFeeFilter ? `/api/admin/fees?status_filter=${encodeURIComponent(currentFeeFilter)}` : "/api/admin/fees"),
    apiFetch("/api/admin/students"),
  ]);
  const stuSel = document.getElementById("fee-student");
  if (stuSel) {
    const prev = stuSel.value;
    stuSel.innerHTML = `<option value="">— Select Student —</option>` +
      (sData.students || []).map((s) => `<option value="${s.id}">${escapeHtml(s.name)} (${escapeHtml(s.phone)})</option>`).join("");
    if (prev) stuSel.value = prev;
  }
  const grpSel = document.getElementById("fee-group");
  if (grpSel) {
    const prev = grpSel.value;
    grpSel.innerHTML = `<option value="">— Select Batch —</option>` +
      allGroups.map((g) => `<option value="${g.id}">${escapeHtml(g.name)}</option>`).join("");
    if (prev) grpSel.value = prev;
  }
  const sm = fData.summary || {};
  const kpi = document.getElementById("adm-fees-kpi");
  if (kpi) {
    kpi.innerHTML = `
      <div class="kpi-card"><small>Total Billed</small><strong>₹${sm.total_due || 0}</strong></div>
      <div class="kpi-card"><small>Collected</small><strong style="color:var(--emerald);">₹${sm.total_collected || 0}</strong></div>
      <div class="kpi-card"><small>Pending</small><strong style="color:var(--rose);">₹${sm.total_pending || 0}</strong></div>
      <div class="kpi-card"><small>Due / Partial / Paid</small><strong>${sm.due_count || 0} / ${sm.partial_count || 0} / ${sm.paid_count || 0}</strong></div>
    `;
  }
  const tbody = document.getElementById("adm-fees-tbody");
  if (!tbody) return;
  const fees = fData.fees || [];
  tbody.innerHTML = fees.length
    ? fees
        .map((f) => {
          const cls = f.status === "paid" ? "badge-green" : f.status === "partial" ? "badge-amber" : "badge-red";
          const digits = String(f.student_phone || "").replace(/\D/g, "");
          const waDigits = digits.length === 10 ? `91${digits}` : digits;
          const waText = encodeURIComponent(
            f.status === "paid"
              ? `Hello! Thank you for paying ₹${f.amount_paid} for ${f.title} (${f.month_label}). Receipt No: ${f.receipt_no}. — Student Mission 2.0`
              : `Gentle Reminder from Student Mission 2.0:\nFee for ${f.student_name} — ${f.title} (${f.month_label})\nPending Balance: ₹${f.balance} (Total ₹${f.amount_due}, Paid ₹${f.amount_paid}).\nPlease pay at your earliest convenience. Thank you!`
          );
          return `<tr>
            <td><strong>${escapeHtml(f.receipt_no)}</strong><br/><small>${escapeHtml(f.student_name)} (${escapeHtml(f.student_phone)})</small></td>
            <td>${escapeHtml(f.month_label)}<br/><small>${escapeHtml(f.title)}</small></td>
            <td>Due: ₹${f.amount_due} | Paid: ₹${f.amount_paid}<br/><strong style="color:${f.balance > 0 ? "var(--rose)" : "var(--emerald)"};">Bal: ₹${f.balance}</strong></td>
            <td><span class="badge ${cls}">${escapeHtml(f.status)}</span></td>
            <td>
              <div style="display:flex;gap:0.35rem;flex-wrap:wrap;">
                ${f.status !== "paid" ? `<button type="button" class="btn btn-success btn-sm fee-pay-btn" data-id="${f.id}" data-due="${f.amount_due}">Mark Paid</button>` : ""}
                <button type="button" class="btn btn-primary btn-sm fee-rcpt-btn" data-id="${f.id}">Receipt</button>
                ${waDigits ? `<a href="https://wa.me/${waDigits}?text=${waText}" target="_blank" rel="noopener noreferrer" class="btn btn-sm wa-link-btn">WhatsApp</a>` : ""}
                <button type="button" class="btn btn-outline btn-sm fee-email-btn" data-id="${f.id}">Email</button>
                <button type="button" class="btn btn-danger btn-sm fee-del-btn" data-id="${f.id}">Delete</button>
              </div>
            </td>
          </tr>`;
        })
        .join("")
    : `<tr><td colspan="5" style="color:var(--muted);">No fee records found.</td></tr>`;

  tbody.querySelectorAll(".fee-pay-btn").forEach((b) => {
    b.addEventListener("click", async () => {
      const due = Number(b.getAttribute("data-due"));
      const raw = window.prompt(`Enter total amount paid (max ₹${due}):`, String(due));
      if (raw === null) return;
      const mode = window.prompt("Payment mode (Cash / UPI / Bank Transfer):", "Cash") || "Cash";
      try {
        const res = await apiFetch(`/api/admin/fees/${b.getAttribute("data-id")}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ amount_paid: Math.max(0, Number(raw) || 0), payment_mode: mode }),
        });
        showToast(res.message, "success");
        await loadAdminFeesAndDropdowns();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
  tbody.querySelectorAll(".fee-rcpt-btn").forEach((b) => {
    b.addEventListener("click", async () => {
      const fee = fees.find((x) => x.id === Number(b.getAttribute("data-id")));
      if (!fee) return;
      currentPosterFilename = `${fee.receipt_no}.png`;
      currentPosterCaption = `Tuition Fee Receipt ${fee.receipt_no} for ${fee.student_name} (${fee.month_label}) — Paid ₹${fee.amount_paid}/₹${fee.amount_due}.`;
      document.getElementById("poster-modal-title").textContent = `Receipt: ${fee.receipt_no}`;
      await renderFeeReceiptCanvas(document.getElementById("poster-canvas"), fee);
      document.getElementById("poster-modal").classList.add("open");
    });
  });
  tbody.querySelectorAll(".fee-email-btn").forEach((b) => {
    b.addEventListener("click", async () => {
      try {
        const res = await apiFetch(`/api/admin/fees/${b.getAttribute("data-id")}/remind`, { method: "POST" });
        showToast(res.message, res.sent ? "success" : "error");
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
  tbody.querySelectorAll(".fee-del-btn").forEach((b) => {
    b.addEventListener("click", async () => {
      try {
        await apiFetch(`/api/admin/fees/${b.getAttribute("data-id")}`, { method: "DELETE" });
        showToast("Fee record deleted.", "success");
        await loadAdminFeesAndDropdowns();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

async function loadAdminQotdAndFlashcards() {
  const qRes = await apiFetch("/api/admin/qotd");
  const qList = document.getElementById("adm-qotd-list");
  if (qList) {
    const items = qRes.items || [];
    qList.innerHTML = items.length
      ? items
          .map(
            (q) => `<div style="border:1px solid var(--border);border-radius:8px;padding:0.65rem;font-size:0.84rem;display:grid;gap:0.25rem;">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:0.4rem;">
                <span class="badge badge-amber">${escapeHtml(q.q_date)}</span>
                <button type="button" class="btn btn-danger btn-sm del-qotd-btn" data-id="${q.id}" style="padding:0.15rem 0.5rem;">&times;</button>
              </div>
              <strong>${escapeHtml(q.question_text)}</strong>
              <small style="color:var(--muted);">Ans: ${escapeHtml(q.correct_option)} &bull; ${q.correct_answers}/${q.total_answers} correct</small>
            </div>`
          )
          .join("")
      : `<p style="color:var(--muted);font-size:0.84rem;">No scheduled QOTDs yet (portal auto-rotates published quiz questions daily).</p>`;
    qList.querySelectorAll(".del-qotd-btn").forEach((b) => {
      b.addEventListener("click", async () => {
        await apiFetch(`/api/admin/qotd/${b.getAttribute("data-id")}`, { method: "DELETE" });
        await loadAdminQotdAndFlashcards();
      });
    });
  }
  const fRes = await apiFetch("/api/admin/flashcards");
  const fList = document.getElementById("adm-flash-list");
  if (fList) {
    const decks = fRes.decks || [];
    fList.innerHTML = decks.length
      ? decks
          .map(
            (d) => `<div style="border:1px solid var(--border);border-radius:8px;padding:0.65rem;font-size:0.84rem;display:flex;justify-content:space-between;align-items:center;gap:0.5rem;">
              <div><strong>${escapeHtml(d.title)}</strong><br/><small style="color:var(--muted);">${escapeHtml(d.subject)} &bull; ${(d.cards || []).length} cards</small></div>
              <button type="button" class="btn btn-danger btn-sm del-af-btn" data-id="${d.id}">Delete</button>
            </div>`
          )
          .join("")
      : `<p style="color:var(--muted);font-size:0.84rem;">No curated decks published yet.</p>`;
    fList.querySelectorAll(".del-af-btn").forEach((b) => {
      b.addEventListener("click", async () => {
        await apiFetch(`/api/admin/flashcards/${b.getAttribute("data-id")}`, { method: "DELETE" });
        await loadAdminQotdAndFlashcards();
      });
    });
  }
}

async function refreshAll() {
  await Promise.all([
    loadOverview(),
    loadBatches(),
    loadSiteContent(),
    loadGroupsAndStudents(),
    loadNotices(),
    loadMaterials(),
    loadAssessments(),
    loadPayments(),
    loadAdminFeesAndDropdowns(),
    loadAdminQotdAndFlashcards(),
    loadCoupons(),
    loadAdminScholarshipAndCerts(),
    loadAdminDoubts(),
    loadEnquiries(),
    loadAdminPrivacyRequests(),
  ]);
}

async function init() {
  document.querySelectorAll(".portal-nav button, .jump-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.getAttribute("data-tab")));
  });

  bindTargetAllToggle("not-target-all", "not-groups-picker");
  bindTargetAllToggle("mat-target-all", "mat-groups-picker");
  bindTargetAllToggle("qz-target-all", "qz-groups-picker");
  bindTargetAllToggle("mk-target-all", "mk-groups-picker");

  document.getElementById("q-modal-close").addEventListener("click", () => document.getElementById("q-modal").classList.remove("open"));
  document.getElementById("info-modal-close").addEventListener("click", () => document.getElementById("info-modal").classList.remove("open"));
  document.getElementById("poster-modal-close")?.addEventListener("click", () => document.getElementById("poster-modal").classList.remove("open"));
  document.getElementById("poster-download-btn")?.addEventListener("click", () => {
    downloadCanvasPng(document.getElementById("poster-canvas"), currentPosterFilename);
  });
  document.getElementById("poster-copy-caption-btn")?.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(currentPosterCaption);
      showToast("Social caption copied!", "success");
    } catch {
      showToast("Copy failed — select caption manually.", "error");
    }
  });
  document.getElementById("scholarship-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await apiFetch("/api/admin/scholarship", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          is_active: document.getElementById("sch-f-active").checked,
          badge_text: document.getElementById("sch-f-badge").value.trim(),
          title: document.getElementById("sch-f-title").value.trim(),
          subtitle: document.getElementById("sch-f-subtitle").value.trim(),
          exam_date_iso: document.getElementById("sch-f-date").value.trim(),
          duration_minutes: Number(document.getElementById("sch-f-duration").value || 45),
          mode: document.getElementById("sch-f-mode").value.trim(),
          syllabus_items: document.getElementById("sch-f-syllabus").value.split("\n").map((s) => s.trim()).filter(Boolean),
          prizes: document.getElementById("sch-f-prizes").value.split("\n").map((s) => s.trim()).filter(Boolean),
          reward_coupon_hint: document.getElementById("sch-f-coupon-hint").value.trim(),
          registration_note: document.getElementById("sch-f-note").value.trim(),
        }),
      });
      showToast(res.message, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });
  document.getElementById("admin-refresh-btn").addEventListener("click", refreshAll);

  document.querySelectorAll(".pay-filter-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".pay-filter-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      currentPayFilter = btn.getAttribute("data-status") || "";
      loadPayments();
    });
  });

  document.querySelectorAll(".doubt-filter-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".doubt-filter-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      currentDoubtFilter = btn.getAttribute("data-status") || "";
      loadAdminDoubts();
    });
  });

  document.getElementById("enq-status-filter")?.addEventListener("change", loadEnquiries);

  document.querySelectorAll(".fee-filter-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".fee-filter-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      currentFeeFilter = btn.getAttribute("data-status") || "";
      loadAdminFeesAndDropdowns();
    });
  });
  document.getElementById("adm-fee-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const sidVal = document.getElementById("fee-student").value;
    const gidVal = document.getElementById("fee-group").value;
    try {
      const res = await apiFetch("/api/admin/fees", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          student_id: sidVal ? Number(sidVal) : null,
          group_id: !sidVal && gidVal ? Number(gidVal) : null,
          month_label: document.getElementById("fee-month").value.trim(),
          title: document.getElementById("fee-title").value.trim() || "Monthly Tuition Fee",
          amount_due: Number(document.getElementById("fee-due").value || 0),
          amount_paid: Number(document.getElementById("fee-paid").value || 0),
          due_date: document.getElementById("fee-due-date").value || "",
          payment_mode: document.getElementById("fee-mode").value || "",
        }),
      });
      e.target.reset();
      showToast(res.message, "success");
      await loadAdminFeesAndDropdowns();
    } catch (err) {
      showToast(err.message, "error");
    }
  });
  const qDateEl = document.getElementById("qotd-date");
  if (qDateEl && !qDateEl.value) qDateEl.value = new Date().toISOString().slice(0, 10);
  document.getElementById("qotd-ai-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = document.getElementById("qotd-ai-btn");
    btn.disabled = true;
    btn.textContent = "Generating...";
    try {
      const res = await apiFetch("/api/admin/qotd/ai-generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          q_date: document.getElementById("qotd-date").value,
          topic: document.getElementById("qotd-topic").value.trim(),
          bonus_xp: Number(document.getElementById("qotd-xp").value || 15),
        }),
      });
      showToast(res.message, "success");
      await loadAdminQotdAndFlashcards();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Generate & Schedule with Gemini";
    }
  });
  document.getElementById("adm-flash-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = document.getElementById("af-gen-btn");
    btn.disabled = true;
    btn.textContent = "Generating...";
    try {
      const res = await apiFetch("/api/admin/flashcards/ai-generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          chapter: document.getElementById("af-chapter").value.trim(),
          subject: document.getElementById("af-subject").value.trim() || "General",
          card_count: Number(document.getElementById("af-count").value || 8),
        }),
      });
      e.target.reset();
      showToast(res.message, "success");
      await loadAdminQotdAndFlashcards();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Generate & Publish to All Students";
    }
  });

  document.getElementById("coupon-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const assessVal = document.getElementById("cpn-assessment").value;
    try {
      const res = await apiFetch("/api/admin/coupons", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          code: document.getElementById("cpn-code").value.trim().toUpperCase(),
          discount_percent: Number(document.getElementById("cpn-discount").value || 50),
          max_uses: Number(document.getElementById("cpn-max-uses").value || 0),
          expires_at: document.getElementById("cpn-expiry").value || "",
          assessment_id: assessVal ? Number(assessVal) : null,
        }),
      });
      e.target.reset();
      showToast(res.message, "success");
      await loadCoupons();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Login
  const adminLoginFormEl = document.getElementById("admin-login-form");
  adminLoginFormEl.addEventListener("submit", async (e) => {
    e.preventDefault();
    const tsActive = await isTurnstileActive();
    const tsToken = getTurnstileToken("ts-admin-login");
    if (tsActive && !tsToken) {
      showToast("Please complete the Cloudflare verification check.", "error");
      return;
    }
    const admBtn = adminLoginFormEl.querySelector('button[type="submit"]');
    if (admBtn) {
      if (admBtn.disabled) return;
      admBtn.disabled = true;
      admBtn.textContent = "Signing in...";
    }
    try {
      const res = await apiFetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email: document.getElementById("admin-email").value.trim(),
          password: document.getElementById("admin-password").value,
          expected_role: "admin",
          "cf-turnstile-response": tsToken,
        }),
      });
      if (res.user.role !== "admin") {
        showToast("This is a Student account. Please sign in at the Student Portal instead.", "error");
        return;
      }
      showAuth(false);
      await refreshAll();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      resetTurnstile("ts-admin-login");
      if (admBtn) {
        admBtn.disabled = false;
        admBtn.textContent = "Sign In to Admin Panel";
      }
    }
  });

  document.getElementById("admin-logout-btn").addEventListener("click", async () => {
    await apiFetch("/api/auth/logout", { method: "POST" });
    showAuth(true);
    renderTurnstile("ts-admin-login", "admin_login");
  });

  // Admin Forgot Password OTP flow
  const adminLoginForm = document.getElementById("admin-login-form");
  const adminForgotForm = document.getElementById("admin-forgot-form");
  const admFpStep1 = document.getElementById("adm-fp-step-1");
  const admFpStep2 = document.getElementById("adm-fp-step-2");

  const startAdmCooldown = (btn, seconds = 60) => {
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

  document.getElementById("admin-forgot-link").addEventListener("click", () => {
    adminLoginForm.classList.add("hidden");
    adminForgotForm.classList.remove("hidden");
    admFpStep1.classList.remove("hidden");
    admFpStep2.classList.add("hidden");
    document.getElementById("adm-fp-email").value = document.getElementById("admin-email").value.trim();
    renderTurnstile("ts-admin-forgot", "admin_forgot_otp");
  });
  document.getElementById("adm-fp-back-btn").addEventListener("click", () => {
    adminForgotForm.classList.add("hidden");
    adminLoginForm.classList.remove("hidden");
    renderTurnstile("ts-admin-login", "admin_login");
  });

  const sendAdminForgotOtp = async (triggerBtn) => {
    const email = document.getElementById("adm-fp-email").value.trim();
    if (!email) {
      showToast("Enter your admin email address.", "error");
      return;
    }
    const tsActive = await isTurnstileActive();
    const tsToken = getTurnstileToken("ts-admin-forgot");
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
        body: JSON.stringify({ email, expected_role: "admin", "cf-turnstile-response": tsToken }),
      });
      document.getElementById("adm-fp-notice").textContent = res.message;
      admFpStep1.classList.add("hidden");
      admFpStep2.classList.remove("hidden");
      document.getElementById("adm-fp-otp").focus();
      startAdmCooldown(document.getElementById("adm-fp-resend-btn"), 60);
      showToast("Reset OTP requested!", "success");
    } catch (err) {
      showToast(err.message, "error");
      if (triggerBtn) {
        triggerBtn.disabled = false;
        triggerBtn.textContent = prevText;
      }
    } finally {
      resetTurnstile("ts-admin-forgot");
    }
  };

  document.getElementById("adm-fp-send-btn").addEventListener("click", (e) => sendAdminForgotOtp(e.currentTarget));
  document.getElementById("adm-fp-resend-btn").addEventListener("click", (e) => sendAdminForgotOtp(e.currentTarget));

  adminForgotForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const email = document.getElementById("adm-fp-email").value.trim();
    const otp_code = document.getElementById("adm-fp-otp").value.trim();
    const new_password = document.getElementById("adm-fp-new-pwd").value;
    if (!/^\d{6}$/.test(otp_code) || new_password.length < 8) {
      showToast("Enter the 6-digit OTP and a new password (min 8 chars).", "error");
      return;
    }
    const btn = document.getElementById("adm-fp-reset-btn");
    btn.disabled = true;
    btn.textContent = "Resetting...";
    try {
      const res = await apiFetch("/api/auth/forgot-password/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, otp_code, new_password, expected_role: "admin" }),
      });
      showToast(res.message, "success");
      adminForgotForm.reset();
      adminForgotForm.classList.add("hidden");
      adminLoginForm.classList.remove("hidden");
      document.getElementById("admin-email").value = email;
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Reset Admin Password";
    }
  });

  document.getElementById("batch-cancel-edit").addEventListener("click", resetBatchForm);

  document.getElementById("batch-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const batchId = document.getElementById("batch-id").value;
    const payload = {
      title: document.getElementById("batch-title").value.trim(),
      category: document.getElementById("batch-category").value.trim(),
      target_audience: document.getElementById("batch-audience").value.trim(),
      timing: document.getElementById("batch-timing").value.trim(),
      duration: document.getElementById("batch-duration").value.trim(),
      mode: document.getElementById("batch-mode").value,
      badge: document.getElementById("batch-badge").value.trim(),
      highlights: document
        .getElementById("batch-highlights")
        .value.split("\n")
        .map((s) => s.trim())
        .filter(Boolean),
      is_active: document.getElementById("batch-active").checked,
      create_student_group: !batchId && document.getElementById("batch-sync-group").checked,
    };
    try {
      const res = await apiFetch(batchId ? `/api/admin/batches/${batchId}` : "/api/admin/batches", {
        method: batchId ? "PUT" : "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      showToast(res.message, "success");
      resetBatchForm();
      await refreshAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Teacher Bio & Achievements
  document.getElementById("teacher-bio-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData();
    fd.append("teacher_name", document.getElementById("adm-teacher-name").value.trim());
    fd.append("teacher_title", document.getElementById("adm-teacher-title").value.trim());
    fd.append("teacher_qualification", document.getElementById("adm-teacher-qual").value.trim());
    fd.append("teacher_experience", document.getElementById("adm-teacher-exp").value.trim());
    fd.append("teacher_bio", document.getElementById("adm-teacher-bio").value.trim());
    const achList = document
      .getElementById("adm-teacher-achievements")
      .value.split("\n")
      .map((s) => s.trim())
      .filter(Boolean);
    fd.append("teacher_achievements_json", JSON.stringify(achList));
    const photoInput = document.getElementById("adm-teacher-photo");
    if (photoInput.files.length) fd.append("photo", photoInput.files[0]);

    try {
      const res = await apiFetch("/api/admin/teacher-profile", { method: "PUT", body: fd });
      showToast(res.message, "success");
      photoInput.value = "";
      await loadSiteContent();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Campus & Helpline settings
  document.getElementById("campus-settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await apiFetch("/api/admin/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          institute_name: document.getElementById("set-name").value.trim(),
          tagline: document.getElementById("set-tagline").value.trim(),
          announcement_text: document.getElementById("set-announcement").value.trim(),
          phone: document.getElementById("set-phone").value.trim(),
          whatsapp: document.getElementById("set-whatsapp").value.trim(),
          email: document.getElementById("set-email").value.trim(),
          address: document.getElementById("set-address").value.trim(),
          timings: document.getElementById("set-timings").value.trim(),
        }),
      });
      showToast(res.message, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Mentors CRUD
  document.getElementById("mentor-cancel-edit").addEventListener("click", resetMentorForm);
  document.getElementById("mentor-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = document.getElementById("mentor-id").value;
    try {
      const res = await apiFetch(id ? `/api/admin/mentors/${id}` : "/api/admin/mentors", {
        method: id ? "PUT" : "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: document.getElementById("mentor-name").value.trim(),
          role_badge: document.getElementById("mentor-role").value.trim(),
          qualification: document.getElementById("mentor-qual").value.trim(),
          bio: document.getElementById("mentor-bio").value.trim(),
          is_active: document.getElementById("mentor-active").checked,
        }),
      });
      showToast(res.message, "success");
      resetMentorForm();
      await loadSiteContent();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Track Record CRUD
  document.getElementById("track-cancel-edit").addEventListener("click", resetTrackForm);
  document.getElementById("track-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = document.getElementById("track-id").value;
    try {
      const res = await apiFetch(id ? `/api/admin/track-records/${id}` : "/api/admin/track-records", {
        method: id ? "PUT" : "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          badge: document.getElementById("track-badge").value.trim(),
          title_name: document.getElementById("track-name").value.trim(),
          description: document.getElementById("track-desc").value.trim(),
          is_active: document.getElementById("track-active").checked,
        }),
      });
      showToast(res.message, "success");
      resetTrackForm();
      await loadSiteContent();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Create group
  document.getElementById("group-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiFetch("/api/admin/groups", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: document.getElementById("grp-name").value.trim(),
          description: document.getElementById("grp-desc").value.trim(),
        }),
      });
      e.target.reset();
      showToast("Batch group created!", "success");
      await refreshAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Publish notice
  document.getElementById("notice-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const target_all = document.getElementById("not-target-all").checked;
    try {
      await apiFetch("/api/admin/notices", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: document.getElementById("not-title").value.trim(),
          body: document.getElementById("not-body").value.trim(),
          priority: document.getElementById("not-priority").value,
          target_all,
          group_ids: target_all ? [] : getSelectedGroupIds("not-groups-picker"),
          notify_email: document.getElementById("not-notify-email")?.checked || false,
        }),
      });
      e.target.reset();
      document.getElementById("not-target-all").checked = true;
      document.getElementById("not-groups-picker").classList.add("hidden");
      showToast("Notice published!", "success");
      await refreshAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Publish study material
  document.getElementById("material-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData();
    const targetAll = document.getElementById("mat-target-all").checked;
    fd.append("title", document.getElementById("mat-title").value.trim());
    fd.append("subject", document.getElementById("mat-subject").value.trim());
    fd.append("description", document.getElementById("mat-desc").value.trim());
    fd.append("external_url", document.getElementById("mat-url").value.trim());
    fd.append("target_all", targetAll ? "true" : "false");
    fd.append("group_ids", JSON.stringify(targetAll ? [] : getSelectedGroupIds("mat-groups-picker")));
    fd.append("notify_email", document.getElementById("mat-notify-email")?.checked ? "true" : "false");
    const fileInput = document.getElementById("mat-file");
    if (fileInput.files.length) fd.append("file", fileInput.files[0]);

    try {
      await apiFetch("/api/admin/materials", { method: "POST", body: fd });
      e.target.reset();
      document.getElementById("mat-target-all").checked = true;
      document.getElementById("mat-groups-picker").classList.add("hidden");
      showToast("Study material published!", "success");
      await refreshAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Create Timed Quiz
  document.getElementById("quiz-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData();
    const targetAll = document.getElementById("qz-target-all").checked;
    fd.append("type", "quiz");
    fd.append("title", document.getElementById("qz-title").value.trim());
    fd.append("description", document.getElementById("qz-desc").value.trim());
    fd.append("time_limit_minutes", document.getElementById("qz-time").value);
    fd.append("negative_marking", document.getElementById("qz-neg").value || "0");
    fd.append("allow_retakes", document.getElementById("qz-retakes").checked ? "true" : "false");
    fd.append("is_published", document.getElementById("qz-published").checked ? "true" : "false");
    fd.append("target_all", targetAll ? "true" : "false");
    fd.append("group_ids", JSON.stringify(targetAll ? [] : getSelectedGroupIds("qz-groups-picker")));
    fd.append("notify_email", document.getElementById("qz-notify-email")?.checked ? "true" : "false");
    fd.append("shuffle_questions", document.getElementById("qz-shuffle")?.checked ? "true" : "false");
    fd.append("anti_cheat_enabled", document.getElementById("qz-anticheat")?.checked ? "true" : "false");
    fd.append("max_tab_switches", document.getElementById("qz-max-switches")?.value || "3");

    try {
      const res = await apiFetch("/api/admin/assessments", { method: "POST", body: fd });
      e.target.reset();
      document.getElementById("qz-target-all").checked = true;
      document.getElementById("qz-groups-picker").classList.add("hidden");
      showToast("Timed quiz created! Add questions now.", "success");
      await refreshAll();
      await openQuestionModal(res.id);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Create Paid Mock Test
  document.getElementById("mock-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData();
    const targetAll = document.getElementById("mk-target-all").checked;
    fd.append("type", "mock_test");
    fd.append("title", document.getElementById("mk-title").value.trim());
    fd.append("description", document.getElementById("mk-desc").value.trim());
    fd.append("price_inr", document.getElementById("mk-price").value);
    fd.append("time_limit_minutes", document.getElementById("mk-time").value);
    fd.append("negative_marking", document.getElementById("mk-neg").value || "0");
    fd.append("upi_id", document.getElementById("mk-upi").value.trim());
    fd.append("is_published", document.getElementById("mk-published").checked ? "true" : "false");
    fd.append("target_all", targetAll ? "true" : "false");
    fd.append("group_ids", JSON.stringify(targetAll ? [] : getSelectedGroupIds("mk-groups-picker")));
    fd.append("notify_email", document.getElementById("mk-notify-email")?.checked ? "true" : "false");
    fd.append("shuffle_questions", document.getElementById("mk-shuffle")?.checked ? "true" : "false");
    fd.append("anti_cheat_enabled", document.getElementById("mk-anticheat")?.checked ? "true" : "false");
    fd.append("max_tab_switches", document.getElementById("mk-max-switches")?.value || "3");
    const qrFile = document.getElementById("mk-qr");
    if (qrFile.files.length) fd.append("qr_image", qrFile.files[0]);

    try {
      const res = await apiFetch("/api/admin/assessments", { method: "POST", body: fd });
      e.target.reset();
      document.getElementById("mk-target-all").checked = true;
      document.getElementById("mk-groups-picker").classList.add("hidden");
      showToast("Paid Mock Test created! Add questions now.", "success");
      await refreshAll();
      await openQuestionModal(res.id);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Add single question
  document.getElementById("add-question-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const aid = document.getElementById("q-assessment-id").value;
    try {
      await apiFetch(`/api/admin/assessments/${aid}/questions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          questions: [
            {
              question_text: document.getElementById("q-text").value.trim(),
              option_a: document.getElementById("q-a").value.trim(),
              option_b: document.getElementById("q-b").value.trim(),
              option_c: document.getElementById("q-c").value.trim(),
              option_d: document.getElementById("q-d").value.trim(),
              correct_option: document.getElementById("q-correct").value,
              marks: Number(document.getElementById("q-marks").value || 1),
              explanation: document.getElementById("q-exp").value.trim(),
              topic: document.getElementById("q-topic")?.value.trim() || "",
            },
          ],
        }),
      });
      e.target.reset();
      document.getElementById("q-assessment-id").value = aid;
      showToast("Question added!", "success");
      await openQuestionModal(aid);
      await loadAssessments();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // AI Question Generator (Gemini)
  document.getElementById("ai-generate-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const aid = document.getElementById("q-assessment-id").value;
    const genBtn = document.getElementById("ai-gen-btn");
    const prevText = genBtn.textContent;
    genBtn.disabled = true;
    genBtn.textContent = "Generating with AI...";
    try {
      const res = await apiFetch(`/api/admin/assessments/${aid}/questions/ai-generate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          topic: document.getElementById("ai-topic").value.trim(),
          exam_level: document.getElementById("ai-level").value,
          difficulty: document.getElementById("ai-diff").value,
          count: Number(document.getElementById("ai-count").value || 5),
          language: document.getElementById("ai-lang").value,
          marks: Number(document.getElementById("ai-marks").value || 2),
        }),
      });
      aiPreviewQuestions = res.questions || [];
      document.getElementById("ai-preview-count").textContent = aiPreviewQuestions.length;
      const pList = document.getElementById("ai-preview-list");
      pList.innerHTML = aiPreviewQuestions
        .map(
          (q, idx) => `
          <label class="ai-preview-item" style="cursor:pointer;">
            <div style="display:flex;gap:0.5rem;align-items:flex-start;">
              <input type="checkbox" class="ai-q-check" data-idx="${idx}" checked style="margin-top:0.2rem;flex-shrink:0;" />
              <div style="display:grid;gap:0.2rem;">
                <strong>Q${idx + 1}. ${escapeHtml(q.question_text)}</strong>
                <span style="color:var(--muted);font-size:0.8rem;">
                  A) ${escapeHtml(q.option_a)} &bull; B) ${escapeHtml(q.option_b)} &bull;
                  C) ${escapeHtml(q.option_c)} &bull; D) ${escapeHtml(q.option_d)}
                </span>
                <span style="color:var(--emerald);font-weight:600;font-size:0.78rem;">Ans: ${escapeHtml(q.correct_option)} (${q.marks} Marks)</span>
                ${q.explanation ? `<span style="color:var(--indigo);font-size:0.78rem;">${escapeHtml(q.explanation)}</span>` : ""}
              </div>
            </div>
          </label>
        `
        )
        .join("");
      document.getElementById("ai-preview-wrap").classList.remove("hidden");
      showToast(res.message, "success");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      genBtn.disabled = false;
      genBtn.textContent = prevText;
    }
  });

  document.getElementById("ai-save-selected-btn")?.addEventListener("click", async () => {
    const aid = document.getElementById("q-assessment-id").value;
    const selected = Array.from(document.querySelectorAll(".ai-q-check:checked"))
      .map((cb) => aiPreviewQuestions[Number(cb.getAttribute("data-idx"))])
      .filter(Boolean);
    if (!selected.length) {
      showToast("Select at least one generated question to save.", "error");
      return;
    }
    const saveBtn = document.getElementById("ai-save-selected-btn");
    saveBtn.disabled = true;
    saveBtn.textContent = "Saving...";
    try {
      const res = await apiFetch(`/api/admin/assessments/${aid}/questions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ questions: selected }),
      });
      aiPreviewQuestions = [];
      document.getElementById("ai-preview-wrap").classList.add("hidden");
      document.getElementById("ai-preview-list").innerHTML = "";
      showToast(res.message, "success");
      await openQuestionModal(aid);
      await loadAssessments();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      saveBtn.disabled = false;
      saveBtn.textContent = "Save Selected Questions";
    }
  });

  // Bulk CSV upload
  document.getElementById("csv-upload-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const aid = document.getElementById("q-assessment-id").value;
    const csvInput = document.getElementById("csv-file");
    if (!csvInput.files.length) return;
    const fd = new FormData();
    fd.append("file", csvInput.files[0]);
    try {
      const res = await apiFetch(`/api/admin/assessments/${aid}/questions/csv`, { method: "POST", body: fd });
      e.target.reset();
      showToast(res.message, "success");
      await openQuestionModal(aid);
      await loadAssessments();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Change Admin password
  document.getElementById("admin-change-pwd-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await apiFetch("/api/auth/change-password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          current_password: document.getElementById("adm-curr-pwd").value,
          new_password: document.getElementById("adm-new-pwd").value,
        }),
      });
      e.target.reset();
      showToast(res.message, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Check demo hint visibility (disabled in production)
  try {
    const cfg = await apiFetch("/api/auth/config");
    if (cfg.show_demo_hints) {
      document.getElementById("admin-demo-hint")?.classList.remove("hidden");
    }
  } catch {
    // Ignore
  }

  // Check existing session
  try {
    const me = await apiFetch("/api/auth/me");
    if (me.user && me.user.role === "admin") {
      showAuth(false);
      await refreshAll();
    } else {
      showAuth(true);
      renderTurnstile("ts-admin-login", "admin_login");
    }
  } catch {
    showAuth(true);
    renderTurnstile("ts-admin-login", "admin_login");
  }
}

init();
