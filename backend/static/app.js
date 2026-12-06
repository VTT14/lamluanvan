/* Frontend Controller for ScholarStudio AI Report & Thesis Company */

const state = {
  projects: [],
  currentProjectId: null,
  bundle: null,
  outlineDraft: [],
  selectedFiles: [],
  explicitSamples: new Set(),
  sse: null,
  editingSectionKey: null,
};

const STATUS_LABELS = {
  created: ["Mới khởi tạo", "badge-slate"],
  analyzing_inputs: ["Phòng 1: Đang quét tài liệu", "badge-blue"],
  awaiting_sample_choice: ["Chờ bạn chọn Bài mẫu", "badge-amber"],
  generating_outline: ["Phòng 1: Đang lập sườn bài", "badge-blue"],
  awaiting_outline_confirm: ["Chờ bạn duyệt Sườn bài", "badge-amber"],
  researching: ["Phòng 2: Đang tìm tài liệu", "badge-blue"],
  extracting_evidence: ["Phòng 3: Đang đọc & bóc tách", "badge-blue"],
  writing: ["Phòng 4: Đang viết bản thảo", "badge-blue"],
  qa_formatting: ["Phòng 5: Đang kiểm duyệt & xuất file", "badge-blue"],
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
  setTimeout(() => el.remove(), 3600);
}

async function api(url, opts = {}) {
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `Lỗi HTTP ${res.status}`);
  }
  return data;
}

/* ==================== SETTINGS ==================== */
async function loadSettings() {
  try {
    const s = await api("/api/settings");
    $("setProvider").value = s.provider || "gemini";
    $("setGeminiKey").value = s.gemini_api_key || "";
    $("setGeminiFast").value = s.gemini_fast_model || "gemini-3.5-flash-lite";
    $("setGeminiDeep").value = s.gemini_deep_model || "gemini-3.5-flash-lite";
    $("setOpenAIKey").value = s.openai_api_key || "";
    $("setOpenAIBase").value = s.openai_base_url || "https://api.openai.com/v1";
    $("setOpenAIFast").value = s.openai_fast_model || "gpt-4o-mini";
    $("setOpenAIDeep").value = s.openai_deep_model || "gpt-4o";
    $("setOllamaBase").value = s.ollama_base_url || "http://localhost:11434/v1";
    $("setOllamaModel").value = s.ollama_model || "qwen2.5:14b";

    $("envGeminiHint").classList.toggle("hidden", !s.has_env_gemini_key);
    updateProviderBoxes();
    const badgeMap = { gemini: "Gemini", openai: "OpenAI", ollama: "Ollama" };
    $("providerBadge").textContent = badgeMap[s.provider] || s.provider;
  } catch (e) {
    console.error(e);
  }
}

function updateProviderBoxes() {
  const p = $("setProvider").value;
  $("cfgGemini").classList.toggle("hidden", p !== "gemini");
  $("cfgOpenAI").classList.toggle("hidden", p !== "openai");
  $("cfgOllama").classList.toggle("hidden", p !== "ollama");
}

function collectSettingsPayload() {
  return {
    provider: $("setProvider").value,
    gemini_api_key: $("setGeminiKey").value.trim(),
    gemini_fast_model: $("setGeminiFast").value.trim(),
    gemini_deep_model: $("setGeminiDeep").value.trim(),
    openai_api_key: $("setOpenAIKey").value.trim(),
    openai_base_url: $("setOpenAIBase").value.trim(),
    openai_fast_model: $("setOpenAIFast").value.trim(),
    openai_deep_model: $("setOpenAIDeep").value.trim(),
    ollama_base_url: $("setOllamaBase").value.trim(),
    ollama_model: $("setOllamaModel").value.trim(),
  };
}

/* ==================== SIDEBAR PROJECTS ==================== */
async function refreshProjectList() {
  const data = await api("/api/projects");
  state.projects = data.projects || [];
  const box = $("projectList");
  if (!state.projects.length) {
    box.innerHTML = `<div style="color:#64748b;font-size:12.5px;padding:8px;">Chưa có dự án nào.</div>`;
    return;
  }
  box.innerHTML = state.projects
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
  await api(`/api/projects/${id}`, { method: "DELETE" });
  if (state.currentProjectId === id) {
    showCreateView();
  }
  await refreshProjectList();
  toast("Đã xóa dự án.");
}

/* ==================== CREATE VIEW & FILE UPLOAD ==================== */
function showCreateView() {
  if (state.sse) {
    state.sse.close();
    state.sse = null;
  }
  state.currentProjectId = null;
  $("viewCreate").classList.remove("hidden");
  $("viewWorkspace").classList.add("hidden");
  refreshProjectList();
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
    if (!state.selectedFiles.some((x) => x.name === f.name && x.size === f.size)) {
      state.selectedFiles.push(f);
    }
  }
  renderSelectedFiles();
}

/* ==================== WORKSPACE & SSE ==================== */
async function openProject(projectId, preserveOutlineEdits = false) {
  state.currentProjectId = projectId;
  $("viewCreate").classList.add("hidden");
  $("viewWorkspace").classList.remove("hidden");

  const bundle = await api(`/api/projects/${projectId}`);
  state.bundle = bundle;
  if (!preserveOutlineEdits || !state.outlineDraft.length) {
    state.outlineDraft = JSON.parse(JSON.stringify(bundle.project.outline || []));
  }

  renderWorkspace();
  refreshProjectList();
  connectProjectSSE(projectId, bundle.logs.length ? bundle.logs[bundle.logs.length - 1].id : 0);
}

function connectProjectSSE(projectId, lastLogId) {
  if (state.sse) {
    state.sse.close();
    state.sse = null;
  }
  const es = new EventSource(`/api/projects/${projectId}/stream?last_log_id=${lastLogId}`);
  state.sse = es;

  es.onmessage = async (ev) => {
    if (!ev.data) return;
    const payload = JSON.parse(ev.data);
    if (state.currentProjectId !== projectId) return;

    const prevStatus = state.bundle?.project?.status;
    const newStatus = payload.project.status;

    if (payload.new_logs && payload.new_logs.length) {
      state.bundle.logs.push(...payload.new_logs);
      renderLogs(state.bundle.logs);
    }

    state.bundle.project = payload.project;
    state.bundle.is_running = payload.is_running;

    // Khi chuyển pha quan trọng hoặc có mục mới hoàn thành -> tải bản đầy đủ để cập nhật Sườn bài / Thẻ / Bản thảo
    if (
      prevStatus !== newStatus ||
      ["writing", "qa_formatting", "completed", "awaiting_outline_confirm", "awaiting_sample_choice"].includes(newStatus)
    ) {
      const fresh = await api(`/api/projects/${projectId}`);
      const keepDraft = newStatus === "awaiting_outline_confirm" && prevStatus === "awaiting_outline_confirm";
      state.bundle = fresh;
      if (!keepDraft) {
        state.outlineDraft = JSON.parse(JSON.stringify(fresh.project.outline || []));
      }
      renderWorkspace(keepDraft);
      refreshProjectList();

      if (newStatus === "completed" && prevStatus !== "completed") {
        switchTab("tabManuscript");
        toast("🎉 Công ty AI đã hoàn thành báo cáo & xuất file Word/PDF!");
      }
    } else {
      renderHeaderAndDepartments();
    }
  };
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

function renderHeaderAndDepartments() {
  const p = state.bundle.project;
  $("wsTitle").textContent = p.title;
  $("wsDocType").textContent = DOC_TYPES[p.doc_type] || p.doc_type;
  $("wsCitationBadge").textContent = CITE_LABELS[p.citation_style] || p.citation_style;
  $("selRebuildStyle").value = p.citation_style || "vn_moet";

  const [stLabel, stCls] = STATUS_LABELS[p.status] || [p.status, "badge-slate"];
  const stBadge = $("wsStatusBadge");
  stBadge.textContent = stLabel;
  stBadge.className = `badge ${stCls}`;

  $("liveIndicator").classList.toggle("hidden", !state.bundle.is_running);

  // Error banner
  const isFailed = p.status === "failed";
  $("wsErrorBanner").classList.toggle("hidden", !isFailed);
  $("btnRetryProject").classList.toggle("hidden", !isFailed);
  if (isFailed) {
    $("wsErrorText").textContent = p.error_message || "Đã xảy ra lỗi kết nối API.";
  }

  // Download buttons in header
  const hasFiles = p.status === "completed" || Boolean(p.docx_path);
  $("btnHeaderDocx").classList.toggle("hidden", !hasFiles);
  $("btnHeaderPdf").classList.toggle("hidden", !hasFiles);
  if (hasFiles) {
    $("btnHeaderDocx").href = `/api/projects/${p.id}/download/docx`;
    $("btnHeaderPdf").href = `/api/projects/${p.id}/download/pdf`;
  }

  // 5 Department Cards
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

  // Footer confirm outline visibility
  const showConfirm = p.status === "awaiting_outline_confirm";
  $("confirmOutlineFooter").classList.toggle("hidden", !showConfirm);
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

  // Bind input changes into state.outlineDraft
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

  // Bind structure action buttons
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
    box.innerHTML = `<div class="empty-hint">Chưa có nhật ký hoạt động.</div>`;
    return;
  }
  box.innerHTML = logs
    .slice()
    .reverse()
    .map((lg) => {
      const timeStr = (lg.created_at || "").slice(11, 19);
      return `
        <div class="log-entry ${escapeHtml(lg.level)}">
          <div class="log-meta">[Phòng ${lg.department}] ${escapeHtml(lg.agent_name)} • ${escapeHtml(timeStr)}</div>
          <div>${escapeHtml(lg.message)}</div>
        </div>
      `;
    })
    .join("");
}

/* ==================== SOURCES & EVIDENCE ==================== */
function renderSourcesAndEvidence() {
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
          : `<span class="badge badge-slate">Chỉ lấy sườn bài</span>`;
        const linkHtml = s.url
          ? `<a href="${escapeHtml(s.url)}" target="_blank" style="color:#2563eb;font-size:12px;">Mở liên kết nguồn ↗</a>`
          : "";
        return `
          <div class="source-item">
            <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
              ${refTag} <span class="badge badge-slate">${typeLbl}</span> ${sampleTag}
            </div>
            <div class="source-title">${escapeHtml(s.title || s.filename)}</div>
            <div class="source-sub">${escapeHtml((s.authors || []).join(", ") || "Chưa rõ tác giả")} (${escapeHtml(s.year || "n.d.")}) ${s.venue ? "• " + escapeHtml(s.venue) : ""}</div>
            ${linkHtml}
          </div>
        `;
      })
      .join("");
  }

  // Populate filter dropdown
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
  const filtered = filterKey ? evidence.filter((e) => e.section_key === filterKey) : evidence;
  const evBox = $("evidenceCardsContainer");

  if (!filtered.length) {
    evBox.innerHTML = `<div class="empty-hint">Phòng 3 sẽ hiển thị các thẻ luận điểm, số liệu và số trang trích xuất tại đây sau khi đọc tài liệu.</div>`;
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

/* ==================== MANUSCRIPT & INLINE EDIT ==================== */
function formatMarkdownPreviewHtml(md) {
  const lines = String(md || "").split("\n");
  let html = "";
  for (const raw of lines) {
    const ln = raw.trim();
    if (!ln) continue;
    let safe = escapeHtml(ln)
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*]+)\*/g, "<em>$1</em>");

    if (ln.startsWith("### ")) {
      html += `<h4 style="margin:14px 0 6px;color:#1e293b;">${safe.replace(/^###\s+/, "")}</h4>`;
    } else if (/^[-*•]\s+/.test(ln)) {
      html += `<div style="padding-left:24px;margin-bottom:6px;">• ${safe.replace(/^[-*•]\s+/, "")}</div>`;
    } else if (ln.startsWith("|")) {
      html += `<div style="font-family:monospace;font-size:13px;background:#f8fafc;padding:3px 8px;overflow-x:auto;">${safe}</div>`;
    } else {
      html += `<p class="ms-para">${safe}</p>`;
    }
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

  $("btnDownloadDocx").href = `/api/projects/${p.id}/download/docx`;
  $("btnDownloadPdf").href = `/api/projects/${p.id}/download/pdf`;

  const writtenSecs = sections.filter((s) => (s.content_md || "").trim().length > 0);
  const paper = $("manuscriptPaper");

  if (!writtenSecs.length) {
    paper.innerHTML = `<div class="empty-hint">Chưa có nội dung bản thảo. Ngay khi Phòng 4 bắt đầu viết từng mục, nội dung sẽ hiển thị trực tiếp tại đây.</div>`;
    return;
  }

  let html = `<div style="text-align:center;margin-bottom:36px;padding-bottom:24px;border-bottom:2px solid #1e3a5f;">
    <div style="font-size:14px;font-weight:700;color:#475569;">${escapeHtml(p.institution || DOC_TYPES[p.doc_type] || "")}</div>
    <h2 style="font-size:24px;margin-top:10px;color:#0f172a;">${escapeHtml(p.title.toUpperCase())}</h2>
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

    html += `<div class="ms-sec-block">
      <div class="ms-sec-header">
        <div class="ms-sec-title">${showSubHeading ? escapeHtml(`${sec.section_key}. ${sec.section_title}`) : ""}</div>
        <button class="icon-act-btn" data-edit-sec="${escapeHtml(sec.section_key)}" style="font-family:Segoe UI,sans-serif;">
          ${isEditing ? "Đóng" : "✏️ Sửa đoạn này"}
        </button>
      </div>
      ${
        isEditing
          ? `
          <div style="font-family:Segoe UI,sans-serif;margin:10px 0;">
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
        const res = await api(`/api/projects/${p.id}/section`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ section_key: k, content_md: newMd }),
        });
        state.bundle.project = res.project;
        state.bundle.sections = res.sections;
        state.editingSectionKey = null;
        renderManuscript();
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

  // Tabs
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.getAttribute("data-tab")));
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
    const btn = $("btnSubmitCreate");
    btn.disabled = true;
    btn.textContent = "Đang khởi tạo & tải tài liệu...";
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
      fd.append("explicit_sample_names", JSON.stringify(Array.from(state.explicitSamples)));
      for (const f of state.selectedFiles) {
        fd.append("files", f);
      }

      const res = await api("/api/projects", { method: "POST", body: fd });
      $("formCreateProject").reset();
      state.selectedFiles = [];
      state.explicitSamples.clear();
      renderSelectedFiles();

      switchTab("tabOutline");
      await openProject(res.project.id);
    } catch (err) {
      alert(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "🚀 Giao việc cho Công ty AI";
    }
  });

  // Sample Choice Yes / No
  $("btnSampleYes").addEventListener("click", async () => {
    if (!state.currentProjectId) return;
    await api(`/api/projects/${state.currentProjectId}/sample-choice`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        use_sample: true,
        include_sample_as_source: $("chkIncludeSampleRef").checked,
      }),
    });
    $("sampleChoiceCard").classList.add("hidden");
    toast("Phòng 1 đang lập sườn bài dựa trên cấu trúc Bài mẫu...");
  });

  $("btnSampleNo").addEventListener("click", async () => {
    if (!state.currentProjectId) return;
    await api(`/api/projects/${state.currentProjectId}/sample-choice`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        use_sample: false,
        include_sample_as_source: $("chkIncludeSampleRef").checked,
      }),
    });
    $("sampleChoiceCard").classList.add("hidden");
    toast("Phòng 1 đang tự thiết kế sườn bài chuẩn cho đề tài...");
  });

  // Outline Buttons
  $("btnAddChapter").addEventListener("click", () => {
    const n = state.outlineDraft.length + 1;
    state.outlineDraft.push({
      number: `CHƯƠNG ${n}`,
      title: "Tiêu đề chương mới",
      notes: "",
      word_target: 500,
      sections: [
        { number: `${n}.1`, title: "Mục con thứ nhất", notes: "", word_target: 450 },
      ],
    });
    renderOutlineEditor();
  });

  $("btnSaveOutlineDraft").addEventListener("click", async () => {
    if (!state.currentProjectId) return;
    await api(`/api/projects/${state.currentProjectId}/outline`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ outline: state.outlineDraft }),
    });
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
      const res = await api(`/api/projects/${state.currentProjectId}/outline/refine`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ outline: state.outlineDraft, feedback: fb }),
      });
      state.outlineDraft = res.outline;
      $("inpOutlineFeedback").value = "";
      renderOutlineEditor();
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
    $("btnConfirmOutline").disabled = true;
    try {
      await api(`/api/projects/${state.currentProjectId}/confirm-outline`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ outline: state.outlineDraft }),
      });
      $("confirmOutlineFooter").classList.add("hidden");
      toast("Đã xác nhận sườn bài! Các phòng ban đang bắt đầu nghiên cứu và viết báo cáo.");
    } catch (e) {
      alert(e.message);
    } finally {
      $("btnConfirmOutline").disabled = false;
    }
  });

  // Retry buttons
  const retryHandler = async () => {
    if (!state.currentProjectId) return;
    await api(`/api/projects/${state.currentProjectId}/retry`, { method: "POST" });
    toast("Đang tiếp tục tiến trình...");
  };
  $("btnRetryProject").addEventListener("click", retryHandler);
  $("btnErrorRetry").addEventListener("click", retryHandler);
  $("btnErrorSettings").addEventListener("click", () => $("modalSettings").classList.remove("hidden"));

  // Filter Evidence
  $("filterEvidenceSection").addEventListener("change", renderFilteredEvidence);

  // Rebuild exports with chosen citation style
  $("btnRebuildExports").addEventListener("click", async () => {
    if (!state.currentProjectId) return;
    const st = $("selRebuildStyle").value;
    const btn = $("btnRebuildExports");
    btn.disabled = true;
    btn.textContent = "Đang chế bản...";
    try {
      const res = await api(`/api/projects/${state.currentProjectId}/rebuild-exports?citation_style=${encodeURIComponent(st)}`, {
        method: "POST",
      });
      state.bundle.project = res.project;
      state.bundle.sections = res.sections;
      renderWorkspace(true);
      toast("Đã cập nhật chuẩn trích dẫn & tạo lại file Word/PDF!");
    } catch (e) {
      alert(e.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "🔄 Chế bản lại";
    }
  });

  // Settings Modal
  $("btnOpenSettings").addEventListener("click", () => {
    loadSettings();
    $("testResultBox").classList.add("hidden");
    $("modalSettings").classList.remove("hidden");
  });
  $("btnCloseSettings").addEventListener("click", () => $("modalSettings").classList.add("hidden"));
  $("setProvider").addEventListener("change", updateProviderBoxes);

  $("btnSaveSettings").addEventListener("click", async () => {
    const payload = collectSettingsPayload();
    await api("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    await loadSettings();
    $("modalSettings").classList.add("hidden");
    toast("Đã lưu cấu hình nguồn AI.");
  });

  $("btnTestAI").addEventListener("click", async () => {
    const box = $("testResultBox");
    box.className = "test-result";
    box.textContent = "Đang kiểm tra kết nối tới mô hình AI...";
    box.classList.remove("hidden");
    try {
      const res = await api("/api/settings/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(collectSettingsPayload()),
      });
      box.classList.add("ok");
      box.textContent = `✓ Kết nối thành công (${res.provider} / ${res.model}): "${res.reply}"`;
    } catch (e) {
      box.classList.add("err");
      box.textContent = `✕ Lỗi kết nối: ${e.message}`;
    }
  });
}

(async function bootstrap() {
  initEvents();
  await loadSettings();
  await refreshProjectList();
})();
