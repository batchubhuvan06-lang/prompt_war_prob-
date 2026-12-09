"use strict";

(function () {
  const DEFAULT_CATEGORIES = [
    { id: "phones", emoji: "\uD83D\uDCF1", label: "Phones" },
    { id: "wallets", emoji: "\uD83D\uDC5B", label: "Wallets" },
    { id: "keys", emoji: "\uD83D\uDD11", label: "Keys" },
    { id: "bags", emoji: "\uD83C\uDF92", label: "Bags" },
    { id: "electronics", emoji: "\uD83C\uDFA7", label: "Electronics" },
    { id: "jewellery_watches", emoji: "\u231A", label: "Jewellery & Watches" },
    { id: "glasses", emoji: "\uD83D\uDC53", label: "Glasses" },
    { id: "documents_ids", emoji: "\uD83E\uDEAA", label: "Documents & IDs" },
    { id: "clothing", emoji: "\uD83E\uDDE5", label: "Clothing" },
    { id: "toys_kids", emoji: "\uD83E\uDDF8", label: "Toys & Kids" },
    { id: "umbrellas_bottles", emoji: "\u2602\uFE0F", label: "Umbrellas & Bottles" },
    { id: "other", emoji: "\uD83D\uDCE6", label: "Other" },
  ];

  let categories = DEFAULT_CATEGORIES;
  let browseState = { kind: "found", category: "", q: "", city: "", sort: "newest", page: 1 };
  let wizardStep = 1;
  let wizardClaimId = null;
  let selectedDeviceReportId = null;
  let activeVerifyMatchId = null;

  const views = {
    home: document.getElementById("view-home"),
    browse: document.getElementById("view-browse"),
    item: document.getElementById("view-item"),
    report: document.getElementById("view-report"),
    "my-reports": document.getElementById("view-my-reports"),
    verify: document.getElementById("view-verify"),
    help: document.getElementById("view-help"),
  };
  const navLinks = Array.from(document.querySelectorAll(".nav-link"));
  const statusBanner = document.getElementById("status-banner");

  function storageGet(key, fallback) {
    try {
      const val = window.localStorage.getItem(key);
      return val !== null ? val : fallback;
    } catch (_) {
      return fallback;
    }
  }

  function storageSet(key, val) {
    try {
      window.localStorage.setItem(key, val);
    } catch (_) {}
  }

  function getSavedReports() {
    try {
      return JSON.parse(storageGet("lf_saved_reports", "[]")) || [];
    } catch (_) {
      return [];
    }
  }

  function saveReportToDevice(entry) {
    const list = getSavedReports().filter((r) => r.id !== entry.id);
    list.unshift(entry);
    storageSet("lf_saved_reports", JSON.stringify(list));
  }

  function removeReportFromDevice(reportId) {
    const list = getSavedReports().filter((r) => r.id !== reportId);
    storageSet("lf_saved_reports", JSON.stringify(list));
  }

  function createEl(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined && text !== null) el.textContent = String(text);
    return el;
  }

  function createCategoryChip(category, isActive, onClick) {
    const btn = createEl("button", `chip-btn${isActive ? " active" : ""}`);
    btn.type = "button";
    btn.setAttribute("aria-pressed", isActive ? "true" : "false");
    const em = createEl("span", "", category.emoji);
    em.setAttribute("aria-hidden", "true");
    btn.appendChild(em);
    btn.appendChild(createEl("span", "", category.label));
    btn.addEventListener("click", onClick);
    return btn;
  }

  function setFieldError(inputId, errorId, message) {
    const input = document.getElementById(inputId);
    const errEl = document.getElementById(errorId);
    if (errEl) errEl.textContent = message || "";
    if (input) {
      if (message) input.setAttribute("aria-invalid", "true");
      else input.removeAttribute("aria-invalid");
    }
    return Boolean(message);
  }

  function copyWithFeedback(buttonEl, text, label) {
    if (!text) return;
    if (navigator.clipboard) {
      navigator.clipboard.writeText(text).then(() => {
        const orig = buttonEl.textContent;
        buttonEl.textContent = "Copied!";
        setStatus(`${label} copied to clipboard.`, "info");
        setTimeout(() => { buttonEl.textContent = orig; }, 2000);
      }).catch(() => {
        setStatus("Could not copy automatically. Please select and copy manually.", "warning");
      });
    }
  }

  function setStatus(message, type) {
    if (!message) {
      statusBanner.hidden = true;
      statusBanner.textContent = "";
      return;
    }
    statusBanner.textContent = message;
    statusBanner.className = `status-banner ${type || "info"}`;
    statusBanner.hidden = false;
  }

  async function apiFetch(url, options) {
    let res;
    try {
      res = await fetch(url, options);
    } catch (_) {
      throw new Error("Could not connect to the server. Please check your internet and try again.");
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      if (res.status === 401) throw new Error("Please add your report's secret key first.");
      if (res.status === 429) throw new Error("Too many requests right now. Please wait a moment.");
      if (typeof data.detail === "string") throw new Error(data.detail);
      throw new Error("Please check your details and try again.");
    }
    return data;
  }

  function timeAgo(isoStr) {
    const diffSec = Math.max(0, Math.floor((Date.now() - new Date(isoStr).getTime()) / 1000));
    if (diffSec < 3600) return `${Math.max(1, Math.floor(diffSec / 60))} minutes ago`;
    if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} hours ago`;
    return `${Math.floor(diffSec / 86400)} days ago`;
  }

  function categoryMeta(catId) {
    return categories.find((c) => c.id === catId) || { id: catId, emoji: "\uD83D\uDCE6", label: catId };
  }

  /* Theme & Text Size */
  const themeBtn = document.getElementById("theme-toggle-btn");
  const themeLabel = document.getElementById("theme-label");
  const themes = ["auto", "light", "dark"];
  function applyTheme(t) {
    if (t === "auto") {
      document.documentElement.removeAttribute("data-theme");
      themeLabel.textContent = "Auto";
    } else {
      document.documentElement.setAttribute("data-theme", t);
      themeLabel.textContent = t === "dark" ? "Dark" : "Light";
    }
    storageSet("lf_theme", t);
  }
  applyTheme(storageGet("lf_theme", "auto"));
  themeBtn.addEventListener("click", () => {
    const cur = storageGet("lf_theme", "auto");
    const next = themes[(themes.indexOf(cur) + 1) % themes.length];
    applyTheme(next);
  });

  function applyFontSize(px) {
    const clamped = Math.max(15, Math.min(22, px));
    document.documentElement.style.fontSize = `${clamped}px`;
    storageSet("lf_font_px", String(clamped));
  }
  const savedPx = parseInt(storageGet("lf_font_px", "18"), 10);
  if (savedPx && savedPx !== 18) applyFontSize(savedPx);
  document.getElementById("font-dec-btn").addEventListener("click", () => applyFontSize((parseInt(storageGet("lf_font_px", "18"), 10) || 18) - 2));
  document.getElementById("font-reset-btn").addEventListener("click", () => applyFontSize(18));
  document.getElementById("font-inc-btn").addEventListener("click", () => applyFontSize((parseInt(storageGet("lf_font_px", "18"), 10) || 18) + 2));

  /* Router */
  const TITLES = {
    home: "Home — Lost & Found Detective",
    browse: "Browse Items — Lost & Found Detective",
    item: "Item Details — Lost & Found Detective",
    report: "Report an Item — Lost & Found Detective",
    "my-reports": "My Reports — Lost & Found Detective",
    verify: "Verify Ownership — Lost & Found Detective",
    help: "Help & Safety — Lost & Found Detective",
  };

  function parseHash() {
    const raw = window.location.hash.replace(/^#\/?/, "");
    const [pathPart, queryPart] = raw.split("?");
    const parts = (pathPart || "home").split("/");
    const route = views[parts[0]] ? parts[0] : "home";
    const param = parts[1] || null;
    const params = new URLSearchParams(queryPart || "");
    return { route, param, params };
  }

  function navigate() {
    const { route, param, params } = parseHash();
    setStatus("");
    Object.keys(views).forEach((k) => {
      views[k].hidden = k !== route;
    });
    navLinks.forEach((link) => {
      if (link.dataset.route === route) {
        link.setAttribute("aria-current", "page");
      } else {
        link.removeAttribute("aria-current");
      }
    });
    document.title = TITLES[route] || "Lost & Found Detective";

    const h1 = views[route].querySelector("h1");
    if (h1) h1.focus();

    if (route === "home") loadHome();
    if (route === "browse") {
      if (params.get("kind")) browseState.kind = params.get("kind");
      if (params.has("category")) browseState.category = params.get("category") || "";
      if (params.has("q")) browseState.q = params.get("q") || "";
      browseState.page = 1;
      syncBrowseInputs();
      loadBrowse(false);
    }
    if (route === "item" && param) loadItemDetail(param);
    if (route === "report") initWizardView(params);
    if (route === "my-reports") loadMyReports();
    if (route === "verify" && param) loadVerifyView(parseInt(param, 10));
  }

  window.addEventListener("hashchange", navigate);

  /* Cards */
  function buildItemCard(item) {
    const a = createEl("a", "card item-card");
    a.href = `#/item/${item.id}`;
    if (item.has_image && item.thumbnail_url) {
      const img = document.createElement("img");
      img.src = item.thumbnail_url;
      img.alt = `${item.category} ${item.kind} item in ${item.city || item.place}`;
      img.className = "item-thumb";
      img.loading = "lazy";
      a.appendChild(img);
    } else {
      const ph = createEl("div", "item-placeholder", categoryMeta(item.category).emoji);
      ph.setAttribute("aria-hidden", "true");
      a.appendChild(ph);
    }

    const badges = createEl("div", "badge-row");
    badges.appendChild(
      createEl("span", `badge badge-${item.kind}`, item.kind === "found" ? "Found" : "Lost")
    );
    const meta = categoryMeta(item.category);
    badges.appendChild(createEl("span", "badge", `${meta.emoji} ${meta.label}`));
    if (item.is_sample) badges.appendChild(createEl("span", "badge badge-sample", "Sample"));
    a.appendChild(badges);

    a.appendChild(createEl("strong", "", item.short_summary));
    a.appendChild(createEl("span", "muted small-text", `${item.city || item.place} · ${timeAgo(item.occurred_at)}`));
    return a;
  }

  function showSkeletons(container, count) {
    container.textContent = "";
    for (let i = 0; i < count; i++) {
      const sk = createEl("div", "skeleton");
      sk.setAttribute("aria-hidden", "true");
      container.appendChild(sk);
    }
  }

  /* HOME */
  async function loadHome() {
    const chipsWrap = document.getElementById("home-category-chips");
    const gridWrap = document.getElementById("home-category-grid");
    chipsWrap.textContent = "";
    gridWrap.textContent = "";

    categories.forEach((c) => {
      chipsWrap.appendChild(
        createCategoryChip(c, false, () => {
          window.location.hash = `#/browse?category=${c.id}`;
        })
      );

      const tile = createEl("a", "cat-tile");
      tile.href = `#/browse?category=${c.id}`;
      const te = createEl("span", "cat-emoji", c.emoji);
      te.setAttribute("aria-hidden", "true");
      tile.appendChild(te);
      tile.appendChild(createEl("span", "", c.label));
      gridWrap.appendChild(tile);
    });

    const foundEl = document.getElementById("home-found-gallery");
    const lostEl = document.getElementById("home-lost-gallery");
    showSkeletons(foundEl, 4);
    showSkeletons(lostEl, 4);

    try {
      const [stats, foundRes, lostRes] = await Promise.all([
        apiFetch("/api/stats"),
        apiFetch("/api/browse?kind=found&page_size=4"),
        apiFetch("/api/browse?kind=lost&page_size=4"),
      ]);
      document.getElementById("stat-reports").textContent = String(stats.reports_count);
      document.getElementById("stat-matches").textContent = String(stats.matches_count);
      document.getElementById("stat-recovered").textContent = String(stats.recovered_count);

      foundEl.textContent = "";
      (foundRes.items.length ? foundRes.items : []).forEach((it) => foundEl.appendChild(buildItemCard(it)));
      if (!foundRes.items.length) foundEl.appendChild(createEl("p", "muted", "No found items yet."));

      lostEl.textContent = "";
      (lostRes.items.length ? lostRes.items : []).forEach((it) => lostEl.appendChild(buildItemCard(it)));
      if (!lostRes.items.length) lostEl.appendChild(createEl("p", "muted", "No lost items yet."));
    } catch (err) {
      setStatus(err.message, "error");
    }
  }

  document.getElementById("home-search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = document.getElementById("home-search-input").value.trim();
    window.location.hash = q ? `#/browse?q=${encodeURIComponent(q)}` : "#/browse";
  });
  document.getElementById("home-lost-btn").addEventListener("click", () => {
    window.location.hash = "#/report?kind=lost";
  });
  document.getElementById("home-found-btn").addEventListener("click", () => {
    window.location.hash = "#/report?kind=found";
  });

  /* BROWSE */
  const browseKindFound = document.getElementById("browse-kind-found");
  const browseKindLost = document.getElementById("browse-kind-lost");

  function syncBrowseInputs() {
    const isFound = browseState.kind === "found";
    browseKindFound.classList.toggle("active", isFound);
    browseKindLost.classList.toggle("active", !isFound);
    browseKindFound.setAttribute("aria-pressed", isFound ? "true" : "false");
    browseKindLost.setAttribute("aria-pressed", !isFound ? "true" : "false");
    document.getElementById("browse-q").value = browseState.q;
    document.getElementById("browse-city").value = browseState.city;
    document.getElementById("browse-sort").value = browseState.sort;

    const chipsWrap = document.getElementById("browse-category-chips");
    chipsWrap.textContent = "";
    const allChip = createEl("button", `chip-btn${browseState.category === "" ? " active" : ""}`, "All");
    allChip.type = "button";
    allChip.setAttribute("aria-pressed", browseState.category === "" ? "true" : "false");
    allChip.addEventListener("click", () => {
      browseState.category = "";
      browseState.page = 1;
      syncBrowseInputs();
      loadBrowse(false);
    });
    chipsWrap.appendChild(allChip);

    categories.forEach((c) => {
      chipsWrap.appendChild(
        createCategoryChip(c, browseState.category === c.id, () => {
          browseState.category = c.id;
          browseState.page = 1;
          syncBrowseInputs();
          loadBrowse(false);
        })
      );
    });
  }

  browseKindFound.addEventListener("click", () => {
    browseState.kind = "found";
    browseState.page = 1;
    syncBrowseInputs();
    loadBrowse(false);
  });
  browseKindLost.addEventListener("click", () => {
    browseState.kind = "lost";
    browseState.page = 1;
    syncBrowseInputs();
    loadBrowse(false);
  });
  document.getElementById("browse-filter-form").addEventListener("submit", (e) => {
    e.preventDefault();
    browseState.q = document.getElementById("browse-q").value.trim();
    browseState.city = document.getElementById("browse-city").value.trim();
    browseState.sort = document.getElementById("browse-sort").value;
    browseState.page = 1;
    loadBrowse(false);
  });

  async function loadBrowse(append) {
    const results = document.getElementById("browse-results");
    const loadMoreBtn = document.getElementById("browse-load-more-btn");
    if (!append) showSkeletons(results, 4);

    const params = new URLSearchParams({
      kind: browseState.kind,
      sort: browseState.sort,
      page: String(browseState.page),
      page_size: "12",
    });
    if (browseState.category) params.set("category", browseState.category);
    if (browseState.q) params.set("q", browseState.q);
    if (browseState.city) params.set("city", browseState.city);

    try {
      const data = await apiFetch(`/api/browse?${params.toString()}`);
      if (!append) results.textContent = "";
      if (data.items.length === 0 && !append) {
        results.appendChild(createEl("p", "muted", "No items match your filters. Try clearing a filter."));
      } else {
        data.items.forEach((it) => results.appendChild(buildItemCard(it)));
      }
      const shown = results.querySelectorAll(".item-card").length;
      loadMoreBtn.hidden = shown >= data.total;
    } catch (err) {
      setStatus(err.message, "error");
    }
  }

  document.getElementById("browse-load-more-btn").addEventListener("click", () => {
    browseState.page += 1;
    loadBrowse(true);
  });

  /* ITEM DETAIL */
  async function loadItemDetail(id) {
    const body = document.getElementById("item-detail-body");
    body.textContent = "Loading item...";
    try {
      const d = await apiFetch(`/api/browse/${id}`);
      body.textContent = "";
      if (d.image_url) {
        const img = document.createElement("img");
        img.src = d.image_url;
        img.alt = `${d.category} item in ${d.city || d.place}`;
        img.className = "item-thumb";
        body.appendChild(img);
      } else {
        const ph = createEl("div", "item-placeholder", categoryMeta(d.category).emoji);
        ph.setAttribute("aria-hidden", "true");
        body.appendChild(ph);
      }
      const meta = categoryMeta(d.category);
      body.appendChild(createEl("p", "badge", `${meta.emoji} ${meta.label} · ${d.kind.toUpperCase()}`));
      body.appendChild(createEl("h2", "", d.short_summary));
      body.appendChild(createEl("p", "muted", `Location: ${d.place}${d.city ? `, ${d.city}` : ""}`));
      body.appendChild(createEl("p", "muted", `When: ${new Date(d.occurred_at).toLocaleString()} (${timeAgo(d.occurred_at)})`));
      body.appendChild(
        createEl("p", "info-box", "Safe handover: Never share secret details publicly. Meet in a busy public place.")
      );

      const claimBtn = createEl(
        "button",
        "btn btn-primary btn-lg",
        d.kind === "found" ? "This might be mine" : "I think I found this"
      );
      claimBtn.type = "button";
      claimBtn.addEventListener("click", () => {
        const targetKind = d.kind === "found" ? "lost" : "found";
        window.location.hash = `#/report?kind=${targetKind}&category=${d.category}&city=${encodeURIComponent(d.city || "")}&suggested=${d.id}`;
      });
      body.appendChild(claimBtn);
    } catch (err) {
      body.textContent = "";
      body.appendChild(createEl("p", "muted", err.message));
    }
  }

  /* REPORT WIZARD */
  const wizPanels = [1, 2, 3, 4].map((n) => document.getElementById(`wiz-panel-${n}`));
  const wizSteps = Array.from(document.querySelectorAll(".wiz-step"));
  let wizKind = "lost";
  let wizLat = null;
  let wizLng = null;

  function setWizStep(step, focusHeading) {
    wizardStep = step;
    wizPanels.forEach((p, idx) => { p.hidden = idx + 1 !== step; });
    wizSteps.forEach((s, idx) => {
      if (idx + 1 === step) s.setAttribute("aria-current", "step");
      else s.removeAttribute("aria-current");
    });
    if (step === 4) {
      document.getElementById("wiz-private-group").hidden = wizKind === "lost";
      const box = document.getElementById("wiz-review-box");
      box.textContent = "";
      box.appendChild(createEl("strong", "", `Review (${wizKind.toUpperCase()}): `));
      box.appendChild(
        createEl(
          "span",
          "",
          `${categoryMeta(document.getElementById("wiz-category").value).label} — ${document.getElementById("wiz-description").value.trim()} (${document.getElementById("wiz-place").value.trim()})`
        )
      );
    }
    if (focusHeading) {
      const activePanel = wizPanels[step - 1];
      const heading = activePanel && activePanel.querySelector("h2");
      if (heading) heading.focus();
    }
  }

  function setWizKind(kind) {
    wizKind = kind;
    const lostBtn = document.getElementById("wiz-choose-lost");
    const foundBtn = document.getElementById("wiz-choose-found");
    lostBtn.classList.toggle("active", kind === "lost");
    foundBtn.classList.toggle("active", kind === "found");
    lostBtn.setAttribute("aria-pressed", kind === "lost" ? "true" : "false");
    foundBtn.setAttribute("aria-pressed", kind === "found" ? "true" : "false");
  }

  function renderWizardCategories() {
    const wrap = document.getElementById("wiz-category-tiles");
    const hiddenCat = document.getElementById("wiz-category");
    wrap.textContent = "";
    categories.forEach((c) => {
      const isSelected = hiddenCat.value === c.id;
      const btn = createEl("button", `cat-tile${isSelected ? " active" : ""}`);
      btn.type = "button";
      btn.setAttribute("aria-pressed", isSelected ? "true" : "false");
      const em = createEl("span", "cat-emoji", c.emoji);
      em.setAttribute("aria-hidden", "true");
      btn.appendChild(em);
      btn.appendChild(createEl("span", "", c.label));
      btn.addEventListener("click", () => {
        hiddenCat.value = c.id;
        renderWizardCategories();
        saveDraft();
      });
      wrap.appendChild(btn);
    });
  }

  function saveDraft() {
    const draft = {
      kind: wizKind,
      category: document.getElementById("wiz-category").value,
      description: document.getElementById("wiz-description").value,
      place: document.getElementById("wiz-place").value,
      city: document.getElementById("wiz-city").value,
      name: document.getElementById("wiz-name").value,
      contact: document.getElementById("wiz-contact").value,
      privateDetail: document.getElementById("wiz-private").value,
    };
    storageSet("lf_report_draft", JSON.stringify(draft));
    document.getElementById("draft-saved-note").hidden = false;
  }

  function initWizardView(params) {
    document.getElementById("wiz-success-box").hidden = true;
    document.getElementById("report-wizard-form").hidden = false;
    wizardClaimId = params.get("suggested") ? parseInt(params.get("suggested"), 10) : null;
    const claimNote = document.getElementById("claim-context-note");
    if (wizardClaimId) {
      claimNote.hidden = false;
      claimNote.textContent = `Linking this report to item #${wizardClaimId}. Submit to score the match and start verification.`;
    } else {
      claimNote.hidden = true;
    }

    try {
      const draft = JSON.parse(storageGet("lf_report_draft", "null"));
      if (draft) {
        setWizKind(draft.kind || "lost");
        document.getElementById("wiz-category").value = draft.category || "other";
        document.getElementById("wiz-description").value = draft.description || "";
        document.getElementById("wiz-place").value = draft.place || "";
        document.getElementById("wiz-city").value = draft.city || "";
        document.getElementById("wiz-name").value = draft.name || "";
        document.getElementById("wiz-contact").value = draft.contact || "";
        document.getElementById("wiz-private").value = draft.privateDetail || "";
      }
    } catch (_) {}

    if (params.get("kind")) setWizKind(params.get("kind"));
    if (params.get("category")) document.getElementById("wiz-category").value = params.get("category");
    if (params.get("city")) document.getElementById("wiz-city").value = params.get("city");

    const now = new Date();
    document.getElementById("wiz-occurred").value = new Date(
      now.getTime() - now.getTimezoneOffset() * 60000
    ).toISOString().slice(0, 16);

    renderWizardCategories();
    setWizStep(1);
  }

  document.getElementById("wiz-choose-lost").addEventListener("click", () => { setWizKind("lost"); saveDraft(); });
  document.getElementById("wiz-choose-found").addEventListener("click", () => { setWizKind("found"); saveDraft(); });
  document.getElementById("wiz-next-1").addEventListener("click", () => setWizStep(2, true));
  document.getElementById("wiz-back-2").addEventListener("click", () => setWizStep(1, true));
  document.getElementById("wiz-next-2").addEventListener("click", () => {
    const desc = document.getElementById("wiz-description").value.trim();
    const invalid = setFieldError(
      "wiz-description",
      "wiz-desc-error",
      desc.length < 5 ? "Please write at least 5 characters." : ""
    );
    if (invalid) {
      document.getElementById("wiz-description").focus();
      return;
    }
    setWizStep(3, true);
  });
  document.getElementById("wiz-back-3").addEventListener("click", () => setWizStep(2, true));
  document.getElementById("wiz-next-3").addEventListener("click", () => {
    const place = document.getElementById("wiz-place").value.trim();
    const invalid = setFieldError(
      "wiz-place",
      "wiz-place-error",
      place.length < 2 ? "Please enter a place or landmark." : ""
    );
    if (invalid) {
      document.getElementById("wiz-place").focus();
      return;
    }
    setWizStep(4, true);
  });
  document.getElementById("wiz-back-4").addEventListener("click", () => setWizStep(3, true));

  ["wiz-description", "wiz-place", "wiz-city", "wiz-name", "wiz-contact", "wiz-private"].forEach((id) => {
    document.getElementById(id).addEventListener("input", saveDraft);
  });

  document.getElementById("clear-draft-btn").addEventListener("click", () => {
    storageSet("lf_report_draft", "");
    document.getElementById("report-wizard-form").reset();
    document.getElementById("draft-saved-note").hidden = true;
    renderWizardCategories();
    setStatus("Draft cleared.", "info");
  });

  document.getElementById("fill-example-btn").addEventListener("click", () => {
    document.getElementById("wiz-category").value = "electronics";
    renderWizardCategories();
    document.getElementById("wiz-place").value = "Indiranagar Metro Station";
    document.getElementById("wiz-city").value = "Bengaluru";
    if (wizKind === "lost") {
      document.getElementById("wiz-name").value = "Ravi";
      document.getElementById("wiz-contact").value = "ravi@example.com";
      document.getElementById("wiz-description").value =
        "Black Sony WH-1000XM5 headphones in a grey zip case lost near Platform 2.";
    } else {
      document.getElementById("wiz-name").value = "Priya";
      document.getElementById("wiz-contact").value = "priya@example.com";
      document.getElementById("wiz-description").value =
        "Found black Sony wireless headphones in a grey zip case on a bench.";
      document.getElementById("wiz-private").value =
        "Yellow star sticker inside left earcup; braided red USB-C cable in mesh pocket.";
    }
    saveDraft();
    setStatus("Example filled in.", "info");
  });

  document.getElementById("wiz-gps-btn").addEventListener("click", () => {
    const out = document.getElementById("wiz-gps-status");
    if (!navigator.geolocation) {
      out.textContent = "Location is not supported by your browser.";
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        wizLat = pos.coords.latitude;
        wizLng = pos.coords.longitude;
        out.textContent = `Saved (${wizLat.toFixed(4)}, ${wizLng.toFixed(4)})`;
      },
      () => { out.textContent = "Could not read location; place name is enough."; }
    );
  });

  document.getElementById("wiz-photo").addEventListener("change", async (e) => {
    const file = e.target.files && e.target.files[0];
    const note = document.getElementById("wiz-ai-note");
    note.hidden = true;
    if (!file) return;
    const fd = new FormData();
    fd.append("image", file);
    setStatus("Analyzing photo...", "info");
    try {
      const res = await apiFetch("/api/analyze-image", { method: "POST", body: fd });
      document.getElementById("wiz-category").value = res.category || "other";
      renderWizardCategories();
      const parts = [res.color, res.brand, res.short_description].filter((v) => v && v !== "unknown");
      if (parts.length) document.getElementById("wiz-description").value = parts.join(" — ");
      note.hidden = false;
      note.textContent =
        res.image_quality === "blurry" || res.image_quality === "unclear"
          ? "AI filled this, please check. Tip: This photo looks a bit blurry — a clearer shot can help."
          : "AI filled this, please check.";
      saveDraft();
      setStatus("Photo analyzed!", "success");
    } catch (err) {
      setStatus(err.message, "warning");
    }
  });

  document.getElementById("report-wizard-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = document.getElementById("wiz-name").value.trim();
    const contact = document.getElementById("wiz-contact").value.trim();
    const badName = setFieldError("wiz-name", "wiz-name-error", !name ? "Please enter your name." : "");
    const badContact = setFieldError(
      "wiz-contact",
      "wiz-contact-error",
      contact.length < 3 ? "Please enter a valid email or phone." : ""
    );
    if (badName) { document.getElementById("wiz-name").focus(); return; }
    if (badContact) { document.getElementById("wiz-contact").focus(); return; }

    const fd = new FormData();
    fd.set("kind", wizKind);
    fd.set("category", document.getElementById("wiz-category").value);
    fd.set("reporter_name", name);
    fd.set("reporter_contact", contact);
    fd.set("description", document.getElementById("wiz-description").value.trim());
    fd.set("place", document.getElementById("wiz-place").value.trim());
    const city = document.getElementById("wiz-city").value.trim();
    if (city) fd.set("city", city);
    if (wizLat !== null && wizLng !== null) {
      fd.set("lat", String(wizLat));
      fd.set("lng", String(wizLng));
    }
    const occ = document.getElementById("wiz-occurred").value;
    fd.set("occurred_at", occ ? new Date(occ).toISOString() : new Date().toISOString());
    if (wizKind === "found") {
      const priv = document.getElementById("wiz-private").value.trim();
      if (priv) fd.set("private_detail", priv);
    }
    if (wizardClaimId) fd.set("suggested_report_id", String(wizardClaimId));
    const file = document.getElementById("wiz-photo").files && document.getElementById("wiz-photo").files[0];
    if (file) fd.set("image", file);

    const btn = document.getElementById("wiz-submit-btn");
    btn.disabled = true;
    btn.textContent = "Submitting...";
    try {
      const res = await apiFetch("/api/reports", { method: "POST", body: fd });
      saveReportToDevice({
        id: res.report.id,
        token: res.report_token,
        kind: res.report.kind,
        category: res.report.category,
        summary: res.report.short_summary,
      });
      storageSet("lf_report_draft", "");
      document.getElementById("report-wizard-form").hidden = true;
      document.getElementById("wiz-success-box").hidden = false;
      document.getElementById("wiz-success-number").textContent = `Report #${res.report.id} (${res.matches_found} potential match(es) found)`;
      document.getElementById("wiz-secret-key").textContent = res.report_token;
      selectedDeviceReportId = res.report.id;
      const successHeading = document.querySelector("#wiz-success-box h2");
      if (successHeading) successHeading.focus();
      refreshBell();
    } catch (err) {
      setStatus(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Submit report";
    }
  });

  document.getElementById("wiz-copy-key-btn").addEventListener("click", (e) => {
    const txt = document.getElementById("wiz-secret-key").textContent.trim();
    copyWithFeedback(e.currentTarget, txt, "Secret key");
  });

  /* MY REPORTS */
  document.getElementById("add-device-report-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const id = parseInt(document.getElementById("add-rep-id").value, 10);
    const token = document.getElementById("add-rep-key").value.trim();
    if (!id || !token) return;
    saveReportToDevice({ id, token, kind: "lost", category: "other", summary: `Report #${id}` });
    document.getElementById("add-device-report-form").reset();
    selectedDeviceReportId = id;
    loadMyReports();
    refreshBell();
  });

  async function loadMyReports() {
    const listWrap = document.getElementById("saved-reports-list");
    const detailWrap = document.getElementById("selected-report-detail");
    const saved = getSavedReports();
    listWrap.textContent = "";

    if (saved.length === 0) {
      detailWrap.hidden = true;
      listWrap.appendChild(createEl("p", "muted", "No reports saved on this device yet. Submit a report or add one above."));
      return;
    }

    if (!selectedDeviceReportId || !saved.some((r) => r.id === selectedDeviceReportId)) {
      selectedDeviceReportId = saved[0].id;
    }

    saved.forEach((rep) => {
      const card = createEl("article", "card");
      card.appendChild(createEl("strong", "", `Report #${rep.id} — ${rep.summary || "Saved report"}`));
      const btn = createEl("button", "btn btn-secondary btn-sm", "Open details");
      btn.type = "button";
      btn.addEventListener("click", () => {
        selectedDeviceReportId = rep.id;
        openSavedReport(rep);
      });
      card.appendChild(btn);
      listWrap.appendChild(card);
    });

    const active = saved.find((r) => r.id === selectedDeviceReportId);
    if (active) openSavedReport(active);
  }

  document.getElementById("remove-device-btn").addEventListener("click", () => {
    if (!selectedDeviceReportId) return;
    removeReportFromDevice(selectedDeviceReportId);
    selectedDeviceReportId = null;
    loadMyReports();
  });

  async function openSavedReport(rep) {
    const detailWrap = document.getElementById("selected-report-detail");
    detailWrap.hidden = false;
    document.getElementById("selected-report-title").textContent = `Report #${rep.id}`;

    const tlWrap = document.getElementById("my-timeline-list");
    const notifWrap = document.getElementById("my-report-notifs");
    const matchWrap = document.getElementById("my-report-matches");
    const stepper = document.getElementById("selected-report-stepper");
    tlWrap.textContent = "";
    notifWrap.textContent = "";
    matchWrap.textContent = "";
    stepper.textContent = "";

    try {
      const [timeline, notifs, allMatches] = await Promise.all([
        apiFetch(`/api/reports/${rep.id}/timeline`, { headers: { "X-Report-Token": rep.token } }),
        apiFetch("/api/notifications", { headers: { "X-Report-Token": rep.token } }),
        apiFetch("/api/matches"),
      ]);

      const myMatches = allMatches.filter((m) => m.lost_report_id === rep.id || m.found_report_id === rep.id);
      const stepsDone = timeline.map((e) => e.step);
      [
        ["Reported", stepsDone.includes("reported")],
        ["Match found", myMatches.length > 0],
        ["Verified", stepsDone.includes("verification_passed") || myMatches.some((m) => ["verified", "returned"].includes(m.status))],
        ["Handed over", stepsDone.includes("recovered") || myMatches.some((m) => m.status === "returned")],
      ].forEach(([label, done]) => {
        stepper.appendChild(createEl("li", `step-pill${done ? " done" : ""}`, label));
      });

      timeline.forEach((ev) => {
        const li = createEl("li");
        li.appendChild(createEl("strong", "", ev.detail));
        li.appendChild(createEl("div", "muted small-text", new Date(ev.created_at).toLocaleString()));
        tlWrap.appendChild(li);
      });
      if (!timeline.length) tlWrap.appendChild(createEl("li", "muted", "No timeline events yet."));

      notifs.forEach((n) => {
        const d = createEl("div", "notif-item");
        d.appendChild(createEl("p", "", n.message));
        notifWrap.appendChild(d);
      });
      if (!notifs.length) notifWrap.appendChild(createEl("p", "muted", "No notifications yet."));

      if (!myMatches.length) {
        matchWrap.appendChild(createEl("p", "muted", "No matches yet. We will alert you when something similar appears."));
        return;
      }

      myMatches.forEach((m) => {
        const card = createEl("article", "card");
        const top = createEl("div", "badge-row");
        top.appendChild(createEl("span", "badge", `Match #${m.id} · ${m.score}%`));
        top.appendChild(createEl("span", "badge", m.status));
        if (m.method === "fallback") top.appendChild(createEl("span", "badge", "Basic matching"));
        if (m.is_sample) top.appendChild(createEl("span", "badge badge-sample", "Sample"));
        card.appendChild(top);

        const bars = createEl("div", "breakdown-grid");
        [
          ["Text", m.text_score],
          ["Image", m.image_score],
          ["Time", m.time_score],
          ["Location", m.location_score],
        ].forEach(([lbl, val]) => {
          const row = createEl("div");
          row.appendChild(createEl("span", "", val === null ? `${lbl}: N/A` : `${lbl}: ${val}%`));
          const p = document.createElement("progress");
          p.className = "score-progress";
          p.max = 100;
          p.value = val || 0;
          p.setAttribute("aria-label", val === null ? `${lbl} score not available` : `${lbl} match score: ${val}%`);
          row.appendChild(p);
          bars.appendChild(row);
        });
        card.appendChild(bars);

        (m.reasons || [m.reason]).forEach((r) => card.appendChild(createEl("p", "muted small-text", r)));

        if (m.lost_report_id === rep.id && ["suggested", "verification_pending"].includes(m.status)) {
          const vBtn = createEl("button", "btn btn-primary btn-sm", "Verify it's yours");
          vBtn.type = "button";
          vBtn.addEventListener("click", () => {
            window.location.hash = `#/verify/${m.id}`;
          });
          card.appendChild(vBtn);
        }

        if (m.found_report_id === rep.id && ["verified", "handover_pending"].includes(m.status)) {
          const hForm = createEl("form", "hero-search-form");
          const pinInput = document.createElement("input");
          pinInput.type = "text";
          pinInput.maxLength = 6;
          pinInput.placeholder = "Enter the 6-digit code from the owner";
          pinInput.setAttribute("aria-label", "Enter the 6-digit code from the owner");
          const hBtn = createEl("button", "btn btn-primary btn-sm", "Confirm handover");
          hBtn.type = "submit";
          hForm.appendChild(pinInput);
          hForm.appendChild(hBtn);
          hForm.addEventListener("submit", async (e) => {
            e.preventDefault();
            try {
              await apiFetch(`/api/matches/${m.id}/handover`, {
                method: "POST",
                headers: { "Content-Type": "application/json", "X-Report-Token": rep.token },
                body: JSON.stringify({ pin: pinInput.value.trim() }),
              });
              setStatus("Handover confirmed! Item marked as returned.", "success");
              openSavedReport(rep);
            } catch (err) {
              setStatus(err.message, "error");
            }
          });
          card.appendChild(hForm);
        }

        matchWrap.appendChild(card);
      });
    } catch (err) {
      setStatus(err.message, "error");
    }
  }

  /* VERIFY */
  async function loadVerifyView(matchId) {
    activeVerifyMatchId = matchId;
    const qWrap = document.getElementById("verify-questions-cards");
    const outcome = document.getElementById("verify-result-banner");
    const pinCard = document.getElementById("verify-pin-card");
    const form = document.getElementById("verify-form");
    qWrap.textContent = "";
    outcome.hidden = true;
    pinCard.hidden = true;

    try {
      const data = await apiFetch(`/api/matches/${matchId}/questions`);
      document.getElementById("verify-attempts-left").textContent = `Attempts left: ${Math.max(0, data.max_attempts - data.attempts_used)}`;
      data.questions.forEach((q, idx) => {
        const card = createEl("div", "card field");
        const lbl = createEl("label", "", `Question ${idx + 1}: ${q}`);
        lbl.htmlFor = `v-ans-${idx}`;
        const inp = document.createElement("input");
        inp.type = "text";
        inp.id = `v-ans-${idx}`;
        inp.required = true;
        inp.maxLength = 300;
        card.appendChild(lbl);
        card.appendChild(inp);
        qWrap.appendChild(card);
      });
      form.hidden = data.status === "locked" || data.status === "verified";
    } catch (err) {
      setStatus(err.message, "error");
    }
  }

  document.getElementById("verify-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!activeVerifyMatchId) return;
    const saved = getSavedReports();
    const active = saved.find((r) => r.id === selectedDeviceReportId) || saved[0];
    if (!active) {
      setStatus("Please add your lost report in My Reports first.", "error");
      return;
    }
    const answers = Array.from(document.querySelectorAll("#verify-questions-cards input")).map((i) => i.value.trim());
    if (answers.some((a) => !a)) {
      setStatus("Please answer every question.", "error");
      return;
    }

    try {
      const res = await apiFetch(`/api/matches/${activeVerifyMatchId}/verify`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Report-Token": active.token },
        body: JSON.stringify({ answers }),
      });
      document.getElementById("verify-attempts-left").textContent = `Attempts left: ${res.attempts_remaining}`;
      const outcome = document.getElementById("verify-result-banner");
      outcome.hidden = false;
      if (res.passed) {
        outcome.className = "outcome-box verified";
        outcome.textContent = "Verified";
        document.getElementById("verify-form").hidden = true;
        if (res.handover_pin) {
          document.getElementById("verify-pin-value").textContent = res.handover_pin;
          document.getElementById("verify-pin-card").hidden = false;
          const pinHeading = document.querySelector("#verify-pin-card h2");
          if (pinHeading) pinHeading.focus();
        } else {
          outcome.focus();
        }
      } else if (res.locked) {
        outcome.className = "outcome-box locked";
        outcome.textContent = "Locked";
        document.getElementById("verify-form").hidden = true;
        outcome.focus();
      } else {
        outcome.className = "outcome-box failed";
        outcome.textContent = `Not verified — Attempts left: ${res.attempts_remaining}`;
        outcome.focus();
      }
      refreshBell();
    } catch (err) {
      setStatus(err.message, "error");
    }
  });

  document.getElementById("verify-copy-pin-btn").addEventListener("click", (e) => {
    const pin = document.getElementById("verify-pin-value").textContent.trim();
    copyWithFeedback(e.currentTarget, pin, "Handover PIN");
  });

  /* BELL */
  const bellBtn = document.getElementById("bell-btn");
  const popover = document.getElementById("notifications-popover");
  async function refreshBell() {
    const list = document.getElementById("notifications-list");
    const badge = document.getElementById("unread-badge");
    const saved = getSavedReports();
    const active = saved.find((r) => r.id === selectedDeviceReportId) || saved[0];
    list.textContent = "";
    if (!active) {
      badge.hidden = true;
      list.appendChild(createEl("p", "muted", "Submit or add a report to see notifications."));
      return;
    }
    try {
      const items = await apiFetch("/api/notifications", { headers: { "X-Report-Token": active.token } });
      const unread = items.filter((n) => !n.is_read).length;
      badge.textContent = String(unread);
      badge.hidden = unread === 0;
      if (!items.length) list.appendChild(createEl("p", "muted", "No notifications yet."));
      items.forEach((n) => {
        const d = createEl("div", "notif-item");
        d.appendChild(createEl("p", "", n.message));
        d.appendChild(createEl("span", "muted small-text", timeAgo(n.created_at)));
        list.appendChild(d);
      });
    } catch (_) {
      badge.hidden = true;
    }
  }
  function closePopover(returnFocus) {
    if (popover.hidden) return;
    popover.hidden = true;
    bellBtn.setAttribute("aria-expanded", "false");
    if (returnFocus) bellBtn.focus();
  }
  bellBtn.addEventListener("click", () => {
    const willOpen = popover.hidden;
    popover.hidden = !willOpen;
    bellBtn.setAttribute("aria-expanded", willOpen ? "true" : "false");
    if (willOpen) refreshBell();
  });
  document.getElementById("close-notifs-btn").addEventListener("click", () => closePopover(true));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !popover.hidden) closePopover(true);
  });
  document.addEventListener("click", (e) => {
    if (!popover.hidden && !popover.contains(e.target) && !bellBtn.contains(e.target)) {
      closePopover(false);
    }
  });
  document.getElementById("refresh-notifs-btn").addEventListener("click", refreshBell);

  async function boot() {
    try {
      const cats = await apiFetch("/api/categories");
      if (Array.isArray(cats) && cats.length) categories = cats;
    } catch (_) {}
    navigate();
    refreshBell();
  }

  boot();
})();
