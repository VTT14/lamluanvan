/* Frontend Controller for ScholarStudio AI PRO (JWT Auth + RBAC + Per-User API Keys + PostgreSQL/SQLite) */

const LS_TOKEN_KEY = "scholarstudio_jwt_v1";

const ACTIVE_STATUSES = new Set([
  "created",
  "analyzing_inputs",
  "generating_outline",
  "researching",
  "extracting_evidence",
  "writing",
  "qa_formatting",
]);

const state = {
  token: localStorage.getItem(LS_TOKEN_KEY) || "",
  user: null,
  projects: [],
  currentProjectId: null,
  bundle: null,
  outlineDraft: [],
  selectedFiles: [],
  explicitSamples: new Set(),
  stepRunnerActive: false,
  pauseRequested: false,
  stepAbortController: null,
  stepRunToken: 0,
  execTimerHandle: null,
  execStartTs: 0,
  isServerless: false,
  editingSectionKey: null,
  editingSourceId: null,
  projectSearch: "",
  customProfiles: [],
  activeCustomId: "",
  hasPersonalKey: false,
  connectedProviders: [],
  accountTierStatus: "",
  googleOAuthConnected: false,
  googleOAuthEmail: "",
  googleUserProjectId: "",
  googleProjects: [],
  googleBillingEnabled: false,
  openPickerId: "",
  thinkingLevel: "medium",
};

/* Danh mục Model thế hệ mới nhất (đã loại bỏ toàn bộ model cũ) — hiển thị giống bộ chọn Model trong Antigravity */
const AGY_MODEL_GROUPS = [
  {
    provider: "gemini",
    groupLabel: "Google Gemini (1M Token)",
    icon: "✨",
    loginUrl: "https://aistudio.google.com/apikey",
    keyInputId: "setGeminiKey",
    models: [
      { label: "Gemini 4 Carbon (Medium)", tierDesc: "Khuyên dùng • Chuyên sâu & Nhanh", deep: "gemini-4-carbon", fast: "gemini-4-hydrogen", thinking: "medium" },
      { label: "Gemini 4 Carbon (High)", tierDesc: "Suy luận tối đa • Luận văn lớn", deep: "gemini-4-carbon", fast: "gemini-4-hydrogen", thinking: "high" },
      { label: "Gemini 4 Neon", tierDesc: "Thế hệ mới • Suy luận sâu & tốc độ cao", deep: "gemini-4-neon", fast: "gemini-4-hydrogen", thinking: "high" },
      { label: "Gemini 4 Argon", tierDesc: "Suy luận hiệu suất cao • Tốc độ nhanh", deep: "gemini-4-argon", fast: "gemini-4-hydrogen", thinking: "medium" },
      { label: "Gemini 4 Hydrogen", tierDesc: "Cân bằng & Phản hồi tức thì", deep: "gemini-4-hydrogen", fast: "gemini-4-hydrogen", thinking: "low" },
      { label: "Gemini 3.5 Flash-Lite", tierDesc: "Siêu tốc • Thông lượng cực cao", deep: "gemini-3.5-flash-lite", fast: "gemini-3.5-flash-lite", thinking: "minimal" },
    ],
  },
  {
    provider: "openai",
    groupLabel: "ChatGPT — OpenAI (GPT-6 Series)",
    icon: "🤖",
    loginUrl: "https://platform.openai.com/api-keys",
    keyInputId: "setOpenAIKey",
    models: [
      { label: "GPT-6.3 Astra", tierDesc: "Mới nhất • Suy luận & Nghiên cứu đỉnh cao", deep: "gpt-6.3-astra", fast: "gpt-6.2-sol", thinking: "medium" },
      { label: "GPT-6.2 Astra", tierDesc: "Chuyên sâu • Lập luận chặt chẽ", deep: "gpt-6.2-astra", fast: "gpt-6.2-sol", thinking: "medium" },
      { label: "GPT-6.2 Sol", tierDesc: "Cân bằng • Đa năng tốc độ tốt", deep: "gpt-6.2-sol", fast: "gpt-6.2-sol", thinking: "low" },
      { label: "GPT-6.1 Terra", tierDesc: "Nhanh & Hiệu quả", deep: "gpt-6.1-terra", fast: "gpt-6.1-terra", thinking: "low" },
      { label: "GPT-6 Luna", tierDesc: "Siêu tốc • Nhẹ", deep: "gpt-6-luna", fast: "gpt-6-luna", thinking: "low" },
    ],
  },
  {
    provider: "claude",
    groupLabel: "Claude — Anthropic (Claude 5 Series)",
    icon: "🧠",
    loginUrl: "https://console.anthropic.com/settings/keys",
    keyInputId: "setClaudeKey",
    models: [
      { label: "Claude Fable 5.2", tierDesc: "Mới nhất • Suy luận học thuật cao nhất", deep: "claude-fable-5-2", fast: "claude-sonnet-5-5", thinking: "high" },
      { label: "Claude Opus 5.5", tierDesc: "Chuyên sâu • Luận văn dài", deep: "claude-opus-5-5", fast: "claude-sonnet-5-5", thinking: "medium" },
      { label: "Claude Sonnet 5.5", tierDesc: "Văn phong tự nhiên & Mượt mà", deep: "claude-sonnet-5-5", fast: "claude-sonnet-5-5", thinking: "medium" },
      { label: "Claude Haiku 5.5", tierDesc: "Siêu tốc • Phản hồi nhanh", deep: "claude-haiku-5-5", fast: "claude-haiku-5-5", thinking: "low" },
    ],
  },
  {
    provider: "deepseek",
    groupLabel: "DeepSeek (V4 1M Token)",
    icon: "🐋",
    loginUrl: "https://platform.deepseek.com/api_keys",
    keyInputId: "setDeepSeekKey",
    models: [
      { label: "DeepSeek V4 Pro", tierDesc: "Suy luận học thuật sâu (1M token)", deep: "deepseek-v4-pro", fast: "deepseek-flash", thinking: "medium" },
      { label: "DeepSeek V4.1 Flash", tierDesc: "Tốc độ cao (1M token)", deep: "deepseek-flash", fast: "deepseek-flash", thinking: "low" },
    ],
  },
];

function _userNs() {
  return state.user?.id || "anon";
}
function _lsSettingsKey() {
  return `scholarstudio_settings_${_userNs()}`;
}
function _lsIndexKey() {
  return `scholarstudio_proj_index_${_userNs()}`;
}
function _lsSnapKey(pid) {
  return `scholarstudio_snap_${_userNs()}_${pid}`;
}

const STATUS_LABELS = {
  created: ["Mới khởi tạo", "badge-slate"],
  analyzing_inputs: ["Phòng 1: Đang quét tài liệu", "badge-blue"],
  awaiting_sample_choice: ["Chờ bạn chọn Bài mẫu", "badge-amber"],
  generating_outline: ["Phòng 1: Đang lập sườn bài", "badge-blue"],
  awaiting_outline_confirm: ["Chờ bạn duyệt Sườn bài", "badge-amber"],
  researching: ["Phòng 2: Đang tìm tài liệu", "badge-blue"],
  extracting_evidence: ["Phòng 3: Đang đọc & bóc tách", "badge-blue"],
  writing: ["Phòng 4: Đang viết từng mục", "badge-blue"],
  qa_formatting: ["Phòng 5: Kiểm duyệt & Xuất file", "badge-blue"],
  completed: ["Hoàn thành xuất bản", "badge-green"],
  failed: ["Tạm dừng (Cần kiểm tra)", "badge-red"],
};

const DOC_TYPES = {
  thesis: "Luận văn / Tiểu luận",
  research_report: "Báo cáo nghiên cứu",
  business_report: "Báo cáo chuyên đề",
};

const CITE_LABELS = {
  vn_moet: "Chuẩn Bộ GD&ĐT VN",
  apa7: "APA 7th",
  ieee: "IEEE",
};

function $(id) {
  return document.getElementById(id);
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function toast(msg) {
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  $("toastContainer").appendChild(el);
  setTimeout(() => el.remove(), 3800);
}

/* ==================== LOCAL SNAPSHOT CACHE (PER-USER) ==================== */
function getCachedSettings() {
  try {
    return JSON.parse(localStorage.getItem(_lsSettingsKey()) || "{}");
  } catch {
    return {};
  }
}

function setCachedSettings(s) {
  try {
    localStorage.setItem(_lsSettingsKey(), JSON.stringify(s || {}));
  } catch {}
}

function saveSnapshotLocally(bundle) {
  if (!bundle || !bundle.project || !bundle.project.id) return;
  const p = bundle.project;
  try {
    if (bundle.snapshot) {
      localStorage.setItem(_lsSnapKey(p.id), JSON.stringify(bundle.snapshot));
    }
    const idx = JSON.parse(localStorage.getItem(_lsIndexKey()) || "[]").filter((x) => x.id !== p.id);
    idx.unshift({
      id: p.id,
      title: p.title,
      status: p.status,
      updated_at: p.updated_at || new Date().toISOString(),
    });
    localStorage.setItem(_lsIndexKey(), JSON.stringify(idx.slice(0, 30)));
  } catch {}
}

function removeSnapshotLocally(projectId) {
  try {
    localStorage.removeItem(_lsSnapKey(projectId));
    const idx = JSON.parse(localStorage.getItem(_lsIndexKey()) || "[]").filter((x) => x.id !== projectId);
    localStorage.setItem(_lsIndexKey(), JSON.stringify(idx));
  } catch {}
}

function setAuthToken(tok) {
  state.token = tok || "";
  if (tok) localStorage.setItem(LS_TOKEN_KEY, tok);
  else localStorage.removeItem(LS_TOKEN_KEY);
}

function showAuthScreen(errorMsg = "") {
  state.user = null;
  state.currentProjectId = null;
  state.stepRunnerActive = false;
  $("appShell").classList.add("hidden");
  $("authScreen").classList.remove("hidden");
  const errBox = $("authErrorBox");
  if (errorMsg) {
    errBox.textContent = errorMsg;
    errBox.classList.remove("hidden");
  } else {
    errBox.classList.add("hidden");
  }
}

function showAppShellForUser(user) {
  state.user = user;
  $("authScreen").classList.add("hidden");
  $("appShell").classList.remove("hidden");

  const initials = (user.full_name || user.email || "U")
    .trim()
    .split(/\s+/)
    .slice(-2)
    .map((w) => w[0]?.toUpperCase() || "")
    .join("") || "U";
  $("userAvatar").textContent = initials;
  $("userDisplayName").textContent = user.full_name || user.email;
  $("userRoleBadge").textContent = user.role === "admin" ? "👑 Quản trị viên (Admin)" : "✍️ Thành viên (User)";
  $("btnOpenAdmin").classList.toggle("hidden", user.role !== "admin");
}

async function api(url, opts = {}) {
  const headers = new Headers(opts.headers || {});
  if (state.token && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${state.token}`);
  }
  const res = await fetch(url, { cache: "no-store", ...opts, headers });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && !url.startsWith("/api/auth/")) {
    setAuthToken("");
    showAuthScreen(data.detail || "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.");
  }
  if (!res.ok) {
    const err = new Error(data.detail || `Lỗi HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return data;
}

async function ensureProjectRestoredIfColdStart(projectId) {
  try {
    return await api(`/api/projects/${projectId}`);
  } catch (err) {
    if (err.status === 404) {
      const rawSnap = localStorage.getItem(_lsSnapKey(projectId));
      if (rawSnap) {
        return await api("/api/projects/restore", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: rawSnap,
        });
      }
    }
    throw err;
  }
}

/* ==================== GOOGLE SIGN-IN (SSO + USER-BILLED GOOGLE AI) & MULTI-PLAN VAULT ==================== */
async function openGoogleOAuthSetupModal() {
  try {
    const cfg = await api("/api/auth/google/config");
    $("gSetupOriginUrl").value = cfg.origin || window.location.origin;
    $("gSetupRedirectUrl").value = cfg.redirect_uri || `${window.location.origin}/api/auth/google/callback`;
    $("inpGoogleClientId").value = cfg.client_id || "";
    $("inpGoogleClientSecret").value = "";
    $("gSetupErrorBox").classList.add("hidden");
    $("modalGoogleSetup").classList.remove("hidden");
  } catch (err) {
    alert(err.message);
  }
}

async function triggerGoogleSignIn() {
  try {
    const cfg = await api("/api/auth/google/config");
    if (!cfg.configured) {
      await openGoogleOAuthSetupModal();
      return;
    }

    // Nếu đã cấu hình cả Client ID + Client Secret -> chạy OAuth Authorization Code chuẩn với refresh_token vĩnh viễn
    if (cfg.has_secret) {
      const linkParam = state.token ? `?link_token=${encodeURIComponent(state.token)}` : "";
      window.location.href = `/api/auth/google/login${linkParam}`;
      return;
    }

    // Nếu chỉ mới cấu hình Client ID -> chạy popup Google Identity Services trực tiếp trên trình duyệt
    if (!window.google || !window.google.accounts || !window.google.accounts.oauth2) {
      alert("Đang tải thư viện Google Sign-In, vui lòng bấm lại sau 1 giây.");
      return;
    }
    const tokenClient = window.google.accounts.oauth2.initTokenClient({
      client_id: cfg.client_id,
      scope: cfg.scopes,
      callback: async (tokenResp) => {
        if (tokenResp.error || !tokenResp.access_token) {
          if (tokenResp.error) toast(`⚠️ Đăng nhập Google bị hủy: ${tokenResp.error}`);
          return;
        }
        try {
          toast("🔵 Đang xác thực tài khoản Google & kiểm tra gói Google AI của bạn...");
          const res = await api("/api/auth/google/token", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              access_token: tokenResp.access_token,
              expires_in: Number(tokenResp.expires_in || 3500),
            }),
          });
          setAuthToken(res.token);
          showAppShellForUser(res.user);
          showCreateView();
          await loadSettings();
          await refreshProjectList();
          toast(`🎉 Đã đăng nhập Google (${res.user.email}) & đồng bộ gói AI của bạn!`);
        } catch (err) {
          alert(`Lỗi đăng nhập Google: ${err.message}`);
        }
      },
    });
    tokenClient.requestAccessToken({ prompt: "consent" });
  } catch (err) {
    alert(`Không thể khởi tạo Đăng nhập Google: ${err.message}`);
  }
}

async function syncGoogleProjectsNow() {
  try {
    toast("🔄 Đang quét lại các Project thanh toán trên tài khoản Google của bạn...");
    const res = await api("/api/settings/google/sync-projects", { method: "POST" });
    if (res.settings) setCachedSettings(res.settings);
    await loadSettings();
    if (res.projects && res.projects.length) {
      toast(`✅ Đã đồng bộ ${res.projects.length} Project từ tài khoản Google của bạn!`);
    } else {
      toast("⚠️ Chưa tìm thấy Project trên Gmail này — hãy mở Google AI Studio nhận $10 Credit gói Pro rồi bấm Đồng bộ lại.");
    }
  } catch (err) {
    toast(`⚠️ ${err.message}`);
  }
}

async function disconnectGoogleAccount() {
  try {
    await api("/api/settings/google/disconnect", { method: "POST" });
    await loadSettings();
    toast("Đã ngắt liên kết phiên Google OAuth.");
  } catch (err) {
    toast(`⚠️ ${err.message}`);
  }
}

function renderGoogleOAuthModalBox() {
  const box = $("googleOAuthTopBox");
  if (!box) return;
  box.classList.toggle("hidden", !state.googleOAuthConnected);
  if (!state.googleOAuthConnected) {
    box.innerHTML = "";
    return;
  }

  const projs = state.googleProjects || [];
  let projControlHtml = "";
  if (projs.length > 0) {
    const opts = projs
      .map((p) => {
        const sel = p.project_id === state.googleUserProjectId ? "selected" : "";
        const billTag = p.billing_enabled ? "💳 Paid Billing" : "Free Tier";
        return `<option value="${escapeHtml(p.project_id)}" ${sel}>${escapeHtml(p.name)} (${escapeHtml(p.project_id)}) — ${billTag}</option>`;
      })
      .join("");
    projControlHtml = `
      <div style="margin-top:8px;display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
        <label style="font-size:12px;font-weight:600;color:#1e3a8a;">Project thanh toán trên Google của bạn:</label>
        <select id="selGoogleUserProject" class="select-sm" style="flex:1;min-width:220px;">${opts}</select>
      </div>
    `;
  } else {
    projControlHtml = `
      <div style="margin-top:8px;padding:8px 10px;background:#fffbeb;border:1px solid #fcd34d;border-radius:8px;font-size:12px;color:#92400e;">
        ⚠️ Gmail <strong>${escapeHtml(state.googleOAuthEmail)}</strong> chưa khởi tạo Project trên Google AI Studio. Hãy mở
        <a href="https://aistudio.google.com/" target="_blank" style="font-weight:700;color:#b45309;">Google AI Studio ↗</a>
        bấm <strong>"Claim monthly credits"</strong> (nhận $10/tháng miễn phí đi kèm gói Google AI Pro) rồi bấm <strong>🔄 Đồng bộ lại</strong>.
        <div style="margin-top:6px;display:flex;gap:6px;align-items:center;">
          <input id="inpManualGoogleProject" type="text" placeholder="Hoặc nhập mã Google Cloud Project ID của bạn..." value="${escapeHtml(state.googleUserProjectId)}" style="font-size:12px;padding:5px 8px;" />
        </div>
      </div>
    `;
  }

  box.innerHTML = `
    <div class="oauth-oneclick-info" style="width:100%;">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
        <div class="oauth-oneclick-title">
          ✅ Đã kết nối Tài khoản Google: <strong>${escapeHtml(state.googleOAuthEmail)}</strong>
          ${
            state.googleBillingEnabled
              ? `<span class="badge badge-green" style="margin-left:6px;">💳 Gói Paid đã kích hoạt</span>`
              : state.googleUserProjectId
                ? `<span class="badge badge-amber" style="margin-left:6px;">Chưa bật Paid Billing trên Project này</span>`
                : ""
          }
        </div>
        <div style="display:flex;gap:6px;">
          <button id="btnModalSyncGoogle" type="button" class="btn btn-outline btn-sm">🔄 Đồng bộ lại</button>
          <button id="btnModalSwitchGoogle" type="button" class="btn btn-outline btn-sm">Đổi Gmail</button>
          <button id="btnModalDisconnectGoogle" type="button" class="btn btn-outline btn-sm" style="color:#dc2626;">Ngắt</button>
        </div>
      </div>
      ${projControlHtml}
    </div>
  `;

  $("btnModalSyncGoogle")?.addEventListener("click", syncGoogleProjectsNow);
  $("btnModalSwitchGoogle")?.addEventListener("click", triggerGoogleSignIn);
  $("btnModalDisconnectGoogle")?.addEventListener("click", disconnectGoogleAccount);
  $("selGoogleUserProject")?.addEventListener("change", (e) => {
    state.googleUserProjectId = e.target.value;
  });
  $("inpManualGoogleProject")?.addEventListener("input", (e) => {
    state.googleUserProjectId = e.target.value.trim();
  });
}

function hasConfiguredCurrentProviderKey() {
  if (state.hasPersonalKey) return true;
  const s = getCachedSettings();
  const p = (s.provider || $("setProvider")?.value || "gemini").toLowerCase();
  if (p === "gemini") {
    if ((s.gemini_api_key || "").trim()) return true;
    return Boolean(state.googleOAuthConnected && state.googleUserProjectId);
  }
  if (p === "ollama") return !state.isServerless && Boolean((s.ollama_base_url || "").trim());
  if (p === "custom") {
    try {
      const list = JSON.parse(s.custom_providers_json || "[]");
      const cur = list.find((x) => x.id === s.active_custom_id) || list[0];
      return Boolean(cur && (cur.api_key || "").trim());
    } catch {
      return false;
    }
  }
  const keyMap = {
    openai: "openai_api_key",
    claude: "claude_api_key",
    deepseek: "deepseek_api_key",
    groq: "groq_api_key",
    openrouter: "openrouter_api_key",
  };
  return Boolean(keyMap[p] && (s[keyMap[p]] || "").trim());
}

function isProviderLinked(prov, customId = "") {
  const p = String(prov || "").toLowerCase();
  const s = getCachedSettings();
  if (p === "gemini") {
    if ((s.gemini_api_key || $("setGeminiKey")?.value || "").trim()) return true;
    return Boolean(state.googleOAuthConnected && state.googleUserProjectId);
  }
  if (p === "openai") return Boolean((s.openai_api_key || $("setOpenAIKey")?.value || "").trim());
  if (p === "claude") return Boolean((s.claude_api_key || $("setClaudeKey")?.value || "").trim());
  if (p === "deepseek") return Boolean((s.deepseek_api_key || $("setDeepSeekKey")?.value || "").trim());
  if (p === "groq") return Boolean((s.groq_api_key || $("setGroqKey")?.value || "").trim());
  if (p === "openrouter") return Boolean((s.openrouter_api_key || $("setOpenRouterKey")?.value || "").trim());
  if (p === "ollama") return !state.isServerless && Boolean((s.ollama_base_url || $("setOllamaBase")?.value || "").trim());
  if (p === "custom") {
    const cid = customId || state.activeCustomId || s.active_custom_id;
    const prof = state.customProfiles.find((x) => x.id === cid) || state.customProfiles[0];
    return Boolean(prof && (prof.api_key || "").trim());
  }
  return false;
}

function getActiveModelDisplayInfo() {
  const s = getCachedSettings();
  const prov = String($("setProvider")?.value || s.provider || "gemini").toLowerCase();
  const deepMap = {
    gemini: $("setGeminiDeep")?.value || s.gemini_deep_model || "gemini-4-carbon",
    openai: $("setOpenAIDeep")?.value || s.openai_deep_model || "gpt-6.3-astra",
    claude: $("setClaudeDeep")?.value || s.claude_deep_model || "claude-opus-5-5",
    deepseek: $("setDeepSeekDeep")?.value || s.deepseek_deep_model || "deepseek-v4-pro",
    groq: $("setGroqDeep")?.value || s.groq_deep_model || "openai/gpt-oss-120b",
    openrouter: $("setOpenRouterDeep")?.value || s.openrouter_deep_model || "anthropic/claude-opus-5-5",
    ollama: $("setOllamaModel")?.value || s.ollama_model || "qwen3.8:27b",
  };
  const curThinking = state.thinkingLevel || s.thinking_level || "medium";
  if (prov === "custom") {
    const cur = state.customProfiles.find((x) => x.id === state.activeCustomId) || state.customProfiles[0];
    return {
      provider: "custom",
      icon: "➕",
      label: cur?.name || "AI Tùy chỉnh",
      deepModel: cur?.deep_model || cur?.fast_model || "custom",
      thinking: curThinking,
      linked: isProviderLinked("custom"),
    };
  }
  const curDeep = deepMap[prov] || "gemini-4-carbon";
  for (const grp of AGY_MODEL_GROUPS) {
    if (grp.provider === prov) {
      const exactMatch = grp.models.find((m) => m.deep === curDeep && (!m.thinking || m.thinking === curThinking));
      const found = exactMatch || grp.models.find((m) => m.deep === curDeep);
      return {
        provider: prov,
        icon: grp.icon,
        label: found ? found.label : curDeep,
        deepModel: curDeep,
        thinking: found?.thinking || curThinking,
        linked: isProviderLinked(prov),
      };
    }
  }
  const fallbackIcons = { groq: "⚡", openrouter: "🌐", ollama: "💻" };
  return {
    provider: prov,
    icon: fallbackIcons[prov] || "🤖",
    label: curDeep,
    deepModel: curDeep,
    thinking: curThinking,
    linked: isProviderLinked(prov),
  };
}

function openProviderLoginPopup(prov) {
  const urlMap = {
    gemini: "https://aistudio.google.com/apikey",
    openai: "https://platform.openai.com/api-keys",
    claude: "https://console.anthropic.com/settings/keys",
    deepseek: "https://platform.deepseek.com/api_keys",
    groq: "https://console.groq.com/keys",
    openrouter: "https://openrouter.ai/keys",
  };
  const inputMap = {
    gemini: "setGeminiKey",
    openai: "setOpenAIKey",
    claude: "setClaudeKey",
    deepseek: "setDeepSeekKey",
    groq: "setGroqKey",
    openrouter: "setOpenRouterKey",
  };

  if (prov === "gemini") {
    // Nếu chủ web đã bật Google OAuth trực tiếp thì chạy OAuth 1 chạm, ngược lại mở cửa sổ đăng nhập Google Gemini ngay bên cạnh!
    api("/api/auth/google/config")
      .then((cfg) => {
        if (cfg && cfg.configured) {
          triggerGoogleSignIn();
        } else {
          _launchCenteredPopup(urlMap.gemini, "Google Gemini Login");
          $(inputMap.gemini)?.focus();
        }
      })
      .catch(() => {
        _launchCenteredPopup(urlMap.gemini, "Google Gemini Login");
        $(inputMap.gemini)?.focus();
      });
    return;
  }

  const targetUrl = urlMap[prov];
  if (targetUrl) {
    _launchCenteredPopup(targetUrl, "AI Account Login");
  }
  const inpId = inputMap[prov];
  if (inpId && $(inpId)) {
    $(inpId).focus();
  }
}

function _launchCenteredPopup(url, title) {
  const w = 600;
  const h = 700;
  const left = Math.max(0, Math.round(window.screenX + (window.outerWidth - w) / 2));
  const top = Math.max(0, Math.round(window.screenY + (window.outerHeight - h) / 2));
  window.open(url, title, `width=${w},height=${h},left=${left},top=${top},noopener=no`);
}

function _applyModelToFormInputs(provider, deepModel, fastModel, thinking = "medium") {
  $("setProvider").value = provider;
  state.thinkingLevel = thinking || "medium";
  if (provider === "gemini") {
    $("setGeminiDeep").value = deepModel;
    $("setGeminiFast").value = fastModel;
  } else if (provider === "openai") {
    $("setOpenAIDeep").value = deepModel;
    $("setOpenAIFast").value = fastModel;
  } else if (provider === "claude") {
    $("setClaudeDeep").value = deepModel;
    $("setClaudeFast").value = fastModel;
  } else if (provider === "deepseek") {
    $("setDeepSeekDeep").value = deepModel;
    $("setDeepSeekFast").value = fastModel;
  }
  updateProviderBoxes();
}

async function selectAgyModel(provider, deepModel, fastModel, displayLabel, thinking = "medium") {
  state.openPickerId = "";
  _applyModelToFormInputs(provider, deepModel, fastModel, thinking);
  renderAgyModelPickers();

  if (isProviderLinked(provider)) {
    const payload = collectSettingsPayload();
    setCachedSettings(payload);
    try {
      await api("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      await loadSettings();
      const curProj = state.bundle?.project;
      const wasActiveOrFailed =
        state.currentProjectId &&
        curProj &&
        (curProj.status === "failed" || ACTIVE_STATUSES.has(curProj.status));
      if (wasActiveOrFailed) {
        const pid = state.currentProjectId;
        abortCurrentStepRunner();
        await ensureProjectRestoredIfColdStart(pid);
        if (state.bundle?.project?.status === "failed") {
          const resumed = await api(`/api/projects/${pid}/retry`, { method: "POST" });
          applyBundleUpdate(resumed, true);
        }
        toast(`🔄 Đã chuyển sang ${displayLabel} — Tiếp tục chạy dự án ngay!`);
        driveStepPipeline(pid);
      } else {
        toast(`✓ Đã chọn model làm việc: ${displayLabel}`);
      }
    } catch (err) {
      toast(`⚠️ ${err.message}`);
    }
    return;
  }

  // Nếu chưa liên kết tài khoản với hãng AI này -> Mở hộp thoại Đăng nhập & Liên kết siêu gọn cho đúng AI vừa chọn!
  $("testResultBox").classList.add("hidden");
  $("modalSettings").classList.remove("hidden");
}

function renderAgyModelPickers() {
  const info = getActiveModelDisplayInfo();
  const hosts = document.querySelectorAll(".agy-picker-host");
  hosts.forEach((host) => {
    const pickerId = host.getAttribute("data-agy-picker") || "create";
    const isOpen = state.openPickerId === pickerId;
    const dropDir = pickerId === "create" ? "drop-up" : "drop-down";
    const dotCls = info.linked ? "ok" : "unlinked";
    const subHint = info.linked ? "" : `<span class="agy-pill-sub">• Bấm để liên kết</span>`;

    let popoverHtml = "";
    if (isOpen) {
      const groupsHtml = AGY_MODEL_GROUPS.map((grp) => {
        const grpLinked = isProviderLinked(grp.provider);
        const statusHtml = grpLinked
          ? `<span class="agy-grp-status ok">● Đã liên kết</span>`
          : `<span class="agy-grp-status unlinked">Liên kết khi chọn</span>`;
        const itemsHtml = grp.models
          .map((m) => {
            const isSel =
              info.provider === grp.provider &&
              info.deepModel === m.deep &&
              (!m.thinking || m.thinking === (info.thinking || "medium"));
            return `
              <button
                type="button"
                class="agy-model-item ${isSel ? "selected" : ""}"
                data-agy-prov="${escapeHtml(grp.provider)}"
                data-agy-deep="${escapeHtml(m.deep)}"
                data-agy-fast="${escapeHtml(m.fast)}"
                data-agy-think="${escapeHtml(m.thinking || "medium")}"
                data-agy-label="${escapeHtml(m.label)}"
              >
                <div class="agy-mi-left">
                  <span class="agy-mi-name">${escapeHtml(grp.icon)} ${escapeHtml(m.label)}</span>
                  <span class="agy-mi-tier">${escapeHtml(m.tierDesc)}</span>
                </div>
                <span class="agy-mi-right">${isSel ? "✓" : grpLinked ? "" : "Liên kết →"}</span>
              </button>
            `;
          })
          .join("");
        return `<div class="agy-group-hdr"><span>${escapeHtml(grp.groupLabel)}</span>${statusHtml}</div>${itemsHtml}`;
      }).join("");

      popoverHtml = `
        <div class="agy-popover ${dropDir}">
          ${groupsHtml}
          <div class="agy-popover-footer">
            <button type="button" class="agy-manage-btn" data-agy-open-modal="1">🔗 Quản lý tài khoản AI đã liên kết...</button>
          </div>
        </div>
      `;
    }

    host.innerHTML = `
      <button type="button" class="agy-model-pill ${isOpen ? "open" : ""}" data-agy-toggle="${escapeHtml(pickerId)}" title="Chọn Model AI làm việc cho bạn">
        <span class="agy-dot ${dotCls}"></span>
        <span>${escapeHtml(info.icon)} ${escapeHtml(info.label)}</span>
        ${subHint}
        <span class="agy-caret">▾</span>
      </button>
      ${popoverHtml}
    `;

    host.querySelector(`[data-agy-toggle="${pickerId}"]`)?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      state.openPickerId = state.openPickerId === pickerId ? "" : pickerId;
      renderAgyModelPickers();
    });

    host.querySelectorAll("button[data-agy-prov]").forEach((itemBtn) => {
      itemBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        selectAgyModel(
          itemBtn.getAttribute("data-agy-prov"),
          itemBtn.getAttribute("data-agy-deep"),
          itemBtn.getAttribute("data-agy-fast"),
          itemBtn.getAttribute("data-agy-label"),
          itemBtn.getAttribute("data-agy-think") || "medium"
        );
      });
    });

    host.querySelector("button[data-agy-open-modal]")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      state.openPickerId = "";
      renderAgyModelPickers();
      loadSettings();
      $("testResultBox").classList.add("hidden");
      $("modalSettings").classList.remove("hidden");
    });
  });
}

function renderAiAccountVaultBanner() {
  renderAgyModelPickers();
}

/* ==================== SETTINGS ==================== */
async function loadSettings() {
  try {
    const serverS = await api("/api/settings");
    state.isServerless = Boolean(serverS.is_serverless);
    const localS = getCachedSettings();
    const s = { ...serverS };
    for (const [k, v] of Object.entries(localS)) {
      if (v && !s[k]) s[k] = v;
    }
    if (!serverS.has_personal_key && localS.provider) {
      s.provider = localS.provider;
    }
    setCachedSettings(s);

    state.hasPersonalKey = Boolean(serverS.has_personal_key);
    state.connectedProviders = Array.isArray(serverS.connected_providers) ? serverS.connected_providers : [];
    state.accountTierStatus = String(s.account_tier_status || "");
    state.googleOAuthConnected = Boolean(serverS.google_oauth_connected);
    state.googleOAuthEmail = String(serverS.google_oauth_email || "");
    state.googleUserProjectId = String(serverS.google_user_project_id || "");
    state.googleProjects = Array.isArray(serverS.google_projects) ? serverS.google_projects : [];
    state.googleBillingEnabled = String(serverS.google_billing_enabled || "false") === "true";

    const upgradeByPrefix = (val, prefixes, replacement) => {
      const v = String(val || "").trim();
      if (!v || prefixes.some((pre) => v.startsWith(pre))) return replacement;
      return v;
    };
    const oldGemPre = ["gemini-1.", "gemini-2.", "gemini-3.0", "gemini-3.1", "gemini-3.8", "gemini-pro", "gemini-flash"];
    const oldOaiPre = ["gpt-3.5", "gpt-4", "gpt-5", "o1", "o3", "o4", "chatgpt-4o"];
    const oldClaudePre = ["claude-2", "claude-3", "claude-instant", "claude-sonnet-4", "claude-opus-4", "claude-haiku-4"];
    const oldDsPre = ["deepseek-chat", "deepseek-reasoner", "deepseek-v2", "deepseek-v3", "deepseek-r1", "deepseek-v4-flash"];
    const oldGroqPre = ["llama-", "mixtral-", "gemma-", "gemma2-", "qwen-2", "deepseek-r1"];

    state.thinkingLevel = String(s.thinking_level || "medium");
    $("setProvider").value = s.provider || "gemini";
    $("setProUnlimited").checked = String(s.pro_unlimited_mode ?? "true") !== "false";
    $("setAllowFallback").checked = String(s.allow_model_fallback ?? "false") === "true";
    $("setMaxTokens").value = String(s.max_output_tokens ?? "0");

    $("setGeminiKey").value = s.gemini_api_key || "";
    $("setGeminiFast").value = upgradeByPrefix(s.gemini_fast_model, oldGemPre, "gemini-4-hydrogen");
    $("setGeminiDeep").value = upgradeByPrefix(s.gemini_deep_model, oldGemPre, "gemini-4-carbon");
    $("setOpenAIKey").value = s.openai_api_key || "";
    $("setOpenAIBase").value = s.openai_base_url || "https://api.openai.com/v1";
    $("setOpenAIFast").value = upgradeByPrefix(s.openai_fast_model, oldOaiPre, "gpt-6.2-sol");
    $("setOpenAIDeep").value = upgradeByPrefix(s.openai_deep_model, oldOaiPre, "gpt-6.3-astra");
    $("setClaudeKey").value = s.claude_api_key || "";
    $("setClaudeFast").value = upgradeByPrefix(s.claude_fast_model, oldClaudePre, "claude-sonnet-5-5");
    $("setClaudeDeep").value = upgradeByPrefix(s.claude_deep_model, oldClaudePre, "claude-opus-5-5");
    $("setDeepSeekKey").value = s.deepseek_api_key || "";
    $("setDeepSeekFast").value = upgradeByPrefix(s.deepseek_fast_model, oldDsPre, "deepseek-flash");
    $("setDeepSeekDeep").value = upgradeByPrefix(s.deepseek_deep_model, oldDsPre, "deepseek-v4-pro");
    $("setGroqKey").value = s.groq_api_key || "";
    $("setGroqFast").value = upgradeByPrefix(s.groq_fast_model, oldGroqPre, "openai/gpt-oss-20b");
    $("setGroqDeep").value = upgradeByPrefix(s.groq_deep_model, oldGroqPre, "openai/gpt-oss-120b");
    $("setOpenRouterKey").value = s.openrouter_api_key || "";
    $("setOpenRouterFast").value = s.openrouter_fast_model || "google/gemini-4-hydrogen";
    $("setOpenRouterDeep").value = s.openrouter_deep_model || "anthropic/claude-opus-5-5";
    $("setOllamaBase").value = s.ollama_base_url || "http://localhost:11434/v1";
    $("setOllamaModel").value = upgradeByPrefix(s.ollama_model, ["qwen2.5", "llama3"], "qwen3.8:27b");

    try {
      state.customProfiles = JSON.parse(s.custom_providers_json || "[]");
      if (!Array.isArray(state.customProfiles)) state.customProfiles = [];
    } catch {
      state.customProfiles = [];
    }
    if (!state.customProfiles.length) {
      state.customProfiles = [
        {
          id: "cus_" + Date.now(),
          name: "Gói AI Cá nhân 1",
          protocol: "openai",
          base_url: "https://api.openai.com/v1",
          api_key: "",
          fast_model: "gpt-6.2-sol",
          deep_model: "gpt-6.2-astra",
        },
      ];
    }
    state.activeCustomId = s.active_custom_id || state.customProfiles[0].id;
    renderCustomProfileSelector();

    $("envGeminiHint").classList.toggle("hidden", !serverS.has_env_gemini_key);
    updateProviderBoxes();
    const activeCus = state.customProfiles.find((x) => x.id === state.activeCustomId);
    const badgeMap = {
      gemini: "Gemini Pro",
      openai: "OpenAI GPT",
      claude: "Claude Pro",
      deepseek: "DeepSeek",
      groq: "Groq",
      openrouter: "OpenRouter",
      ollama: "Ollama",
      custom: activeCus?.name ? activeCus.name.slice(0, 12) : "Custom AI",
    };
    const activeInfo = getActiveModelDisplayInfo();
    $("providerBadge").textContent = activeInfo.linked ? activeInfo.label : "Liên kết AI";
    $("providerBadge").className = activeInfo.linked ? "badge badge-green" : "badge badge-amber";
    renderGoogleOAuthModalBox();
    renderAgyModelPickers();
  } catch (e) {
    console.error(e);
  }
}

function _saveCurrentCustomFormToMemory() {
  const cur = state.customProfiles.find((x) => x.id === state.activeCustomId);
  if (!cur) return;
  cur.name = $("cusName").value.trim() || "Gói AI Cá nhân";
  cur.protocol = $("cusProtocol").value;
  cur.base_url = $("cusBaseUrl").value.trim();
  cur.api_key = $("cusApiKey").value.trim();
  cur.fast_model = $("cusFastModel").value.trim();
  cur.deep_model = $("cusDeepModel").value.trim();
}

function renderCustomProfileSelector() {
  const sel = $("selCustomProfile");
  if (!sel) return;
  if (!state.customProfiles.some((x) => x.id === state.activeCustomId) && state.customProfiles.length) {
    state.activeCustomId = state.customProfiles[0].id;
  }
  sel.innerHTML = state.customProfiles
    .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name || "Gói AI Tùy chỉnh")}</option>`)
    .join("");
  sel.value = state.activeCustomId;

  const cur = state.customProfiles.find((x) => x.id === state.activeCustomId);
  if (cur) {
    $("cusName").value = cur.name || "";
    $("cusProtocol").value = cur.protocol || "openai";
    $("cusBaseUrl").value = cur.base_url || "";
    $("cusApiKey").value = cur.api_key || "";
    $("cusFastModel").value = cur.fast_model || "";
    $("cusDeepModel").value = cur.deep_model || "";
    $("cusBaseUrlWrap").classList.toggle("hidden", cur.protocol === "gemini");
  }
}

function updateProviderBoxes() {
  const p = $("setProvider").value;
  $("cfgGemini").classList.toggle("hidden", p !== "gemini");
  $("cfgOpenAI").classList.toggle("hidden", p !== "openai");
  $("cfgClaude").classList.toggle("hidden", p !== "claude");
  $("cfgDeepSeek").classList.toggle("hidden", p !== "deepseek");
  $("cfgGroq").classList.toggle("hidden", p !== "groq");
  $("cfgOpenRouter").classList.toggle("hidden", p !== "openrouter");
  $("cfgOllama").classList.toggle("hidden", p !== "ollama");
  $("cfgCustom").classList.toggle("hidden", p !== "custom");

  $("advModelsGemini")?.classList.toggle("hidden", p !== "gemini");
  $("advModelsOpenAI")?.classList.toggle("hidden", p !== "openai");
  $("advModelsClaude")?.classList.toggle("hidden", p !== "claude");
  $("advModelsOther")?.classList.toggle("hidden", !["deepseek", "groq", "openrouter"].includes(p));

  document.querySelectorAll(".provider-card").forEach((card) => {
    card.classList.toggle("active", card.getAttribute("data-provider") === p);
  });

  // Cập nhật trạng thái Đã liên kết / Chưa liên kết trên 3 thẻ lớn
  const statusTargets = [
    ["gemini", "linkStateGemini", "geminiConnectedNotice", "Google Gemini"],
    ["openai", "linkStateOpenAI", "openaiConnectedNotice", "ChatGPT (OpenAI)"],
    ["claude", "linkStateClaude", "claudeConnectedNotice", "Claude (Anthropic)"],
  ];
  for (const [provId, badgeId, noticeId, label] of statusTargets) {
    const linked = isProviderLinked(provId);
    const badgeEl = $(badgeId);
    if (badgeEl) {
      badgeEl.textContent = linked ? "✓ Đã liên kết" : "Chưa liên kết";
      badgeEl.classList.toggle("linked", linked);
    }
    const noticeEl = $(noticeId);
    if (noticeEl) {
      noticeEl.classList.toggle("hidden", !linked);
      if (linked) {
        noticeEl.textContent =
          provId === "gemini" && state.googleOAuthConnected && state.googleOAuthEmail
            ? `✅ Đã liên kết với tài khoản Google (${state.googleOAuthEmail})`
            : `✅ Đã liên kết tài khoản ${label} — Sẵn sàng sử dụng!`;
      }
    }
  }

  const info = getActiveModelDisplayInfo();
  const saveBtn = $("btnSaveSettings");
  if (saveBtn) {
    saveBtn.textContent = info.linked
      ? `✅ Sử dụng ${info.label}`
      : `🔗 Liên kết & Sử dụng ${info.label}`;
  }
}

function collectSettingsPayload() {
  _saveCurrentCustomFormToMemory();
  return {
    provider: $("setProvider").value,
    pro_unlimited_mode: $("setProUnlimited").checked ? "true" : "false",
    max_output_tokens: $("setMaxTokens").value,
    thinking_level: state.thinkingLevel || "medium",
    allow_model_fallback: $("setAllowFallback").checked ? "true" : "false",
    google_user_project_id: state.googleUserProjectId || "",
    gemini_api_key: $("setGeminiKey").value.trim(),
    gemini_fast_model: $("setGeminiFast").value.trim(),
    gemini_deep_model: $("setGeminiDeep").value.trim(),
    openai_api_key: $("setOpenAIKey").value.trim(),
    openai_base_url: $("setOpenAIBase").value.trim(),
    openai_fast_model: $("setOpenAIFast").value.trim(),
    openai_deep_model: $("setOpenAIDeep").value.trim(),
    claude_api_key: $("setClaudeKey").value.trim(),
    claude_fast_model: $("setClaudeFast").value.trim(),
    claude_deep_model: $("setClaudeDeep").value.trim(),
    deepseek_api_key: $("setDeepSeekKey").value.trim(),
    deepseek_fast_model: $("setDeepSeekFast").value.trim(),
    deepseek_deep_model: $("setDeepSeekDeep").value.trim(),
    groq_api_key: $("setGroqKey").value.trim(),
    groq_fast_model: $("setGroqFast").value.trim(),
    groq_deep_model: $("setGroqDeep").value.trim(),
    openrouter_api_key: $("setOpenRouterKey").value.trim(),
    openrouter_fast_model: $("setOpenRouterFast").value.trim(),
    openrouter_deep_model: $("setOpenRouterDeep").value.trim(),
    ollama_base_url: $("setOllamaBase").value.trim(),
    ollama_model: $("setOllamaModel").value.trim(),
    custom_providers_json: JSON.stringify(state.customProfiles),
    active_custom_id: state.activeCustomId,
  };
}

/* ==================== SIDEBAR PROJECTS & DB STATUS ==================== */
async function refreshProjectList() {
  const data = await api("/api/projects");
  state.isServerless = Boolean(data.is_serverless);

  // Update DB status indicator
  if (data.db) {
    const dbCard = $("dbStatusCard");
    dbCard.classList.toggle("persistent", Boolean(data.db.persistent));
    $("dbStatusTitle").textContent = data.db.engine === "postgresql" ? "PostgreSQL Cloud" : data.db.engine === "sqlite_local" ? "SQLite Cục bộ" : "Chế độ Tạm thời (/tmp)";
    $("dbStatusSub").textContent = data.db.persistent ? "Đã đồng bộ vĩnh viễn" : "Thêm DATABASE_URL để lưu Cloud";
  }

  // Update KPI Stats
  if (data.stats) {
    $("kpiTotalProjects").textContent = data.stats.total_projects || 0;
    $("kpiCompletedProjects").textContent = data.stats.completed_projects || 0;
    $("kpiTotalWords").textContent = (data.stats.total_words || 0).toLocaleString("vi-VN");
    $("kpiTotalSources").textContent = data.stats.total_sources || 0;
  }

  const serverProjs = data.projects || [];
  const byId = new Map(serverProjs.map((p) => [p.id, p]));
  try {
    const localIdx = JSON.parse(localStorage.getItem(_lsIndexKey()) || "[]");
    for (const lp of localIdx) {
      if (!byId.has(lp.id) && localStorage.getItem(_lsSnapKey(lp.id))) {
        byId.set(lp.id, lp);
      }
    }
  } catch {}

  state.projects = Array.from(byId.values());
  renderSidebarProjectList();
}

function renderSidebarProjectList() {
  const box = $("projectList");
  const q = state.projectSearch.trim().toLowerCase();
  const filtered = q
    ? state.projects.filter((p) => (p.title || "").toLowerCase().includes(q))
    : state.projects;

  if (!filtered.length) {
    box.innerHTML = `<div style="color:#64748b;font-size:12.5px;padding:8px;">${q ? "Không tìm thấy dự án khớp." : "Chưa có dự án nào."}</div>`;
    return;
  }

  box.innerHTML = filtered
    .map((p) => {
      const [stText] = STATUS_LABELS[p.status] || [p.status];
      const activeCls = p.id === state.currentProjectId ? "active" : "";
      return `
        <div class="proj-item ${activeCls}" data-id="${p.id}">
          <div style="flex:1;min-width:0;">
            <div class="proj-item-title">${escapeHtml(p.title)}</div>
            <div class="proj-item-meta">${escapeHtml(stText)}</div>
          </div>
          <button class="proj-del-btn" data-del="${p.id}" title="Xóa dự án">✕</button>
        </div>
      `;
    })
    .join("");

  box.querySelectorAll(".proj-item").forEach((el) => {
    el.addEventListener("click", (ev) => {
      const delId = ev.target.getAttribute("data-del");
      if (delId) {
        ev.stopPropagation();
        handleDeleteProject(delId);
        return;
      }
      openProject(el.getAttribute("data-id"));
    });
  });
}

async function handleDeleteProject(id) {
  if (!confirm("Bạn có chắc muốn xóa dự án báo cáo này không?")) return;
  await api(`/api/projects/${id}`, { method: "DELETE" }).catch(() => {});
  removeSnapshotLocally(id);
  if (state.currentProjectId === id) {
    showCreateView();
  }
  await refreshProjectList();
  toast("Đã xóa dự án.");
}

/* ==================== CREATE VIEW & FILE UPLOAD ==================== */
function showCreateView() {
  state.currentProjectId = null;
  state.stepRunnerActive = false;
  $("viewCreate").classList.remove("hidden");
  $("viewWorkspace").classList.add("hidden");
  $("viewAdmin").classList.add("hidden");
  refreshProjectList();
}

async function openAdminView() {
  if (state.user?.role !== "admin") return;
  state.currentProjectId = null;
  state.stepRunnerActive = false;
  $("viewCreate").classList.add("hidden");
  $("viewWorkspace").classList.add("hidden");
  $("viewAdmin").classList.remove("hidden");
  renderSidebarProjectList();
  await loadAdminOverview();
}

async function loadAdminOverview() {
  try {
    const data = await api("/api/admin/overview");
    const st = data.stats || {};
    $("admTotalUsers").textContent = st.total_users || 0;
    $("admActiveUsers").textContent = st.active_users || 0;
    $("admTotalProjects").textContent = st.total_projects || 0;
    $("admTotalWords").textContent = (st.total_words || 0).toLocaleString("vi-VN");

    const tbody = $("adminUsersTbody");
    const users = data.users || [];
    tbody.innerHTML = users
      .map((u) => {
        const isMe = u.id === state.user?.id;
        const roleBadge =
          u.role === "admin"
            ? `<span class="badge badge-blue">👑 Admin</span>`
            : `<span class="badge badge-slate">✍️ User</span>`;
        const statusBadge = u.is_active
          ? `<span class="badge badge-green">Hoạt động</span>`
          : `<span class="badge badge-red">Đã khóa</span>`;
        const joined = (u.created_at || "").slice(0, 10);
        const actions = isMe
          ? `<span class="muted-sm">Tài khoản của bạn</span>`
          : `
            <button class="icon-act-btn" data-adm-role="${u.id}" data-next-role="${u.role === "admin" ? "user" : "admin"}">
              ${u.role === "admin" ? "Hạ xuống User" : "Cấp quyền Admin"}
            </button>
            <button class="icon-act-btn" data-adm-lock="${u.id}" data-next-active="${u.is_active ? "0" : "1"}">
              ${u.is_active ? "🔒 Khóa" : "🔓 Mở khóa"}
            </button>
            <button class="icon-act-btn" data-adm-del="${u.id}" style="color:#dc2626;">🗑️</button>
          `;
        return `
          <tr>
            <td>
              <div style="font-weight:600;">${escapeHtml(u.full_name)}</div>
              <div class="muted-sm">${escapeHtml(u.email)}</div>
            </td>
            <td>${roleBadge}</td>
            <td><strong>${u.project_count || 0}</strong> bài • ${(u.total_words || 0).toLocaleString("vi-VN")} từ</td>
            <td>${statusBadge}</td>
            <td>${escapeHtml(joined)}</td>
            <td><div class="admin-actions-cell">${actions}</div></td>
          </tr>
        `;
      })
      .join("");

    tbody.querySelectorAll("button[data-adm-role]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const uid = btn.getAttribute("data-adm-role");
        const nextRole = btn.getAttribute("data-next-role");
        await api(`/api/admin/users/${uid}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ role: nextRole }),
        });
        toast(`Đã cập nhật vai trò thành ${nextRole.toUpperCase()}.`);
        loadAdminOverview();
      });
    });

    tbody.querySelectorAll("button[data-adm-lock]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const uid = btn.getAttribute("data-adm-lock");
        const nextActive = btn.getAttribute("data-next-active") === "1";
        await api(`/api/admin/users/${uid}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ is_active: nextActive }),
        });
        toast(nextActive ? "Đã mở khóa tài khoản." : "Đã khóa tài khoản.");
        loadAdminOverview();
      });
    });

    tbody.querySelectorAll("button[data-adm-del]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const uid = btn.getAttribute("data-adm-del");
        if (!confirm("Xóa tài khoản này sẽ xóa luôn toàn bộ dự án của họ. Bạn chắc chắn chứ?")) return;
        await api(`/api/admin/users/${uid}`, { method: "DELETE" });
        toast("Đã xóa tài khoản.");
        loadAdminOverview();
      });
    });
  } catch (e) {
    toast(`Lỗi tải trang Quản trị: ${e.message}`);
  }
}

function renderSelectedFiles() {
  const box = $("selectedFilesList");
  if (!state.selectedFiles.length) {
    box.innerHTML = "";
    return;
  }
  box.innerHTML = state.selectedFiles
    .map((f, idx) => {
      const checked = state.explicitSamples.has(f.name) ? "checked" : "";
      const kb = Math.max(1, Math.round(f.size / 1024));
      return `
        <div class="file-row">
          <div><strong>📄 ${escapeHtml(f.name)}</strong> <span class="muted-sm">(${kb} KB)</span></div>
          <div class="file-row-right">
            <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer;">
              <input type="checkbox" data-sample-name="${escapeHtml(f.name)}" ${checked} />
              Đánh dấu là Bài mẫu
            </label>
            <button type="button" class="icon-act-btn" data-rm-idx="${idx}">Xóa</button>
          </div>
        </div>
      `;
    })
    .join("");

  box.querySelectorAll("input[data-sample-name]").forEach((chk) => {
    chk.addEventListener("change", () => {
      const nm = chk.getAttribute("data-sample-name");
      if (chk.checked) state.explicitSamples.add(nm);
      else state.explicitSamples.delete(nm);
    });
  });

  box.querySelectorAll("button[data-rm-idx]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const i = Number(btn.getAttribute("data-rm-idx"));
      const removed = state.selectedFiles.splice(i, 1)[0];
      if (removed) state.explicitSamples.delete(removed.name);
      renderSelectedFiles();
    });
  });
}

function addFilesToSelection(fileList) {
  for (const f of fileList) {
    if (state.isServerless && f.size > 4.4 * 1024 * 1024) {
      alert(`Lưu ý trên Vercel: File "${f.name}" lớn hơn giới hạn 4.4 MB mỗi file của Vercel Serverless. Vui lòng nén nhỏ hoặc tách file.`);
      continue;
    }
    if (!state.selectedFiles.some((x) => x.name === f.name && x.size === f.size)) {
      state.selectedFiles.push(f);
    }
  }
  renderSelectedFiles();
}

function abortCurrentStepRunner() {
  state.stepRunToken += 1;
  if (state.stepAbortController) {
    try {
      state.stepAbortController.abort();
    } catch {}
    state.stepAbortController = null;
  }
  state.stepRunnerActive = false;
}

/* ==================== WORKSPACE & ATOMIC STEP RUNNER ==================== */
async function openProject(projectId, preserveOutlineEdits = false) {
  if (state.currentProjectId !== projectId) {
    abortCurrentStepRunner();
  }
  state.currentProjectId = projectId;
  $("viewCreate").classList.add("hidden");
  $("viewAdmin").classList.add("hidden");
  $("viewWorkspace").classList.remove("hidden");

  const bundle = await ensureProjectRestoredIfColdStart(projectId);
  applyBundleUpdate(bundle, preserveOutlineEdits);
  await refreshProjectList();

  if (ACTIVE_STATUSES.has(bundle.project.status)) {
    driveStepPipeline(projectId);
  }
}

function applyBundleUpdate(bundle, preserveOutlineEdits = false) {
  const prevStatus = state.bundle?.project?.status;
  state.bundle = bundle;
  saveSnapshotLocally(bundle);

  if (!preserveOutlineEdits || !state.outlineDraft.length) {
    state.outlineDraft = JSON.parse(JSON.stringify(bundle.project.outline || []));
  }
  renderWorkspace(preserveOutlineEdits);

  if (bundle.project.status === "completed" && prevStatus && prevStatus !== "completed") {
    switchTab("tabManuscript");
    toast("🎉 Công ty AI đã hoàn thành báo cáo & xuất file Word/PDF!");
  }
}

function _startExecTelemetry(project) {
  const bar = $("apiExecutionBar");
  bar.classList.remove("hidden");
  const s = getCachedSettings();
  let prov = (s.provider || "gemini").toUpperCase();
  let cusObj = null;
  if ((s.provider || "") === "custom") {
    try {
      const list = JSON.parse(s.custom_providers_json || "[]");
      cusObj = list.find((x) => x.id === s.active_custom_id) || list[0];
      if (cusObj?.name) prov = cusObj.name;
    } catch {}
  }
  const isFastDept = ["analyzing_inputs", "generating_outline", "researching", "extracting_evidence"].includes(project?.status || "");
  const modelMap = isFastDept
    ? {
        openai: "gpt-6.2-sol",
        claude: "claude-sonnet-5-5",
        deepseek: s.deepseek_fast_model || "deepseek-flash",
        groq: s.groq_fast_model || "openai/gpt-oss-20b",
        openrouter: s.openrouter_fast_model || "google/gemini-4-hydrogen",
        ollama: s.ollama_model || "qwen3.8:27b",
        gemini:
          s.gemini_fast_model && !["gemini-4-carbon", "gemini-4-neon"].includes(s.gemini_fast_model)
            ? s.gemini_fast_model
            : "gemini-4-hydrogen",
        custom: cusObj?.fast_model || cusObj?.deep_model || "custom-model",
      }
    : {
        openai: s.openai_deep_model || "gpt-6.3-astra",
        claude: s.claude_deep_model || "claude-opus-5-5",
        deepseek: s.deepseek_deep_model || "deepseek-v4-pro",
        groq: s.groq_deep_model || "openai/gpt-oss-120b",
        openrouter: s.openrouter_deep_model || "anthropic/claude-opus-5-5",
        ollama: s.ollama_model || "qwen3.8:27b",
        gemini: s.gemini_deep_model || "gemini-4-carbon",
        custom: cusObj?.deep_model || cusObj?.fast_model || "custom-model",
      };
  const mdl = modelMap[s.provider || "gemini"] || "gemini-4-hydrogen";
  $("apiExecModelPill").textContent = `⚡ ${prov} • ${mdl}`;
  const [baseStLabel] = STATUS_LABELS[project?.status] || ["Đang kết nối API..."];
  const qa = project?.qa_report || {};
  const cardsTag = typeof qa.extract_cards_count === "number" ? ` • ${qa.extract_cards_count} thẻ` : "";
  const extraCount =
    project?.status === "extracting_evidence" && qa.extract_total_sources
      ? ` (${qa.extract_done_sources || 0}/${qa.extract_total_sources} tài liệu${cardsTag} — 3 luồng tốc độ cao)`
      : "";
  $("apiExecTitle").textContent = baseStLabel + extraCount;

  if (!state.execTimerHandle) {
    state.execStartTs = Date.now();
    $("apiExecTimer").textContent = "00:00";
    state.execTimerHandle = setInterval(() => {
      const sec = Math.floor((Date.now() - state.execStartTs) / 1000);
      const mm = String(Math.floor(sec / 60)).padStart(2, "0");
      const ss = String(sec % 60).padStart(2, "0");
      $("apiExecTimer").textContent = `${mm}:${ss}`;
    }, 500);
  }
}

function _stopExecTelemetry() {
  $("apiExecutionBar").classList.add("hidden");
  if (state.execTimerHandle) {
    clearInterval(state.execTimerHandle);
    state.execTimerHandle = null;
  }
}

async function runStepViaSseStream(projectId, signal) {
  const headers = new Headers({ "Content-Type": "application/json" });
  if (state.token) headers.set("Authorization", `Bearer ${state.token}`);

  const curStatus = state.bundle?.project?.status || "";
  const maxStepMs = curStatus === "writing" ? 245000 : 85000;
  let stepTimedOut = false;
  const localCtrl = new AbortController();
  const onParentAbort = () => localCtrl.abort();
  if (signal) {
    if (signal.aborted) localCtrl.abort();
    else signal.addEventListener("abort", onParentAbort, { once: true });
  }
  const timerId = setTimeout(() => {
    stepTimedOut = true;
    localCtrl.abort();
  }, maxStepMs);

  const _handleSsePart = (part, ref) => {
    const dataLines = part
      .split("\n")
      .filter((l) => l.startsWith("data:"))
      .map((l) => l.slice(5).trim());
    if (!dataLines.length) return;
    const rawJson = dataLines.join("\n").trim();
    if (!rawJson) return;
    let evt;
    try {
      evt = JSON.parse(rawJson);
    } catch {
      return;
    }
    if (evt.type === "heartbeat") {
      const subEl = $("apiExecSub");
      if (subEl) {
        subEl.textContent = `⚡ Luồng kết nối ổn định (${evt.elapsed}s) — ${evt.latest_log || "Đang xử lý..."}`;
      }
      if (evt.qa_report && evt.qa_report.extract_progress_pct) {
        const pct = Number(evt.qa_report.extract_progress_pct);
        $("pipelineProgressFill").style.width = `${pct}%`;
        $("pipelineProgressText").textContent = `${pct}%`;
      }
    } else if (evt.type === "done") {
      ref.finalResult = evt.result;
    } else if (evt.type === "error") {
      const errEvt = new Error(evt.detail || "Lỗi xử lý chặng trên máy chủ.");
      errEvt.status = 500;
      throw errEvt;
    }
  };

  try {
    const resp = await fetch(`/api/projects/${projectId}/run-step-stream`, {
      method: "POST",
      cache: "no-store",
      headers,
      signal: localCtrl.signal,
      body: JSON.stringify({ settings_override: getCachedSettings() }),
    });

    if (resp.status === 401) {
      setAuthToken("");
      showAuthScreen("Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.");
      const err401 = new Error("Phiên đăng nhập đã hết hạn.");
      err401.status = 401;
      throw err401;
    }
    if (!resp.ok) {
      const errData = await resp.json().catch(() => ({}));
      const errHttp = new Error(errData.detail || `Lỗi HTTP ${resp.status}`);
      errHttp.status = resp.status;
      throw errHttp;
    }
    if (!resp.body || !resp.body.getReader) {
      return await api(`/api/projects/${projectId}/run-step`, {
        method: "POST",
        signal: localCtrl.signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ settings_override: getCachedSettings() }),
      });
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    const ref = { finalResult: null };

    while (true) {
      const { value, done } = await reader.read();
      if (done) {
        buffer += decoder.decode();
        break;
      }
      buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
      const parts = buffer.split("\n\n");
      buffer = parts.pop() || "";
      for (const part of parts) {
        _handleSsePart(part, ref);
      }
    }

    if (buffer.trim()) {
      for (const part of buffer.replace(/\r\n/g, "\n").split("\n\n")) {
        if (part.trim()) _handleSsePart(part, ref);
      }
    }

    if (!ref.finalResult) {
      const cutErr = new Error("Luồng kết nối tạm ngắt — đang tự động đồng bộ lại tiến độ...");
      cutErr.isTransientStreamCut = true;
      throw cutErr;
    }
    return ref.finalResult;
  } catch (err) {
    if (stepTimedOut) {
      const toErr = new Error("Chặng xử lý quá thời gian chờ — đang tự động đồng bộ và chạy tiếp...");
      toErr.isTransientStreamCut = true;
      throw toErr;
    }
    throw err;
  } finally {
    clearTimeout(timerId);
    if (signal) signal.removeEventListener("abort", onParentAbort);
  }
}

async function driveStepPipeline(projectId) {
  if (state.stepRunnerActive) return;
  const myRunToken = ++state.stepRunToken;
  state.stepRunnerActive = true;
  state.pauseRequested = false;
  $("liveIndicator").classList.remove("hidden");
  if (state.bundle?.project) {
    renderHeaderAndDepartments();
  }
  _startExecTelemetry(state.bundle?.project);

  let transientRetries = 0;
  try {
    while (
      state.currentProjectId === projectId &&
      !state.pauseRequested &&
      state.stepRunToken === myRunToken
    ) {
      const freshBundle = await ensureProjectRestoredIfColdStart(projectId);
      if (freshBundle?.project) {
        applyBundleUpdate(freshBundle, true);
        if (!ACTIVE_STATUSES.has(freshBundle.project.status)) {
          break;
        }
      }
      _startExecTelemetry(state.bundle?.project);
      const stepCtrl = new AbortController();
      state.stepAbortController = stepCtrl;
      let res;
      try {
        res = await runStepViaSseStream(projectId, stepCtrl.signal);
        transientRetries = 0;
      } catch (stepErr) {
        if (state.pauseRequested || state.stepRunToken !== myRunToken || stepErr.name === "AbortError") {
          break;
        }
        const isNetOrTimeout =
          stepErr.isTransientStreamCut ||
          stepErr.status === 504 ||
          stepErr.status === 502 ||
          stepErr.status === 503 ||
          stepErr.name === "TypeError";
        if (isNetOrTimeout && transientRetries < 4) {
          transientRetries += 1;
          toast(`⏳ Tự động đồng bộ & tiếp tục chặng hiện tại (lần ${transientRetries}/4)...`);
          await new Promise((r) => setTimeout(r, 1500));
          continue;
        }
        throw stepErr;
      } finally {
        if (state.stepAbortController === stepCtrl) {
          state.stepAbortController = null;
        }
      }

      if (state.currentProjectId !== projectId || state.stepRunToken !== myRunToken) break;
      applyBundleUpdate(res, false);
      await refreshProjectList();

      if (!res.needs_more_steps || res.paused_for_user || !ACTIVE_STATUSES.has(res.project.status)) {
        break;
      }
      const cachedCfg = getCachedSettings();
      if ((cachedCfg.provider || "") === "groq" && String(cachedCfg.pro_unlimited_mode ?? "true") === "false") {
        await new Promise((r) => setTimeout(r, 1200));
      }
    }
    if (state.pauseRequested && state.stepRunToken === myRunToken) {
      toast("⏸️ Đã tạm dừng ngay lập tức. Bạn có thể bấm 'Tiếp tục chạy dự án' bất cứ lúc nào.");
    }
  } catch (err) {
    if (state.stepRunToken === myRunToken && err.name !== "AbortError") {
      console.error("Step pipeline error:", err);
      toast(`⚠️ Tạm dừng: ${err.message}`);
    }
  } finally {
    if (state.stepRunToken === myRunToken) {
      state.stepRunnerActive = false;
      state.stepAbortController = null;
      _stopExecTelemetry();
      $("liveIndicator").classList.toggle("hidden", true);
      if (state.bundle?.project) {
        renderHeaderAndDepartments();
      }
    }
  }
}

function renderWorkspace(skipOutlineDomRebuild = false) {
  renderHeaderAndDepartments();
  renderSampleChoicePrompt();
  if (!skipOutlineDomRebuild) {
    renderOutlineEditor();
  }
  renderLogs(state.bundle.logs || []);
  renderSourcesAndEvidence();
  renderManuscript();
}

async function downloadExportFile(fmt) {
  if (!state.currentProjectId) return;
  try {
    await ensureProjectRestoredIfColdStart(state.currentProjectId);
    const tokParam = encodeURIComponent(state.token || "");
    window.open(`/api/projects/${state.currentProjectId}/download/${fmt}?token=${tokParam}`, "_blank");
  } catch (e) {
    alert(e.message);
  }
}

function computeProgressPercent(p, sections) {
  if (p.status === "completed") return 100;
  if (p.status === "created" || p.status === "analyzing_inputs") return 8;
  if (p.status === "awaiting_sample_choice") return 14;
  if (p.status === "generating_outline") return 20;
  if (p.status === "awaiting_outline_confirm") return 26;
  if (p.status === "researching") return 38;
  if (p.status === "extracting_evidence") {
    return Number(p.qa_report?.extract_progress_pct || 42);
  }
  if (p.status === "writing") {
    const total = Math.max((sections || []).length, 1);
    const done = (sections || []).filter((s) => s.status === "written" || s.status === "completed").length;
    return Math.round(60 + (done / total) * 30);
  }
  if (p.status === "qa_formatting") return 94;
  return 15;
}

function renderHeaderAndDepartments() {
  const p = state.bundle.project;
  const sections = state.bundle.sections || [];
  $("wsTitle").textContent = p.title;
  $("wsDocType").textContent = DOC_TYPES[p.doc_type] || p.doc_type;
  $("wsCitationBadge").textContent = CITE_LABELS[p.citation_style] || p.citation_style;
  $("selRebuildStyle").value = p.citation_style || "vn_moet";

  const [stLabel, stCls] = STATUS_LABELS[p.status] || [p.status, "badge-slate"];
  const stBadge = $("wsStatusBadge");
  stBadge.textContent = stLabel;
  stBadge.className = `badge ${stCls}`;

  const pct = computeProgressPercent(p, sections);
  $("pipelineProgressFill").style.width = `${pct}%`;
  $("pipelineProgressText").textContent = `${pct}%`;

  $("liveIndicator").classList.toggle("hidden", !ACTIVE_STATUSES.has(p.status));

  const isFailed = p.status === "failed";
  const isPausedMidway = ACTIVE_STATUSES.has(p.status) && !state.stepRunnerActive;
  $("wsErrorBanner").classList.toggle("hidden", !isFailed);
  $("btnRetryProject").classList.toggle("hidden", !(isFailed || isPausedMidway));
  $("btnRetryProject").textContent = isFailed ? "🔄 Chạy tiếp từ bước dừng" : "▶️ Tiếp tục chạy dự án";
  if (isFailed) {
    $("wsErrorText").textContent = p.error_message || "Đã xảy ra lỗi kết nối API.";
  }

  const hasContent = p.status === "completed" || sections.some((s) => (s.content_md || "").length > 0);
  $("btnHeaderDocx").classList.toggle("hidden", !hasContent);
  $("btnHeaderPdf").classList.toggle("hidden", !hasContent);

  const curDept = p.current_department || 1;
  document.querySelectorAll(".dept-card").forEach((card) => {
    const d = Number(card.getAttribute("data-dept"));
    card.classList.remove("active", "waiting", "done");
    const stEl = card.querySelector(".dept-state");

    if (p.status === "completed") {
      card.classList.add("done");
      stEl.textContent = "✓ Hoàn thành";
    } else if (d < curDept) {
      card.classList.add("done");
      stEl.textContent = "✓ Hoàn thành";
    } else if (d === curDept) {
      if (p.status === "awaiting_sample_choice" || p.status === "awaiting_outline_confirm") {
        card.classList.add("waiting");
        stEl.textContent = "⏳ Chờ bạn xác nhận";
      } else if (p.status === "failed") {
        card.classList.add("waiting");
        stEl.textContent = "⚠️ Đang tạm dừng";
      } else {
        card.classList.add("active");
        stEl.textContent = "⚙️ Đang làm việc...";
      }
    } else {
      stEl.textContent = "Chờ lượt";
    }
  });

  $("confirmOutlineFooter").classList.toggle("hidden", p.status !== "awaiting_outline_confirm");
}

function renderSampleChoicePrompt() {
  const p = state.bundle.project;
  const sample = state.bundle.sample_source;
  const card = $("sampleChoiceCard");

  if (p.status !== "awaiting_sample_choice" || !sample) {
    card.classList.add("hidden");
    return;
  }
  card.classList.remove("hidden");
  $("sampleReasonText").innerHTML = `Hệ thống nhận thấy file <strong>"${escapeHtml(sample.filename)}"</strong> (${escapeHtml(sample.sample_reason || "có bố cục chương mục rõ ràng")}). Bạn muốn Phòng Đề cương bám sát theo khung sườn bài của file mẫu này hay tự thiết kế sườn bài mới?`;

  const headings = sample.headings || [];
  if (headings.length) {
    $("sampleHeadingsPreview").innerHTML =
      `<div style="font-weight:700;margin-bottom:6px;">Sườn đề mục phát hiện trong bài mẫu:</div>` +
      headings
        .slice(0, 25)
        .map((h) => {
          const pad = (h.level - 1) * 16;
          return `<div style="padding-left:${pad}px;">• ${escapeHtml(h.number ? h.number + " " : "")}${escapeHtml(h.title)}</div>`;
        })
        .join("");
  } else {
    $("sampleHeadingsPreview").innerHTML = `<em>File mẫu sẵn sàng để trích xuất cấu trúc.</em>`;
  }
}

/* ==================== INTERACTIVE OUTLINE EDITOR ==================== */
function renderOutlineEditor() {
  const box = $("outlineEditorContainer");
  const chapters = state.outlineDraft || [];
  const p = state.bundle.project;

  if (!chapters.length) {
    const msg =
      p.status === "awaiting_sample_choice"
        ? "Vui lòng trả lời câu hỏi về Bài mẫu ở hộp thoại phía trên để Phòng 1 lập sườn bài."
        : "Phòng 1 (Quản lý & Đề cương) đang phân tích đề tài và thiết kế sườn bài...";
    box.innerHTML = `<div class="empty-hint">${escapeHtml(msg)}</div>`;
    return;
  }

  box.innerHTML = chapters
    .map((ch, cIdx) => {
      const secs = ch.sections || [];
      const secsHtml = secs
        .map(
          (sec, sIdx) => `
          <div class="subsec-card">
            <div class="subsec-top">
              <input type="text" class="inp-sec-num" value="${escapeHtml(sec.number)}" data-c="${cIdx}" data-s="${sIdx}" data-field="number" title="Số mục" />
              <input type="text" class="inp-sec-title" value="${escapeHtml(sec.title)}" data-c="${cIdx}" data-s="${sIdx}" data-field="title" placeholder="Tên mục con..." />
              <input type="number" class="inp-sec-words" value="${sec.word_target || 450}" data-c="${cIdx}" data-s="${sIdx}" data-field="word_target" title="Số từ mục tiêu" />
              <button type="button" class="icon-act-btn" data-act="sec-up" data-c="${cIdx}" data-s="${sIdx}" title="Lên">↑</button>
              <button type="button" class="icon-act-btn" data-act="sec-down" data-c="${cIdx}" data-s="${sIdx}" title="Xuống">↓</button>
              <button type="button" class="icon-act-btn" data-act="sec-del" data-c="${cIdx}" data-s="${sIdx}" title="Xóa mục">✕</button>
            </div>
            <input type="text" class="inp-sec-notes" value="${escapeHtml(sec.notes || "")}" data-c="${cIdx}" data-s="${sIdx}" data-field="notes" placeholder="Ghi chú chỉ đạo nội dung cho mục này..." />
          </div>
        `
        )
        .join("");

      return `
        <div class="chapter-box">
          <div class="chapter-header-row">
            <input type="text" class="inp-ch-num" value="${escapeHtml(ch.number)}" data-c="${cIdx}" data-ch-field="number" placeholder="CHƯƠNG 1" />
            <input type="text" class="inp-ch-title" value="${escapeHtml(ch.title)}" data-c="${cIdx}" data-ch-field="title" placeholder="Tên chương / phần lớn..." />
            <button type="button" class="icon-act-btn" data-act="ch-up" data-c="${cIdx}" title="Chuyển lên">↑</button>
            <button type="button" class="icon-act-btn" data-act="ch-down" data-c="${cIdx}" title="Chuyển xuống">↓</button>
            <button type="button" class="icon-act-btn" data-act="sec-add" data-c="${cIdx}">＋ Mục con</button>
            <button type="button" class="icon-act-btn" data-act="ch-del" data-c="${cIdx}" title="Xóa chương">🗑️</button>
          </div>
          <input type="text" class="inp-sec-notes" value="${escapeHtml(ch.notes || "")}" data-c="${cIdx}" data-ch-field="notes" placeholder="Mục tiêu / định hướng chung của phần này..." />
          <div class="sub-sections-list">${secsHtml}</div>
        </div>
      `;
    })
    .join("");

  box.querySelectorAll("input[data-ch-field]").forEach((inp) => {
    inp.addEventListener("input", () => {
      const c = Number(inp.getAttribute("data-c"));
      const f = inp.getAttribute("data-ch-field");
      state.outlineDraft[c][f] = inp.value;
    });
  });

  box.querySelectorAll("input[data-field]").forEach((inp) => {
    inp.addEventListener("input", () => {
      const c = Number(inp.getAttribute("data-c"));
      const s = Number(inp.getAttribute("data-s"));
      const f = inp.getAttribute("data-field");
      state.outlineDraft[c].sections[s][f] = f === "word_target" ? Number(inp.value) || 400 : inp.value;
    });
  });

  box.querySelectorAll("button[data-act]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const act = btn.getAttribute("data-act");
      const c = Number(btn.getAttribute("data-c"));
      const s = Number(btn.getAttribute("data-s"));
      const arr = state.outlineDraft;

      if (act === "ch-up" && c > 0) {
        [arr[c - 1], arr[c]] = [arr[c], arr[c - 1]];
      } else if (act === "ch-down" && c < arr.length - 1) {
        [arr[c + 1], arr[c]] = [arr[c], arr[c + 1]];
      } else if (act === "ch-del") {
        arr.splice(c, 1);
      } else if (act === "sec-add") {
        arr[c].sections = arr[c].sections || [];
        const nextIdx = arr[c].sections.length + 1;
        const chDigits = (arr[c].number.match(/\d+/) || [c + 1])[0];
        arr[c].sections.push({
          number: `${chDigits}.${nextIdx}`,
          title: "Tiêu đề mục con mới",
          notes: "",
          word_target: 450,
        });
      } else if (act === "sec-up" && s > 0) {
        const secs = arr[c].sections;
        [secs[s - 1], secs[s]] = [secs[s], secs[s - 1]];
      } else if (act === "sec-down" && s < arr[c].sections.length - 1) {
        const secs = arr[c].sections;
        [secs[s + 1], secs[s]] = [secs[s], secs[s + 1]];
      } else if (act === "sec-del") {
        arr[c].sections.splice(s, 1);
      }
      renderOutlineEditor();
    });
  });
}

function renderLogs(logs) {
  const box = $("logsContainer");
  if (!logs.length) {
    box.innerHTML = `<div class="empty-hint">Chưa có sự kiện API nào được ghi nhận.</div>`;
    return;
  }
  const icons = { success: "✓", warn: "⚠", error: "✕", info: "›" };
  box.innerHTML = logs
    .slice()
    .reverse()
    .map((lg) => {
      const timeStr = (lg.created_at || "").slice(11, 19);
      const icon = icons[lg.level] || "›";
      return `
        <div class="log-entry ${escapeHtml(lg.level)}">
          <div class="log-meta">
            <span>${icon} [P${lg.department}] ${escapeHtml(lg.agent_name)}</span>
            <span style="opacity:0.75;">${escapeHtml(timeStr)}</span>
          </div>
          <div>${escapeHtml(lg.message)}</div>
        </div>
      `;
    })
    .join("");
}

/* ==================== SOURCES & EVIDENCE ==================== */
function renderSourcesAndEvidence() {
  const pid = state.bundle.project.id;
  const sources = state.bundle.sources || [];
  const evidence = state.bundle.evidence || [];
  const sections = state.bundle.sections || [];

  $("sourcesCountLabel").textContent = sources.length;
  $("badgeEvidenceCount").textContent = evidence.length;

  const srcBox = $("sourcesListContainer");
  if (!sources.length) {
    srcBox.innerHTML = `<div class="empty-hint">Chưa có tài liệu nào trong kho dự án.</div>`;
  } else {
    srcBox.innerHTML = sources
      .map((s) => {
        const typeLbl = s.source_type === "academic_paper" ? "🌐 Bài báo khoa học" : "📄 File tải lên";
        const sampleTag = s.is_sample_candidate ? `<span class="badge badge-amber">Bài mẫu</span>` : "";
        const refTag = s.include_in_references
          ? `<span class="badge badge-green">${escapeHtml(s.cite_key)}</span>`
          : `<span class="badge badge-slate">Không trích dẫn</span>`;
        const linkHtml = s.url
          ? `<a href="${escapeHtml(s.url)}" target="_blank" style="color:#2563eb;font-size:12px;">Mở liên kết nguồn ↗</a>`
          : "";
        const isEdit = state.editingSourceId === s.id;

        return `
          <div class="source-item">
            <div class="source-item-top">
              <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
                ${refTag} <span class="badge badge-slate">${typeLbl}</span> ${sampleTag}
              </div>
              <div style="display:flex;gap:5px;">
                <button class="icon-act-btn" data-src-toggle="${s.id}" data-cur-ref="${s.include_in_references ? "1" : "0"}">
                  ${s.include_in_references ? "✓ Dùng trích dẫn" : "+ Bật trích dẫn"}
                </button>
                <button class="icon-act-btn" data-src-edit="${s.id}">${isEdit ? "Đóng" : "✏️ Sửa"}</button>
              </div>
            </div>
            <div class="source-title">${escapeHtml(s.title || s.filename)}</div>
            <div class="source-sub">${escapeHtml((s.authors || []).join(", ") || "Chưa rõ tác giả")} (${escapeHtml(s.year || "n.d.")}) ${s.venue ? "• " + escapeHtml(s.venue) : ""}</div>
            ${linkHtml}
            ${
              isEdit
                ? `
              <div class="source-edit-box">
                <input type="text" id="esTitle_${s.id}" value="${escapeHtml(s.title || s.filename)}" placeholder="Tên tài liệu" />
                <input type="text" id="esAuth_${s.id}" value="${escapeHtml((s.authors || []).join(", "))}" placeholder="Tác giả (cách nhau bởi dấu phẩy)" />
                <div style="display:flex;gap:8px;">
                  <input type="text" id="esYear_${s.id}" value="${escapeHtml(s.year || "")}" placeholder="Năm (VD: 2025)" style="width:110px;" />
                  <input type="text" id="esVenue_${s.id}" value="${escapeHtml(s.venue || "")}" placeholder="Tạp chí / Nhà xuất bản" style="flex:1;" />
                </div>
                <div style="display:flex;justify-content:flex-end;">
                  <button class="btn btn-primary btn-sm" data-src-save="${s.id}">💾 Lưu thông tin nguồn</button>
                </div>
              </div>
            `
                : ""
            }
          </div>
        `;
      })
      .join("");

    srcBox.querySelectorAll("button[data-src-toggle]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const sid = Number(btn.getAttribute("data-src-toggle"));
        const cur = btn.getAttribute("data-cur-ref") === "1";
        const res = await api(`/api/projects/${pid}/sources/${sid}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ include_in_references: !cur }),
        });
        applyBundleUpdate(res, true);
        toast(!cur ? "Đã bật nguồn này vào danh mục tham khảo." : "Đã loại nguồn này khỏi danh mục tham khảo.");
      });
    });

    srcBox.querySelectorAll("button[data-src-edit]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const sid = Number(btn.getAttribute("data-src-edit"));
        state.editingSourceId = state.editingSourceId === sid ? null : sid;
        renderSourcesAndEvidence();
      });
    });

    srcBox.querySelectorAll("button[data-src-save]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const sid = Number(btn.getAttribute("data-src-save"));
        const authors = $(`esAuth_${sid}`).value
          .split(",")
          .map((x) => x.trim())
          .filter(Boolean);
        const res = await api(`/api/projects/${pid}/sources/${sid}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            title: $(`esTitle_${sid}`).value.trim(),
            authors,
            year: $(`esYear_${sid}`).value.trim(),
            venue: $(`esVenue_${sid}`).value.trim(),
          }),
        });
        state.editingSourceId = null;
        applyBundleUpdate(res, true);
        toast("Đã cập nhật thông tin thư mục nguồn.");
      });
    });
  }

  const sel = $("filterEvidenceSection");
  const curFilter = sel.value;
  sel.innerHTML =
    `<option value="">Tất cả các mục (${evidence.length} thẻ)</option>` +
    sections
      .map((sec) => `<option value="${escapeHtml(sec.section_key)}">${escapeHtml(sec.section_key)} - ${escapeHtml(sec.section_title)}</option>`)
      .join("");
  sel.value = curFilter;

  renderFilteredEvidence();
}

function renderFilteredEvidence() {
  const evidence = state.bundle?.evidence || [];
  const filterKey = $("filterEvidenceSection").value;
  const kw = ($("inpSearchEvidence").value || "").trim().toLowerCase();
  const filtered = evidence.filter((e) => {
    if (filterKey && e.section_key !== filterKey) return false;
    if (kw) {
      const hay = `${e.claim} ${e.data_points} ${e.quote} ${e.cite_key}`.toLowerCase();
      if (!hay.includes(kw)) return false;
    }
    return true;
  });

  const evBox = $("evidenceCardsContainer");
  if (!filtered.length) {
    evBox.innerHTML = `<div class="empty-hint">${evidence.length ? "Không tìm thấy thẻ bằng chứng khớp bộ lọc." : "Phòng 3 sẽ hiển thị các thẻ luận điểm, số liệu và số trang trích xuất tại đây sau khi đọc tài liệu."}</div>`;
    return;
  }

  evBox.innerHTML = filtered
    .map(
      (ev) => `
      <div class="ev-card">
        <div class="ev-top">
          <span class="badge badge-blue">Mục ${escapeHtml(ev.section_key)}</span>
          <span><strong>[${escapeHtml(ev.cite_key)}]</strong> • ${escapeHtml(ev.page_ref)}</span>
        </div>
        <div class="ev-claim">${escapeHtml(ev.claim)}</div>
        ${ev.data_points ? `<div style="margin-top:5px;font-size:12.5px;color:#047857;"><strong>📊 Số liệu:</strong> ${escapeHtml(ev.data_points)}</div>` : ""}
        ${ev.quote ? `<div class="ev-quote">"${escapeHtml(ev.quote)}"</div>` : ""}
      </div>
    `
    )
    .join("");
}

/* ==================== MANUSCRIPT HTML RENDERER (WITH REAL TABLES) ==================== */
function renderInlineMd(raw) {
  return escapeHtml(raw)
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*]+)\*/g, "<em>$1</em>");
}

function buildHtmlTableFromLines(tableLines) {
  const rows = [];
  for (const tl of tableLines) {
    const cells = tl
      .trim()
      .replace(/^\|/, "")
      .replace(/\|$/, "")
      .split("|")
      .map((c) => c.trim());
    if (cells.every((c) => /^:?-{2,}:?$/.test(c) || c === "")) continue;
    if (cells.some(Boolean)) rows.push(cells);
  }
  if (!rows.length) return "";
  const [header, ...body] = rows;
  let html = `<div class="ms-table-wrap"><table class="ms-table"><thead><tr>`;
  for (const h of header) {
    html += `<th>${renderInlineMd(h.replace(/\*+/g, ""))}</th>`;
  }
  html += `</tr></thead><tbody>`;
  for (const r of body) {
    html += `<tr>`;
    for (let i = 0; i < header.length; i++) {
      html += `<td>${renderInlineMd(r[i] || "")}</td>`;
    }
    html += `</tr>`;
  }
  html += `</tbody></table></div>`;
  return html;
}

function formatMarkdownPreviewHtml(md) {
  const lines = String(md || "").split("\n");
  let html = "";
  let i = 0;
  while (i < lines.length) {
    const ln = lines[i].trim();
    if (!ln) {
      i++;
      continue;
    }
    if (ln.startsWith("|") && ln.endsWith("|") && ln.split("|").length >= 3) {
      const tblBuf = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        tblBuf.push(lines[i]);
        i++;
      }
      html += buildHtmlTableFromLines(tblBuf);
      continue;
    }
    if (/^#{2,4}\s+/.test(ln)) {
      html += `<h4 style="margin:14px 0 6px;color:#1e293b;">${renderInlineMd(ln.replace(/^#{2,4}\s+/, ""))}</h4>`;
    } else if (/^[-*•]\s+/.test(ln)) {
      html += `<div style="padding-left:24px;margin-bottom:6px;text-align:justify;">• ${renderInlineMd(ln.replace(/^[-*•]\s+/, ""))}</div>`;
    } else if (/^\d+[.)]\s+/.test(ln)) {
      html += `<div style="padding-left:24px;margin-bottom:6px;text-align:justify;">${renderInlineMd(ln)}</div>`;
    } else {
      html += `<p class="ms-para">${renderInlineMd(ln)}</p>`;
    }
    i++;
  }
  return html;
}

function renderManuscript() {
  const p = state.bundle.project;
  const sections = state.bundle.sections || [];
  const bib = p.bibliography || [];
  const qa = p.qa_report || {};

  const totalWords = sections.reduce((acc, s) => acc + (s.word_count || 0), 0);
  $("badgeWordCount").textContent = `${totalWords.toLocaleString("vi-VN")} từ`;
  $("mTotalWords").textContent = `${totalWords.toLocaleString("vi-VN")} từ`;
  $("mVerifiedCites").textContent = `${qa.verified_citation_mentions || 0} lượt (${qa.unique_sources_cited || 0} nguồn)`;
  $("mBibCount").textContent = `${bib.length} tài liệu`;

  const writtenSecs = sections.filter((s) => (s.content_md || "").trim().length > 0);
  const jumpSel = $("selJumpSection");
  jumpSel.innerHTML =
    `<option value="">📑 Nhảy tới mục...</option>` +
    writtenSecs.map((s) => `<option value="sec_${escapeHtml(s.section_key)}">${escapeHtml(s.section_key)} - ${escapeHtml(s.section_title)}</option>`).join("");

  const paper = $("manuscriptPaper");
  if (!writtenSecs.length) {
    paper.innerHTML = `<div class="empty-hint">Chưa có nội dung bản thảo. Ngay khi Phòng 4 bắt đầu viết từng mục, nội dung sẽ hiển thị trực tiếp tại đây.</div>`;
    return;
  }

  let html = `<div style="text-align:center;margin-bottom:36px;padding-bottom:24px;border-bottom:2px solid #1e3a5f;">
    <div style="font-size:14px;font-weight:700;color:#475569;">${escapeHtml(p.institution || DOC_TYPES[p.doc_type] || "")}</div>
    <h2 style="font-size:24px;margin-top:10px;color:#0f172a;">${escapeHtml(p.title.toUpperCase())}</h2>
    ${p.author_name ? `<div style="margin-top:8px;font-size:15px;font-style:italic;color:#475569;">Người thực hiện: ${escapeHtml(p.author_name)}</div>` : ""}
  </div>`;

  const seenCh = new Set();
  for (const sec of writtenSecs) {
    const chKey = `${sec.chapter_number}|${sec.chapter_title}`;
    if (!seenCh.has(chKey)) {
      seenCh.add(chKey);
      const chTitle =
        sec.chapter_number && sec.chapter_number.toUpperCase() !== sec.chapter_title.toUpperCase()
          ? `${sec.chapter_number}: ${sec.chapter_title}`
          : sec.chapter_title || sec.chapter_number;
      html += `<div class="ms-chapter-heading">${escapeHtml(chTitle.toUpperCase())}</div>`;
    }

    const showSubHeading =
      sec.level === 2 && sec.section_title.trim().toLowerCase() !== sec.chapter_title.trim().toLowerCase();
    const isEditing = state.editingSectionKey === sec.section_key;
    const displayBody = sec.rendered_md || sec.content_md || "";

    html += `<div class="ms-sec-block" id="sec_${escapeHtml(sec.section_key)}">
      <div class="ms-sec-header">
        <div class="ms-sec-title">${showSubHeading ? escapeHtml(`${sec.section_key}. ${sec.section_title}`) : ""}</div>
        <div style="display:flex;gap:6px;">
          <button class="icon-act-btn" data-humanize-sec="${escapeHtml(sec.section_key)}" style="font-family:'Be Vietnam Pro',sans-serif;" title="Viết lại tự nhiên theo chuẩn blader/humanizer v4.0 (giữ nguyên trích dẫn)">
            ✨ Khử văn AI
          </button>
          <button class="icon-act-btn" data-edit-sec="${escapeHtml(sec.section_key)}" style="font-family:'Be Vietnam Pro',sans-serif;">
            ${isEditing ? "Đóng" : "✏️ Sửa đoạn này"}
          </button>
        </div>
      </div>
      ${
        isEditing
          ? `
          <div style="font-family:'Be Vietnam Pro',sans-serif;margin:10px 0;">
            <textarea id="taEditSec" rows="10" style="width:100%;font-size:14px;line-height:1.5;">${escapeHtml(sec.content_md)}</textarea>
            <div style="margin-top:8px;display:flex;justify-content:space-between;align-items:center;">
              <small class="muted-sm">Mẹo: Giữ các mã [SRC-01] để hệ thống tự động đồng bộ danh mục Tài liệu tham khảo.</small>
              <button class="btn btn-primary btn-sm" data-save-sec="${escapeHtml(sec.section_key)}">💾 Lưu & Xuất lại Word/PDF</button>
            </div>
          </div>
        `
          : formatMarkdownPreviewHtml(displayBody)
      }
    </div>`;
  }

  if (bib.length) {
    html += `<div class="ms-chapter-heading">TÀI LIỆU THAM KHẢO</div><div class="ms-bib-list">`;
    for (const b of bib) {
      html += `<div class="ms-bib-item">${escapeHtml(b.formatted)}</div>`;
    }
    html += `</div>`;
  }

  paper.innerHTML = html;

  paper.querySelectorAll("button[data-humanize-sec]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const k = btn.getAttribute("data-humanize-sec");
      btn.disabled = true;
      btn.textContent = "⏳ Đang khử văn AI...";
      try {
        await ensureProjectRestoredIfColdStart(p.id);
        const res = await api(`/api/projects/${p.id}/section/humanize`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            section_key: k,
            settings_override: getCachedSettings(),
          }),
        });
        applyBundleUpdate(res, true);
        const st = res.humanize_stats;
        const msg = st
          ? `✨ Đã khử văn phong AI mục ${k} (dấu hiệu AI: ${st.before.total_tells} → ${st.after.total_tells}) & cập nhật Word/PDF!`
          : `✨ Đã khử văn phong AI cho mục ${k}!`;
        toast(msg);
      } catch (e) {
        alert(e.message);
      } finally {
        btn.disabled = false;
        btn.textContent = "✨ Khử văn AI";
      }
    });
  });

  paper.querySelectorAll("button[data-edit-sec]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const k = btn.getAttribute("data-edit-sec");
      state.editingSectionKey = state.editingSectionKey === k ? null : k;
      renderManuscript();
    });
  });

  paper.querySelectorAll("button[data-save-sec]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const k = btn.getAttribute("data-save-sec");
      const newMd = $("taEditSec").value;
      btn.disabled = true;
      btn.textContent = "Đang lưu & chế bản...";
      try {
        await ensureProjectRestoredIfColdStart(p.id);
        const res = await api(`/api/projects/${p.id}/section`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ section_key: k, content_md: newMd }),
        });
        state.editingSectionKey = null;
        applyBundleUpdate(res, true);
        toast("Đã lưu nội dung và cập nhật lại file Word & PDF!");
      } catch (e) {
        alert(e.message);
      } finally {
        btn.disabled = false;
      }
    });
  });
}

/* ==================== TABS & EVENTS ==================== */
function switchTab(tabId) {
  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.classList.toggle("active", b.getAttribute("data-tab") === tabId);
  });
  ["tabOutline", "tabSources", "tabManuscript"].forEach((id) => {
    $(id).classList.toggle("hidden", id !== tabId);
  });
}

function initEvents() {
  $("btnNewProject").addEventListener("click", showCreateView);
  $("inpSearchProjects").addEventListener("input", (e) => {
    state.projectSearch = e.target.value;
    renderSidebarProjectList();
  });

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.getAttribute("data-tab")));
  });

  ["btnHeaderDocx", "btnDownloadDocx"].forEach((id) => {
    $(id).addEventListener("click", (e) => {
      e.preventDefault();
      downloadExportFile("docx");
    });
  });
  ["btnHeaderPdf", "btnDownloadPdf"].forEach((id) => {
    $(id).addEventListener("click", (e) => {
      e.preventDefault();
      downloadExportFile("pdf");
    });
  });
  $("btnDownloadMd").addEventListener("click", (e) => {
    e.preventDefault();
    downloadExportFile("md");
  });

  $("selJumpSection").addEventListener("change", (e) => {
    const targetId = e.target.value;
    if (targetId && $(targetId)) {
      $(targetId).scrollIntoView({ behavior: "smooth", block: "start" });
    }
  });

  $("btnCopyManuscript").addEventListener("click", async () => {
    const text = $("manuscriptPaper")?.innerText || "";
    if (!text.trim()) return;
    await navigator.clipboard.writeText(text);
    toast("📋 Đã sao chép toàn bộ nội dung bản thảo vào clipboard!");
  });

  // Dropzone
  const dz = $("dropZone");
  const inpFiles = $("inpFiles");
  dz.addEventListener("click", () => inpFiles.click());
  inpFiles.addEventListener("change", () => {
    if (inpFiles.files.length) addFilesToSelection(inpFiles.files);
    inpFiles.value = "";
  });
  dz.addEventListener("dragover", (e) => {
    e.preventDefault();
    dz.classList.add("dragover");
  });
  dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("dragover");
    if (e.dataTransfer.files.length) addFilesToSelection(e.dataTransfer.files);
  });

  // Create form submit
  $("formCreateProject").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!hasConfiguredCurrentProviderKey()) {
      await loadSettings();
      $("testResultBox").classList.add("hidden");
      $("modalSettings").classList.remove("hidden");
      toast("🤖 Vui lòng chọn và liên kết Trợ lý AI (Gemini, ChatGPT hoặc Claude) để bắt đầu làm việc!");
      return;
    }
    const btn = $("btnSubmitCreate");
    btn.disabled = true;
    btn.textContent = "Đang khởi tạo dự án...";
    try {
      const fd = new FormData();
      fd.append("title", $("inpTitle").value.trim());
      fd.append("doc_type", $("inpDocType").value);
      fd.append("target_length", $("inpLength").value);
      fd.append("citation_style", $("inpCitation").value);
      fd.append("author_name", $("inpAuthor").value.trim());
      fd.append("institution", $("inpInstitution").value.trim());
      fd.append("description", $("inpDesc").value.trim());
      fd.append("auto_search", $("inpAutoSearch").checked ? "true" : "false");
      fd.append("humanize_enabled", $("inpHumanize").checked ? "true" : "false");
      fd.append("defer_start", "true");

      const created = await api("/api/projects", { method: "POST", body: fd });
      const pid = created.project.id;

      for (let i = 0; i < state.selectedFiles.length; i++) {
        const f = state.selectedFiles[i];
        btn.textContent = `Đang tải tài liệu (${i + 1}/${state.selectedFiles.length}): ${f.name}...`;
        const ufd = new FormData();
        ufd.append("file", f);
        ufd.append("is_sample", state.explicitSamples.has(f.name) ? "true" : "false");
        await api(`/api/projects/${pid}/upload`, { method: "POST", body: ufd });
      }

      $("formCreateProject").reset();
      state.selectedFiles = [];
      state.explicitSamples.clear();
      renderSelectedFiles();

      switchTab("tabOutline");
      await openProject(pid);
    } catch (err) {
      alert(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "🚀 Giao việc cho Công ty AI";
    }
  });

  // Sample Choice Yes / No
  const handleSampleAnswer = async (useSample) => {
    if (!state.currentProjectId) return;
    const pid = state.currentProjectId;
    await ensureProjectRestoredIfColdStart(pid);
    const bundle = await api(`/api/projects/${pid}/sample-choice`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        use_sample: useSample,
        include_sample_as_source: $("chkIncludeSampleRef").checked,
      }),
    });
    $("sampleChoiceCard").classList.add("hidden");
    applyBundleUpdate(bundle);
    toast(useSample ? "Phòng 1 đang lập sườn bài theo cấu trúc Bài mẫu..." : "Phòng 1 đang tự thiết kế sườn bài chuẩn...");
    driveStepPipeline(pid);
  };
  $("btnSampleYes").addEventListener("click", () => handleSampleAnswer(true));
  $("btnSampleNo").addEventListener("click", () => handleSampleAnswer(false));

  // Outline Buttons
  $("btnAddChapter").addEventListener("click", () => {
    const n = state.outlineDraft.length + 1;
    state.outlineDraft.push({
      number: `CHƯƠNG ${n}`,
      title: "Tiêu đề chương mới",
      notes: "",
      word_target: 500,
      sections: [{ number: `${n}.1`, title: "Mục con thứ nhất", notes: "", word_target: 450 }],
    });
    renderOutlineEditor();
  });

  $("btnSaveOutlineDraft").addEventListener("click", async () => {
    if (!state.currentProjectId) return;
    await ensureProjectRestoredIfColdStart(state.currentProjectId);
    const res = await api(`/api/projects/${state.currentProjectId}/outline`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ outline: state.outlineDraft }),
    });
    applyBundleUpdate(res, true);
    toast("Đã lưu sườn bài.");
  });

  $("btnRefineOutlineAI").addEventListener("click", async () => {
    if (!state.currentProjectId) return;
    const fb = $("inpOutlineFeedback").value.trim();
    if (!fb) {
      alert("Vui lòng nhập yêu cầu chỉnh sửa sườn bài cho AI.");
      return;
    }
    const btn = $("btnRefineOutlineAI");
    btn.disabled = true;
    btn.textContent = "Đang chỉnh...";
    try {
      await ensureProjectRestoredIfColdStart(state.currentProjectId);
      const res = await api(`/api/projects/${state.currentProjectId}/outline/refine`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          outline: state.outlineDraft,
          feedback: fb,
          settings_override: getCachedSettings(),
        }),
      });
      state.outlineDraft = res.outline;
      $("inpOutlineFeedback").value = "";
      applyBundleUpdate(res);
      toast("AI đã cập nhật lại sườn bài!");
    } catch (e) {
      alert(e.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "✨ AI Chỉnh lại";
    }
  });

  $("btnConfirmOutline").addEventListener("click", async () => {
    if (!state.currentProjectId) return;
    if (!state.outlineDraft.length) {
      alert("Sườn bài đang trống!");
      return;
    }
    const pid = state.currentProjectId;
    $("btnConfirmOutline").disabled = true;
    try {
      await ensureProjectRestoredIfColdStart(pid);
      const bundle = await api(`/api/projects/${pid}/confirm-outline`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ outline: state.outlineDraft }),
      });
      $("confirmOutlineFooter").classList.add("hidden");
      applyBundleUpdate(bundle, true);
      toast("Đã xác nhận sườn bài! Dây chuyền Phòng 2 → 3 → 4 → 5 đang chạy.");
      driveStepPipeline(pid);
    } catch (e) {
      alert(e.message);
    } finally {
      $("btnConfirmOutline").disabled = false;
    }
  });

  const retryHandler = async () => {
    if (!state.currentProjectId) return;
    const pid = state.currentProjectId;
    abortCurrentStepRunner();
    const fresh = await ensureProjectRestoredIfColdStart(pid);
    if (fresh) applyBundleUpdate(fresh, true);
    const curStatus = state.bundle?.project?.status;
    if (curStatus === "failed") {
      const bundle = await api(`/api/projects/${pid}/retry`, { method: "POST" });
      applyBundleUpdate(bundle, true);
    }
    toast("▶️ Đang tiếp tục chạy dự án từ đúng bước đang dở...");
    driveStepPipeline(pid);
  };
  $("btnRetryProject").addEventListener("click", retryHandler);
  $("btnErrorRetry").addEventListener("click", retryHandler);
  $("btnErrorSettings").addEventListener("click", () => $("modalSettings").classList.remove("hidden"));

  $("filterEvidenceSection").addEventListener("change", renderFilteredEvidence);
  $("inpSearchEvidence").addEventListener("input", renderFilteredEvidence);

  $("btnRebuildExports").addEventListener("click", async () => {
    if (!state.currentProjectId) return;
    const pid = state.currentProjectId;
    const st = $("selRebuildStyle").value;
    const btn = $("btnRebuildExports");
    btn.disabled = true;
    btn.textContent = "Đang chế bản...";
    try {
      await ensureProjectRestoredIfColdStart(pid);
      const res = await api(`/api/projects/${pid}/rebuild-exports?citation_style=${encodeURIComponent(st)}`, {
        method: "POST",
      });
      applyBundleUpdate(res, true);
      toast("Đã cập nhật chuẩn trích dẫn & tạo lại file Word/PDF!");
    } catch (e) {
      alert(e.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "🔄 Chế bản lại";
    }
  });

  // Pause API execution immediately via AbortController
  $("btnPausePipeline").addEventListener("click", () => {
    state.pauseRequested = true;
    abortCurrentStepRunner();
    _stopExecTelemetry();
    $("liveIndicator").classList.toggle("hidden", true);
    if (state.bundle?.project) {
      renderHeaderAndDepartments();
    }
    toast("⏸️ Đã tạm dừng ngay lập tức. Bạn có thể bấm 'Tiếp tục chạy dự án' bất cứ lúc nào.");
  });

  // Provider Card selector, Custom AI Profile events & Live Model Discovery
  document.querySelectorAll(".provider-card").forEach((card) => {
    card.addEventListener("click", () => {
      $("setProvider").value = card.getAttribute("data-provider");
      $("discoveredModelsBox").classList.add("hidden");
      updateProviderBoxes();
    });
  });

  $("selCustomProfile").addEventListener("change", () => {
    _saveCurrentCustomFormToMemory();
    state.activeCustomId = $("selCustomProfile").value;
    renderCustomProfileSelector();
  });

  $("cusProtocol").addEventListener("change", () => {
    const proto = $("cusProtocol").value;
    $("cusBaseUrlWrap").classList.toggle("hidden", proto === "gemini");
    if (proto === "claude" && (!$("cusBaseUrl").value || $("cusBaseUrl").value.includes("openai"))) {
      $("cusBaseUrl").value = "https://api.anthropic.com";
    } else if (proto === "openai" && !$("cusBaseUrl").value) {
      $("cusBaseUrl").value = "https://api.openai.com/v1";
    }
  });

  $("cusName").addEventListener("input", () => {
    const cur = state.customProfiles.find((x) => x.id === state.activeCustomId);
    if (cur) {
      cur.name = $("cusName").value;
      const opt = $("selCustomProfile").querySelector(`option[value="${cur.id}"]`);
      if (opt) opt.textContent = cur.name || "Gói AI Tùy chỉnh";
    }
  });

  $("btnAddCustomProfile").addEventListener("click", () => {
    _saveCurrentCustomFormToMemory();
    const newId = "cus_" + Date.now();
    state.customProfiles.push({
      id: newId,
      name: `Gói AI Cá nhân ${state.customProfiles.length + 1}`,
      protocol: "openai",
      base_url: "https://api.openai.com/v1",
      api_key: "",
      fast_model: "",
      deep_model: "",
    });
    state.activeCustomId = newId;
    renderCustomProfileSelector();
    toast("➕ Đã tạo hồ sơ Gói AI mới — hãy điền thông tin và bấm Lưu.");
  });

  $("btnDeleteCustomProfile").addEventListener("click", () => {
    if (state.customProfiles.length <= 1) {
      alert("Cần giữ lại ít nhất 1 mẫu hồ sơ trong mục Gói AI Tùy chỉnh.");
      return;
    }
    state.customProfiles = state.customProfiles.filter((x) => x.id !== state.activeCustomId);
    state.activeCustomId = state.customProfiles[0].id;
    renderCustomProfileSelector();
  });

  function _assignDiscoveredModel(modelId, targetTier) {
    const p = $("setProvider").value;
    const mapFast = {
      gemini: "setGeminiFast",
      openai: "setOpenAIFast",
      claude: "setClaudeFast",
      deepseek: "setDeepSeekFast",
      groq: "setGroqFast",
      openrouter: "setOpenRouterFast",
      ollama: "setOllamaModel",
      custom: "cusFastModel",
    };
    const mapDeep = {
      gemini: "setGeminiDeep",
      openai: "setOpenAIDeep",
      claude: "setClaudeDeep",
      deepseek: "setDeepSeekDeep",
      groq: "setGroqDeep",
      openrouter: "setOpenRouterDeep",
      ollama: "setOllamaModel",
      custom: "cusDeepModel",
    };
    const idToSet = targetTier === "fast" ? mapFast[p] : mapDeep[p];
    if (idToSet && $(idToSet)) {
      $(idToSet).value = modelId;
      toast(`Đã gán '${modelId}' cho ${targetTier === "fast" ? "Phòng 1–3 (Đọc/Đề cương)" : "Phòng 4–5 (Viết sâu)"}!`);
    }
  }

  $("btnDiscoverModels").addEventListener("click", async () => {
    const btn = $("btnDiscoverModels");
    const box = $("discoveredModelsBox");
    btn.disabled = true;
    btn.textContent = "⏳ Đang quét từ tài khoản...";
    try {
      const payload = collectSettingsPayload();
      const res = await api("/api/settings/discover-models", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const models = res.models || [];
      $("discoveredModelsList").innerHTML = models.map((m) => `<option value="${escapeHtml(m)}"></option>`).join("");
      if (!models.length) {
        box.innerHTML = `<span class="muted-sm">Không tìm thấy model văn bản nào từ endpoint này.</span>`;
      } else {
        box.innerHTML =
          `<div style="width:100%;font-size:11.5px;color:#334155;margin-bottom:4px;">✓ Tìm thấy <strong>${models.length}</strong> model trong tài khoản của bạn (bấm chuột trái để gán vào <em>Model Viết sâu</em>, giữ Shift+Click để gán vào <em>Model Đọc</em>):</div>` +
          models
            .map((m) => `<button type="button" class="disc-chip" data-disc-m="${escapeHtml(m)}">${escapeHtml(m)}</button>`)
            .join("");
        box.querySelectorAll("button[data-disc-m]").forEach((chip) => {
          chip.addEventListener("click", (ev) => {
            _assignDiscoveredModel(chip.getAttribute("data-disc-m"), ev.shiftKey ? "fast" : "deep");
          });
        });
      }
      box.classList.remove("hidden");
    } catch (err) {
      box.innerHTML = `<span style="color:#dc2626;font-size:12px;">✕ ${escapeHtml(err.message)}</span>`;
      box.classList.remove("hidden");
    } finally {
      btn.disabled = false;
      btn.textContent = "🔄 Quét Model từ Key của tôi";
    }
  });

  document.querySelectorAll("button[data-quick-groq]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const [fastM, deepM] = (btn.getAttribute("data-quick-groq") || "").split("|");
      if (fastM) $("setGroqFast").value = fastM;
      if (deepM) $("setGroqDeep").value = deepM;
    });
  });

  document.querySelectorAll("button[data-toggle-secret]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.getAttribute("data-toggle-secret");
      const inp = $(targetId);
      if (!inp) return;
      const isPwd = inp.type === "password";
      inp.type = isPwd ? "text" : "password";
      btn.textContent = isPwd ? "🙈" : "👁️";
    });
  });

  // Settings Modal & Google OAuth Setup Modal
  $("btnAdminGoogleOAuthCfg")?.addEventListener("click", openGoogleOAuthSetupModal);
  $("btnCloseGoogleSetup")?.addEventListener("click", () => $("modalGoogleSetup").classList.add("hidden"));
  $("btnCancelGoogleSetup")?.addEventListener("click", () => $("modalGoogleSetup").classList.add("hidden"));

  document.querySelectorAll("button[data-copy-target]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const inp = $(btn.getAttribute("data-copy-target"));
      if (inp && inp.value) {
        await navigator.clipboard.writeText(inp.value);
        toast("📋 Đã sao chép đường dẫn!");
      }
    });
  });

  $("btnSaveGoogleSetup")?.addEventListener("click", async () => {
    const errBox = $("gSetupErrorBox");
    errBox.classList.add("hidden");
    const cid = $("inpGoogleClientId").value.trim();
    const csec = $("inpGoogleClientSecret").value.trim();
    const btn = $("btnSaveGoogleSetup");
    btn.disabled = true;
    try {
      await api("/api/auth/google/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ client_id: cid, client_secret: csec }),
      });
      $("modalGoogleSetup").classList.add("hidden");
      toast("✅ Đã kích hoạt Đăng nhập bằng Google cho toàn hệ thống!");
      triggerGoogleSignIn();
    } catch (err) {
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
    } finally {
      btn.disabled = false;
    }
  });

  // Đóng menu chọn Model kiểu Antigravity khi bấm ra ngoài
  document.addEventListener("click", () => {
    if (state.openPickerId) {
      state.openPickerId = "";
      renderAgyModelPickers();
    }
  });

  // Các nút "Đăng nhập tài khoản [Gemini / ChatGPT / Claude...]" mở thẳng cửa sổ đăng nhập hãng đó
  ["setGeminiKey", "setOpenAIKey", "setClaudeKey", "setDeepSeekKey", "setGroqKey", "setOpenRouterKey"].forEach((id) => {
    $(id)?.addEventListener("input", () => updateProviderBoxes());
  });

  $("btnPopupLoginGemini")?.addEventListener("click", () => openProviderLoginPopup("gemini"));
  $("btnPopupLoginOpenAI")?.addEventListener("click", () => openProviderLoginPopup("openai"));
  $("btnPopupLoginClaude")?.addEventListener("click", () => openProviderLoginPopup("claude"));
  $("btnPopupLoginDeepSeek")?.addEventListener("click", () => openProviderLoginPopup("deepseek"));
  $("btnPopupLoginGroq")?.addEventListener("click", () => openProviderLoginPopup("groq"));
  $("btnPopupLoginOpenRouter")?.addEventListener("click", () => openProviderLoginPopup("openrouter"));

  $("btnOpenSettings").addEventListener("click", () => {
    loadSettings();
    $("testResultBox").classList.add("hidden");
    $("modalSettings").classList.remove("hidden");
  });
  $("btnCloseSettings").addEventListener("click", () => $("modalSettings").classList.add("hidden"));

  $("btnSaveSettings").addEventListener("click", async () => {
    const payload = collectSettingsPayload();
    const box = $("testResultBox");
    const btn = $("btnSaveSettings");
    const info = getActiveModelDisplayInfo();

    if (!isProviderLinked(payload.provider)) {
      box.className = "test-result err";
      box.textContent = "⚠️ Vui lòng bấm nút Đăng nhập ở Bước 1 và dán mã liên kết của bạn vào ô bên trên trước khi hoàn tất.";
      box.classList.remove("hidden");
      return;
    }

    const prevBtnText = btn.textContent;
    btn.disabled = true;
    btn.textContent = `⏳ Đang xác thực liên kết ${info.label}...`;
    box.className = "test-result";
    box.textContent = `⏳ Đang kết nối thử với ${info.label}...`;
    box.classList.remove("hidden");

    try {
      await api("/api/settings/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });

      setCachedSettings(payload);
      await api("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      await loadSettings();
      box.classList.add("hidden");
      $("modalSettings").classList.add("hidden");

      const curProj = state.bundle?.project;
      if (
        state.currentProjectId &&
        curProj &&
        (curProj.status === "failed" || (ACTIVE_STATUSES.has(curProj.status) && !state.stepRunnerActive))
      ) {
        const pid = state.currentProjectId;
        await ensureProjectRestoredIfColdStart(pid);
        if (curProj.status === "failed") {
          const resumed = await api(`/api/projects/${pid}/retry`, { method: "POST" });
          applyBundleUpdate(resumed, true);
        }
        toast(`🔄 Đã liên kết ${info.label} — Tự động chạy tiếp dự án!`);
        driveStepPipeline(pid);
      } else {
        toast(`✅ Đã liên kết & chọn model làm việc: ${info.label}`);
      }
    } catch (err) {
      box.className = "test-result err";
      box.textContent = `✕ Chưa thể liên kết: ${err.message}`;
      box.classList.remove("hidden");
    } finally {
      btn.disabled = false;
      updateProviderBoxes();
      if (!btn.textContent) btn.textContent = prevBtnText;
    }
  });

  $("btnTestAI").addEventListener("click", async () => {
    const box = $("testResultBox");
    box.className = "test-result";
    box.textContent = "⏳ Đang gửi ping kiểm tra kết nối tới máy chủ API...";
    box.classList.remove("hidden");
    const t0 = performance.now();
    try {
      const payload = collectSettingsPayload();
      const res = await api("/api/settings/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const ms = Math.round(performance.now() - t0);
      setCachedSettings(payload);
      const tierInfo = res.tier_info || {};
      const isFreeWarn = tierInfo.tier === "free_warning" || tierInfo.is_paid === false;
      box.classList.add(isFreeWarn ? "warn" : "ok");
      box.innerHTML =
        `<strong>✓ Kết nối API thành công (${ms} ms)</strong> — Gói: <code>${escapeHtml(res.provider)}</code> • Model: <code>${escapeHtml(res.model)}</code> • Phản hồi: "${escapeHtml(res.reply)}"` +
        (tierInfo.summary ? `<div style="margin-top:5px;font-size:12px;">${escapeHtml(tierInfo.summary)}</div>` : "");
    } catch (e) {
      box.classList.add("err");
      box.textContent = `✕ Lỗi kết nối API: ${e.message}`;
    }
  });
}

function initAuthEvents() {
  $("btnGoogleSsoAuth")?.addEventListener("click", triggerGoogleSignIn);

  $("tabAuthLogin").addEventListener("click", () => {
    $("tabAuthLogin").classList.add("active");
    $("tabAuthRegister").classList.remove("active");
    $("formLogin").classList.remove("hidden");
    $("formRegister").classList.add("hidden");
    $("authErrorBox").classList.add("hidden");
  });

  $("tabAuthRegister").addEventListener("click", () => {
    $("tabAuthRegister").classList.add("active");
    $("tabAuthLogin").classList.remove("active");
    $("formRegister").classList.remove("hidden");
    $("formLogin").classList.add("hidden");
    $("authErrorBox").classList.add("hidden");
  });

  $("formLogin").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("btnLoginSubmit");
    const errBox = $("authErrorBox");
    errBox.classList.add("hidden");
    btn.disabled = true;
    btn.textContent = "Đang đăng nhập...";
    try {
      const res = await api("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email: $("loginEmail").value.trim(),
          password: $("loginPassword").value,
        }),
      });
      setAuthToken(res.token);
      showAppShellForUser(res.user);
      $("formLogin").reset();
      showCreateView();
      await loadSettings();
      await refreshProjectList();
      toast(`Chào mừng trở lại, ${res.user.full_name}!`);
    } catch (err) {
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
    } finally {
      btn.disabled = false;
      btn.textContent = "🔐 Đăng nhập";
    }
  });

  $("formRegister").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("btnRegSubmit");
    const errBox = $("authErrorBox");
    errBox.classList.add("hidden");
    btn.disabled = true;
    btn.textContent = "Đang tạo tài khoản...";
    try {
      const res = await api("/api/auth/register", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          full_name: $("regName").value.trim(),
          email: $("regEmail").value.trim(),
          password: $("regPassword").value,
        }),
      });
      setAuthToken(res.token);
      showAppShellForUser(res.user);
      $("formRegister").reset();
      showCreateView();
      await loadSettings();
      await refreshProjectList();
      toast(
        res.user.role === "admin"
          ? "🎉 Đăng ký thành công (Admin)! Hãy chọn Model AI (Gemini / ChatGPT / Claude) ở thanh dưới để bắt đầu."
          : "🎉 Tạo tài khoản thành công! Hãy chọn Model AI (Gemini / ChatGPT / Claude) ở thanh dưới để liên kết."
      );
    } catch (err) {
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
    } finally {
      btn.disabled = false;
      btn.textContent = "✨ Tạo tài khoản & Bắt đầu";
    }
  });

  $("btnLogout").addEventListener("click", () => {
    setAuthToken("");
    showAuthScreen("");
    toast("Đã đăng xuất.");
  });

  $("btnOpenAdmin").addEventListener("click", openAdminView);
  $("btnRefreshAdmin").addEventListener("click", loadAdminOverview);
}

(async function bootstrap() {
  initAuthEvents();
  initEvents();
  const initParams = new URLSearchParams(window.location.search);
  const justConnectedGoogle = initParams.get("google_connected") === "1";
  const needsGoogleSetup = initParams.get("google_setup_needed") === "1";
  if (justConnectedGoogle || needsGoogleSetup) {
    window.history.replaceState({}, document.title, window.location.pathname);
  }
  state.token = localStorage.getItem(LS_TOKEN_KEY) || "";

  if (!state.token) {
    showAuthScreen("");
    if (needsGoogleSetup) {
      openGoogleOAuthSetupModal();
    }
    return;
  }
  try {
    const me = await api("/api/auth/me");
    showAppShellForUser(me.user);
    showCreateView();
    await loadSettings();
    await refreshProjectList();
    if (justConnectedGoogle) {
      toast(`🎉 Đã đăng nhập bằng Google (${me.user.email}) & đồng bộ gói AI của bạn!`);
    } else if (needsGoogleSetup) {
      openGoogleOAuthSetupModal();
    }
  } catch {
    setAuthToken("");
    showAuthScreen("");
  }
})();
