// SkillGap AI - frontend logic. Works with index.html and styles.css in the same folder.
const $ = (id) => document.getElementById(id);
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

const SESSION_KEY = "skillgap_session";
const USERS_KEY = "skillgap_users";
const THEME_KEY = "skillgap_theme";
const ALLOWED = [".pdf", ".doc", ".docx", ".txt", ".md", ".png", ".jpg", ".jpeg",
                 ".bmp", ".tif", ".tiff", ".webp", ".gif"];
const MAX_BYTES = 12 * 1024 * 1024;
const VIEWS = {
  dashboard: ["YOUR CAREER WORKSPACE", "Good to see you", "A clearer picture of your next career move starts here."],
  analyze: ["STEP BY STEP", "Analyze your fit", "Upload your resume and describe the role you want."],
  history: ["PAST COMPARISONS", "Your analysis history", "Every analysis you run is saved in this browser."],
  about: ["ABOUT THE PROJECT", "About SkillGap AI", "How the analyzer works."],
};

let mode = "login";
let user = null;
let templates = {};
let selectedFile = null;
let records = [];

const historyKey = () => `skillgap_history_${user.email}`;
const saveRecords = () => localStorage.setItem(historyKey(), JSON.stringify(records));

// ---------- Theme ----------
function applyTheme(name) {
  document.documentElement.dataset.theme = name;
  localStorage.setItem(THEME_KEY, name);
  $("footerThemeBtn").textContent = name === "dark" ? "Switch to light appearance" : "Switch to dark appearance";
}
function toggleTheme() {
  applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
}
["authThemeBtn", "themeBtn", "footerThemeBtn"].forEach((id) => $(id).addEventListener("click", toggleTheme));
// themeBtnDesktop's inline onclick already clicks themeBtn, so it needs no listener here.

// ---------- Login / sign up ----------
function setMode(next) {
  mode = next;
  const signup = mode === "signup";
  $("loginTab").classList.toggle("active", !signup);
  $("signupTab").classList.toggle("active", signup);
  $("nameField").classList.toggle("hidden", !signup);
  $("authTitle").textContent = signup ? "Create your account" : "Welcome back";
  $("authSubtitle").textContent = signup
    ? "Start comparing your resume with real roles."
    : "Sign in to pick up where you left off.";
  $("authSubmit").firstElementChild.textContent = signup ? "Create account" : "Sign in";
  $("authMessage").textContent = "";
}
$("loginTab").addEventListener("click", () => setMode("login"));
$("signupTab").addEventListener("click", () => setMode("signup"));

$("authForm").addEventListener("submit", (event) => {
  event.preventDefault();
  const email = $("email").value.trim().toLowerCase();
  const password = $("password").value;
  const name = $("fullName").value.trim();
  const message = (text) => { $("authMessage").textContent = text; };
  const users = JSON.parse(localStorage.getItem(USERS_KEY) || "{}");

  if (password.length < 6) return message("Password must be at least 6 characters.");
  if (mode === "signup") {
    if (!name) return message("Please enter your full name.");
    if (users[email]) return message("An account with this email already exists. Sign in instead.");
    users[email] = { name, password };
    localStorage.setItem(USERS_KEY, JSON.stringify(users));
  } else if (!users[email] || users[email].password !== password) {
    return message("Email or password is incorrect.");
  }
  startSession({ email, name: users[email].name });
});

function startSession(session) {
  user = session;
  localStorage.setItem(SESSION_KEY, JSON.stringify(session));
  records = JSON.parse(localStorage.getItem(historyKey()) || "[]");
  $("authView").classList.add("hidden");
  $("appView").classList.remove("hidden");
  $("profileName").textContent = session.name;
  $("profileEmail").textContent = session.email;
  $("avatar").textContent = session.name.charAt(0).toUpperCase();
  showView("dashboard");
}

$("logoutBtn").addEventListener("click", () => {
  localStorage.removeItem(SESSION_KEY);
  user = null;
  $("appView").classList.add("hidden");
  $("authView").classList.remove("hidden");
  $("authForm").reset();
  setMode("login");
});

// ---------- Navigation ----------
function showView(name) {
  document.querySelectorAll(".view-section").forEach((s) => s.classList.add("hidden"));
  $(`view-${name}`).classList.remove("hidden");
  document.querySelectorAll(".nav-link").forEach((b) => b.classList.toggle("active", b.dataset.view === name));
  const [eyebrow, title, description] = VIEWS[name];
  $("pageEyebrow").textContent = eyebrow;
  $("pageTitle").textContent = title;
  $("pageDescription").textContent = description;
  $("sidebar").classList.remove("open");
  renderDashboard();
  renderHistory();
}
document.querySelectorAll(".nav-link").forEach((b) => b.addEventListener("click", () => showView(b.dataset.view)));
document.querySelectorAll("[data-go]").forEach((b) => b.addEventListener("click", () => showView(b.dataset.go)));
$("menuBtn").addEventListener("click", () => $("sidebar").classList.toggle("open"));

// ---------- Resume input ----------
function setFileStatus(text) { $("fileStatus").textContent = text; }

function chooseFile(file) {
  selectedFile = null;
  if (!file) return;
  const extension = "." + file.name.split(".").pop().toLowerCase();
  if (!ALLOWED.includes(extension)) {
    setFileStatus("This file type is not supported. Use PDF, DOC, DOCX, TXT or an image.");
    return;
  }
  if (file.size > MAX_BYTES) {
    setFileStatus("The file must be 12 MB or smaller.");
    return;
  }
  selectedFile = file;
  setFileStatus(`Selected: ${file.name}`);
}

const dropZone = $("resumeDropZone");
dropZone.addEventListener("click", () => $("resumeFile").click());
dropZone.addEventListener("keydown", (e) => {
  if (e.key === "Enter" || e.key === " ") { e.preventDefault(); $("resumeFile").click(); }
});
dropZone.addEventListener("dragover", (e) => e.preventDefault());
dropZone.addEventListener("drop", (e) => {
  e.preventDefault();
  $("resumeFile").files = e.dataTransfer.files;
  chooseFile(e.dataTransfer.files[0]);
});
$("resumeFile").addEventListener("change", () => chooseFile($("resumeFile").files[0]));
$("resumeText").addEventListener("input", () => {
  $("resumeCount").textContent = $("resumeText").value.length;
});
$("jobText").addEventListener("input", () => {
  $("jobCount").textContent = $("jobText").value.length;
});

// ---------- Role templates ----------
fetch("/api/templates/")
  .then((r) => r.json())
  .then((data) => { templates = data.templates || {}; })
  .catch(() => setMsg("Could not load role templates. Is the Python server running?"));

$("jobTemplate").addEventListener("change", () => {
  const text = templates[$("jobTemplate").value] || "";
  $("jobText").value = text;
  $("jobCount").textContent = text.length;
});

// ---------- Analysis ----------
const setMsg = (text) => { $("analysisMessage").textContent = text; };

$("analyzeBtn").addEventListener("click", async () => {
  const role = $("jobTemplate").value;
  const jobText = $("jobText").value.trim();
  const resumeText = $("resumeText").value.trim();

  if (!selectedFile && !resumeText) return setMsg("Upload a file or paste your resume text.");
  if (!jobText && !role) return setMsg("Paste a job description or choose a role template.");

  const form = new FormData();
  if (selectedFile) form.append("resume", selectedFile);
  else form.append("resume_text", resumeText);
  form.append("job_description", jobText);
  form.append("role", role || "Custom role");

  const button = $("analyzeBtn");
  button.disabled = true;
  setMsg("Analyzing... please wait.");
  try {
    const response = await fetch("/api/analyze/", { method: "POST", body: form });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Analysis failed.");
    data.created_at = new Date().toISOString();
    records.unshift(data);
    saveRecords();
    renderAnalysis(data);
    setMsg("Analysis complete.");
    renderDashboard();
  } catch (error) {
    setMsg(error.message);
  } finally {
    button.disabled = false;
  }
});

function pills(items, cls = "") {
  if (!items || !items.length) return '<span class="muted">None detected</span>';
  return items.map((item) => `<span class="pill ${cls}">${esc(item)}</span>`).join("");
}

function renderAnalysis(d) {
  const box = $("analysisResult");
  const categories = (d.category_breakdown || []).map((row) => `
    <div class="category-row">
      <span>${esc(row.category)} <small class="muted">${row.matched}/${row.required}</small></span>
      <div class="bar"><span style="width:${row.percent}%"></span></div>
    </div>`).join("") || '<p class="muted">The job names no catalog skills.</p>';

  box.innerHTML = `
    <article class="panel">
      <p class="eyebrow">RESULT · ${esc(d.role)}</p>
      <h2>${d.match_score}% · ${esc(d.strength)}</h2>
      <div class="bar big"><span style="width:${d.match_score}%"></span></div>
      <p class="muted">${esc(d.score_explanation)}</p>
      <div class="stats-grid">
        <article class="stat-card"><span>Skill coverage</span><strong>${d.skill_coverage}<span class="stat-unit">%</span></strong></article>
        <article class="stat-card"><span>Text similarity</span><strong>${d.text_similarity}<span class="stat-unit">%</span></strong></article>
        <article class="stat-card"><span>Keyword overlap</span><strong>${d.keyword_coverage}<span class="stat-unit">%</span></strong></article>
      </div>
    </article>
    <div class="two-col">
      <article class="panel"><h3>Matched skills</h3>${pills(d.matched_skills)}</article>
      <article class="panel"><h3>Missing skills</h3>${pills(d.missing_skills, "missing")}</article>
    </div>
    <div class="two-col">
      <article class="panel"><h3>Skill categories</h3>${categories}</article>
      <article class="panel">
        <h3>Important job keywords</h3>${pills(d.keywords)}
        <h3>Missing keywords</h3>${pills(d.missing_keywords, "missing")}
      </article>
    </div>
    <article class="panel"><h3>Skills found in your resume</h3>${pills(d.resume_skills)}</article>
    <article class="panel">
      <h3>Personalized recommendations</h3>
      <ul class="tips">${(d.recommendations || []).map((t) => `<li>${esc(t)}</li>`).join("")}</ul>
      <button id="downloadBtn" class="secondary-button" type="button">Download report (JSON)</button>
    </article>`;
  box.classList.remove("hidden");

  $("downloadBtn").addEventListener("click", () => {
    const blob = new Blob([JSON.stringify(d, null, 2)], { type: "application/json" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = "resume_analysis_report.json";
    link.click();
    URL.revokeObjectURL(link.href);
  });
  box.scrollIntoView({ behavior: "smooth", block: "start" });
}

// ---------- Dashboard and history ----------
function renderDashboard() {
  const count = records.length;
  const average = count ? Math.round(records.reduce((s, r) => s + r.match_score, 0) / count) : 0;
  const best = count ? Math.max(...records.map((r) => r.match_score)) : 0;

  $("statCount").textContent = count;
  $("statAverage").innerHTML = `${average}<span class="stat-unit">%</span>`;
  $("statBest").innerHTML = `${best}<span class="stat-unit">%</span>`;
  $("statGaps").textContent = count ? records[0].missing_skills.length : 0;

  $("latestResult").innerHTML = count
    ? `<p><strong>${esc(records[0].role)}</strong> · ${records[0].match_score}% (${esc(records[0].strength)})</p>
       <p class="muted">${new Date(records[0].created_at).toLocaleString()}</p>`
    : '<p class="muted">No analyses yet. Run one from Analyze resume.</p>';

  drawTrend(records.slice().reverse().map((r) => r.match_score));
}

function drawTrend(scores) {
  const canvas = $("trendChart");
  $("chartEmpty").classList.toggle("hidden", scores.length > 0);
  canvas.classList.toggle("hidden", scores.length === 0);
  if (!scores.length) return;

  const ratio = window.devicePixelRatio || 1;
  const width = canvas.clientWidth || 600;
  const height = canvas.clientHeight || 240;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  const ctx = canvas.getContext("2d");
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, width, height);

  const pad = 30;
  const step = scores.length > 1 ? (width - 2 * pad) / (scores.length - 1) : 0;
  const y = (v) => height - pad - (v / 100) * (height - 2 * pad);

  ctx.strokeStyle = getComputedStyle(document.documentElement).getPropertyValue("--line");
  ctx.beginPath(); ctx.moveTo(pad, y(0)); ctx.lineTo(width - pad, y(0)); ctx.stroke();

  ctx.strokeStyle = getComputedStyle(document.documentElement).getPropertyValue("--teal");
  ctx.lineWidth = 3;
  ctx.beginPath();
  scores.forEach((s, i) => (i ? ctx.lineTo(pad + i * step, y(s)) : ctx.moveTo(pad, y(s))));
  ctx.stroke();

  ctx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue("--accent");
  scores.forEach((s, i) => { ctx.beginPath(); ctx.arc(pad + i * step, y(s), 5, 0, Math.PI * 2); ctx.fill(); });
}

function renderHistory() {
  const box = $("historyContent");
  if (!records.length) {
    box.innerHTML = '<p class="muted">No analyses yet. Run one from Analyze resume.</p>';
    return;
  }
  box.innerHTML = records.map((r, i) => `
    <div class="history-row">
      <div><strong>${esc(r.role)}</strong><small>${new Date(r.created_at).toLocaleString()}</small></div>
      <div><strong>${r.match_score}%</strong> · ${esc(r.strength)}</div>
      <button class="secondary-button" data-open="${i}" type="button">Open</button>
    </div>`).join("");
  box.querySelectorAll("[data-open]").forEach((b) => b.addEventListener("click", () => {
    showView("analyze");
    renderAnalysis(records[Number(b.dataset.open)]);
  }));
}

$("clearHistoryBtn").addEventListener("click", () => {
  if (!confirm("Clear all saved analyses for this account?")) return;
  records = [];
  saveRecords();
  renderDashboard();
  renderHistory();
});

// ---------- Start ----------
function init() {
  const saved = localStorage.getItem(THEME_KEY);
  const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  applyTheme(saved || (prefersDark ? "dark" : "light"));

  const session = JSON.parse(localStorage.getItem(SESSION_KEY) || "null");
  if (session) startSession(session);
  else setMode("login");
}
init();