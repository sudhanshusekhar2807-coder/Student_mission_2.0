import { apiFetch, escapeHtml, formatDate } from "/static/js/common.js";

async function runVerify(code) {
  const clean = String(code || "").trim().toUpperCase();
  const box = document.getElementById("verify-result");
  if (!clean) return;
  box.classList.remove("hidden");
  box.innerHTML = `<p style="color:var(--muted);text-align:center;">Checking verification registry...</p>`;
  try {
    const res = await apiFetch(`/api/public/verify/${encodeURIComponent(clean)}`);
    const c = res.certificate;
    box.style.borderColor = "var(--emerald)";
    box.innerHTML = `
      <div style="text-align:center;display:grid;gap:0.65rem;">
        <span class="badge badge-green" style="margin:0 auto;font-size:0.86rem;padding:0.35rem 0.9rem;">VERIFIED &bull; AUTHENTIC CERTIFICATE</span>
        <h2 style="margin-top:0.2rem;">${escapeHtml(c.student_name)}</h2>
        <p style="color:var(--muted);font-size:0.95rem;">
          Awarded for outstanding performance in<br/>
          <strong style="color:var(--navy);">${escapeHtml(c.assessment_title)}</strong>
        </p>
        <div class="kpi-grid" style="margin-top:0.5rem;">
          <div class="kpi-card"><small>Score</small><strong>${c.score} / ${c.total_marks}</strong></div>
          <div class="kpi-card"><small>Percentage</small><strong style="color:var(--emerald);">${c.percentage}%</strong></div>
          <div class="kpi-card"><small>Rank</small><strong style="color:var(--indigo);">${c.rank ? `#${c.rank}` : "Merit"}</strong></div>
        </div>
        <div style="border-top:1px solid var(--border);padding-top:0.85rem;font-size:0.84rem;color:var(--muted);">
          <div>Certificate ID: <strong style="color:var(--navy);">${escapeHtml(c.code)}</strong></div>
          <div>Issued On: <strong>${escapeHtml(formatDate(c.issued_at))}</strong></div>
          <div>Issued By: <strong>${escapeHtml(res.institute_name)}</strong> (${escapeHtml(res.signatory_name)})</div>
        </div>
      </div>
    `;
  } catch (err) {
    box.style.borderColor = "var(--rose)";
    box.innerHTML = `
      <div style="text-align:center;display:grid;gap:0.5rem;">
        <span class="badge badge-red" style="margin:0 auto;font-size:0.86rem;">NOT FOUND</span>
        <h3>Certificate Could Not Be Verified</h3>
        <p style="color:var(--muted);font-size:0.9rem;">${escapeHtml(err.message)}</p>
      </div>
    `;
  }
}

document.getElementById("verify-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const code = document.getElementById("verify-code-input").value.trim().toUpperCase();
  window.history.replaceState({}, "", `/verify/${encodeURIComponent(code)}`);
  runVerify(code);
});

const pathMatch = window.location.pathname.match(/^\/verify\/([^/]+)$/);
if (pathMatch && pathMatch[1]) {
  const initialCode = decodeURIComponent(pathMatch[1]).toUpperCase();
  document.getElementById("verify-code-input").value = initialCode;
  runVerify(initialCode);
}
