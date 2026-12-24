/* Branded HTML5 Canvas generators for Topper Posters (1080x1080) and Verified Certificates (1400x990) */

function loadLogoImage() {
  return new Promise((resolve) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => resolve(img);
    img.onerror = () => resolve(null);
    img.src = "/static/assets/logo-mark.png";
  });
}

function wrapText(ctx, text, x, y, maxWidth, lineHeight, maxLines = 3) {
  const words = String(text || "").split(/\s+/);
  let line = "";
  let lineNum = 0;
  for (let i = 0; i < words.length; i += 1) {
    const test = line ? `${line} ${words[i]}` : words[i];
    if (ctx.measureText(test).width > maxWidth && line) {
      ctx.fillText(line, x, y + lineNum * lineHeight);
      line = words[i];
      lineNum += 1;
      if (lineNum >= maxLines - 1) {
        const rest = [line, ...words.slice(i + 1)].join(" ");
        ctx.fillText(rest.slice(0, 60), x, y + lineNum * lineHeight);
        return y + (lineNum + 1) * lineHeight;
      }
    } else {
      line = test;
    }
  }
  if (line) ctx.fillText(line, x, y + lineNum * lineHeight);
  return y + (lineNum + 1) * lineHeight;
}

export async function renderSingleTopperPoster(canvas, data) {
  const ctx = canvas.getContext("2d");
  canvas.width = 1080;
  canvas.height = 1080;

  // Deep navy gradient background
  const grad = ctx.createLinearGradient(0, 0, 1080, 1080);
  grad.addColorStop(0, "#0f172a");
  grad.addColorStop(0.55, "#1e3a8a");
  grad.addColorStop(1, "#0f172a");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, 1080, 1080);

  // Decorative gold frame
  ctx.strokeStyle = "#fbbf24";
  ctx.lineWidth = 10;
  ctx.strokeRect(36, 36, 1008, 1008);
  ctx.strokeStyle = "rgba(251,191,36,0.35)";
  ctx.lineWidth = 3;
  ctx.strokeRect(56, 56, 968, 968);

  // Logo badge
  const logo = await loadLogoImage();
  if (logo) {
    ctx.fillStyle = "#ffffff";
    ctx.beginPath();
    ctx.arc(540, 160, 74, 0, Math.PI * 2);
    ctx.fill();
    ctx.drawImage(logo, 480, 100, 120, 120);
  }

  ctx.textAlign = "center";
  ctx.fillStyle = "#fbbf24";
  ctx.font = "800 32px Outfit, Arial, sans-serif";
  ctx.fillText("STUDENT MISSION 2.0", 540, 286);

  ctx.fillStyle = "#e2e8f0";
  ctx.font = "600 22px Inter, Arial, sans-serif";
  ctx.fillText("LEARNING  •  ACHIEVING  •  EXCELLING", 540, 322);

  // Congratulations pill
  ctx.fillStyle = "#fbbf24";
  ctx.beginPath();
  ctx.roundRect(270, 365, 540, 62, 31);
  ctx.fill();
  ctx.fillStyle = "#0f172a";
  ctx.font = "800 28px Outfit, Arial, sans-serif";
  ctx.fillText(`CONGRATULATIONS  •  RANK #${data.rank || 1}`, 540, 406);

  // Student Name
  ctx.fillStyle = "#ffffff";
  ctx.font = "800 64px Outfit, Arial, sans-serif";
  wrapText(ctx, data.student_name || "Topper", 540, 520, 880, 72, 2);

  // Test Title
  ctx.fillStyle = "#93c5fd";
  ctx.font = "600 30px Inter, Arial, sans-serif";
  wrapText(ctx, data.assessment_title || "Mock Test Series", 540, 635, 860, 40, 2);

  // Stats boxes
  const pct = data.total_marks > 0 ? Math.round((data.score / data.total_marks) * 1000) / 10 : 0;
  const boxes = [
    { label: "SCORE", value: `${data.score}/${data.total_marks}` },
    { label: "PERCENTAGE", value: `${pct}%` },
    { label: "PERCENTILE", value: `${data.percentile ?? 100}%` },
  ];
  boxes.forEach((b, idx) => {
    const bx = 120 + idx * 290;
    ctx.fillStyle = "rgba(255,255,255,0.1)";
    ctx.strokeStyle = "rgba(251,191,36,0.55)";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.roundRect(bx, 735, 260, 145, 20);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = "#cbd5e1";
    ctx.font = "700 20px Inter, Arial, sans-serif";
    ctx.fillText(b.label, bx + 130, 785);
    ctx.fillStyle = "#fbbf24";
    ctx.font = "800 44px Outfit, Arial, sans-serif";
    ctx.fillText(b.value, bx + 130, 845);
  });

  // Footer
  ctx.fillStyle = "#e2e8f0";
  ctx.font = "600 24px Inter, Arial, sans-serif";
  ctx.fillText("Foundation (6th–10th)  |  Navodaya / Sainik  |  SSC & Competitive", 540, 945);
  ctx.fillStyle = "#94a3b8";
  ctx.font = "500 20px Inter, Arial, sans-serif";
  ctx.fillText("student-mission-2-0.vercel.app", 540, 985);
}

export async function renderTop3PodiumPoster(canvas, title, topRows) {
  const ctx = canvas.getContext("2d");
  canvas.width = 1080;
  canvas.height = 1080;

  const grad = ctx.createLinearGradient(0, 0, 1080, 1080);
  grad.addColorStop(0, "#0f172a");
  grad.addColorStop(0.5, "#1e3a8a");
  grad.addColorStop(1, "#0f172a");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, 1080, 1080);

  ctx.strokeStyle = "#fbbf24";
  ctx.lineWidth = 10;
  ctx.strokeRect(36, 36, 1008, 1008);

  const logo = await loadLogoImage();
  if (logo) {
    ctx.fillStyle = "#fff";
    ctx.beginPath();
    ctx.arc(540, 130, 60, 0, Math.PI * 2);
    ctx.fill();
    ctx.drawImage(logo, 492, 82, 96, 96);
  }

  ctx.textAlign = "center";
  ctx.fillStyle = "#fbbf24";
  ctx.font = "800 34px Outfit, Arial, sans-serif";
  ctx.fillText("STUDENT MISSION 2.0", 540, 236);
  ctx.fillStyle = "#ffffff";
  ctx.font = "800 44px Outfit, Arial, sans-serif";
  ctx.fillText("TOP 3 ACHIEVERS", 540, 294);
  ctx.fillStyle = "#93c5fd";
  ctx.font = "600 26px Inter, Arial, sans-serif";
  wrapText(ctx, title || "Assessment Leaderboard", 540, 342, 860, 34, 2);

  const colors = ["#fbbf24", "#e2e8f0", "#f59e0b"];
  const labels = ["RANK #1 CHAMPION", "RANK #2 RUNNER-UP", "RANK #3 ACHIEVER"];
  topRows.slice(0, 3).forEach((r, i) => {
    const ry = 420 + i * 165;
    ctx.fillStyle = "rgba(255,255,255,0.1)";
    ctx.strokeStyle = colors[i];
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.roundRect(100, ry, 880, 135, 22);
    ctx.fill();
    ctx.stroke();

    ctx.textAlign = "left";
    ctx.fillStyle = colors[i];
    ctx.font = "800 22px Outfit, Arial, sans-serif";
    ctx.fillText(labels[i], 145, ry + 48);
    ctx.fillStyle = "#ffffff";
    ctx.font = "800 40px Outfit, Arial, sans-serif";
    ctx.fillText(String(r.student_name || "Learner").slice(0, 28), 145, ry + 100);

    ctx.textAlign = "right";
    const pct = r.total_marks > 0 ? Math.round((r.score / r.total_marks) * 1000) / 10 : 0;
    ctx.fillStyle = "#fbbf24";
    ctx.font = "800 38px Outfit, Arial, sans-serif";
    ctx.fillText(`${r.score}/${r.total_marks}`, 940, ry + 72);
    ctx.fillStyle = "#cbd5e1";
    ctx.font = "600 22px Inter, Arial, sans-serif";
    ctx.fillText(`${pct}%`, 940, ry + 108);
  });

  ctx.textAlign = "center";
  ctx.fillStyle = "#e2e8f0";
  ctx.font = "600 24px Inter, Arial, sans-serif";
  ctx.fillText("Join our next Free Open Scholarship Test at /scholarship", 540, 965);
}

export async function renderCertificateCanvas(canvas, cert) {
  const ctx = canvas.getContext("2d");
  canvas.width = 1400;
  canvas.height = 990;

  // Warm ivory paper background
  ctx.fillStyle = "#fffdf7";
  ctx.fillRect(0, 0, 1400, 990);

  // Classic royal blue & gold double border
  ctx.strokeStyle = "#1e3a8a";
  ctx.lineWidth = 22;
  ctx.strokeRect(26, 26, 1348, 938);
  ctx.strokeStyle = "#d97706";
  ctx.lineWidth = 5;
  ctx.strokeRect(56, 56, 1288, 878);

  const logo = await loadLogoImage();
  if (logo) ctx.drawImage(logo, 640, 92, 120, 120);

  ctx.textAlign = "center";
  ctx.fillStyle = "#1e3a8a";
  ctx.font = "800 34px Outfit, Arial, sans-serif";
  ctx.fillText("STUDENT MISSION 2.0", 700, 255);
  ctx.fillStyle = "#64748b";
  ctx.font = "600 18px Inter, Arial, sans-serif";
  ctx.fillText("LEARNING  •  ACHIEVING  •  EXCELLING", 700, 286);

  ctx.fillStyle = "#d97706";
  ctx.font = "800 54px Outfit, Arial, sans-serif";
  ctx.fillText("CERTIFICATE OF EXCELLENCE", 700, 365);

  ctx.fillStyle = "#475569";
  ctx.font = "500 24px Inter, Arial, sans-serif";
  ctx.fillText("This certificate is proudly presented to", 700, 425);

  ctx.fillStyle = "#0f172a";
  ctx.font = "800 62px Outfit, Arial, sans-serif";
  ctx.fillText(String(cert.student_name || "Student").slice(0, 34), 700, 505);

  // Underline
  ctx.strokeStyle = "#d97706";
  ctx.lineWidth = 3;
  ctx.beginPath();
  ctx.moveTo(320, 526);
  ctx.lineTo(1080, 526);
  ctx.stroke();

  ctx.fillStyle = "#334155";
  ctx.font = "500 25px Inter, Arial, sans-serif";
  ctx.fillText("for demonstrating outstanding dedication and excellence in", 700, 582);

  ctx.fillStyle = "#1e3a8a";
  ctx.font = "700 34px Outfit, Arial, sans-serif";
  wrapText(ctx, cert.assessment_title || "Assessment", 700, 636, 1080, 42, 2);

  ctx.fillStyle = "#0f172a";
  ctx.font = "700 26px Inter, Arial, sans-serif";
  const rankPart = cert.rank ? `   •   Rank: #${cert.rank}` : "";
  ctx.fillText(`Score: ${cert.score} / ${cert.total_marks} (${cert.percentage}%)${rankPart}`, 700, 725);

  // Signature & Verification footer
  ctx.textAlign = "left";
  ctx.fillStyle = "#475569";
  ctx.font = "600 18px Inter, Arial, sans-serif";
  ctx.fillText(`Certificate ID: ${cert.code}`, 120, 825);
  ctx.fillText(`Verify online: ${window.location.origin}/verify/${cert.code}`, 120, 855);
  const dtStr = cert.issued_at ? new Date(cert.issued_at).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" }) : "";
  ctx.fillText(`Issued on: ${dtStr}`, 120, 885);

  ctx.textAlign = "right";
  ctx.strokeStyle = "#0f172a";
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(980, 835);
  ctx.lineTo(1280, 835);
  ctx.stroke();
  ctx.fillStyle = "#0f172a";
  ctx.font = "700 22px Outfit, Arial, sans-serif";
  ctx.fillText("Authorized Signatory", 1280, 865);
  ctx.fillStyle = "#64748b";
  ctx.font = "500 18px Inter, Arial, sans-serif";
  ctx.fillText("Director • Student Mission 2.0", 1280, 892);
}

export function downloadCanvasPng(canvas, filename) {
  const link = document.createElement("a");
  link.download = filename;
  link.href = canvas.toDataURL("image/png");
  link.click();
}

export async function renderFeeReceiptCanvas(canvas, fee) {
  const ctx = canvas.getContext("2d");
  canvas.width = 1100;
  canvas.height = 720;

  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, 1100, 720);
  ctx.strokeStyle = "#1e3a8a";
  ctx.lineWidth = 10;
  ctx.strokeRect(20, 20, 1060, 680);

  // Header band
  ctx.fillStyle = "#0f172a";
  ctx.fillRect(25, 25, 1050, 125);
  const logo = await loadLogoImage();
  if (logo) ctx.drawImage(logo, 56, 46, 82, 82);

  ctx.textAlign = "left";
  ctx.fillStyle = "#fbbf24";
  ctx.font = "800 30px Outfit, Arial, sans-serif";
  ctx.fillText("STUDENT MISSION 2.0", 160, 82);
  ctx.fillStyle = "#cbd5e1";
  ctx.font = "500 18px Inter, Arial, sans-serif";
  ctx.fillText("Official Tuition Fee Receipt  •  Learning • Achieving • Excelling", 160, 116);

  ctx.textAlign = "right";
  ctx.fillStyle = "#ffffff";
  ctx.font = "700 22px Outfit, Arial, sans-serif";
  ctx.fillText(`Receipt: ${fee.receipt_no || ""}`, 1040, 82);
  const statusColor = fee.status === "paid" ? "#4ade80" : fee.status === "partial" ? "#fbbf24" : "#f87171";
  ctx.fillStyle = statusColor;
  ctx.font = "800 20px Inter, Arial, sans-serif";
  ctx.fillText(String(fee.status || "DUE").toUpperCase(), 1040, 116);

  // Details grid
  ctx.textAlign = "left";
  const rows = [
    ["Student Name", fee.student_name || ""],
    ["Email / Phone", `${fee.student_email || ""}  ${fee.student_phone ? "• " + fee.student_phone : ""}`.trim()],
    ["Fee Description", `${fee.title || "Monthly Tuition Fee"} (${fee.month_label || ""})`],
    ["Payment Mode", fee.payment_mode || "—"],
    ["Due Date", fee.due_date || "—"],
    ["Paid On", fee.paid_at ? new Date(fee.paid_at).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" }) : "Pending"],
  ];
  let y = 210;
  rows.forEach(([label, val]) => {
    ctx.fillStyle = "#64748b";
    ctx.font = "600 18px Inter, Arial, sans-serif";
    ctx.fillText(label, 70, y);
    ctx.fillStyle = "#0f172a";
    ctx.font = "700 20px Inter, Arial, sans-serif";
    ctx.fillText(String(val).slice(0, 56), 310, y);
    ctx.strokeStyle = "#e2e8f0";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(70, y + 16);
    ctx.lineTo(1030, y + 16);
    ctx.stroke();
    y += 52;
  });

  // Amount summary boxes
  const bal = Math.max(0, Number(fee.amount_due || 0) - Number(fee.amount_paid || 0));
  const cards = [
    { lbl: "AMOUNT DUE", val: `₹${fee.amount_due || 0}`, col: "#1e3a8a", bg: "#eff6ff" },
    { lbl: "AMOUNT PAID", val: `₹${fee.amount_paid || 0}`, col: "#15803d", bg: "#f0fdf4" },
    { lbl: "BALANCE", val: `₹${bal}`, col: bal > 0 ? "#b91c1c" : "#15803d", bg: bal > 0 ? "#fef2f2" : "#f0fdf4" },
  ];
  cards.forEach((c, idx) => {
    const cx = 70 + idx * 330;
    ctx.fillStyle = c.bg;
    ctx.strokeStyle = c.col;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.roundRect(cx, 530, 300, 100, 14);
    ctx.fill();
    ctx.stroke();
    ctx.textAlign = "center";
    ctx.fillStyle = "#64748b";
    ctx.font = "700 16px Inter, Arial, sans-serif";
    ctx.fillText(c.lbl, cx + 150, 566);
    ctx.fillStyle = c.col;
    ctx.font = "800 32px Outfit, Arial, sans-serif";
    ctx.fillText(c.val, cx + 150, 610);
  });

  ctx.textAlign = "left";
  ctx.fillStyle = "#64748b";
  ctx.font = "500 15px Inter, Arial, sans-serif";
  ctx.fillText(fee.notes ? `Note: ${String(fee.notes).slice(0, 70)}` : "Computer-generated receipt from Student Mission 2.0", 70, 672);
  ctx.textAlign = "right";
  ctx.fillStyle = "#0f172a";
  ctx.font = "700 16px Outfit, Arial, sans-serif";
  ctx.fillText("Authorized Signatory", 1030, 672);
}
