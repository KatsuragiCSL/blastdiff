/* BlastDiff Zero-Build Web Review Workbench */

(function () {
  "use strict";

  const STORY_BUCKETS = [
    { key: "contract", label: "CONTRACT & SCHEMA" },
    { key: "core", label: "CORE LOGIC" },
    { key: "tests", label: "TESTS" },
    { key: "config", label: "CONFIG" },
    { key: "docs", label: "DOCS" },
  ];

  const PROOF_META = {
    proven_by_coverage: { label: "Proven by Coverage", dot: "dot-proven", pill: "pill-proven" },
    reached_by_tests: { label: "Reached by Tests", dot: "dot-reached", pill: "pill-reached" },
    unverified: { label: "Unverified", dot: "dot-unverified", pill: "pill-unverified" },
    non_executable: { label: "Non-Executable", dot: "dot-nonexec", pill: "pill-nonexec" },
  };

  const SEVERITY_RANK = { critical: 0, high: 1, medium: 2 };

  const state = {
    analysis: null,
    selectedFilePath: null,
    diffMode: "unified",
    deltaEnabled: false,
    deltaRound: null,
    deltaData: null,
    fileFilter: "",
    blastRadiusScope: "file",
    activeComposer: null,
    loading: false,
    exportModalOpen: false,
    callerDrawer: null,
    symbolDrawer: null,
    selectedBaseRef: null,
    repoRefs: null,
    hiddenFiles: new Set(),
    hiddenStorageKey: null,
    showHiddenSection: false,
    collapsedHunks: new Set(),
    collapsedHunksKey: null,
  };

  const dom = {
    repoName: document.getElementById("repo-name"),
    branchName: document.getElementById("branch-name"),
    baseRefSelect: document.getElementById("base-ref-select"),
    analysisMs: document.getElementById("analysis-ms"),
    kpiFiles: document.getElementById("kpi-files"),
    kpiHazards: document.getElementById("kpi-hazards"),
    kpiHazardsPill: document.getElementById("kpi-hazards-pill"),
    kpiCallers: document.getElementById("kpi-callers"),
    kpiCallersPill: document.getElementById("kpi-callers-pill"),
    kpiCoverage: document.getElementById("kpi-coverage"),
    kpiCoveragePill: document.getElementById("kpi-coverage-pill"),
    kpiThreads: document.getElementById("kpi-threads"),
    kpiThreadsPill: document.getElementById("kpi-threads-pill"),
    deltaToggleBtn: document.getElementById("delta-toggle-btn"),
    deltaToggleLabel: document.getElementById("delta-toggle-label"),
    deltaRoundSelect: document.getElementById("delta-round-select"),
    deltaBanner: document.getElementById("delta-banner"),
    modeUnifiedBtn: document.getElementById("mode-unified-btn"),
    modeSplitBtn: document.getElementById("mode-split-btn"),
    rescanBtn: document.getElementById("rescan-btn"),
    exportCopyBtn: document.getElementById("export-copy-btn"),
    exportPreviewBtn: document.getElementById("export-preview-btn"),
    sidebarRoundPill: document.getElementById("sidebar-round-pill"),
    fileFilterInput: document.getElementById("file-filter-input"),
    storyList: document.getElementById("story-list"),
    diffPane: document.getElementById("diff-pane"),
    diffContent: document.getElementById("diff-content"),
    brScopeFile: document.getElementById("br-scope-file"),
    brScopeAll: document.getElementById("br-scope-all"),
    blastRadiusBody: document.getElementById("blast-radius-body"),
    proofSummaryBody: document.getElementById("proof-summary-body"),
    roundsTimelineBody: document.getElementById("rounds-timeline-body"),
    exportModal: document.getElementById("export-modal"),
    exportModalClose: document.getElementById("export-modal-close"),
    exportIncludeHazards: document.getElementById("export-include-hazards"),
    exportModalCopy: document.getElementById("export-modal-copy"),
    exportMarkdownBox: document.getElementById("export-markdown-box"),
    callerDrawerBackdrop: document.getElementById("caller-drawer-backdrop"),
    callerDrawerKind: document.getElementById("caller-drawer-kind"),
    callerDrawerLang: document.getElementById("caller-drawer-lang"),
    callerDrawerSymbol: document.getElementById("caller-drawer-symbol"),
    callerDrawerTitle: document.getElementById("caller-drawer-title"),
    callerDrawerSubtitle: document.getElementById("caller-drawer-subtitle"),
    callerDrawerClose: document.getElementById("caller-drawer-close"),
    callerViewToggle: document.getElementById("caller-view-toggle"),
    callerModeDiff: document.getElementById("caller-mode-diff"),
    callerModeContext: document.getElementById("caller-mode-context"),
    callerExpandBtn: document.getElementById("caller-expand-btn"),
    callerCommentToggleBtn: document.getElementById("caller-comment-toggle-btn"),
    callerJumpWorkbenchBtn: document.getElementById("caller-jump-workbench-btn"),
    callerVscodeLink: document.getElementById("caller-vscode-link"),
    callerComposerWrap: document.getElementById("caller-composer-wrap"),
    callerComposerTitle: document.getElementById("caller-composer-title"),
    callerComposerSeverity: document.getElementById("caller-composer-severity"),
    callerComposerBody: document.getElementById("caller-composer-body"),
    callerComposerCancel: document.getElementById("caller-composer-cancel"),
    callerComposerSubmit: document.getElementById("caller-composer-submit"),
    callerDrawerBody: document.getElementById("caller-drawer-body"),
    symbolDrawerBackdrop: document.getElementById("symbol-drawer-backdrop"),
    symbolDrawerKind: document.getElementById("symbol-drawer-kind"),
    symbolDrawerScope: document.getElementById("symbol-drawer-scope"),
    symbolDrawerMs: document.getElementById("symbol-drawer-ms"),
    symbolDrawerTitle: document.getElementById("symbol-drawer-title"),
    symbolDrawerSubtitle: document.getElementById("symbol-drawer-subtitle"),
    symbolDrawerClose: document.getElementById("symbol-drawer-close"),
    symbolDrawerKpis: document.getElementById("symbol-drawer-kpis"),
    symbolDrawerBody: document.getElementById("symbol-drawer-body"),
    toastContainer: document.getElementById("toast-container"),
  };

  function escapeHtml(value) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  const NON_CLICKABLE_KEYWORDS = new Set([
    "def", "class", "return", "import", "from", "as", "if", "elif", "else",
    "for", "while", "break", "continue", "pass", "try", "except", "finally",
    "raise", "with", "yield", "lambda", "and", "or", "not", "in", "is",
    "None", "True", "False", "async", "await", "assert", "del", "global",
    "nonlocal", "self", "cls", "int", "str", "float", "bool", "dict", "list",
    "set", "tuple", "bytes", "Any", "Optional",
    "function", "const", "let", "var", "export", "default", "interface", "type",
    "extends", "implements", "new", "this", "super", "null", "undefined",
    "true", "false", "typeof", "instanceof", "void", "number", "string",
    "boolean", "switch", "case", "throw", "catch", "of", "public", "private",
    "protected", "readonly", "static",
    "package", "func", "struct", "defer", "go", "chan", "select", "range",
    "map", "fallthrough", "nil", "error", "byte", "rune",
    "fn", "pub", "mut", "impl", "trait", "enum", "mod", "use", "crate",
    "match", "loop", "move", "ref", "where", "unsafe", "extern", "dyn",
    "Self", "Option", "Result", "Some", "Ok", "Err", "String", "Vec",
    "i8", "i16", "i32", "i64", "isize", "u8", "u16", "u32", "u64", "usize", "f32", "f64",
  ]);

  const CLICKABLE_LANGUAGES = new Set(["python", "typescript", "javascript", "go", "rust"]);
  const IDENT_TOKEN_RE = /\b[A-Za-z_][A-Za-z0-9_]{1,}\b/g;

  function renderCodeIdentifiersOnly(segment, filePath, anchorLine) {
    let out = "";
    let lastIndex = 0;
    IDENT_TOKEN_RE.lastIndex = 0;
    let match;
    while ((match = IDENT_TOKEN_RE.exec(segment)) !== null) {
      const start = match.index;
      const token = match[0];
      if (start > lastIndex) {
        out += escapeHtml(segment.slice(lastIndex, start));
      }
      if (NON_CLICKABLE_KEYWORDS.has(token)) {
        out += escapeHtml(token);
      } else {
        out +=
          `<span class="code-ident" data-ident="${escapeHtml(token)}" data-ident-file="${escapeHtml(filePath)}" data-ident-line="${anchorLine}" title="Click to inspect Called By &amp; Calls for '${escapeHtml(token)}'">` +
            escapeHtml(token) +
          `</span>`;
      }
      lastIndex = start + token.length;
    }
    if (lastIndex < segment.length) {
      out += escapeHtml(segment.slice(lastIndex));
    }
    return out;
  }

  function renderPythonFString(raw, startIdx, quote, filePath, anchorLine) {
    const qLen = quote.length;
    const len = raw.length;
    let i = startIdx + qLen;
    let out = escapeHtml(quote);
    let plainStart = i;

    while (i < len) {
      if (raw[i] === "\\") {
        i += 2;
        continue;
      }
      if (raw.slice(i, i + qLen) === quote) {
        out += escapeHtml(raw.slice(plainStart, i + qLen));
        return { html: out, nextIndex: i + qLen };
      }
      if (raw[i] === "{") {
        if (raw[i + 1] === "{") {
          i += 2;
          continue;
        }
        // Flush literal string text before `{`
        out += escapeHtml(raw.slice(plainStart, i + 1));
        i += 1;
        // Scan expression inside `{ ... }` tracking nested braces and format spec `:`
        let depth = 1;
        let exprStart = i;
        let fmtStart = -1;
        let innerQuote = "";
        while (i < len && depth > 0) {
          const ch = raw[i];
          if (innerQuote) {
            if (ch === "\\") {
              i += 2;
              continue;
            }
            if (ch === innerQuote) innerQuote = "";
            i += 1;
            continue;
          }
          if (ch === "'" || ch === '"') {
            innerQuote = ch;
            i += 1;
            continue;
          }
          if (ch === "{") {
            depth += 1;
          } else if (ch === "}") {
            depth -= 1;
            if (depth === 0) break;
          } else if (ch === ":" && depth === 1 && fmtStart === -1) {
            fmtStart = i;
          }
          i += 1;
        }
        const exprEnd = fmtStart !== -1 ? fmtStart : i;
        out += renderClickableCode(raw.slice(exprStart, exprEnd), "python", filePath, anchorLine);
        if (fmtStart !== -1) {
          out += escapeHtml(raw.slice(fmtStart, i));
        }
        if (i < len && raw[i] === "}") {
          out += "}";
          i += 1;
        }
        plainStart = i;
        continue;
      }
      i += 1;
    }

    out += escapeHtml(raw.slice(plainStart));
    return { html: out, nextIndex: len };
  }

  function renderJsTemplateLiteral(raw, startIdx, filePath, anchorLine) {
    const len = raw.length;
    let i = startIdx + 1;
    let out = "`";
    let plainStart = i;

    while (i < len) {
      if (raw[i] === "\\") {
        i += 2;
        continue;
      }
      if (raw[i] === "`") {
        out += escapeHtml(raw.slice(plainStart, i + 1));
        return { html: out, nextIndex: i + 1 };
      }
      if (raw[i] === "$" && raw[i + 1] === "{") {
        out += escapeHtml(raw.slice(plainStart, i + 2));
        i += 2;
        let depth = 1;
        let exprStart = i;
        let innerQuote = "";
        while (i < len && depth > 0) {
          const ch = raw[i];
          if (innerQuote) {
            if (ch === "\\") {
              i += 2;
              continue;
            }
            if (ch === innerQuote) innerQuote = "";
            i += 1;
            continue;
          }
          if (ch === "'" || ch === '"' || ch === "`") {
            innerQuote = ch;
            i += 1;
            continue;
          }
          if (ch === "{") depth += 1;
          else if (ch === "}") {
            depth -= 1;
            if (depth === 0) break;
          }
          i += 1;
        }
        out += renderClickableCode(raw.slice(exprStart, i), "typescript", filePath, anchorLine);
        if (i < len && raw[i] === "}") {
          out += "}";
          i += 1;
        }
        plainStart = i;
        continue;
      }
      i += 1;
    }

    out += escapeHtml(raw.slice(plainStart));
    return { html: out, nextIndex: len };
  }

  function renderClickableCode(content, language, filePath, anchorLine) {
    const raw = String(content || "");
    if (!anchorLine || !CLICKABLE_LANGUAGES.has(language)) {
      return escapeHtml(raw);
    }

    const isPython = language === "python";
    const len = raw.length;
    let i = 0;
    let codeStart = 0;
    let out = "";

    const flushCode = (endIdx) => {
      if (endIdx > codeStart) {
        out += renderCodeIdentifiersOnly(raw.slice(codeStart, endIdx), filePath, anchorLine);
      }
    };

    while (i < len) {
      const ch = raw[i];

      // 1. Comments (never clickable)
      if (isPython && ch === "#") {
        flushCode(i);
        out += escapeHtml(raw.slice(i));
        return out;
      }
      if (!isPython && ch === "/" && raw[i + 1] === "/") {
        flushCode(i);
        out += escapeHtml(raw.slice(i));
        return out;
      }
      if (!isPython && ch === "/" && raw[i + 1] === "*") {
        flushCode(i);
        const endComment = raw.indexOf("*/", i + 2);
        if (endComment === -1) {
          out += escapeHtml(raw.slice(i));
          return out;
        }
        out += escapeHtml(raw.slice(i, endComment + 2));
        i = endComment + 2;
        codeStart = i;
        continue;
      }

      // 2. Python prefixed strings (f"...", rf"...", r"...", b"...", u"...")
      if (isPython && /[rRbBuUfF]/.test(ch)) {
        const prev = i > 0 ? raw[i - 1] : "";
        if (!/[A-Za-z0-9_]/.test(prev)) {
          const prefMatch = raw.slice(i).match(/^([rRbBuUfF]{1,2})('''|"""|'|\")/);
          if (prefMatch) {
            const prefix = prefMatch[1];
            const quote = prefMatch[2];
            const isFString = prefix.toLowerCase().includes("f");
            flushCode(i);
            out += escapeHtml(prefix);
            const qStart = i + prefix.length;
            if (isFString) {
              const res = renderPythonFString(raw, qStart, quote, filePath, anchorLine);
              out += res.html;
              i = res.nextIndex;
              codeStart = i;
              continue;
            }
            // Non-f prefixed string: skip verbatim
            const qLen = quote.length;
            let j = qStart + qLen;
            while (j < len) {
              if (raw[j] === "\\") {
                j += 2;
                continue;
              }
              if (raw.slice(j, j + qLen) === quote) {
                j += qLen;
                break;
              }
              j += 1;
            }
            out += escapeHtml(raw.slice(qStart, j));
            i = j;
            codeStart = i;
            continue;
          }
        }
      }

      // 3. JS/TS template literals (`...${expr}...`) or Go raw strings (`...`)
      if (!isPython && ch === "`") {
        flushCode(i);
        if (language === "go") {
          const endRaw = raw.indexOf("`", i + 1);
          if (endRaw === -1) {
            out += escapeHtml(raw.slice(i));
            return out;
          }
          out += escapeHtml(raw.slice(i, endRaw + 1));
          i = endRaw + 1;
          codeStart = i;
          continue;
        }
        const res = renderJsTemplateLiteral(raw, i, filePath, anchorLine);
        out += res.html;
        i = res.nextIndex;
        codeStart = i;
        continue;
      }

      // 4. Plain single/double/triple-quoted strings (never clickable)
      if (ch === "'" || ch === '"') {
        flushCode(i);
        const isTriple = isPython && raw.slice(i, i + 3) === ch + ch + ch;
        const quote = isTriple ? ch + ch + ch : ch;
        const qLen = quote.length;
        let j = i + qLen;
        while (j < len) {
          if (raw[j] === "\\") {
            j += 2;
            continue;
          }
          if (raw.slice(j, j + qLen) === quote) {
            j += qLen;
            break;
          }
          j += 1;
        }
        out += escapeHtml(raw.slice(i, j));
        i = j;
        codeStart = i;
        continue;
      }

      i += 1;
    }

    flushCode(len);
    return out;
  }

  function splitPath(filePath) {
    const normalized = String(filePath || "").replace(/\\/g, "/");
    const idx = normalized.lastIndexOf("/");
    if (idx === -1) {
      return { dir: "", base: normalized };
    }
    return {
      dir: normalized.slice(0, idx + 1),
      base: normalized.slice(idx + 1),
    };
  }

  function statusLetter(status) {
    switch (status) {
      case "added":
        return "A";
      case "deleted":
        return "D";
      case "renamed":
        return "R";
      default:
        return "M";
    }
  }

  function riskClass(score) {
    if (score >= 60) return "risk-high";
    if (score >= 25) return "risk-med";
    return "risk-low";
  }

  function proofInfo(status) {
    return PROOF_META[status] || PROOF_META.non_executable;
  }

  function formatTimestamp(isoStr) {
    if (!isoStr) return "";
    try {
      const dt = new Date(isoStr);
      if (Number.isNaN(dt.getTime())) return isoStr;
      return dt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    } catch (_err) {
      return isoStr;
    }
  }

  async function apiFetch(url, options) {
    const res = await fetch(url, options);
    const text = await res.text();
    let data = null;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch (_err) {
        data = { detail: text };
      }
    }
    if (!res.ok) {
      const detail = (data && data.detail) || `Request failed (${res.status})`;
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return data;
  }

  function showToast(message, variant, actionLabel, onAction) {
    const toast = document.createElement("div");
    toast.className = `toast ${variant ? "toast-" + variant : ""}`;

    const textSpan = document.createElement("span");
    textSpan.textContent = message;
    toast.appendChild(textSpan);

    if (actionLabel && typeof onAction === "function") {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "toast-action";
      btn.textContent = actionLabel;
      btn.addEventListener("click", () => {
        onAction();
        toast.remove();
      });
      toast.appendChild(btn);
    }

    dom.toastContainer.appendChild(toast);
    window.setTimeout(() => {
      if (toast.parentNode) toast.remove();
    }, 3600);
  }

  function loadHiddenFilesForRepo(repoName) {
    const key = `blastdiff:hidden:${repoName || "default"}`;
    const hunkKey = `blastdiff:collapsed-hunks:${repoName || "default"}`;
    if (state.hiddenStorageKey !== key) {
      state.hiddenStorageKey = key;
      state.hiddenFiles = new Set();
      try {
        const raw = window.localStorage.getItem(key);
        if (raw) {
          const parsed = JSON.parse(raw);
          if (Array.isArray(parsed)) {
            for (const item of parsed) {
              if (typeof item === "string") state.hiddenFiles.add(item);
            }
          }
        }
      } catch (_err) {
        // Ignore storage access errors in restricted browsers.
      }
    }
    if (state.collapsedHunksKey !== hunkKey) {
      state.collapsedHunksKey = hunkKey;
      state.collapsedHunks = new Set();
      try {
        const rawHunks = window.localStorage.getItem(hunkKey);
        if (rawHunks) {
          const parsed = JSON.parse(rawHunks);
          if (Array.isArray(parsed)) {
            for (const item of parsed) {
              if (typeof item === "string") state.collapsedHunks.add(item);
            }
          }
        }
      } catch (_err) {
        // Ignore storage access errors in restricted browsers.
      }
    }
  }

  function saveCollapsedHunks() {
    if (!state.collapsedHunksKey) return;
    try {
      window.localStorage.setItem(
        state.collapsedHunksKey,
        JSON.stringify(Array.from(state.collapsedHunks))
      );
    } catch (_err) {
      // Ignore storage quota errors.
    }
  }

  function makeHunkKey(filePath, hunk) {
    const fp = hunk.fingerprint || `${hunk.old_start}:${hunk.new_start}`;
    return `${filePath}::${fp}`;
  }

  function toggleHunkCollapsed(hunkKey) {
    if (!hunkKey) return;
    if (state.collapsedHunks.has(hunkKey)) {
      state.collapsedHunks.delete(hunkKey);
    } else {
      state.collapsedHunks.add(hunkKey);
    }
    saveCollapsedHunks();
    renderDiffPane();
  }

  function expandAllHunksForFile(filePath) {
    if (!filePath) return;
    const prefix = `${filePath}::`;
    for (const key of Array.from(state.collapsedHunks)) {
      if (key.startsWith(prefix)) {
        state.collapsedHunks.delete(key);
      }
    }
    saveCollapsedHunks();
    renderDiffPane();
  }

  function saveHiddenFiles() {
    if (!state.hiddenStorageKey) return;
    try {
      window.localStorage.setItem(
        state.hiddenStorageKey,
        JSON.stringify(Array.from(state.hiddenFiles))
      );
    } catch (_err) {
      // Ignore storage quota errors.
    }
  }

  function hideFile(filePath) {
    if (!filePath || state.hiddenFiles.has(filePath)) return;
    const beforeVisible = getOrderedFiles(false);
    const idx = beforeVisible.findIndex((f) => f.path === filePath);
    state.hiddenFiles.add(filePath);
    saveHiddenFiles();
    if (state.selectedFilePath === filePath) {
      const afterVisible = getOrderedFiles(false);
      if (afterVisible.length > 0) {
        const nextIdx = Math.min(Math.max(idx, 0), afterVisible.length - 1);
        state.selectedFilePath = afterVisible[nextIdx].path;
      } else {
        state.selectedFilePath = null;
      }
      state.activeComposer = null;
    }
    renderAll();
    showToast(`Ignored ${filePath}`, "success", "Undo", () => unhideFile(filePath));
  }

  function unhideFile(filePath) {
    if (!filePath || !state.hiddenFiles.has(filePath)) return;
    state.hiddenFiles.delete(filePath);
    saveHiddenFiles();
    state.selectedFilePath = filePath;
    renderAll();
  }

  function restoreAllHiddenFiles() {
    if (state.hiddenFiles.size === 0) return;
    state.hiddenFiles.clear();
    state.showHiddenSection = false;
    saveHiddenFiles();
    renderAll();
    showToast("Restored all ignored files", "success");
  }

  function getOrderedFiles(includeHidden) {
    if (!state.analysis || !Array.isArray(state.analysis.files)) return [];

    let files = state.analysis.files.slice();

    if (state.deltaEnabled && state.deltaData) {
      const changedSet = new Set([
        ...(state.deltaData.changed_files || []),
        ...(state.deltaData.added_files || []),
      ]);
      files = files.filter((f) => changedSet.has(f.path));
    }

    if (!includeHidden && state.hiddenFiles.size > 0) {
      files = files.filter((f) => !state.hiddenFiles.has(f.path));
    }

    const query = state.fileFilter.trim().toLowerCase();
    if (query) {
      files = files.filter((f) => f.path.toLowerCase().includes(query));
    }

    const bucketOrder = new Map(STORY_BUCKETS.map((b, i) => [b.key, i]));
    files.sort((a, b) => {
      const ba = bucketOrder.has(a.story_bucket) ? bucketOrder.get(a.story_bucket) : 99;
      const bb = bucketOrder.has(b.story_bucket) ? bucketOrder.get(b.story_bucket) : 99;
      if (ba !== bb) return ba - bb;
      if (b.risk_score !== a.risk_score) return b.risk_score - a.risk_score;
      return a.path.localeCompare(b.path);
    });

    return files;
  }

  function getSelectedFile() {
    const visibleFiles = getOrderedFiles(false);
    if (state.selectedFilePath) {
      const foundVisible = visibleFiles.find((f) => f.path === state.selectedFilePath);
      if (foundVisible) return foundVisible;
      const foundHidden = getOrderedFiles(true).find((f) => f.path === state.selectedFilePath);
      if (foundHidden && state.hiddenFiles.has(foundHidden.path)) return foundHidden;
    }
    if (visibleFiles.length === 0) return null;
    state.selectedFilePath = visibleFiles[0].path;
    return visibleFiles[0];
  }

  function getThreadsForFile(filePath) {
    if (!state.analysis || !Array.isArray(state.analysis.threads)) return [];
    return state.analysis.threads.filter((t) => t.file_path === filePath);
  }

  function syncDeltaControls() {
    const rounds = (state.analysis && state.analysis.rounds) || [];
    const currentRound = (state.analysis && state.analysis.current_round) || 1;
    const priorRounds = rounds.filter((r) => r.round_number < currentRound);

    if (priorRounds.length === 0) {
      state.deltaEnabled = false;
      state.deltaData = null;
      state.deltaRound = null;
      dom.deltaRoundSelect.classList.add("hidden");
      dom.deltaToggleBtn.disabled = true;
      dom.deltaToggleBtn.classList.remove("btn-active-delta");
      dom.deltaToggleLabel.textContent = "All Changes";
      dom.deltaToggleBtn.title = "Round Delta activates once Round 2 is recorded";
      return;
    }

    dom.deltaToggleBtn.disabled = false;
    dom.deltaToggleBtn.title = "Toggle Round Delta filter (d)";
    dom.deltaRoundSelect.classList.remove("hidden");

    const latestPrior = priorRounds[priorRounds.length - 1].round_number;
    if (!state.deltaRound || !priorRounds.some((r) => r.round_number === state.deltaRound)) {
      state.deltaRound = latestPrior;
    }

    dom.deltaRoundSelect.innerHTML = priorRounds
      .slice()
      .reverse()
      .map(
        (r) =>
          `<option value="${r.round_number}" ${r.round_number === state.deltaRound ? "selected" : ""}>Since R${r.round_number}</option>`
      )
      .join("");

    if (state.deltaEnabled) {
      dom.deltaToggleBtn.classList.add("btn-active-delta");
      dom.deltaToggleLabel.textContent = `Changed Since R${state.deltaRound}`;
    } else {
      dom.deltaToggleBtn.classList.remove("btn-active-delta");
      dom.deltaToggleLabel.textContent = "All Changes";
    }
  }

  function renderMissionBar() {
    const a = state.analysis;
    if (!a) return;

    dom.repoName.textContent = a.repo_name;
    dom.branchName.textContent = a.branch;
    dom.analysisMs.textContent = `${a.analysis_ms} ms`;
    syncBaseRefSelect(a.base_ref);
    dom.sidebarRoundPill.textContent = `Round ${a.current_round}`;

    const visibleFiles = getOrderedFiles(false);
    dom.kpiFiles.textContent =
      visibleFiles.length !== a.files.length
        ? `${visibleFiles.length}/${a.files.length}`
        : String(a.files.length);

    const hazardCount = a.hazards.length;
    const hasBlockingHazard = a.hazards.some(
      (h) => h.severity === "critical" || h.severity === "high"
    );
    dom.kpiHazards.textContent = String(hazardCount);
    dom.kpiHazardsPill.classList.remove("kpi-danger", "kpi-warn", "kpi-good");
    dom.kpiHazardsPill.classList.add(
      hasBlockingHazard ? "kpi-danger" : hazardCount > 0 ? "kpi-warn" : "kpi-good"
    );

    const untouched = (a.blast_radius && a.blast_radius.unmodified_callers_total) || 0;
    dom.kpiCallers.textContent = String(untouched);
    dom.kpiCallersPill.classList.remove("kpi-danger", "kpi-good");
    dom.kpiCallersPill.classList.add(untouched > 0 ? "kpi-danger" : "kpi-good");

    const pct = a.proof ? a.proof.coverage_pct : null;
    dom.kpiCoverage.textContent = pct !== null && pct !== undefined ? `${Math.round(pct)}%` : "N/A";
    dom.kpiCoveragePill.classList.remove("kpi-good", "kpi-warn");
    if (pct !== null && pct !== undefined) {
      dom.kpiCoveragePill.classList.add(pct >= 80 ? "kpi-good" : "kpi-warn");
    }

    const openThreads = (a.threads || []).filter((t) => t.status === "open").length;
    dom.kpiThreads.textContent = String(openThreads);
    dom.kpiThreadsPill.classList.remove("kpi-warn", "kpi-good");
    if (openThreads > 0) {
      dom.kpiThreadsPill.classList.add("kpi-warn");
    }

    dom.modeUnifiedBtn.classList.toggle("active", state.diffMode === "unified");
    dom.modeSplitBtn.classList.toggle("active", state.diffMode === "split");

    syncDeltaControls();
  }

  function renderSidebar() {
    const a = state.analysis;
    if (!a) return;

    const files = getOrderedFiles(false);
    const hiddenFiles = getOrderedFiles(true).filter((f) => state.hiddenFiles.has(f.path));
    const activeFile = getSelectedFile();

    if (state.deltaEnabled && state.deltaData) {
      const hiddenCount = (state.deltaData.unchanged_files || []).length;
      dom.deltaBanner.classList.remove("hidden");
      dom.deltaBanner.innerHTML =
        `<span>Showing changes since R${state.deltaData.from_round} (${hiddenCount} unchanged hidden)</span>` +
        `<button type="button" id="clear-delta-btn">Show all</button>`;
      const clearBtn = document.getElementById("clear-delta-btn");
      if (clearBtn) {
        clearBtn.addEventListener("click", () => {
          state.deltaEnabled = false;
          renderAll();
        });
      }
    } else {
      dom.deltaBanner.classList.add("hidden");
      dom.deltaBanner.innerHTML = "";
    }

    if (files.length === 0 && hiddenFiles.length === 0) {
      dom.storyList.innerHTML = `<div class="inspector-empty" style="padding: 16px 12px;">No matching files.</div>`;
      return;
    }

    const openThreadsByFile = new Map();
    for (const thread of a.threads || []) {
      if (thread.status === "open") {
        openThreadsByFile.set(
          thread.file_path,
          (openThreadsByFile.get(thread.file_path) || 0) + 1
        );
      }
    }

    const htmlParts = [];
    if (files.length === 0 && hiddenFiles.length > 0) {
      htmlParts.push(
        `<div class="inspector-empty" style="padding: 14px 10px;">All files ignored / reviewed.</div>`
      );
    }
    for (const bucket of STORY_BUCKETS) {
      const bucketFiles = files.filter((f) => f.story_bucket === bucket.key);
      if (bucketFiles.length === 0) continue;

      htmlParts.push(`<div class="story-bucket">`);
      htmlParts.push(
        `<div class="story-bucket-header"><span>${escapeHtml(bucket.label)}</span><span class="bucket-count">${bucketFiles.length}</span></div>`
      );

      for (const file of bucketFiles) {
        const { dir, base } = splitPath(file.path);
        const isActive = activeFile && activeFile.path === file.path;
        const pInfo = proofInfo(file.proof_status);
        const hzCount = (file.hazards || []).length;
        const threadCount = openThreadsByFile.get(file.path) || 0;

        htmlParts.push(
          `<div class="file-item ${isActive ? "active" : ""}" data-file-path="${escapeHtml(file.path)}" tabindex="0" role="button">` +
            `<div class="file-item-top">` +
              `<span class="proof-dot ${pInfo.dot}" title="${escapeHtml(pInfo.label)}"></span>` +
              `<span class="file-name-wrap">` +
                `<span class="file-basename" title="${escapeHtml(file.path)}">${escapeHtml(base)}</span>` +
                (dir ? `<span class="file-dirname">${escapeHtml(dir)}</span>` : "") +
              `</span>` +
              `<span class="risk-badge ${riskClass(file.risk_score)}" title="Risk score ${file.risk_score}">R${file.risk_score}</span>` +
            `</div>` +
            `<div class="file-item-meta">` +
              `<span>` +
                `<span class="status-letter">${statusLetter(file.status)}</span> ` +
                `<span class="diff-stat-add">+${file.additions}</span>` +
                `<span class="diff-stat-del">-${file.deletions}</span>` +
              `</span>` +
              `<span class="file-badges">` +
                (hzCount > 0 ? `<span class="mini-badge mini-badge-hazard" title="${hzCount} hazard(s)">! ${hzCount}</span>` : "") +
                (threadCount > 0 ? `<span class="mini-badge mini-badge-thread" title="${threadCount} open thread(s)">#${threadCount}</span>` : "") +
                `<button type="button" class="file-hide-btn" data-hide-file="${escapeHtml(file.path)}" title="Ignore / mark reviewed" aria-label="Ignore ${escapeHtml(file.path)}">&times;</button>` +
              `</span>` +
            `</div>` +
          `</div>`
        );
      }
      htmlParts.push(`</div>`);
    }

    if (hiddenFiles.length > 0) {
      htmlParts.push(`<div class="hidden-files-section">`);
      htmlParts.push(
        `<div class="hidden-files-header">` +
          `<button type="button" class="hidden-files-toggle" data-toggle-hidden-section="1" aria-expanded="${state.showHiddenSection ? "true" : "false"}">` +
            `<span>${state.showHiddenSection ? "&#9662;" : "&#9656;"} IGNORED (${hiddenFiles.length})</span>` +
          `</button>` +
          `<button type="button" class="hidden-restore-all-btn" data-restore-all-hidden="1">Restore all</button>` +
        `</div>`
      );
      if (state.showHiddenSection) {
        for (const file of hiddenFiles) {
          const { dir, base } = splitPath(file.path);
          const isActive = activeFile && activeFile.path === file.path;
          htmlParts.push(
            `<div class="file-item file-item-hidden ${isActive ? "active" : ""}" data-file-path="${escapeHtml(file.path)}" tabindex="0" role="button">` +
              `<div class="file-item-top">` +
                `<span class="file-name-wrap">` +
                  `<span class="file-basename" title="${escapeHtml(file.path)}">${escapeHtml(base)}</span>` +
                  (dir ? `<span class="file-dirname">${escapeHtml(dir)}</span>` : "") +
                `</span>` +
                `<button type="button" class="file-restore-btn" data-unhide-file="${escapeHtml(file.path)}" title="Restore file to Story Order">Restore</button>` +
              `</div>` +
            `</div>`
          );
        }
      }
      htmlParts.push(`</div>`);
    }

    dom.storyList.innerHTML = htmlParts.join("");
  }

  function renderThreadCard(thread) {
    const isResolved = thread.status === "resolved";
    const toggleTarget = isResolved ? "open" : "resolved";
    const toggleLabel = isResolved ? "Reopen" : "Resolve";
    const toggleClass = isResolved ? "btn-subtle" : "btn-success";

    return (
      `<div class="thread-card sev-${escapeHtml(thread.severity)} status-${escapeHtml(thread.status)}">` +
        `<div class="thread-header">` +
          `<div class="thread-meta">` +
            `<span class="thread-sev thread-sev-${escapeHtml(thread.severity)}">${escapeHtml(thread.severity)}</span>` +
            `<span class="thread-status thread-status-${escapeHtml(thread.status)}">${escapeHtml(thread.status)}</span>` +
            `<span class="pill pill-mono">L${thread.line}</span>` +
            `<span class="pill pill-mono">R${thread.round_created}</span>` +
            (thread.symbol_name ? `<span class="pill pill-mono">${escapeHtml(thread.symbol_name)}</span>` : "") +
          `</div>` +
          `<div class="thread-actions">` +
            `<button type="button" class="btn btn-sm ${toggleClass}" data-thread-toggle="${escapeHtml(thread.id)}" data-next-status="${toggleTarget}">${toggleLabel}</button>` +
            `<button type="button" class="btn btn-sm btn-danger" data-thread-delete="${escapeHtml(thread.id)}">Delete</button>` +
          `</div>` +
        `</div>` +
        `<div class="thread-body">${escapeHtml(thread.body)}</div>` +
      `</div>`
    );
  }

  function renderComposerCard(composer) {
    return (
      `<div class="composer-card" id="active-composer-card">` +
        `<div class="composer-top">` +
          `<span class="composer-title">Add review comment on ${escapeHtml(composer.filePath)}:${composer.line}` +
            (composer.symbolName ? ` (${escapeHtml(composer.symbolName)})` : "") +
          `</span>` +
          `<select id="composer-severity" class="composer-select" aria-label="Comment severity">` +
            `<option value="blocker">Blocker</option>` +
            `<option value="suggestion">Suggestion</option>` +
            `<option value="question">Question</option>` +
            `<option value="note">Note</option>` +
          `</select>` +
        `</div>` +
        `<textarea id="composer-body" class="composer-textarea" placeholder="Describe the concrete defect, caller risk, or requested change..."></textarea>` +
        `<div class="composer-footer">` +
          `<span class="composer-hint">Ctrl+Enter to submit &middot; Esc to cancel</span>` +
          `<div class="composer-buttons">` +
            `<button type="button" class="btn btn-sm" id="composer-cancel-btn">Cancel</button>` +
            `<button type="button" class="btn btn-sm btn-primary" id="composer-submit-btn">Save Thread</button>` +
          `</div>` +
        `</div>` +
      `</div>`
    );
  }

  function buildSplitRows(lines) {
    const rows = [];
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (line.kind === "ctx") {
        rows.push({ left: line, right: line });
        i += 1;
        continue;
      }

      const dels = [];
      const adds = [];
      while (i < lines.length && lines[i].kind === "del") {
        dels.push(lines[i]);
        i += 1;
      }
      while (i < lines.length && lines[i].kind === "add") {
        adds.push(lines[i]);
        i += 1;
      }

      const count = Math.max(dels.length, adds.length);
      for (let j = 0; j < count; j += 1) {
        rows.push({
          left: dels[j] || null,
          right: adds[j] || null,
        });
      }
    }
    return rows;
  }

  function coverageGutterAttrs(line) {
    if (!line || line.kind !== "add" || line.coverage_hits === null || line.coverage_hits === undefined) {
      return { cls: "", title: "" };
    }
    if (line.coverage_hits > 0) {
      return {
        cls: "cov-hit",
        title: `Executed by tests (${line.coverage_hits} hit${line.coverage_hits === 1 ? "" : "s"})`,
      };
    }
    return { cls: "cov-miss", title: "Uncovered added line (0 hits)" };
  }

  function renderHunkUnified(file, hunk, threadsByLine, renderedThreadLines) {
    const rows = [];
    const newLinesInHunk = new Set();
    for (const line of hunk.lines || []) {
      if (line.new_lineno !== null && line.new_lineno !== undefined) {
        newLinesInHunk.add(line.new_lineno);
      }
    }

    for (const line of hunk.lines || []) {
      const anchorLine = line.new_lineno !== null && line.new_lineno !== undefined ? line.new_lineno : line.old_lineno;
      const canAttachThread =
        anchorLine &&
        (line.kind !== "del" || !newLinesInHunk.has(anchorLine));
      const cov = coverageGutterAttrs(line);
      const sign = line.kind === "add" ? "+" : line.kind === "del" ? "-" : " ";
      const lineAnchorAttr = anchorLine ? `data-diff-line="${anchorLine}"` : "";

      rows.push(
        `<tr class="diff-row kind-${escapeHtml(line.kind)}" ${lineAnchorAttr}>` +
          `<td class="cov-cell ${cov.cls}" title="${escapeHtml(cov.title)}"></td>` +
          `<td class="lineno-cell" ${anchorLine ? `data-comment-line="${anchorLine}" data-hunk-fp="${escapeHtml(hunk.fingerprint)}" data-symbol="${escapeHtml(hunk.symbol_name || "")}"` : ""} title="Click to add comment">${line.old_lineno ?? ""}</td>` +
          `<td class="lineno-cell" ${anchorLine ? `data-comment-line="${anchorLine}" data-hunk-fp="${escapeHtml(hunk.fingerprint)}" data-symbol="${escapeHtml(hunk.symbol_name || "")}"` : ""} title="Click to add comment">${line.new_lineno ?? ""}</td>` +
          `<td class="action-cell">` +
            (anchorLine
              ? `<button type="button" class="add-comment-btn" data-comment-line="${anchorLine}" data-hunk-fp="${escapeHtml(hunk.fingerprint)}" data-symbol="${escapeHtml(hunk.symbol_name || "")}" title="Add review comment on line ${anchorLine}">+</button>`
              : "") +
          `</td>` +
          `<td class="sign-cell">${sign}</td>` +
          `<td class="code-cell">${renderClickableCode(line.content, file.language, file.path, anchorLine)}</td>` +
        `</tr>`
      );

      if (canAttachThread) {
        const matchedThreads =
          !renderedThreadLines.has(anchorLine) && threadsByLine.has(anchorLine)
            ? threadsByLine.get(anchorLine)
            : [];
        const showComposer =
          state.activeComposer &&
          state.activeComposer.filePath === file.path &&
          state.activeComposer.line === anchorLine &&
          state.activeComposer.hunkFingerprint === hunk.fingerprint;

        if (matchedThreads.length > 0 || showComposer) {
          if (matchedThreads.length > 0) {
            renderedThreadLines.add(anchorLine);
          }
          rows.push(
            `<tr class="thread-row"><td colspan="6"><div class="thread-stack">` +
              matchedThreads.map(renderThreadCard).join("") +
              (showComposer ? renderComposerCard(state.activeComposer) : "") +
            `</div></td></tr>`
          );
        }
      }
    }

    return (
      `<div class="diff-table-wrap"><table class="diff-table">` +
        `<colgroup>` +
          `<col class="col-cov"><col class="col-lineno"><col class="col-lineno"><col class="col-action"><col class="col-sign"><col>` +
        `</colgroup>` +
        `<tbody>${rows.join("")}</tbody>` +
      `</table></div>`
    );
  }

  function renderHunkSplit(file, hunk, threadsByLine, renderedThreadLines) {
    const pairs = buildSplitRows(hunk.lines || []);
    const rows = [];

    for (const pair of pairs) {
      const left = pair.left;
      const right = pair.right;

      const leftKindCls = left ? (left.kind === "del" ? "split-cell-del" : "") : "split-cell-empty";
      const rightKindCls = right ? (right.kind === "add" ? "split-cell-add" : "") : "split-cell-empty";
      const cov = coverageGutterAttrs(right);

      const rightLine = right && right.new_lineno !== null && right.new_lineno !== undefined ? right.new_lineno : null;
      const leftLine = left && left.old_lineno !== null && left.old_lineno !== undefined ? left.old_lineno : null;
      const anchorLine = rightLine !== null ? rightLine : leftLine;
      const lineAnchorAttr = anchorLine ? `data-diff-line="${anchorLine}"` : "";

      const leftSign = left ? (left.kind === "del" ? "-" : " ") : "";
      const rightSign = right ? (right.kind === "add" ? "+" : " ") : "";

      rows.push(
        `<tr class="diff-row" ${lineAnchorAttr}>` +
          `<td class="lineno-cell split-lineno ${leftKindCls}" ${leftLine ? `data-comment-line="${leftLine}" data-hunk-fp="${escapeHtml(hunk.fingerprint)}" data-symbol="${escapeHtml(hunk.symbol_name || "")}"` : ""}>${leftLine ?? ""}</td>` +
          `<td class="sign-cell ${leftKindCls}">${leftSign}</td>` +
          `<td class="code-cell split-code ${leftKindCls}">${left ? renderClickableCode(left.content, file.language, file.path, leftLine) : ""}</td>` +
          `<td class="cov-cell split-divider ${cov.cls}" title="${escapeHtml(cov.title)}"></td>` +
          `<td class="lineno-cell split-lineno ${rightKindCls}" ${anchorLine ? `data-comment-line="${anchorLine}" data-hunk-fp="${escapeHtml(hunk.fingerprint)}" data-symbol="${escapeHtml(hunk.symbol_name || "")}"` : ""} title="Click to add comment">${rightLine ?? ""}</td>` +
          `<td class="action-cell ${rightKindCls}">` +
            (anchorLine
              ? `<button type="button" class="add-comment-btn" data-comment-line="${anchorLine}" data-hunk-fp="${escapeHtml(hunk.fingerprint)}" data-symbol="${escapeHtml(hunk.symbol_name || "")}" title="Add review comment on line ${anchorLine}">+</button>`
              : "") +
          `</td>` +
          `<td class="sign-cell ${rightKindCls}">${rightSign}</td>` +
          `<td class="code-cell split-code ${rightKindCls}">${right ? renderClickableCode(right.content, file.language, file.path, rightLine) : ""}</td>` +
        `</tr>`
      );

      if (anchorLine) {
        const matchedThreads =
          !renderedThreadLines.has(anchorLine) && threadsByLine.has(anchorLine)
            ? threadsByLine.get(anchorLine)
            : [];
        const showComposer =
          state.activeComposer &&
          state.activeComposer.filePath === file.path &&
          state.activeComposer.line === anchorLine &&
          state.activeComposer.hunkFingerprint === hunk.fingerprint;

        if (matchedThreads.length > 0 || showComposer) {
          if (matchedThreads.length > 0) {
            renderedThreadLines.add(anchorLine);
          }
          rows.push(
            `<tr class="thread-row"><td colspan="8"><div class="thread-stack">` +
              matchedThreads.map(renderThreadCard).join("") +
              (showComposer ? renderComposerCard(state.activeComposer) : "") +
            `</div></td></tr>`
          );
        }
      }
    }

    return (
      `<div class="diff-table-wrap"><table class="diff-table diff-table-split">` +
        `<tbody>${rows.join("")}</tbody>` +
      `</table></div>`
    );
  }

  function renderDiffPane() {
    const a = state.analysis;
    if (!a) return;

    const file = getSelectedFile();
    if (!file) {
      const isClean = a.files.length === 0;
      const allHidden = !isClean && state.hiddenFiles.size > 0 && getOrderedFiles(true).length > 0;
      const msg = isClean
        ? "Working tree is clean against this base ref. Make edits or compare against a previous commit or branch."
        : allHidden
          ? "All files in this view have been ignored / marked reviewed."
          : "No files match the current filter or Round Delta selection.";
      const hasCommits =
        isClean &&
        state.repoRefs &&
        state.repoRefs.recent_commits &&
        state.repoRefs.recent_commits.length >= 2;
      const quickButtons = hasCommits
        ? `<div class="empty-actions">` +
            `<button type="button" class="btn btn-primary btn-sm" data-quick-base="HEAD~1">Review Last Commit (HEAD~1)</button>` +
            (state.repoRefs.recent_commits.length >= 4
              ? `<button type="button" class="btn btn-subtle btn-sm" data-quick-base="HEAD~3">Review Last 3 Commits (HEAD~3)</button>`
              : "") +
          `</div>`
        : allHidden
          ? `<div class="empty-actions">` +
              `<button type="button" class="btn btn-primary btn-sm" data-restore-all-hidden="1">Restore All Ignored Files</button>` +
            `</div>`
          : "";
      dom.diffContent.innerHTML =
        `<div class="empty-state"><h3>${allHidden ? "All Files Reviewed" : "No Diff Selected"}</h3><p>${escapeHtml(msg)}</p>${quickButtons}</div>`;
      return;
    }

    const pInfo = proofInfo(file.proof_status);
    const totalCov = file.covered_added_lines + file.uncovered_added_lines;
    const covLabel =
      totalCov > 0
        ? `${file.covered_added_lines}/${totalCov} added lines covered`
        : pInfo.label;

    const parts = [];

    const collapsedInFile = (file.hunks || []).filter((h) =>
      state.collapsedHunks.has(makeHunkKey(file.path, h))
    ).length;

    // File Header Card
    parts.push(
      `<div class="file-header-card">` +
        `<div class="file-header-top">` +
          `<div class="file-title-group">` +
            `<span class="file-full-path">${escapeHtml(file.path)}</span>` +
            `<span class="pill pill-mono">${escapeHtml(file.language)}</span>` +
            `<span class="pill">${escapeHtml(file.status)}</span>` +
            `<span class="pill ${pInfo.pill}"><span class="proof-dot-inline ${pInfo.dot}"></span>${escapeHtml(covLabel)}</span>` +
          `</div>` +
          `<div class="file-title-group">` +
            `<span class="pill pill-mono"><span class="diff-stat-add">+${file.additions}</span><span class="diff-stat-del">-${file.deletions}</span></span>` +
            `<span class="risk-badge ${riskClass(file.risk_score)}">Risk ${file.risk_score}</span>` +
            (collapsedInFile > 0
              ? `<button type="button" class="btn btn-sm btn-subtle" data-expand-file-hunks="${escapeHtml(file.path)}" title="Expand all collapsed diff blocks in this file">Expand ${collapsedInFile}</button>`
              : "") +
            (state.hiddenFiles.has(file.path)
              ? `<button type="button" class="btn btn-sm btn-subtle" data-unhide-file="${escapeHtml(file.path)}" title="Restore file to Story Order">Restore</button>`
              : `<button type="button" class="btn btn-sm btn-subtle" data-hide-file="${escapeHtml(file.path)}" title="Ignore / mark reviewed (hide from Story Order)">Ignore</button>`) +
          `</div>` +
        `</div>` +
        (file.reaching_tests && file.reaching_tests.length > 0
          ? `<div class="reaching-tests-row">` +
              `<span class="reaching-label">Reaching Tests:</span>` +
              file.reaching_tests.map((t) => `<span class="test-chip">${escapeHtml(t)}</span>`).join("") +
            `</div>`
          : "") +
      `</div>`
    );

    // File-Level Hazards Banner
    if (file.hazards && file.hazards.length > 0) {
      const sortedHazards = file.hazards.slice().sort((x, y) => {
        const rx = SEVERITY_RANK[x.severity] ?? 9;
        const ry = SEVERITY_RANK[y.severity] ?? 9;
        if (rx !== ry) return rx - ry;
        return x.line - y.line;
      });
      parts.push(`<div class="hazards-banner">`);
      for (const hz of sortedHazards) {
        parts.push(
          `<div class="hazard-card sev-${escapeHtml(hz.severity)}">` +
            `<div class="hazard-top">` +
              `<span class="sev-badge sev-badge-${escapeHtml(hz.severity)}">${escapeHtml(hz.severity)}</span>` +
              `<span class="pill pill-mono">${escapeHtml(hz.kind)}</span>` +
              `<span class="hazard-title">${escapeHtml(hz.title)}</span>` +
              `<button type="button" class="hazard-loc" data-jump-line="${hz.line}">${escapeHtml(hz.file_path)}:${hz.line}</button>` +
            `</div>` +
            `<div class="hazard-evidence">${escapeHtml(hz.evidence)}</div>` +
            (hz.suggestion ? `<div class="hazard-suggestion">Suggestion: ${escapeHtml(hz.suggestion)}</div>` : "") +
          `</div>`
        );
      }
      parts.push(`</div>`);
    }

    // Group file threads by line
    const fileThreads = getThreadsForFile(file.path);
    const threadsByLine = new Map();
    for (const thread of fileThreads) {
      if (!threadsByLine.has(thread.line)) {
        threadsByLine.set(thread.line, []);
      }
      threadsByLine.get(thread.line).push(thread);
    }
    const renderedThreadLines = new Set();

    // Render Hunks
    const hunkParts = [];
    for (const hunk of file.hunks || []) {
      const hunkKey = makeHunkKey(file.path, hunk);
      const isCollapsed = state.collapsedHunks.has(hunkKey);
      const hpInfo = proofInfo(hunk.proof_status);
      const hunkCovTotal = hunk.covered_lines + hunk.uncovered_lines;
      const hunkProofText =
        hunkCovTotal > 0
          ? `${hunk.covered_lines}/${hunkCovTotal} covered`
          : hpInfo.label;

      const tableHtml = isCollapsed
        ? ""
        : state.diffMode === "split"
          ? renderHunkSplit(file, hunk, threadsByLine, renderedThreadLines)
          : renderHunkUnified(file, hunk, threadsByLine, renderedThreadLines);

      hunkParts.push(
        `<div class="hunk-card ${isCollapsed ? "is-collapsed" : ""}">` +
          `<div class="hunk-header">` +
            `<div class="hunk-header-left">` +
              `<span class="hunk-range">@@ -${hunk.old_start},${hunk.old_count} +${hunk.new_start},${hunk.new_count} @@</span>` +
              (hunk.symbol_name ? `<span class="hunk-symbol">${escapeHtml(hunk.symbol_name)}</span>` : "") +
              (isCollapsed ? `<span class="hunk-collapsed-note">Collapsed</span>` : "") +
            `</div>` +
            `<div class="hunk-header-right">` +
              `<span class="pill ${hpInfo.pill}">${escapeHtml(hunkProofText)}</span>` +
              `<button type="button" class="hunk-collapse-btn" data-toggle-hunk="${escapeHtml(hunkKey)}" aria-expanded="${isCollapsed ? "false" : "true"}" title="${isCollapsed ? "Expand diff block" : "Collapse / ignore diff block"}">${isCollapsed ? "&#9656; Expand" : "&#9662; Hide"}</button>` +
            `</div>` +
          `</div>` +
          tableHtml +
        `</div>`
      );
    }

    // Unanchored file threads (lines outside displayed hunks)
    const unanchoredThreads = fileThreads.filter((t) => !renderedThreadLines.has(t.line));
    if (unanchoredThreads.length > 0) {
      parts.push(
        `<div class="file-threads-box">` +
          `<div class="file-threads-title">FILE REVIEW THREADS (OUTSIDE DISPLAYED HUNKS)</div>` +
          `<div class="thread-stack">${unanchoredThreads.map(renderThreadCard).join("")}</div>` +
        `</div>`
      );
    }

    if (hunkParts.length === 0) {
      parts.push(
        `<div class="empty-state"><p>No textual diff hunks available for this file (binary, empty, or pure rename).</p></div>`
      );
    } else {
      parts.push(hunkParts.join(""));
    }

    dom.diffContent.innerHTML = parts.join("");

    // Focus composer textarea if open
    if (state.activeComposer) {
      const textarea = document.getElementById("composer-body");
      if (textarea) {
        textarea.focus();
      }
    }
  }

  function renderInspector() {
    const a = state.analysis;
    if (!a) return;

    const selectedFile = getSelectedFile();
    dom.brScopeFile.classList.toggle("active", state.blastRadiusScope === "file");
    dom.brScopeAll.classList.toggle("active", state.blastRadiusScope === "all");

    // 1. Blast Radius
    let changes = [];
    if (state.blastRadiusScope === "file" && selectedFile) {
      changes = selectedFile.symbol_changes || [];
    } else {
      changes = (a.blast_radius && a.blast_radius.changes) || [];
    }

    if (changes.length === 0) {
      dom.blastRadiusBody.innerHTML =
        `<div class="inspector-empty">No AST symbol changes detected in ${state.blastRadiusScope === "file" ? "this file" : "this diff"}.</div>`;
    } else {
      dom.blastRadiusBody.innerHTML = changes
        .map((sc) => {
          const untouchedCallers = (sc.callers || []).filter((c) => !c.in_diff && !c.is_test);
          const testCallers = sc.test_callers || [];
          const hasSigDiff =
            (sc.old_signature && sc.old_signature !== sc.new_signature) ||
            (sc.change_type === "removed" && sc.old_signature);

          return (
            `<div class="symbol-card ${sc.unmodified_caller_count > 0 ? "has-untouched" : ""}">` +
              `<div class="symbol-card-head">` +
                `<span class="symbol-name">${escapeHtml(sc.name)}</span>` +
                `<span class="change-type-tag ct-${escapeHtml(sc.change_type)}">${escapeHtml(sc.change_type.replace("_", " "))}</span>` +
              `</div>` +
              `<div class="symbol-file-ref">${escapeHtml(sc.kind)} &middot; ${escapeHtml(sc.file_path)}:${sc.start_line}</div>` +
              (hasSigDiff
                ? `<div class="sig-diff">` +
                    (sc.old_signature ? `<div class="sig-old">- ${escapeHtml(sc.old_signature)}</div>` : "") +
                    (sc.new_signature ? `<div class="sig-new">+ ${escapeHtml(sc.new_signature)}</div>` : "") +
                  `</div>`
                : "") +
              (untouchedCallers.length > 0
                ? `<div class="caller-group-title danger">Untouched External Callers (${untouchedCallers.length})</div>` +
                  untouchedCallers
                    .map(
                      (c) =>
                        `<button type="button" class="caller-item" data-caller-path="${escapeHtml(c.file_path)}" data-caller-line="${c.line}" data-caller-enclosing="${escapeHtml(c.enclosing_symbol || "")}" data-caller-kind="untouched" data-changed-symbol="${escapeHtml(sc.name)}" title="Click to inspect surrounding code">` +
                          `<div class="caller-item-top">` +
                            `<span class="caller-loc">${escapeHtml(c.file_path)}:${c.line}</span>` +
                            `<span class="caller-inspect-hint">Inspect &rarr;</span>` +
                          `</div>` +
                          (c.enclosing_symbol ? `<div class="caller-enclosing">in ${escapeHtml(c.enclosing_symbol)}</div>` : "") +
                          (c.snippet ? `<div class="caller-snippet">${escapeHtml(c.snippet)}</div>` : "") +
                        `</button>`
                    )
                    .join("")
                : `<div class="caller-group-title">Untouched External Callers: 0</div>`) +
              (testCallers.length > 0
                ? `<div class="caller-group-title tests">Reaching Tests (${testCallers.length})</div>` +
                  testCallers
                    .map(
                      (tc) =>
                        `<button type="button" class="caller-item" data-caller-path="${escapeHtml(tc.file_path)}" data-caller-line="${tc.line}" data-caller-enclosing="${escapeHtml(tc.enclosing_symbol || "")}" data-caller-kind="test" data-changed-symbol="${escapeHtml(sc.name)}" title="Click to inspect test context">` +
                          `<div class="caller-item-top">` +
                            `<span class="caller-loc">${escapeHtml(tc.file_path)}:${tc.line}</span>` +
                            `<span class="caller-inspect-hint">Inspect &rarr;</span>` +
                          `</div>` +
                          (tc.enclosing_symbol ? `<div class="caller-enclosing">${escapeHtml(tc.enclosing_symbol)}</div>` : "") +
                        `</button>`
                    )
                    .join("")
                : "") +
            `</div>`
          );
        })
        .join("");
    }

    // 2. Proof Summary
    const proof = a.proof || {};
    const pct = proof.coverage_pct;
    const pctNum = pct !== null && pct !== undefined ? Math.max(0, Math.min(100, pct)) : 0;
    const pctText = pct !== null && pct !== undefined ? `${pct.toFixed(1)}%` : "N/A";

    dom.proofSummaryBody.innerHTML =
      `<div class="proof-kv"><span class="proof-k">Coverage Source</span><span class="proof-v">${escapeHtml(proof.coverage_source || "None detected")}</span></div>` +
      `<div class="proof-kv"><span class="proof-k">Diff Line Coverage</span><span class="proof-v">${escapeHtml(pctText)} (${proof.covered_added_lines || 0}/${proof.added_lines_total || 0})</span></div>` +
      `<div class="proof-bar-wrap"><div class="proof-bar-track"><div class="proof-bar-fill ${pct !== null && pct < 80 ? "low" : ""}" style="width:${pctNum}%"></div></div></div>` +
      `<div class="proof-kv"><span class="proof-k">Uncovered Additions</span><span class="proof-v">${proof.uncovered_added_lines || 0}</span></div>` +
      `<div class="proof-kv"><span class="proof-k">Statically Reached</span><span class="proof-v">${proof.statically_reached_symbols || 0} reached / ${proof.unreached_symbols || 0} unreached</span></div>` +
      `<div class="proof-kv"><span class="proof-k">Arch Rules Loaded</span><span class="proof-v">${a.arch_rules_loaded || 0}</span></div>` +
      (proof.last_verify_command
        ? `<div class="verify-box">` +
            `<span class="pill ${proof.last_verify_passed ? "pill-proven" : "sev-badge-critical"}">${proof.last_verify_passed ? "VERIFY PASSED" : "VERIFY FAILED"}</span>` +
            `<div class="verify-cmd">${escapeHtml(proof.last_verify_command)}</div>` +
          `</div>`
        : "");

    // 3. Review Rounds Timeline
    const rounds = (a.rounds || []).slice().reverse();
    if (rounds.length === 0) {
      dom.roundsTimelineBody.innerHTML = `<div class="inspector-empty">No review rounds recorded yet.</div>`;
    } else {
      dom.roundsTimelineBody.innerHTML = rounds
        .map((r) => {
          const isCurrent = r.round_number === a.current_round;
          const shortSha = (r.head_sha || "").slice(0, 7);
          const fileCount = r.file_hashes ? Object.keys(r.file_hashes).length : 0;
          return (
            `<div class="round-row ${isCurrent ? "current" : ""}">` +
              `<div class="round-main">` +
                `<div class="round-title">Round ${r.round_number} ${isCurrent ? "(current)" : ""}</div>` +
                `<div class="round-meta">${escapeHtml(shortSha)} &middot; ${fileCount} file(s) &middot; ${escapeHtml(formatTimestamp(r.created_at))}</div>` +
                (r.summary ? `<div class="round-summary">${escapeHtml(r.summary)}</div>` : "") +
              `</div>` +
              (!isCurrent
                ? `<button type="button" class="btn btn-sm" data-delta-round="${r.round_number}">Delta</button>`
                : "") +
            `</div>`
          );
        })
        .join("");
    }
  }

  function renderAll() {
    renderMissionBar();
    renderSidebar();
    renderDiffPane();
    renderInspector();
  }

  function activeBaseRefParam() {
    if (state.selectedBaseRef === null || state.selectedBaseRef === undefined) return "";
    return state.selectedBaseRef;
  }

  function appendBaseRefQuery(params) {
    const ref = activeBaseRefParam();
    if (ref && ref !== "HEAD") {
      params.set("base_ref", ref);
    }
    return params;
  }

  function syncBaseRefSelect(activeRef) {
    if (!dom.baseRefSelect) return;
    const refs = state.repoRefs;
    const options = [];
    const seen = new Set();

    const addOpt = (val, label) => {
      if (seen.has(val)) return;
      seen.add(val);
      options.push({ val, label });
    };

    addOpt("HEAD", "HEAD (working tree)");
    if (refs && refs.recent_commits && refs.recent_commits.length >= 2) {
      addOpt("HEAD~1", "HEAD~1 (last commit)");
    }
    if (refs && refs.recent_commits && refs.recent_commits.length >= 4) {
      addOpt("HEAD~3", "HEAD~3 (last 3 commits)");
    }
    if (refs && refs.branches) {
      for (const br of refs.branches) {
        if (br !== refs.current_branch) {
          addOpt(br, `branch: ${br}`);
        }
      }
    }
    if (refs && refs.recent_commits) {
      for (const c of refs.recent_commits.slice(1, 6)) {
        addOpt(c.sha, `${c.sha} ${c.subject.slice(0, 32)}`);
      }
    }
    if (activeRef && !seen.has(activeRef)) {
      addOpt(activeRef, activeRef);
    }

    const desired = activeRef || "HEAD";
    dom.baseRefSelect.innerHTML = options
      .map((o) => `<option value="${escapeHtml(o.val)}">${escapeHtml(o.label)}</option>`)
      .join("");
    dom.baseRefSelect.value = desired;
  }

  async function loadRepoRefs() {
    try {
      const refs = await apiFetch("/api/refs");
      state.repoRefs = refs;
      if (refs.default_base_ref && state.selectedBaseRef === null) {
        state.selectedBaseRef = refs.default_base_ref;
      }
      syncBaseRefSelect(state.analysis ? state.analysis.base_ref : state.selectedBaseRef || "HEAD");
    } catch (_err) {
      // Optional enhancement; keep current selector state
    }
  }

  async function switchBaseRef(nextRef) {
    state.selectedBaseRef = nextRef === "HEAD" ? "" : nextRef;
    state.selectedFilePath = null;
    state.deltaEnabled = false;
    state.deltaData = null;
    state.activeComposer = null;
    closeCallerDrawer();
    closeSymbolImpactDrawer();
    await loadAnalysis(true);
    showToast(`Comparing against ${nextRef || "HEAD"}`, "success");
  }

  async function loadAnalysis(recordRound) {
    if (state.loading) return;
    state.loading = true;
    dom.rescanBtn.disabled = true;

    try {
      const params = appendBaseRefQuery(
        new URLSearchParams({ record_round: recordRound ? "true" : "false" })
      );
      const data = await apiFetch(`/api/analysis?${params.toString()}`);
      state.analysis = data;
      loadHiddenFilesForRepo(data.repo_name);

      if (state.deltaEnabled && state.deltaRound) {
        const hasRound = (data.rounds || []).some((r) => r.round_number === state.deltaRound);
        if (hasRound && state.deltaRound < data.current_round) {
          const dParams = appendBaseRefQuery(new URLSearchParams());
          const dQs = dParams.toString() ? `?${dParams.toString()}` : "";
          state.deltaData = await apiFetch(`/api/rounds/${state.deltaRound}/delta${dQs}`);
        } else {
          state.deltaEnabled = false;
          state.deltaData = null;
        }
      }

      renderAll();
    } catch (err) {
      dom.diffContent.innerHTML =
        `<div class="empty-state"><h3>Analysis Failed</h3><p>${escapeHtml(err.message)}</p></div>`;
      showToast(err.message, "error");
    } finally {
      state.loading = false;
      dom.rescanBtn.disabled = false;
    }
  }

  async function activateDeltaForRound(roundNum) {
    try {
      const delta = await apiFetch(`/api/rounds/${roundNum}/delta`);
      state.deltaRound = roundNum;
      state.deltaData = delta;
      state.deltaEnabled = true;
      renderAll();
      showToast(`Filtered to files changed since Round ${roundNum}`, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function toggleDelta() {
    if (dom.deltaToggleBtn.disabled) {
      showToast("Make an edit and click Re-scan to record Round 2 for Round Delta.", "error");
      return;
    }
    if (state.deltaEnabled) {
      state.deltaEnabled = false;
      renderAll();
      return;
    }
    const targetRound = Number(dom.deltaRoundSelect.value || state.deltaRound);
    if (!targetRound) return;
    await activateDeltaForRound(targetRound);
  }

  async function submitActiveComposer() {
    if (!state.activeComposer) return;
    const bodyEl = document.getElementById("composer-body");
    const sevEl = document.getElementById("composer-severity");
    const submitBtn = document.getElementById("composer-submit-btn");
    if (!bodyEl || !sevEl) return;

    const body = bodyEl.value.trim();
    if (!body) {
      showToast("Enter a review comment before saving.", "error");
      bodyEl.focus();
      return;
    }

    if (submitBtn) submitBtn.disabled = true;
    try {
      const created = await apiFetch("/api/threads", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          file_path: state.activeComposer.filePath,
          line: state.activeComposer.line,
          body,
          severity: sevEl.value,
          symbol_name: state.activeComposer.symbolName || null,
          hunk_fingerprint: state.activeComposer.hunkFingerprint || "",
        }),
      });
      state.analysis.threads = [...(state.analysis.threads || []), created];
      state.activeComposer = null;
      renderAll();
      showToast("Review thread saved to .git/blastdiff/", "success");
    } catch (err) {
      showToast(err.message, "error");
      if (submitBtn) submitBtn.disabled = false;
    }
  }

  async function toggleThreadStatus(threadId, nextStatus) {
    try {
      await apiFetch(`/api/threads/${encodeURIComponent(threadId)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: nextStatus }),
      });
      state.analysis.threads = (state.analysis.threads || []).map((t) =>
        t.id === threadId ? { ...t, status: nextStatus } : t
      );
      renderAll();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function deleteThread(threadId) {
    try {
      await apiFetch(`/api/threads/${encodeURIComponent(threadId)}`, {
        method: "DELETE",
      });
      state.analysis.threads = (state.analysis.threads || []).filter((t) => t.id !== threadId);
      renderAll();
      showToast("Review thread deleted", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function fetchExportMarkdown(includeHazards) {
    const params = appendBaseRefQuery(
      new URLSearchParams({ include_hazards: includeHazards ? "true" : "false" })
    );
    const data = await apiFetch(`/api/export?${params.toString()}`);
    return data.markdown || "";
  }

  async function copyTextToClipboard(text) {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      await navigator.clipboard.writeText(text);
      return true;
    }
    return false;
  }

  async function openExportModal() {
    state.exportModalOpen = true;
    dom.exportModal.classList.remove("hidden");
    dom.exportMarkdownBox.value = "Generating Agent Repair Prompt...";
    try {
      const md = await fetchExportMarkdown(dom.exportIncludeHazards.checked);
      dom.exportMarkdownBox.value = md;
      dom.exportMarkdownBox.focus();
      dom.exportMarkdownBox.select();
    } catch (err) {
      dom.exportMarkdownBox.value = `Failed to export repair prompt: ${err.message}`;
    }
  }

  function closeExportModal() {
    state.exportModalOpen = false;
    dom.exportModal.classList.add("hidden");
  }

  function findDiffFileReview(filePath) {
    if (!state.analysis || !state.analysis.files) return null;
    return state.analysis.files.find((f) => f.path === filePath) || null;
  }

  function selectRelevantHunks(fileReview, targetLine, symbolHint) {
    const hunks = fileReview.hunks || [];
    if (hunks.length === 0) return [];
    // 1. Prefer hunks whose line span contains targetLine (or within +-6 lines)
    const byLine = hunks.filter((h) => {
      const start = Math.max(1, h.new_start - 6);
      const end = h.new_start + Math.max(1, h.new_count) + 6;
      return targetLine >= start && targetLine <= end;
    });
    if (byLine.length > 0) return byLine;
    // 2. Next prefer hunks matching symbolHint
    if (symbolHint) {
      const bare = symbolHint.split(".").pop();
      const bySym = hunks.filter(
        (h) => h.symbol_name && (h.symbol_name === symbolHint || h.symbol_name.endsWith("." + bare) || h.symbol_name === bare)
      );
      if (bySym.length > 0) return bySym;
    }
    // 3. Fallback: show all hunks of that changed file
    return hunks;
  }

  function renderCallerDrawerBody() {
    const ctx = state.callerDrawer;
    if (!ctx) return;

    const isTest = ctx.kind === "test";
    const isInDiff = ctx.kind === "in_diff" || ctx.kind === "upstream_changed";
    const targetCls = isTest || isInDiff ? "is-target-test" : "is-target-untouched";

    const diffFile = findDiffFileReview(ctx.path);
    const hasDiffHunks = Boolean(diffFile && diffFile.hunks && diffFile.hunks.length > 0);
    const showDiffOnly = ctx.viewMode === "diff" && hasDiffHunks;

    dom.callerViewToggle.classList.toggle("hidden", !hasDiffHunks);
    dom.callerModeDiff.classList.toggle("active", showDiffOnly);
    dom.callerModeContext.classList.toggle("active", !showDiffOnly);
    dom.callerExpandBtn.classList.toggle("hidden", showDiffOnly);
    dom.callerJumpWorkbenchBtn.classList.toggle("hidden", !hasDiffHunks);

    const matchingThreads = ((state.analysis && state.analysis.threads) || []).filter(
      (t) => t.file_path === ctx.path
    );
    const threadsHtml =
      matchingThreads.length > 0
        ? `<div class="caller-threads-section">` +
            `<div class="caller-threads-heading">Review Threads on ${escapeHtml(ctx.path)} (${matchingThreads.length})</div>` +
            `<div class="thread-stack">${matchingThreads.map(renderThreadCard).join("")}</div>` +
          `</div>`
        : "";

    if (showDiffOnly && diffFile) {
      const relevantHunks = selectRelevantHunks(diffFile, ctx.line, ctx.enclosingSymbol || ctx.changedSymbol);
      const hunkBlocks = relevantHunks.map((hunk) => {
        const rows = (hunk.lines || [])
          .map((dl) => {
            const lineno = dl.new_lineno !== null && dl.new_lineno !== undefined ? dl.new_lineno : dl.old_lineno;
            const isTarget = lineno === ctx.line && dl.kind !== "del";
            const sign = dl.kind === "add" ? "+" : dl.kind === "del" ? "-" : " ";
            const diffCls = dl.kind === "add" ? "diff-add" : dl.kind === "del" ? "diff-del" : "";
            const cov = coverageGutterAttrs(dl);
            return (
              `<tr class="caller-code-row ${diffCls} ${isTarget ? targetCls : ""}" ${isTarget ? 'data-caller-target-row="1"' : ""}>` +
                `<td class="caller-code-marker ${cov.cls}" title="${escapeHtml(cov.title)}"></td>` +
                `<td class="caller-code-lineno">${dl.old_lineno ?? ""}</td>` +
                `<td class="caller-code-lineno">${dl.new_lineno ?? ""}</td>` +
                `<td class="caller-code-sign">${sign}</td>` +
                `<td class="caller-code-content">${escapeHtml(dl.content)}</td>` +
              `</tr>`
            );
          })
          .join("");

        return (
          `<div class="hunk-card">` +
            `<div class="hunk-header">` +
              `<div class="hunk-header-left">` +
                `<span class="hunk-range">@@ -${hunk.old_start},${hunk.old_count} +${hunk.new_start},${hunk.new_count} @@</span>` +
                (hunk.symbol_name ? `<span class="hunk-symbol">${escapeHtml(hunk.symbol_name)}</span>` : "") +
              `</div>` +
              `<span class="pill pill-mono">+${diffFile.additions} / -${diffFile.deletions}</span>` +
            `</div>` +
            `<table class="caller-code-table"><tbody>${rows}</tbody></table>` +
          `</div>`
        );
      });

      const showingSubset = relevantHunks.length < diffFile.hunks.length;
      const note = showingSubset
        ? `Showing ${relevantHunks.length} of ${diffFile.hunks.length} diff hunk(s) near line ${ctx.line}. Switch to Full Context for surrounding unchanged lines.`
        : `Showing ${relevantHunks.length} diff hunk(s) changed in this branch.`;

      dom.callerDrawerBody.innerHTML =
        `<div class="drawer-diff-wrap">` +
          `<div class="drawer-diff-note">${escapeHtml(note)}</div>` +
          hunkBlocks.join("") +
        `</div>` +
        threadsHtml;

      const targetRow = dom.callerDrawerBody.querySelector('[data-caller-target-row="1"]');
      if (targetRow && typeof targetRow.scrollIntoView === "function") {
        targetRow.scrollIntoView({ block: "center" });
      }
      return;
    }

    if (!ctx.data) {
      dom.callerDrawerBody.innerHTML = `<div class="empty-state">Loading file context...</div>`;
      return;
    }

    const data = ctx.data;
    const codeRows = (data.lines || [])
      .map((item) => {
        const isTarget = item.lineno === data.target_line;
        return (
          `<tr class="caller-code-row ${isTarget ? targetCls : ""}" ${isTarget ? 'data-caller-target-row="1"' : ""}>` +
            `<td class="caller-code-marker"></td>` +
            `<td class="caller-code-lineno">${item.lineno}</td>` +
            `<td class="caller-code-content">${escapeHtml(item.content)}</td>` +
          `</tr>`
        );
      })
      .join("");

    dom.callerDrawerBody.innerHTML =
      `<table class="caller-code-table"><tbody>${codeRows}</tbody></table>` + threadsHtml;

    const targetRow = dom.callerDrawerBody.querySelector('[data-caller-target-row="1"]');
    if (targetRow && typeof targetRow.scrollIntoView === "function") {
      targetRow.scrollIntoView({ block: "center" });
    }
  }

  async function openCallerDrawer(opts) {
    const radius = opts.radius || 18;
    const diffFile = findDiffFileReview(opts.path);
    const hasDiffHunks = Boolean(diffFile && diffFile.hunks && diffFile.hunks.length > 0);
    const defaultViewMode =
      opts.viewMode || (opts.preferDiff && hasDiffHunks ? "diff" : "context");

    state.callerDrawer = {
      path: opts.path,
      line: opts.line,
      enclosingSymbol: opts.enclosingSymbol || "",
      kind: opts.kind || "untouched",
      changedSymbol: opts.changedSymbol || "",
      preferDiff: Boolean(opts.preferDiff),
      viewMode: defaultViewMode,
      radius,
      data: null,
    };

    const badgeMap = {
      untouched: { text: "UNTOUCHED CALLER", cls: "sev-badge sev-badge-critical" },
      test: { text: "REACHING TEST", cls: "sev-badge pill-reached" },
      in_diff: { text: "CHANGED IN DIFF", cls: "sev-badge pill-proven" },
      upstream_changed: { text: "UPSTREAM CHANGED", cls: "sev-badge sev-badge-medium" },
    };
    const badge = badgeMap[state.callerDrawer.kind] || badgeMap.untouched;
    dom.callerDrawerKind.textContent = badge.text;
    dom.callerDrawerKind.className = badge.cls;
    dom.callerDrawerTitle.textContent = `${opts.path}:${opts.line}`;
    dom.callerDrawerSubtitle.textContent = state.callerDrawer.changedSymbol
      ? `Related to '${state.callerDrawer.changedSymbol}'${opts.enclosingSymbol ? ` inside ${opts.enclosingSymbol}` : ""}`
      : opts.enclosingSymbol
        ? `Inside ${opts.enclosingSymbol}`
        : "";

    if (opts.enclosingSymbol) {
      dom.callerDrawerSymbol.textContent = opts.enclosingSymbol;
      dom.callerDrawerSymbol.classList.remove("hidden");
    } else {
      dom.callerDrawerSymbol.classList.add("hidden");
    }

    if (diffFile) {
      dom.callerDrawerLang.textContent = diffFile.language || "text";
    }

    dom.callerComposerWrap.classList.add("hidden");
    dom.callerComposerBody.value = "";
    dom.callerDrawerBackdrop.classList.remove("hidden");

    // If Diff Only mode is active, render immediately with zero wait!
    if (defaultViewMode === "diff" && hasDiffHunks) {
      renderCallerDrawerBody();
    } else {
      dom.callerDrawerBody.innerHTML = `<div class="empty-state">Loading caller context...</div>`;
    }

    try {
      const qs = new URLSearchParams({
        path: opts.path,
        line: String(opts.line),
        radius: String(radius),
      });
      const data = await apiFetch(`/api/file-context?${qs.toString()}`);
      if (!state.callerDrawer || state.callerDrawer.path !== opts.path) return;
      state.callerDrawer.data = data;
      dom.callerDrawerLang.textContent = data.language || "text";
      dom.callerExpandBtn.textContent =
        data.start_line === 1 && data.end_line >= data.total_lines
          ? `Full File (${data.total_lines} lines)`
          : `Expand Context (L${data.start_line}-${data.end_line} / ${data.total_lines})`;
      dom.callerExpandBtn.disabled = data.start_line === 1 && data.end_line >= data.total_lines;
      dom.callerVscodeLink.href = `vscode://file/${encodeURI(data.abs_path)}:${data.target_line}`;
      if (state.callerDrawer.viewMode === "context") {
        renderCallerDrawerBody();
      }
    } catch (err) {
      if (state.callerDrawer && state.callerDrawer.viewMode === "context") {
        dom.callerDrawerBody.innerHTML = `<div class="empty-state"><h3>Could not load caller context</h3><p>${escapeHtml(err.message)}</p></div>`;
        showToast(err.message, "error");
      }
    }
  }

  function closeCallerDrawer() {
    state.callerDrawer = null;
    dom.callerComposerWrap.classList.add("hidden");
    dom.callerDrawerBackdrop.classList.add("hidden");
  }

  function renderSymbolOccButton(occ, kindLabel, symbolName, preferDiff) {
    const useDiff = Boolean(preferDiff || occ.in_diff);
    const hintText = useDiff ? "Inspect diff &rarr;" : "Inspect &rarr;";
    return (
      `<button type="button" class="caller-item" data-symbol-preview-path="${escapeHtml(occ.file_path)}" data-symbol-preview-line="${occ.line}" data-symbol-preview-enclosing="${escapeHtml(occ.enclosing_symbol || "")}" data-symbol-preview-kind="${escapeHtml(kindLabel)}" data-symbol-preview-name="${escapeHtml(symbolName)}" data-symbol-prefer-diff="${useDiff ? "1" : "0"}" title="Click to inspect ${useDiff ? "diff hunks" : "surrounding code"}">` +
        `<div class="caller-item-top">` +
          `<span class="caller-loc">${escapeHtml(occ.file_path)}:${occ.line}</span>` +
          `<span class="caller-inspect-hint">${hintText}</span>` +
        `</div>` +
        `<div class="impact-meta-row">` +
          `<span class="role-pill">${escapeHtml(occ.role)}</span>` +
          (occ.line_in_diff ? `<span class="changed-in-diff-pill">Modified line</span>` : "") +
          (occ.enclosing_symbol ? `<span class="caller-enclosing">in ${escapeHtml(occ.enclosing_symbol)}</span>` : "") +
        `</div>` +
        (occ.snippet ? `<div class="caller-snippet">${escapeHtml(occ.snippet)}</div>` : "") +
      `</button>`
    );
  }

  function renderUpstreamItemButton(dep) {
    const previewPath = dep.target_file || dep.file_path;
    const previewLine = dep.target_line || dep.line;
    const locText = dep.target_file
      ? `${dep.target_file}:${dep.target_line || 1}`
      : `${dep.file_path}:${dep.line}`;
    const useDiff = Boolean(dep.changed_in_diff);
    const kindLabel = useDiff ? "upstream_changed" : "test";

    return (
      `<button type="button" class="caller-item" data-symbol-preview-path="${escapeHtml(previewPath)}" data-symbol-preview-line="${previewLine}" data-symbol-preview-enclosing="${escapeHtml(dep.name)}" data-symbol-preview-kind="${kindLabel}" data-symbol-preview-name="${escapeHtml(dep.name)}" data-symbol-prefer-diff="${useDiff ? "1" : "0"}" title="Click to inspect upstream ${useDiff ? "diff hunks" : "code"}">` +
        `<div class="caller-item-top">` +
          `<span class="caller-loc">${escapeHtml(dep.name)}</span>` +
          `<span class="caller-inspect-hint">${useDiff ? "Diff: " : ""}${escapeHtml(locText)} &rarr;</span>` +
        `</div>` +
        `<div class="impact-meta-row">` +
          `<span class="role-pill">${escapeHtml(dep.kind)}</span>` +
          (dep.changed_in_diff ? `<span class="changed-in-diff-pill">Changed in diff</span>` : "") +
          `<span class="caller-enclosing">at ${escapeHtml(dep.file_path)}:${dep.line}</span>` +
        `</div>` +
        (dep.snippet ? `<div class="caller-snippet">${escapeHtml(dep.snippet)}</div>` : "") +
      `</button>`
    );
  }

  function renderSymbolDrawerContent(report) {
    dom.symbolDrawerKind.textContent = report.inferred_kind || "symbol";
    dom.symbolDrawerScope.textContent = report.scope === "local" ? "local scope" : "repository scope";
    dom.symbolDrawerMs.textContent = `${report.analysis_ms ?? 0} ms`;
    dom.symbolDrawerTitle.textContent = report.symbol;
    dom.symbolDrawerSubtitle.textContent =
      `Clicked at ${report.source_file}:${report.source_line}` +
      (report.enclosing_symbol ? ` inside ${report.enclosing_symbol}` : "");

    const untouchedCount = (report.downstream_untouched || []).length;
    const inDiffCount = (report.downstream_in_diff || []).length;
    const testCount = (report.downstream_tests || []).length;
    const upstreamCount = (report.upstream || []).length;
    const upstreamChanged = report.upstream_changed_in_diff_count || 0;
    const isVarOrAttr =
      report.inferred_kind === "variable" || report.inferred_kind === "attribute";
    const usedByPrefix = isVarOrAttr ? "Read / Used By" : "Called By";

    const activeFilter = (state.symbolDrawer && state.symbolDrawer.activeFilter) || null;
    const filterPill = (key, label, valueText, extraCls) =>
      `<button type="button" class="kpi-pill kpi-filter-btn ${extraCls || ""} ${activeFilter === key ? "is-filter-active" : ""}" data-impact-filter="${key}" aria-pressed="${activeFilter === key ? "true" : "false"}" title="Click to show only ${escapeHtml(label)} (click again to show all)">` +
        `<span class="kpi-label">${label}</span>` +
        `<span class="kpi-value">${valueText}</span>` +
      `</button>`;

    dom.symbolDrawerKpis.innerHTML =
      filterPill("untouched", isVarOrAttr ? "Untouched Reads" : "Untouched Callers", String(untouchedCount), untouchedCount > 0 ? "kpi-danger" : "") +
      filterPill("in_diff", "In This Diff", String(inDiffCount), inDiffCount > 0 ? "kpi-ok" : "") +
      filterPill("tests", "Tests", String(testCount), "") +
      filterPill(
        "upstream",
        isVarOrAttr ? "Writes" : "Calls / Deps",
        `${upstreamCount}${upstreamChanged > 0 ? ` (${upstreamChanged} changed)` : ""}`,
        upstreamChanged > 0 ? "kpi-warn" : ""
      );

    const sections = [];

    // 1. Definitions (shown when no category filter is active)
    const defs = report.definitions || [];
    if (!activeFilter && defs.length > 0) {
      sections.push(
        `<div class="impact-section">` +
          `<div class="impact-section-head"><span class="impact-section-title">Definitions (${defs.length})</span></div>` +
          defs.map((d) => renderSymbolOccButton(d, "test", report.symbol)).join("") +
        `</div>`
      );
    }

    // 2. Called By / Read By: Untouched External (highest risk)
    if (!activeFilter || activeFilter === "untouched") {
      sections.push(
        `<div class="impact-section">` +
          `<div class="impact-section-head">` +
            `<span class="impact-section-title danger">${usedByPrefix} &middot; Untouched External (${untouchedCount})</span>` +
            `<span class="caller-enclosing">Affected if this changes</span>` +
          `</div>` +
          (untouchedCount > 0
            ? report.downstream_untouched.map((o) => renderSymbolOccButton(o, "untouched", report.symbol)).join("")
            : `<div class="inspector-empty">No untouched external references outside this diff.</div>`) +
        `</div>`
      );
    }

    // 3. Called By / Read By: Updated / Referenced in This Diff
    if ((!activeFilter && inDiffCount > 0) || activeFilter === "in_diff") {
      sections.push(
        `<div class="impact-section">` +
          `<div class="impact-section-head">` +
            `<span class="impact-section-title proven">${usedByPrefix} &middot; In This Diff (${inDiffCount})</span>` +
          `</div>` +
          (inDiffCount > 0
            ? report.downstream_in_diff.map((o) => renderSymbolOccButton(o, "in_diff", report.symbol, true)).join("")
            : `<div class="inspector-empty">No references in modified files of this diff.</div>`) +
        `</div>`
      );
    }

    // 4. Called By / Read By: Reaching Tests
    if ((!activeFilter && testCount > 0) || activeFilter === "tests") {
      sections.push(
        `<div class="impact-section">` +
          `<div class="impact-section-head">` +
            `<span class="impact-section-title tests">${usedByPrefix} &middot; Tests (${testCount})</span>` +
          `</div>` +
          (testCount > 0
            ? report.downstream_tests.map((o) => renderSymbolOccButton(o, "test", report.symbol, o.in_diff)).join("")
            : `<div class="inspector-empty">No test references found for this symbol.</div>`) +
        `</div>`
      );
    }

    // 5. Calls / Depends On (or Written / Assigned At for variables)
    const upstreamLabel = isVarOrAttr
      ? `Written / Assigned At (${upstreamCount})`
      : `Calls / Depends On (${upstreamCount})`;
    const upstreamHint = isVarOrAttr ? "Sets this value" : "Affects this if changed";

    if (!activeFilter || activeFilter === "upstream") {
      sections.push(
        `<div class="impact-section">` +
          `<div class="impact-section-head">` +
            `<span class="impact-section-title upstream">${upstreamLabel}</span>` +
            `<span class="caller-enclosing">${upstreamHint}</span>` +
          `</div>` +
          (upstreamCount > 0
            ? report.upstream.map(renderUpstreamItemButton).join("")
            : `<div class="inspector-empty">No direct repo dependencies or write sites found.</div>`) +
        `</div>`
      );
    }

    dom.symbolDrawerBody.innerHTML = sections.join("");
  }

  async function openSymbolImpactDrawer(filePath, line, symbol) {
    state.symbolDrawer = { filePath, line, symbol, report: null, activeFilter: null };
    dom.symbolDrawerTitle.textContent = symbol;
    dom.symbolDrawerSubtitle.textContent = `Tracing upstream & downstream impact from ${filePath}:${line}...`;
    dom.symbolDrawerKind.textContent = "analyzing";
    dom.symbolDrawerScope.textContent = "...";
    dom.symbolDrawerMs.textContent = "-- ms";
    dom.symbolDrawerKpis.innerHTML = "";
    dom.symbolDrawerBody.innerHTML = `<div class="empty-state">Tracing AST references across repository...</div>`;
    dom.symbolDrawerBackdrop.classList.remove("hidden");

    try {
      const qs = appendBaseRefQuery(
        new URLSearchParams({
          path: filePath,
          line: String(line),
          symbol,
        })
      );
      const report = await apiFetch(`/api/symbol-impact?${qs.toString()}`);
      if (!state.symbolDrawer || state.symbolDrawer.symbol !== symbol) return;
      state.symbolDrawer.report = report;
      renderSymbolDrawerContent(report);
    } catch (err) {
      dom.symbolDrawerBody.innerHTML = `<div class="empty-state"><h3>Symbol impact failed</h3><p>${escapeHtml(err.message)}</p></div>`;
      showToast(err.message, "error");
    }
  }

  function closeSymbolImpactDrawer() {
    state.symbolDrawer = null;
    dom.symbolDrawerBackdrop.classList.add("hidden");
  }

  async function submitCallerComment() {
    if (!state.callerDrawer) return;
    const body = dom.callerComposerBody.value.trim();
    if (!body) {
      showToast("Enter a comment before saving.", "error");
      dom.callerComposerBody.focus();
      return;
    }
    dom.callerComposerSubmit.disabled = true;
    try {
      const created = await apiFetch("/api/threads", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          file_path: state.callerDrawer.path,
          line: state.callerDrawer.line,
          body,
          severity: dom.callerComposerSeverity.value,
          symbol_name: state.callerDrawer.enclosingSymbol || state.callerDrawer.changedSymbol || null,
          hunk_fingerprint: "",
        }),
      });
      state.analysis.threads = [...(state.analysis.threads || []), created];
      dom.callerComposerBody.value = "";
      dom.callerComposerWrap.classList.add("hidden");
      renderAll();
      renderCallerDrawerBody();
      showToast(`Review thread saved on ${state.callerDrawer.path}:${state.callerDrawer.line}`, "success");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      dom.callerComposerSubmit.disabled = false;
    }
  }

  async function copyRepairPromptQuick() {
    try {
      const md = await fetchExportMarkdown(dom.exportIncludeHazards.checked);
      const copied = await copyTextToClipboard(md).catch(() => false);
      if (copied) {
        showToast("Agent Repair Prompt copied to clipboard", "success", "Preview", openExportModal);
      } else {
        dom.exportMarkdownBox.value = md;
        state.exportModalOpen = true;
        dom.exportModal.classList.remove("hidden");
        dom.exportMarkdownBox.focus();
        dom.exportMarkdownBox.select();
        showToast("Clipboard blocked by browser; prompt opened for manual copy.", "error");
      }
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function navigateFile(delta) {
    const files = getOrderedFiles();
    if (files.length === 0) return;
    const currentIdx = files.findIndex((f) => f.path === state.selectedFilePath);
    const nextIdx =
      currentIdx === -1
        ? 0
        : (currentIdx + delta + files.length) % files.length;
    state.selectedFilePath = files[nextIdx].path;
    state.activeComposer = null;
    renderAll();
    dom.diffPane.scrollTop = 0;

    const activeEl = dom.storyList.querySelector(".file-item.active");
    if (activeEl && typeof activeEl.scrollIntoView === "function") {
      activeEl.scrollIntoView({ block: "nearest" });
    }
  }

  function jumpToDiffLine(lineNum) {
    const row = dom.diffContent.querySelector(`tr[data-diff-line="${lineNum}"]`);
    if (!row) {
      showToast(`Line ${lineNum} is outside the displayed diff hunks.`, "error");
      return;
    }
    row.scrollIntoView({ behavior: "smooth", block: "center" });
    row.classList.add("line-flash");
    window.setTimeout(() => row.classList.remove("line-flash"), 1600);
  }

  function bindEvents() {
    // Sidebar file selection & ignore/restore actions
    dom.storyList.addEventListener("click", (evt) => {
      const hideBtn = evt.target.closest("[data-hide-file]");
      if (hideBtn) {
        evt.stopPropagation();
        hideFile(hideBtn.getAttribute("data-hide-file"));
        return;
      }
      const unhideBtn = evt.target.closest("[data-unhide-file]");
      if (unhideBtn) {
        evt.stopPropagation();
        unhideFile(unhideBtn.getAttribute("data-unhide-file"));
        return;
      }
      if (evt.target.closest("[data-restore-all-hidden]")) {
        evt.stopPropagation();
        restoreAllHiddenFiles();
        return;
      }
      if (evt.target.closest("[data-toggle-hidden-section]")) {
        evt.stopPropagation();
        state.showHiddenSection = !state.showHiddenSection;
        renderSidebar();
        return;
      }
      const item = evt.target.closest(".file-item");
      if (!item) return;
      const path = item.getAttribute("data-file-path");
      if (!path) return;
      state.selectedFilePath = path;
      state.activeComposer = null;
      renderAll();
      dom.diffPane.scrollTop = 0;
    });

    dom.fileFilterInput.addEventListener("input", (evt) => {
      state.fileFilter = evt.target.value || "";
      renderSidebar();
      renderDiffPane();
      renderInspector();
    });

    // Top bar controls
    if (dom.baseRefSelect) {
      dom.baseRefSelect.addEventListener("change", () => {
        switchBaseRef(dom.baseRefSelect.value);
      });
    }

    dom.modeUnifiedBtn.addEventListener("click", () => {
      state.diffMode = "unified";
      renderMissionBar();
      renderDiffPane();
    });

    dom.modeSplitBtn.addEventListener("click", () => {
      state.diffMode = "split";
      renderMissionBar();
      renderDiffPane();
    });

    dom.deltaToggleBtn.addEventListener("click", toggleDelta);
    dom.deltaRoundSelect.addEventListener("change", () => {
      const roundNum = Number(dom.deltaRoundSelect.value);
      if (roundNum) {
        activateDeltaForRound(roundNum);
      }
    });

    dom.rescanBtn.addEventListener("click", () => {
      loadAnalysis(true).then(() => {
        showToast("Repository re-scanned", "success");
      });
    });

    dom.exportCopyBtn.addEventListener("click", copyRepairPromptQuick);
    dom.exportPreviewBtn.addEventListener("click", openExportModal);

    // Inspector scope & round delta buttons
    dom.brScopeFile.addEventListener("click", () => {
      state.blastRadiusScope = "file";
      renderInspector();
    });

    dom.brScopeAll.addEventListener("click", () => {
      state.blastRadiusScope = "all";
      renderInspector();
    });

    dom.roundsTimelineBody.addEventListener("click", (evt) => {
      const btn = evt.target.closest("[data-delta-round]");
      if (!btn) return;
      const roundNum = Number(btn.getAttribute("data-delta-round"));
      if (roundNum) activateDeltaForRound(roundNum);
    });

    // Clickable Blast Radius callers & reaching tests
    dom.blastRadiusBody.addEventListener("click", (evt) => {
      const callerBtn = evt.target.closest("[data-caller-path]");
      if (!callerBtn) return;
      const path = callerBtn.getAttribute("data-caller-path");
      const line = Number(callerBtn.getAttribute("data-caller-line") || "1");
      const enclosingSymbol = callerBtn.getAttribute("data-caller-enclosing") || "";
      const kind = callerBtn.getAttribute("data-caller-kind") || "untouched";
      const changedSymbol = callerBtn.getAttribute("data-changed-symbol") || "";
      if (path) {
        openCallerDrawer({ path, line, enclosingSymbol, kind, changedSymbol, radius: 18 });
      }
    });

    // Caller Context Preview Drawer controls
    dom.callerDrawerClose.addEventListener("click", closeCallerDrawer);
    dom.callerDrawerBackdrop.addEventListener("click", (evt) => {
      if (evt.target === dom.callerDrawerBackdrop) closeCallerDrawer();
    });

    dom.callerExpandBtn.addEventListener("click", () => {
      if (!state.callerDrawer) return;
      const nextRadius = Math.min(100, (state.callerDrawer.radius || 18) + 35);
      openCallerDrawer({ ...state.callerDrawer, viewMode: "context", radius: nextRadius });
    });

    dom.callerModeDiff.addEventListener("click", () => {
      if (!state.callerDrawer) return;
      state.callerDrawer.viewMode = "diff";
      renderCallerDrawerBody();
    });

    dom.callerModeContext.addEventListener("click", () => {
      if (!state.callerDrawer) return;
      state.callerDrawer.viewMode = "context";
      renderCallerDrawerBody();
    });

    dom.callerJumpWorkbenchBtn.addEventListener("click", () => {
      if (!state.callerDrawer) return;
      const targetPath = state.callerDrawer.path;
      const targetLine = state.callerDrawer.line;
      closeCallerDrawer();
      closeSymbolImpactDrawer();
      state.selectedFilePath = targetPath;
      state.activeComposer = null;
      renderAll();
      window.setTimeout(() => jumpToDiffLine(targetLine), 30);
    });

    dom.callerCommentToggleBtn.addEventListener("click", () => {
      if (!state.callerDrawer) return;
      const isHidden = dom.callerComposerWrap.classList.contains("hidden");
      dom.callerComposerWrap.classList.toggle("hidden", !isHidden);
      if (isHidden) {
        dom.callerComposerTitle.textContent = `Comment on ${state.callerDrawer.path}:${state.callerDrawer.line}`;
        dom.callerComposerBody.focus();
      }
    });

    dom.callerComposerCancel.addEventListener("click", () => {
      dom.callerComposerWrap.classList.add("hidden");
    });

    dom.callerComposerSubmit.addEventListener("click", submitCallerComment);
    dom.callerComposerBody.addEventListener("keydown", (evt) => {
      if ((evt.ctrlKey || evt.metaKey) && evt.key === "Enter") {
        evt.preventDefault();
        submitCallerComment();
      }
    });

    dom.callerDrawerBody.addEventListener("click", (evt) => {
      const toggleBtn = evt.target.closest("[data-thread-toggle]");
      if (toggleBtn) {
        const id = toggleBtn.getAttribute("data-thread-toggle");
        const nextStatus = toggleBtn.getAttribute("data-next-status");
        if (id && nextStatus) {
          toggleThreadStatus(id, nextStatus).then(renderCallerDrawerBody);
        }
        return;
      }
      const deleteBtn = evt.target.closest("[data-thread-delete]");
      if (deleteBtn) {
        const id = deleteBtn.getAttribute("data-thread-delete");
        if (id) {
          deleteThread(id).then(renderCallerDrawerBody);
        }
      }
    });

    // Diff pane delegated actions (ignore/restore, hunk collapse, comments, thread resolve/delete, hazard jump, symbol impact)
    dom.diffContent.addEventListener("click", (evt) => {
      const hunkToggleBtn = evt.target.closest("[data-toggle-hunk]");
      if (hunkToggleBtn) {
        toggleHunkCollapsed(hunkToggleBtn.getAttribute("data-toggle-hunk"));
        return;
      }
      const expandAllHunksBtn = evt.target.closest("[data-expand-file-hunks]");
      if (expandAllHunksBtn) {
        expandAllHunksForFile(expandAllHunksBtn.getAttribute("data-expand-file-hunks"));
        return;
      }
      const hideBtn = evt.target.closest("[data-hide-file]");
      if (hideBtn) {
        hideFile(hideBtn.getAttribute("data-hide-file"));
        return;
      }
      const unhideBtn = evt.target.closest("[data-unhide-file]");
      if (unhideBtn) {
        unhideFile(unhideBtn.getAttribute("data-unhide-file"));
        return;
      }
      if (evt.target.closest("[data-restore-all-hidden]")) {
        restoreAllHiddenFiles();
        return;
      }

      const quickBaseBtn = evt.target.closest("[data-quick-base]");
      if (quickBaseBtn) {
        const ref = quickBaseBtn.getAttribute("data-quick-base");
        if (ref) switchBaseRef(ref);
        return;
      }

      const identEl = evt.target.closest(".code-ident");
      if (identEl) {
        const selection = window.getSelection ? String(window.getSelection()) : "";
        if (!selection) {
          const symbol = identEl.getAttribute("data-ident");
          const filePath = identEl.getAttribute("data-ident-file");
          const line = Number(identEl.getAttribute("data-ident-line") || "1");
          if (symbol && filePath) {
            openSymbolImpactDrawer(filePath, line, symbol);
          }
        }
        return;
      }

      const jumpBtn = evt.target.closest("[data-jump-line]");
      if (jumpBtn) {
        const line = Number(jumpBtn.getAttribute("data-jump-line"));
        if (line) jumpToDiffLine(line);
        return;
      }

      const commentTarget = evt.target.closest("[data-comment-line]");
      if (commentTarget) {
        const file = getSelectedFile();
        if (!file) return;
        const line = Number(commentTarget.getAttribute("data-comment-line"));
        const hunkFp = commentTarget.getAttribute("data-hunk-fp") || "";
        const symbol = commentTarget.getAttribute("data-symbol") || null;
        if (line) {
          state.activeComposer = {
            filePath: file.path,
            line,
            hunkFingerprint: hunkFp,
            symbolName: symbol,
          };
          renderDiffPane();
        }
        return;
      }

      if (evt.target.id === "composer-cancel-btn") {
        state.activeComposer = null;
        renderDiffPane();
        return;
      }

      if (evt.target.id === "composer-submit-btn") {
        submitActiveComposer();
        return;
      }

      const toggleBtn = evt.target.closest("[data-thread-toggle]");
      if (toggleBtn) {
        const id = toggleBtn.getAttribute("data-thread-toggle");
        const nextStatus = toggleBtn.getAttribute("data-next-status");
        if (id && nextStatus) toggleThreadStatus(id, nextStatus);
        return;
      }

      const deleteBtn = evt.target.closest("[data-thread-delete]");
      if (deleteBtn) {
        const id = deleteBtn.getAttribute("data-thread-delete");
        if (id) deleteThread(id);
      }
    });

    dom.diffContent.addEventListener("keydown", (evt) => {
      if (evt.target && evt.target.id === "composer-body") {
        if ((evt.ctrlKey || evt.metaKey) && evt.key === "Enter") {
          evt.preventDefault();
          submitActiveComposer();
        } else if (evt.key === "Escape") {
          evt.preventDefault();
          state.activeComposer = null;
          renderDiffPane();
        }
      }
    });

    // Symbol Impact Drawer controls
    dom.symbolDrawerClose.addEventListener("click", closeSymbolImpactDrawer);
    dom.symbolDrawerBackdrop.addEventListener("click", (evt) => {
      if (evt.target === dom.symbolDrawerBackdrop) closeSymbolImpactDrawer();
    });
    dom.symbolDrawerKpis.addEventListener("click", (evt) => {
      const filterBtn = evt.target.closest("[data-impact-filter]");
      if (!filterBtn || !state.symbolDrawer || !state.symbolDrawer.report) return;
      const key = filterBtn.getAttribute("data-impact-filter");
      state.symbolDrawer.activeFilter = state.symbolDrawer.activeFilter === key ? null : key;
      renderSymbolDrawerContent(state.symbolDrawer.report);
    });
    dom.symbolDrawerBody.addEventListener("click", (evt) => {
      const previewBtn = evt.target.closest("[data-symbol-preview-path]");
      if (!previewBtn) return;
      const path = previewBtn.getAttribute("data-symbol-preview-path");
      const line = Number(previewBtn.getAttribute("data-symbol-preview-line") || "1");
      const enclosingSymbol = previewBtn.getAttribute("data-symbol-preview-enclosing") || "";
      const kind = previewBtn.getAttribute("data-symbol-preview-kind") || "untouched";
      const changedSymbol = previewBtn.getAttribute("data-symbol-preview-name") || "";
      const preferDiff = previewBtn.getAttribute("data-symbol-prefer-diff") === "1";
      if (path) {
        openCallerDrawer({
          path,
          line,
          enclosingSymbol,
          kind,
          changedSymbol,
          preferDiff,
          radius: 18,
        });
      }
    });

    // Export modal controls
    dom.exportModalClose.addEventListener("click", closeExportModal);
    dom.exportModal.addEventListener("click", (evt) => {
      if (evt.target === dom.exportModal) closeExportModal();
    });

    dom.exportIncludeHazards.addEventListener("change", () => {
      if (state.exportModalOpen) openExportModal();
    });

    dom.exportModalCopy.addEventListener("click", async () => {
      const md = dom.exportMarkdownBox.value;
      const copied = await copyTextToClipboard(md).catch(() => false);
      if (copied) {
        showToast("Markdown copied to clipboard", "success");
      } else {
        dom.exportMarkdownBox.focus();
        dom.exportMarkdownBox.select();
        showToast("Press Ctrl+C to copy selected Markdown.", "error");
      }
    });

    // Global keyboard shortcuts
    document.addEventListener("keydown", (evt) => {
      if (evt.key === "Escape") {
        if (state.callerDrawer) {
          closeCallerDrawer();
          return;
        }
        if (state.symbolDrawer) {
          closeSymbolImpactDrawer();
          return;
        }
        if (state.exportModalOpen) {
          closeExportModal();
          return;
        }
        if (state.activeComposer) {
          state.activeComposer = null;
          renderDiffPane();
          return;
        }
      }

      const tag = (evt.target && evt.target.tagName) || "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || evt.ctrlKey || evt.metaKey || evt.altKey) {
        return;
      }

      switch (evt.key) {
        case "j":
          evt.preventDefault();
          navigateFile(1);
          break;
        case "k":
          evt.preventDefault();
          navigateFile(-1);
          break;
        case "u":
          evt.preventDefault();
          state.diffMode = "unified";
          renderMissionBar();
          renderDiffPane();
          break;
        case "s":
          evt.preventDefault();
          state.diffMode = "split";
          renderMissionBar();
          renderDiffPane();
          break;
        case "d":
          evt.preventDefault();
          toggleDelta();
          break;
        case "r":
          evt.preventDefault();
          loadAnalysis(true).then(() => showToast("Repository re-scanned", "success"));
          break;
        case "e":
          evt.preventDefault();
          copyRepairPromptQuick();
          break;
        default:
          break;
      }
    });
  }

  bindEvents();
  loadRepoRefs();
  loadAnalysis(true);
})();
