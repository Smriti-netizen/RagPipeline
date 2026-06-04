const $ = (sel) => document.querySelector(sel);

const wakeBanner = $("#wake-banner");
const appEl = $("#app");
const signinModal = $("#signin-modal");
const signinForm = $("#signin-form");
const signinName = $("#signin-name");
const signinDept = $("#signin-department");
const rolePreview = $("#role-preview");
const rolePreviewText = $("#role-preview-text");
const accessPreviewText = $("#access-preview-text");
const profileChip = $("#profile-chip");
const profileName = $("#profile-name");
const profileMeta = $("#profile-meta");
const messagesEl = $("#messages");
const typingEl = $("#typing");
const chatForm = $("#chat-form");
const queryInput = $("#query-input");
const btnSend = $("#btn-send");
const btnSignout = $("#btn-signout");
const exampleList = $("#example-list");

let profile = null;
let departments = [];
let healthPollTimer = null;

async function api(path, options = {}) {
  const res = await fetch(path, {
    credentials: "include",
    headers: { "Content-Type": "application/json", ...options.headers },
    ...options,
  });
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!res.ok) {
    const err = new Error(data?.detail || data?.reason || res.statusText);
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

function showWakeBanner(show) {
  wakeBanner.classList.toggle("hidden", !show);
}

async function waitForHealth(maxAttempts = 40) {
  showWakeBanner(true);
  for (let i = 0; i < maxAttempts; i++) {
    try {
      const h = await api("/api/health");
      if (h.rag_ready && h.index?.chunks > 0) {
        showWakeBanner(false);
        return true;
      }
    } catch {
      /* retry */
    }
    await new Promise((r) => setTimeout(r, 1500));
  }
  showWakeBanner(false);
  return false;
}

function updateRolePreview() {
  const id = signinDept.value;
  const dept = departments.find((d) => d.id === id);
  if (!dept) {
    rolePreview.classList.add("hidden");
    return;
  }
  rolePreview.classList.remove("hidden");
  rolePreviewText.textContent = dept.role_label;
  accessPreviewText.textContent = `Access: ${(dept.allowed_departments || []).join(", ")} · clearance ${dept.clearance_level}`;
}

async function loadDepartments() {
  const data = await api("/api/departments");
  departments = data.departments || [];
  signinDept.innerHTML = '<option value="">Select department…</option>';
  for (const d of departments) {
    const opt = document.createElement("option");
    opt.value = d.id;
    opt.textContent = d.label;
    signinDept.appendChild(opt);
  }
  signinDept.addEventListener("change", updateRolePreview);
}

function showSignin() {
  signinModal.classList.remove("hidden");
  appEl.classList.add("hidden");
  profile = null;
  profileChip.classList.add("hidden");
}

function showApp() {
  signinModal.classList.add("hidden");
  appEl.classList.remove("hidden");
  profileChip.classList.remove("hidden");
}

function setProfile(p) {
  profile = p;
  profileName.textContent = p.name;
  profileMeta.textContent = `${p.department_label} · ${p.role_label}`;
  loadExamples(p.department_id);
}

async function loadExamples(departmentId) {
  exampleList.innerHTML = "";
  try {
    const data = await api(`/api/examples?department_id=${encodeURIComponent(departmentId)}`);
    for (const q of data.examples || []) {
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = q;
      btn.addEventListener("click", () => {
        queryInput.value = q;
        queryInput.focus();
      });
      li.appendChild(btn);
      exampleList.appendChild(li);
    }
  } catch {
    /* optional */
  }
}

function renderWelcome() {
  messagesEl.innerHTML = `
    <div class="welcome-msg">
      <p>Signed in as <strong>${escapeHtml(profile.name)}</strong>.</p>
      <p>Ask anything allowed for <strong>${escapeHtml(profile.department_label)}</strong> — answers include citations from authorized sources only.</p>
    </div>`;
}

function escapeHtml(s) {
  const d = document.createElement("div");
  d.textContent = s;
  return d.innerHTML;
}

function appendMessage(role, content, extras = {}) {
  const welcome = messagesEl.querySelector(".welcome-msg");
  if (welcome) welcome.remove();

  const wrap = document.createElement("div");
  wrap.className = `msg ${role}${extras.denied ? " denied" : ""}`;

  let html = "";
  if (extras.denied) {
    html += '<span class="denied-badge">Access denied</span>';
  }
  html += `<div class="bubble">${escapeHtml(content)}</div>`;

  if (extras.citations?.length) {
    html += '<div class="citations">';
    for (const c of extras.citations) {
      html += `<div class="citation">
        <strong>${escapeHtml(c.source_id)}</strong>
        <span class="cite-meta">${escapeHtml(c.department)} · score ${Number(c.relevance_score).toFixed(3)}</span>
        <p>${escapeHtml(c.snippet || "")}</p>
      </div>`;
    }
    html += "</div>";
  }

  if (extras.meta) {
    html += `<div class="msg-meta">${escapeHtml(extras.meta)}</div>`;
  }

  wrap.innerHTML = html;
  messagesEl.appendChild(wrap);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function setLoading(on) {
  typingEl.classList.toggle("hidden", !on);
  btnSend.disabled = on;
  queryInput.disabled = on;
}

async function tryRestoreSession() {
  try {
    const data = await api("/api/auth/me");
    if (data.authenticated && data.profile) {
      setProfile(data.profile);
      showApp();
      renderWelcome();
      return true;
    }
  } catch {
    /* not signed in */
  }
  return false;
}

signinForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("#btn-signin");
  btn.disabled = true;
  try {
    const data = await api("/api/auth/signin", {
      method: "POST",
      body: JSON.stringify({
        name: signinName.value.trim(),
        department_id: signinDept.value,
      }),
    });
    setProfile(data.profile);
    showApp();
    renderWelcome();
  } catch (err) {
    alert(err.message || "Sign in failed");
  } finally {
    btn.disabled = false;
  }
});

btnSignout.addEventListener("click", async () => {
  await api("/api/auth/signout", { method: "POST" });
  messagesEl.innerHTML = "";
  showSignin();
});

chatForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const query = queryInput.value.trim();
  if (!query) return;

  appendMessage("user", query);
  queryInput.value = "";
  queryInput.style.height = "auto";
  setLoading(true);

  try {
    const res = await api("/api/ask", {
      method: "POST",
      body: JSON.stringify({ query }),
    });
    appendMessage("assistant", res.answer, {
      denied: res.access_denied,
      citations: res.access_denied ? [] : res.citations,
    });
  } catch (err) {
    if (err.status === 401) {
      showSignin();
      alert("Session expired. Please sign in again.");
    } else {
      appendMessage("assistant", err.message || "Request failed. Try again.");
    }
  } finally {
    setLoading(false);
    queryInput.focus();
  }
});

queryInput.addEventListener("input", () => {
  queryInput.style.height = "auto";
  queryInput.style.height = `${Math.min(queryInput.scrollHeight, 160)}px`;
});

queryInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    chatForm.requestSubmit();
  }
});

async function init() {
  const ready = await waitForHealth();
  if (!ready) {
    showWakeBanner(true);
    wakeBanner.textContent =
      "Server is still starting or unreachable. Refresh in a minute.";
  }

  try {
    await loadDepartments();
  } catch (err) {
    alert("Could not load departments: " + err.message);
  }

  const restored = await tryRestoreSession();
  if (!restored) {
    showSignin();
  }
}

init();
