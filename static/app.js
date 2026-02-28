/* =========================================================
   Creative Analysis Tool — Frontend Logic
   ========================================================= */

(function () {
  "use strict";

  // ── DOM refs ──────────────────────────────────────────────
  const dropZone        = document.getElementById("drop-zone");
  const browseBtn       = document.getElementById("browse-btn");
  const fileInput       = document.getElementById("file-input");
  const fileList        = document.getElementById("file-list");
  const businessCtx     = document.getElementById("business-context");
  const goalsInput      = document.getElementById("goals");
  const analyzeBtn      = document.getElementById("analyze-btn");
  const backBtn         = document.getElementById("back-btn");
  const loadingSection  = document.getElementById("loading-section");
  const loadingStatus   = document.getElementById("loading-status");
  const uploadSection   = document.getElementById("upload-section");
  const resultsSection  = document.getElementById("results-section");
  const toast           = document.getElementById("toast");

  const perAdGrid         = document.getElementById("per-ad-grid");
  const strategyContent   = document.getElementById("strategy-content");
  const iterationsContent = document.getElementById("iterations-content");

  // ── State ─────────────────────────────────────────────────
  // Each entry: { file: File, platform: string, dataUrl: string|null }
  let selectedFiles = [];

  // ── Drag & Drop ───────────────────────────────────────────
  dropZone.addEventListener("click", (e) => {
    if (e.target !== browseBtn) fileInput.click();
  });
  browseBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    fileInput.click();
  });
  dropZone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") fileInput.click();
  });
  dropZone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropZone.classList.add("drag-over");
  });
  dropZone.addEventListener("dragleave", () => dropZone.classList.remove("drag-over"));
  dropZone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropZone.classList.remove("drag-over");
    addFiles(Array.from(e.dataTransfer.files));
  });
  fileInput.addEventListener("change", () => {
    addFiles(Array.from(fileInput.files));
    fileInput.value = "";
  });

  function addFiles(incoming) {
    const allowed = ["image/jpeg", "image/png", "image/gif", "image/webp"];
    incoming.forEach((f) => {
      if (!allowed.includes(f.type)) return;
      const dup = selectedFiles.find((s) => s.file.name === f.name && s.file.size === f.size);
      if (dup) return;

      const entry = { file: f, platform: "TikTok", dataUrl: null };
      // Read data URL for thumbnail preview
      const reader = new FileReader();
      reader.onload = (e) => {
        entry.dataUrl = e.target.result;
        renderFileList(); // refresh thumb once loaded
      };
      reader.readAsDataURL(f);
      selectedFiles.push(entry);
    });
    renderFileList();
    updateAnalyzeBtn();
  }

  function renderFileList() {
    fileList.innerHTML = "";
    selectedFiles.forEach((entry, idx) => {
      const item = document.createElement("div");
      item.className = "file-item";

      const thumb = document.createElement("img");
      thumb.className = "file-thumb";
      thumb.alt = entry.file.name;
      if (entry.dataUrl) thumb.src = entry.dataUrl;

      const info = document.createElement("div");
      info.className = "file-info";

      const name = document.createElement("span");
      name.className = "file-name";
      name.textContent = entry.file.name;

      const size = document.createElement("span");
      size.className = "file-size";
      size.textContent = formatBytes(entry.file.size);

      const platformWrap = document.createElement("div");
      platformWrap.className = "platform-select-wrap";

      const platLabel = document.createElement("label");
      platLabel.className = "platform-label";
      platLabel.textContent = "Platform:";

      const sel = document.createElement("select");
      sel.className = "platform-select";
      ["TikTok", "Instagram", "Meta"].forEach((p) => {
        const opt = document.createElement("option");
        opt.value = p;
        opt.textContent = p;
        if (p === entry.platform) opt.selected = true;
        sel.appendChild(opt);
      });
      sel.addEventListener("change", () => { selectedFiles[idx].platform = sel.value; });

      platformWrap.appendChild(platLabel);
      platformWrap.appendChild(sel);

      info.appendChild(name);
      info.appendChild(size);
      info.appendChild(platformWrap);

      const removeBtn = document.createElement("button");
      removeBtn.className = "remove-btn";
      removeBtn.setAttribute("aria-label", "Remove file");
      removeBtn.innerHTML = "&times;";
      removeBtn.addEventListener("click", () => {
        selectedFiles.splice(idx, 1);
        renderFileList();
        updateAnalyzeBtn();
      });

      item.appendChild(thumb);
      item.appendChild(info);
      item.appendChild(removeBtn);
      fileList.appendChild(item);
    });
  }

  function formatBytes(bytes) {
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1048576) return (bytes / 1024).toFixed(1) + " KB";
    return (bytes / 1048576).toFixed(1) + " MB";
  }

  function updateAnalyzeBtn() {
    analyzeBtn.disabled = selectedFiles.length === 0;
  }

  // ── Client-side image compression ────────────────────────
  // Resize to max 1568px using Canvas before sending — keeps payload < 4.5 MB
  function compressImage(file, maxLongEdge = 1568) {
    return new Promise((resolve) => {
      const img = new Image();
      const url = URL.createObjectURL(file);
      img.onload = () => {
        URL.revokeObjectURL(url);
        const w = img.width, h = img.height;
        const scale = Math.min(1, maxLongEdge / Math.max(w, h));
        const canvas = document.createElement("canvas");
        canvas.width  = Math.floor(w * scale);
        canvas.height = Math.floor(h * scale);
        canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
        canvas.toBlob(
          (blob) => resolve(blob || file), // fallback to original if blob fails
          "image/jpeg",
          0.85
        );
      };
      img.onerror = () => { URL.revokeObjectURL(url); resolve(file); };
      img.src = url;
    });
  }

  // ── Tabs ──────────────────────────────────────────────────
  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((t) => {
        t.classList.remove("active");
        t.setAttribute("aria-selected", "false");
      });
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.add("hidden"));
      tab.classList.add("active");
      tab.setAttribute("aria-selected", "true");
      document.getElementById("tab-" + tab.dataset.tab).classList.remove("hidden");
    });
  });

  // ── Back button ───────────────────────────────────────────
  backBtn.addEventListener("click", () => {
    showSection("upload");
    selectedFiles = [];
    renderFileList();
    updateAnalyzeBtn();
  });

  // ── Analyze ───────────────────────────────────────────────
  analyzeBtn.addEventListener("click", runAnalysis);

  async function runAnalysis() {
    if (selectedFiles.length === 0) return;

    showSection("loading");
    setStatus("Compressing images…");

    // Compress all images client-side before sending
    const compressed = await Promise.all(
      selectedFiles.map(({ file }) => compressImage(file))
    );

    setStatus("Analyzing with Claude… (this takes ~20–30 s)");

    const formData = new FormData();
    compressed.forEach((blob, i) => {
      formData.append("files", blob, selectedFiles[i].file.name);
    });
    selectedFiles.forEach(({ platform }) => formData.append("platforms", platform));
    formData.append("business_context", businessCtx.value.trim());
    formData.append("goals", goalsInput.value.trim());

    let result;
    try {
      const res = await fetch("/analyze", { method: "POST", body: formData });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: res.statusText }));
        throw new Error(err.detail || "Analysis failed");
      }
      setStatus("Rendering results…");
      result = await res.json();
    } catch (e) {
      alert("Error: " + e.message);
      showSection("upload");
      return;
    }

    // Inject client-side data URLs as thumbnails (no server-side file serving needed)
    result.per_image.forEach((img, i) => {
      img.thumbnail_url = selectedFiles[i]?.dataUrl || "";
    });

    renderResults(result);
    showSection("results");
  }

  // ── Render results ────────────────────────────────────────
  function renderResults({ per_image, strategy }) {
    renderPerAd(per_image);
    renderStrategy(strategy);
    renderIterations(strategy.iteration_suggestions || []);

    // Reset to first tab
    document.querySelectorAll(".tab").forEach((t, i) => {
      t.classList.toggle("active", i === 0);
      t.setAttribute("aria-selected", i === 0 ? "true" : "false");
    });
    document.querySelectorAll(".tab-panel").forEach((p, i) => {
      p.classList.toggle("hidden", i !== 0);
    });
  }

  // ── Per-Ad Cards ──────────────────────────────────────────
  function renderPerAd(analyses) {
    perAdGrid.innerHTML = "";
    analyses.forEach((ad) => {
      const card = document.createElement("div");
      card.className = "ad-card";

      card.innerHTML = `
        <div class="ad-card-header">
          ${ad.thumbnail_url ? `<img class="ad-thumb" src="${escHtml(ad.thumbnail_url)}" alt="${escHtml(ad.filename)}" />` : ""}
          <div class="ad-card-meta">
            <span class="platform-badge platform-${(ad.platform || "").toLowerCase()}">${escHtml(ad.platform)}</span>
            <span class="mood-badge">${escHtml(ad.mood || "—")}</span>
          </div>
        </div>
        <div class="ad-card-body">
          <p class="ad-filename">${escHtml(ad.filename)}</p>

          ${ad.cta_text ? `<div class="cta-chip">CTA: <strong>${escHtml(ad.cta_text)}</strong></div>` : ""}

          <div class="section-mini-title">Objects Detected</div>
          <ul class="tag-list">${(ad.objects || []).map((o) => `<li class="tag">${escHtml(o)}</li>`).join("")}</ul>

          ${ad.text_detected && ad.text_detected.length
            ? `<div class="section-mini-title">Text Found</div>
               <ul class="tag-list">${ad.text_detected.map((t) => `<li class="tag tag-text">${escHtml(t)}</li>`).join("")}</ul>`
            : ""}

          <div class="section-mini-title">Composition</div>
          <p class="composition-notes">${escHtml(ad.composition_notes || "—")}</p>

          <div class="colors-row">
            <div class="color-group">
              <div class="section-mini-title">Dominant Colors</div>
              <div class="swatch-row">${renderSwatches(ad.dominant_colors || [])}</div>
            </div>
            <div class="color-group">
              <div class="section-mini-title">Claude Perceived</div>
              <div class="swatch-row">${renderSwatches(ad.colors_perceived || [])}</div>
            </div>
          </div>

          <div class="fit-score-wrap">
            <span class="fit-label">Platform Fit</span>
            <div class="fit-bar-track">
              <div class="fit-bar-fill" style="width:${((ad.platform_fit_score || 0) / 10) * 100}%"></div>
            </div>
            <span class="fit-score-num">${ad.platform_fit_score || 0}/10</span>
          </div>
          <p class="fit-reasoning">${escHtml(ad.platform_fit_reasoning || "")}</p>
        </div>
      `;

      perAdGrid.appendChild(card);
    });
  }

  function renderSwatches(colors) {
    return colors
      .map((hex) => {
        const safe = escHtml(hex);
        return `<button class="swatch" style="background:${safe}" title="${safe}" data-hex="${safe}" aria-label="Copy ${safe}"></button>`;
      })
      .join("");
  }

  // ── Creative Strategy ─────────────────────────────────────
  function renderStrategy(strategy) {
    strategyContent.innerHTML = "";

    if (strategy.recommended_palettes && strategy.recommended_palettes.length) {
      const section = makeSection("Recommended Palettes");
      const palGrid = document.createElement("div");
      palGrid.className = "palette-grid";

      strategy.recommended_palettes.forEach((pal) => {
        const palCard = document.createElement("div");
        palCard.className = "palette-card";
        palCard.innerHTML = `
          <div class="palette-swatches">
            ${(pal.colors || []).map((hex) => {
              const safe = escHtml(hex);
              return `<button class="palette-swatch" style="background:${safe}" data-hex="${safe}" title="${safe}" aria-label="Copy ${safe}">
                        <span class="swatch-hex">${safe}</span>
                      </button>`;
            }).join("")}
          </div>
          <p class="palette-name">${escHtml(pal.name)}</p>
          <p class="palette-rationale">${escHtml(pal.rationale)}</p>
        `;
        palGrid.appendChild(palCard);
      });

      section.appendChild(palGrid);
      strategyContent.appendChild(section);
    }

    if (strategy.winning_objects && strategy.winning_objects.length) {
      const section = makeSection("Winning Visual Elements");
      const list = document.createElement("ul");
      list.className = "strategy-list";
      strategy.winning_objects.forEach((obj) => {
        const li = document.createElement("li");
        li.textContent = obj;
        list.appendChild(li);
      });
      section.appendChild(list);
      strategyContent.appendChild(section);
    }

    if (strategy.winning_copy_patterns && strategy.winning_copy_patterns.length) {
      const section = makeSection("Winning Copy Patterns");
      const list = document.createElement("ul");
      list.className = "strategy-list";
      strategy.winning_copy_patterns.forEach((pattern) => {
        const li = document.createElement("li");
        li.textContent = pattern;
        list.appendChild(li);
      });
      section.appendChild(list);
      strategyContent.appendChild(section);
    }

    if (strategy.platform_insights) {
      const section = makeSection("Platform Insights");
      Object.entries(strategy.platform_insights).forEach(([platform, insight]) => {
        const details = document.createElement("details");
        details.className = "platform-details";
        details.open = true;

        const summary = document.createElement("summary");
        summary.innerHTML = `<span class="platform-badge platform-${platform.toLowerCase()}">${escHtml(platform)}</span>`;
        details.appendChild(summary);

        const body = document.createElement("div");
        body.className = "platform-insight-body";
        body.innerHTML = `
          <div class="insight-row">
            <span class="insight-label insight-good">What's Working</span>
            <p>${escHtml(insight.whats_working || "—")}</p>
          </div>
          <div class="insight-row">
            <span class="insight-label insight-gap">Gaps</span>
            <p>${escHtml(insight.gaps || "—")}</p>
          </div>
          <div class="insight-row">
            <span class="insight-label insight-format">Format Recommendation</span>
            <p>${escHtml(insight.format_recommendation || "—")}</p>
          </div>
        `;
        details.appendChild(body);
        section.appendChild(details);
      });
      strategyContent.appendChild(section);
    }
  }

  // ── Iterations ────────────────────────────────────────────
  function renderIterations(suggestions) {
    iterationsContent.innerHTML = "";
    if (!suggestions || suggestions.length === 0) {
      iterationsContent.innerHTML = "<p>No iteration suggestions available.</p>";
      return;
    }

    const order = { high: 0, medium: 1, low: 2 };
    const sorted = [...suggestions].sort(
      (a, b) => (order[a.priority] ?? 3) - (order[b.priority] ?? 3)
    );

    sorted.forEach((sug) => {
      const card = document.createElement("div");
      card.className = `iteration-card priority-${(sug.priority || "low").toLowerCase()}`;
      card.innerHTML = `
        <div class="iteration-header">
          <h3 class="iteration-title">${escHtml(sug.title)}</h3>
          <div class="iteration-badges">
            <span class="platform-badge platform-${(sug.platform || "all").toLowerCase().replace(/\s+/g, "")}">${escHtml(sug.platform || "All")}</span>
            <span class="priority-badge priority-badge-${(sug.priority || "low").toLowerCase()}">${escHtml(sug.priority || "low")}</span>
          </div>
        </div>
        <p class="iteration-description">${escHtml(sug.description)}</p>
        <div class="hypothesis-block">
          <span class="hypothesis-label">Hypothesis</span>
          <p class="hypothesis-text">${escHtml(sug.hypothesis)}</p>
        </div>
      `;
      iterationsContent.appendChild(card);
    });
  }

  // ── Helpers ───────────────────────────────────────────────
  function makeSection(title) {
    const section = document.createElement("div");
    section.className = "strategy-section";
    const h = document.createElement("h3");
    h.className = "strategy-section-title";
    h.textContent = title;
    section.appendChild(h);
    return section;
  }

  function escHtml(str) {
    if (str == null) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showSection(which) {
    uploadSection.classList.toggle("hidden",  which !== "upload");
    loadingSection.classList.toggle("hidden", which !== "loading");
    resultsSection.classList.toggle("hidden", which !== "results");
  }

  function setStatus(msg) {
    loadingStatus.textContent = msg;
  }

  // ── Copy hex on swatch click ──────────────────────────────
  document.addEventListener("click", (e) => {
    const hex = e.target.closest("[data-hex]")?.dataset.hex;
    if (!hex) return;
    navigator.clipboard.writeText(hex).then(() => showToast("Copied " + hex));
  });

  function showToast(msg) {
    toast.textContent = msg;
    toast.classList.remove("hidden");
    clearTimeout(toast._timer);
    toast._timer = setTimeout(() => toast.classList.add("hidden"), 2000);
  }

})();
