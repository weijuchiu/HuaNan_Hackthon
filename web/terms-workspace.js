"use strict";

const publicNewsBrands = new Set([...Object.keys(cancellationReports),
  "World Gym", "健身工廠", "中華電信", "台灣大哥大", "遠傳電信", "KKBOX", "Microsoft 365",
  "Google One", "Apple Music", "ChatGPT Plus", "Uber Eats", "Nintendo Switch Online"]);
const maxContractFiles = 8;
const maxContractFileBytes = 8 * 1024 * 1024;
const maxContractTotalText = 1200000;
const contractTypes = {pdf: "application/pdf", docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document"};
function termsBrandKey(value) {
  return value.normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase();
}

function setupTermsWorkspace(subscriptionList) {
  const termsPanel = document.querySelector("[data-terms-brands]");
  const knownBrands = new Map(Object.entries(JSON.parse(termsPanel?.dataset.termsBrands || "{}")));
  const input = document.getElementById("terms-input");
  const files = document.getElementById("contract-files");
  const profile = document.getElementById("contract-profile");
  const queue = document.getElementById("contract-file-queue");
  const fileList = document.getElementById("contract-file-list");
  const fileStatus = document.getElementById("contract-files-status");
  const pickerStatus = document.getElementById("contract-picker-status");
  const result = document.getElementById("terms-result");
  const scan = document.getElementById("examine-terms");
  const example = document.getElementById("example-terms");
  let selectedFiles = [];
  let scanRequest = null;

  function resetScan() {
    scanRequest?.abort();
    scanRequest = null;
    result.replaceChildren();
    scan.disabled = false;
    example.disabled = false;
  }
  function clearContracts() {
    resetScan();
    input.value = "";
    files.value = "";
    selectedFiles = [];
    pickerStatus.hidden = true;
    renderFileQueue();
  }
  function renderFileQueue() {
    const pasted = Boolean(input.value.trim());
    const count = selectedFiles.length + Number(pasted);
    queue.hidden = !count;
    fileStatus.textContent = `我的文件 · ${count} 份待檢查`;
    const line = (name, id) => `<li><span>${escapeHtml(name)}</span><button type="button" class="feedback-button" data-remove-contract="${id}" aria-label="移除 ${escapeHtml(name)}">移除</button></li>`;
    fileList.innerHTML = selectedFiles.map((file, index) => line(file.name, index)).join("") +
      (pasted ? line("貼上的條文", "pasted") : "");
  }
  files.addEventListener("change", () => {
    const combined = new Map([...selectedFiles, ...files.files].map(file =>
      [JSON.stringify([file.name, file.size, file.lastModified]), file]));
    selectedFiles = [...combined.values()].slice(0, maxContractFiles);
    files.value = "";
    pickerStatus.hidden = combined.size <= maxContractFiles;
    pickerStatus.textContent = "最多保留 8 個檔案。請先移除目前的文件，再加入其他檔案。";
    resetScan();
    renderFileQueue();
  });
  fileList.addEventListener("click", event => {
    const button = event.target.closest("[data-remove-contract]");
    if (!button) return;
    if (button.dataset.removeContract === "pasted") input.value = "";
    else selectedFiles.splice(Number(button.dataset.removeContract), 1);
    resetScan();
    pickerStatus.hidden = true;
    renderFileQueue();
    files.focus();
  });
  profile.addEventListener("change", resetScan);
  input.addEventListener("input", () => {
    resetScan();
    renderFileQueue();
  });
  document.getElementById("clear-terms").addEventListener("click", () => {
    clearContracts();
    input.focus();
  });
  example.addEventListener("click", () => {
    inspectContracts(sampleLongContract(), [], "gym", true);
  });

  async function readContract(file, signal) {
    const extension = file.name.split(".").pop().toLowerCase();
    if (!file.size || file.size > maxContractFileBytes) throw new Error("檔案為空，或超過 8 MB。");
    if (extension === "txt") {
      let text;
      try {
        text = new TextDecoder("utf-8", {fatal: true}).decode(await file.arrayBuffer());
      } catch {
        throw new Error("請將文字檔另存為 UTF-8。");
      }
      if (text.length > MAX_CONTRACT_TEXT) throw new Error("超過 40 萬字，請分檔。");
      return {sections: text.trim() ? [{label: "文字檔", text}] : [], unreadable: []};
    }
    if (!Object.hasOwn(contractTypes, extension)) throw new Error("請選 PDF、DOCX 或 TXT。");
    const response = await fetch("/api/contracts/extract", {
      method: "POST", headers: {"Content-Type": contractTypes[extension]}, body: file, signal,
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "本機文字擷取失敗。");
    return data;
  }

  async function inspectContracts(documents, selected, scanProfile, simulated = false) {
    resetScan();
    const request = new AbortController();
    scanRequest = request;
    scan.disabled = true;
    example.disabled = true;
    result.textContent = "正在本機讀取文件並逐條檢查…";
    const warnings = [];
    const countText = sections => sections.reduce((length, section) => length + section.text.length, 0);
    let chars = documents.reduce((length, doc) => length + countText(doc.sections), 0);
    try {
      for (const file of selected) {
        try {
          const {sections, unreadable} = await readContract(file, request.signal);
          if (request.signal.aborted) return;
          const added = countText(sections);
          if (!added) throw new Error("找不到可擷取文字。掃描件請先轉成可搜尋 PDF 或 TXT。");
          if (chars + added > maxContractTotalText) throw new Error("合計超過 120 萬字，請改為分批檢查。");
          chars += added;
          documents.push({name: file.name, sections});
          if (unreadable.length) warnings.push(`${file.name}｜${unreadable.join("、")}無可擷取文字，請核對掃描頁。`);
        } catch (error) {
          if (request.signal.aborted) return;
          warnings.push(`${file.name}｜${error.message}`);
        }
      }
      result.replaceChildren();
      const heading = document.createElement("h3");
      heading.textContent = simulated ? "健身房合約範例結果" : "我的文件檢查結果";
      const report = document.createElement("div");
      result.append(heading, report);
      renderContractReport(report, documents, warnings, chars, scanProfile);
    } finally {
      if (scanRequest === request) {
        scanRequest = null;
        scan.disabled = false;
        example.disabled = false;
      }
    }
  }
  scan.addEventListener("click", () => {
    const documents = input.value.trim() ? [{name: "貼上的條文", sections: [{label: "全文", text: input.value}]}] : [];
    if (!selectedFiles.length && !documents.length) {
      resetScan();
      result.textContent = "請先選擇文件或貼上完整條文。";
      return;
    }
    inspectContracts(documents, [...selectedFiles], profile.value);
  });

  window.addEventListener("pagehide", clearContracts);
  setupOfficialTerms();
  const updateTermsSearch = setupTermsSearch();
  const updateSubscriptionNews = setupPublicNews(subscriptionList);
  return {
    updateSubscriptionNews,
    updateTermsSubscriptions(subscriptions) {
      const grouped = new Map();
      const unmatched = new Set();
      for (const item of subscriptions) {
        if (!item.canonical_name) continue;
        const key = termsBrandKey(item.canonical_name);
        const name = knownBrands.get(key);
        if (!name) {
          unmatched.add(key);
          continue;
        }
        if (!grouped.has(name)) grouped.set(name, {name, ended: true, aliases: new Set()});
        const group = grouped.get(name);
        group.ended = group.ended && item.status === "ended";
        group.aliases.add(key);
      }
      const services = [...grouped.values()].sort((a, b) => a.name.localeCompare(b.name, "zh-TW"));
      updateTermsSearch(services, unmatched.size);
    },
  };
}

function setupTermsSearch() {
  const form = document.getElementById("terms-search-form");
  const field = document.getElementById("terms-search-brand");
  const results = document.getElementById("terms-search-results");
  const report = document.getElementById("terms-search-report");
  let request = null;
  let candidates = [];

  function reset() {
    request?.abort();
    request = null;
    candidates = [];
    results.replaceChildren();
    report.replaceChildren();
  }
  async function send(endpoint, payload, signal) {
    const response = await fetch(endpoint, {method: "POST", signal, headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload)});
    if (response.status === 404 && endpoint === "/api/terms/check") {
      throw new Error("目前的本機服務未提供批次查詢。請重啟本機網站後再試，也可展開單一品牌搜尋。");
    }
    const data = await response.json();
    if (!response.ok) {
      const error = new Error(data.error || "目前無法取得資料。");
      error.status = response.status;
      throw error;
    }
    return data;
  }
  const updateBatch = setupTermsBatch(send, brand => {
    form.closest("details").open = true;
    field.value = brand;
    reset();
    field.focus();
  });
  field.addEventListener("input", reset);
  window.addEventListener("pagehide", reset);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const brand = field.value.trim();
    if (!brand) return;
    reset();
    const active = new AbortController();
    request = active;
    results.textContent = "正在連網搜尋條款…";
    let showFallback = false;
    try {
      const data = await send("/api/terms/search", {brand}, active.signal);
      if (active.signal.aborted) return;
      candidates = data.results;
      showFallback = !candidates.some(candidate => candidate.official);
      results.innerHTML = candidates.length ? candidates.map((candidate, index) => `<article class="terms-finding">
        <strong>${escapeHtml(candidate.title)}</strong><p>${candidate.official ? "官方來源 · " : ""}${escapeHtml(candidate.host)}</p>
        <div class="terms-actions"><a href="${escapeHtml(candidate.url)}" target="_blank" rel="noreferrer">開啟來源 ↗</a>
        ${candidate.readable === false ? "" : `<button class="button button-secondary" type="button" data-terms-candidate="${index}">確認來源並擷取</button>`}</div>
      </article>`).join("") : "<p>這次未找到符合的條款頁。</p>";
    } catch (error) {
      if (active.signal.aborted) return;
      results.textContent = error.message;
      showFallback = error.status === 502;
    }
    if (showFallback) {
      const fallback = `https://duckduckgo.com/?q=${encodeURIComponent(`${brand} 台灣 使用條款 訂閱`)}`;
      results.insertAdjacentHTML("beforeend", `<p><a href="${escapeHtml(fallback)}" target="_blank" rel="noreferrer">開啟網頁搜尋 ↗</a></p>`);
    }
  });
  results.addEventListener("click", async event => {
    const button = event.target.closest("[data-terms-candidate]");
    const candidate = button && candidates[Number(button.dataset.termsCandidate)];
    if (!candidate) return;
    request?.abort();
    const active = new AbortController();
    request = active;
    report.textContent = "正在擷取所選頁面…";
    try {
      const data = await send("/api/terms/read", {url: candidate.url}, active.signal);
      if (active.signal.aborted) return;
      const fetched = new Intl.DateTimeFormat("zh-TW", {timeZone: "Asia/Taipei", dateStyle: "medium", timeStyle: "medium"})
        .format(new Date(data.fetched_at));
      report.innerHTML = `<p><a href="${escapeHtml(data.source_url)}" target="_blank" rel="noreferrer">查看所選來源 ↗</a> · 擷取時間 ${escapeHtml(fetched)}（台灣時間）</p>`;
      const findings = document.createElement("div");
      report.append(findings);
      renderContractReport(findings, [{name: data.title, sections: data.sections}], [],
        data.sections.reduce((total, section) => total + section.text.length, 0), "general", false);
    } catch (error) {
      if (!active.signal.aborted) report.textContent = error.message;
    }
  });

  return (names, unmatched) => {
    reset();
    field.value = "";
    updateBatch(names, unmatched);
  };
}

function setupTermsBatch(send, retryBrand) {
  const form = document.getElementById("terms-batch-form");
  const services = document.getElementById("terms-services-list");
  const filter = document.getElementById("terms-service-filter");
  const noMatch = document.getElementById("terms-service-no-match");
  const current = document.getElementById("terms-current-services");
  const history = document.getElementById("terms-history-services");
  const ended = document.getElementById("terms-ended-services");
  const historySummary = document.getElementById("terms-history-summary");
  const note = document.getElementById("terms-services-note");
  const selection = document.getElementById("terms-batch-selection");
  const submit = document.getElementById("terms-batch-submit");
  const stop = document.getElementById("terms-batch-stop");
  const status = document.getElementById("terms-batch-status");
  const results = document.getElementById("terms-batch-results");
  const clock = new Intl.DateTimeFormat("zh-TW", {timeZone: "Asia/Taipei", dateStyle: "medium", timeStyle: "short"});
  let request = null;

  const checked = () => Array.from(services.querySelectorAll("input:checked"), box => box.value);
  function filterServices() {
    const query = termsBrandKey(filter.value);
    for (const label of services.querySelectorAll("label")) {
      label.hidden = !label.dataset.searchNames.includes(query);
    }
    current.hidden = !current.querySelector("label:not([hidden])");
    history.hidden = !ended.querySelector("label:not([hidden])");
    if (query && !history.hidden) history.open = true;
    noMatch.hidden = !current.hidden || !history.hidden;
  }
  function updateSelection() {
    const names = checked();
    selection.textContent = names.length ? `已勾選 ${names.length} 家 · ${names.join("、")}` : "尚未勾選品牌。";
    submit.disabled = Boolean(request) || !names.length;
    stop.hidden = !request;
    for (const box of services.querySelectorAll("input")) box.disabled = Boolean(request);
  }

  services.addEventListener("change", updateSelection);
  filter.addEventListener("input", filterServices);
  results.addEventListener("click", event => {
    const retry = event.target.closest("[data-retry-terms-brand]");
    if (retry) retryBrand(retry.dataset.retryTermsBrand);
  });
  stop.addEventListener("click", () => request?.abort());
  window.addEventListener("pagehide", () => request?.abort());
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const names = checked();
    if (!names.length || request) return;
    const active = new AbortController();
    request = active;
    updateSelection();
    results.replaceChildren();
    status.hidden = false;
    status.textContent = `已完成 0／${names.length} 家`;
    const rows = names.map(name => {
      const row = document.createElement("article");
      row.className = "terms-batch-result";
      const heading = document.createElement("h4");
      heading.textContent = name;
      const body = document.createElement("div");
      body.textContent = "等待查詢";
      row.append(heading, body);
      results.append(row);
      return body;
    });
    let next = 0;
    let done = 0;
    async function checkNext() {
      while (!active.signal.aborted && next < names.length) {
        const index = next++;
        const body = rows[index];
        body.textContent = "查詢中…";
        try {
          const data = await send("/api/terms/check", {brand: names[index]}, active.signal);
          if (!active.signal.aborted) renderBatchTerms(body, data, clock, names[index]);
        } catch (error) {
          if (!active.signal.aborted) showTermsRetry(body, names[index], error.message || "查詢失敗，可稍後重試。");
        }
        if (!active.signal.aborted) {
          done++;
          status.textContent = `已完成 ${done}／${names.length} 家`;
        }
      }
    }
    await Promise.all([checkNext(), checkNext()]);
    if (request !== active) return;
    if (active.signal.aborted) {
      status.textContent = `已停止 · 完成 ${done}／${names.length} 家`;
      for (const body of rows) {
        if (["查詢中…", "等待查詢"].includes(body.textContent)) body.textContent = "未完成查詢";
      }
    }
    request = null;
    updateSelection();
  });

  return (subscriptions, unmatched) => {
    request?.abort();
    request = null;
    status.hidden = true;
    results.replaceChildren();
    filter.value = "";
    history.open = false;
    current.replaceChildren();
    ended.replaceChildren();
    let pastCount = 0;
    for (const {name, ended: historical, aliases} of subscriptions) {
      const label = document.createElement("label");
      label.className = "feedback-button";
      label.dataset.searchNames = [termsBrandKey(name), ...aliases].join("\n");
      const box = document.createElement("input");
      box.type = "checkbox";
      box.value = name;
      label.append(box, name);
      (historical ? ended : current).append(label);
      if (historical) pastCount++;
    }
    form.hidden = !subscriptions.length;
    historySummary.textContent = `歷史訂閱（${pastCount}）`;
    const summary = subscriptions.length ? `可批次查詢 ${subscriptions.length} 個品牌 · 目前 ${subscriptions.length - pastCount} 項 · 歷史 ${pastCount} 項。`
      : "本次沒有符合已知官方來源的品牌。";
    note.textContent = unmatched ? `${summary} 另有 ${unmatched} 個名稱尚未核對官網，可確認公開品牌後到下方搜尋。`
      : subscriptions.length ? summary : "先匯入並確認資料，即可批次查詢有官方來源的訂閱。";
    filterServices();
    updateSelection();
  };
}

function showTermsRetry(body, brand, message) {
  body.innerHTML = `<p>${escapeHtml(message)}</p>
    <button type="button" class="feedback-button" data-retry-terms-brand="${escapeHtml(brand)}">修改品牌名稱重查</button>`;
}

function officialTermsLinks(sources, openedUrl) {
  const alternatives = (sources || []).filter(source => source.url !== openedUrl);
  return alternatives.length ? `<ul>${alternatives.map(source =>
    `<li><a href="${escapeHtml(source.url)}" target="_blank" rel="noreferrer">${escapeHtml(source.title)} ↗</a></li>`
  ).join("")}</ul>` : "";
}

function renderBatchTerms(body, data, clock, brand) {
  if (data.status !== "checked") {
    if (data.official_links?.length) {
      const description = data.status === "official_links" ? "已找到官方訂閱說明。"
        : "已找到官網條款，可開啟原文核對。本次未能自動讀取正文。";
      body.innerHTML = `<p>${description}</p>${officialTermsLinks(data.official_links)}`;
      return;
    }
    const messages = {
      not_found: "找不到可確認為品牌官網的條款。",
      unreadable: "找到候選官網，但目前無法讀取條款正文。",
      unavailable: "搜尋服務暫時無法取得結果，可稍後重試。",
    };
    showTermsRetry(body, brand, messages[data.status] || "目前無法完成查詢。");
    for (const url of data.sources || []) {
      body.insertAdjacentHTML("beforeend", `<p><a href="${escapeHtml(url)}" target="_blank" rel="noreferrer">${escapeHtml(new URL(url).hostname)} 原文 ↗</a></p>`);
    }
    return;
  }
  const document = data.document;
  const region = data.region === "taiwan" ? "台灣官網入口" : "官網入口地區未確認";
  body.innerHTML = `<p>${region} · <a href="${escapeHtml(document.source_url)}" target="_blank" rel="noreferrer">${escapeHtml(document.title)} ↗</a> · 擷取時間 ${escapeHtml(clock.format(new Date(document.fetched_at)))}（台灣時間）</p>${officialTermsLinks(data.official_links, document.source_url)}<div></div>`;
  const chars = document.sections.reduce((sum, section) => sum + section.text.length, 0);
  renderContractReport(body.lastElementChild, [{name: document.title, sections: document.sections}], [], chars, "general", false);
}

function renderContractReport(result, documents, warnings, chars, profile, showLegalReference = true) {
  const reports = documents.map(document => ({
    name: document.name,
    findings: examineContractSections(document.sections, profile).sort((a, b) => Number(b.priority) - Number(a.priority)),
  }));
  const total = reports.reduce((count, report) => count + report.findings.length, 0);
  let rendered = 0;
  // Render another batch on demand so very long contracts can keep all findings accessible.
  function renderNext() {
    rendered += 60;
    let remaining = rendered;
    result.innerHTML = `<p><strong>已讀取 ${reports.length} 份 · ${chars.toLocaleString("zh-TW")} 字 · ${total} 項疑點</strong></p>
      ${showLegalReference ? "" : '<p class="subtle">同一官網可能收錄多地區條文。請依摘錄上下文與實際簽約版本確認適用地區。</p>'}
      ${warnings.length ? `<ul class="contract-warnings">${warnings.map(message => `<li>${escapeHtml(message)}</li>`).join("")}</ul>` : ""}
      ${reports.map(report => {
        const visible = report.findings.slice(0, Math.max(0, remaining));
        remaining -= visible.length;
        return `<section class="contract-report"><h3>${escapeHtml(report.name)} <small>${report.findings.length} 項</small></h3>
          ${visible.map(finding => `<article class="terms-finding">
            <strong>${finding.priority ? "優先核對 · " : ""}${escapeHtml(finding.title)}</strong>
            <p class="subtle">${escapeHtml([finding.location, finding.article, `第 ${finding.line} 行`].filter(Boolean).join(" · "))}</p>
            ${showLegalReference ? "" : `<p class="subtle">${["class_action", "arbitration", "complaint_waiver"].includes(finding.code) ? "管轄或爭議條款 · 適用地區待核對" : "適用地區請核對簽約版本"}</p>`}
            <blockquote>${escapeHtml(finding.excerpt)}</blockquote><p>${escapeHtml(finding.action)}</p>
            ${showLegalReference ? `<a href="${escapeHtml(finding.reference)}" target="_blank" rel="noreferrer">${profile === "gym" ? "查閱健身中心定型化契約規範" : "查閱消保法第 12 條"} ↗</a>` : ""}
          </article>`).join("") || (!report.findings.length ? "<p>未命中目前規則。仍請核對原始合約與附件。</p>" : "")}</section>`;
      }).join("")}`;
    if (rendered < total) {
      const more = document.createElement("button");
      more.type = "button";
      more.className = "button button-secondary";
      more.textContent = `再顯示 60 項（已顯示 ${rendered}／${total}）`;
      more.addEventListener("click", renderNext);
      result.append(more);
    }
  }
  renderNext();
}

function setupOfficialTerms() {
  const form = document.getElementById("official-terms-form");
  const source = document.getElementById("official-terms-source");
  const meta = document.getElementById("official-terms-meta");
  const result = document.getElementById("official-terms-result");
  const button = form.querySelector("button");
  let request = null;

  function reset() {
    request?.abort();
    request = null;
    meta.replaceChildren();
    result.replaceChildren();
    button.disabled = !source.value;
  }
  source.addEventListener("change", reset);
  window.addEventListener("pagehide", reset);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    reset();
    const picked = source.selectedOptions[0];
    if (!picked?.value) return;
    const active = new AbortController();
    request = active;
    button.disabled = true;
    meta.textContent = "正在向官網擷取最新可讀正文…";
    try {
      const response = await fetch(`/api/official-terms?source=${encodeURIComponent(picked.value)}`, {
        cache: "no-store", signal: active.signal
      });
      const data = await response.json();
      if (active.signal.aborted) return;
      if (!response.ok) throw new Error(data.error || "目前無法擷取官網條款。");
      const fetched = new Intl.DateTimeFormat("zh-TW", {
        timeZone: "Asia/Taipei", dateStyle: "medium", timeStyle: "medium"
      }).format(new Date(data.fetched_at));
      meta.innerHTML = `<p><strong>${escapeHtml(data.brand)} · ${escapeHtml(data.version)}</strong> · <a href="${escapeHtml(data.source_url)}" target="_blank" rel="noreferrer">查看官方原文 ↗</a></p>
        <p class="subtle">擷取時間 <time datetime="${escapeHtml(data.fetched_at)}">${escapeHtml(fetched)}（台灣時間）</time></p>
        ${data.source_dates.length ? `<details class="source-tools"><summary>原文提到的日期</summary>
          <p>${escapeHtml(data.source_dates.join("、"))}</p><p class="subtle">日期用途請查原文確認。</p></details>` : ""}`;
      const length = data.sections.reduce((total, section) => total + section.text.length, 0);
      renderContractReport(result, [{name: data.title, sections: data.sections}], [], length, "general", false);
    } catch (error) {
      if (active.signal.aborted) return;
      meta.innerHTML = `<p>${escapeHtml(error.message)} <a href="${escapeHtml(picked.dataset.officialUrl)}" target="_blank" rel="noreferrer">開啟官網 ↗</a></p>`;
    } finally {
      if (request === active) {
        request = null;
        button.disabled = false;
      }
    }
  });
  reset();
}

async function queryPublicNews(brand, signal) {
  try {
    const response = await fetch("/api/public-news", {
      method: "POST", headers: {"Content-Type": "application/json"}, signal,
      body: JSON.stringify({brand}),
    });
    const data = await response.json();
    return response.ok ? {articles: data.articles, fetchedAt: data.fetched_at, partial: data.partial,
        summarySignature: data.summary_signature, highlights: data.highlights, error: "", searchLink: true}
      : {articles: [], error: data.error || "目前無法取得即時新聞。", searchLink: response.status === 502};
  } catch (error) {
    return {articles: [], error: error.message, searchLink: false};
  }
}

function renderNewsMatches(brand, {articles, fetchedAt, partial, error, searchLink}) {
  const url = `https://news.google.com/search?q=${encodeURIComponent(`"${brand}" (退訂 OR 訂閱 OR 扣款 OR 退款 OR 漲價 OR subscription OR billing OR refund) when:90d`)}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant`;
  const fetched = fetchedAt ? new Intl.DateTimeFormat("zh-TW", {
    timeZone: "Asia/Taipei", dateStyle: "medium", timeStyle: "short"
  }).format(new Date(fetchedAt)) : "";
  return `${fetched ? `<p class="subtle">查詢時間 <time datetime="${escapeHtml(fetchedAt)}">${escapeHtml(fetched)}（台灣時間）</time></p>` : ""}
    ${partial ? '<p class="subtle">部分新聞來源暫時未回應，以下顯示已取得的結果。</p>' : ""}
    ${error ? `<p>${escapeHtml(error)}</p>` : articles.length ? articles.map(article => `<article class="terms-finding">
    <strong><a href="${escapeHtml(article.url)}" target="_blank" rel="noreferrer">${escapeHtml(article.title)}</a></strong>
    <p>${escapeHtml(article.date)} · ${escapeHtml(article.publisher)} · ${escapeHtml(article.topics.join("、"))}</p></article>`).join("")
    : "<p>這次未找到相關報導。可試用品牌別名，或開啟 Google 新聞繼續搜尋。</p>"}
    ${searchLink ? `<p><a href="${escapeHtml(url)}" target="_blank" rel="noreferrer">開啟 Google 新聞搜尋 ↗</a></p>` : ""}`;
}

function subscriptionNewsScope(analysis) {
  const brands = new Set();
  const skipped = new Set();
  for (const item of analysis?.subscriptions || []) {
    if (item.status === "ended") continue;
    if (publicNewsBrands.has(item.canonical_name)) brands.add(item.canonical_name);
    else if (item.canonical_name) skipped.add(item.canonical_name);
  }
  return {brands: [...brands].sort(), skipped: [...skipped].sort((a, b) => a.localeCompare(b, "zh-TW"))};
}

function newsWindowLabel(when = new Date()) {
  const first = new Date(when.getTime() - 90 * 86400000);
  return `${first.toISOString().slice(0, 10)} 至 ${when.toISOString().slice(0, 10)}（UTC）`;
}

function renderNewsSummary(content, points, articles, note) {
  const list = document.createElement("ul");
  for (const point of points) {
    const item = document.createElement("li");
    item.append(point.text);
    for (const index of point.sources) {
      const article = articles[index - 1];
      const link = document.createElement("a");
      link.href = article.url;
      link.target = "_blank";
      link.rel = "noreferrer";
      link.textContent = "[" + index + "]";
      link.setAttribute("aria-label", "來源 " + index + "：" + article.title);
      item.append(" ", link);
    }
    list.append(item);
  }
  const detail = document.createElement("p");
  detail.className = "subtle";
  detail.textContent = note;
  content.replaceChildren(list, detail);
}

function showNewsHighlights(content, {articles, highlights}) {
  const sections = [
    ["價格變動", highlights?.price, "本批標題未提供具體漲幅或調整後金額。"],
    ["續訂與退訂", highlights?.renewal, "本批標題未提到具體續訂或退訂問題。"],
  ];
  const details = sections.flatMap(([label, points, empty]) => points?.length
    ? points.map(point => ({text: label + "｜" + point.text, sources: point.sources}))
    : [{text: label + "｜" + empty, sources: []}]);
  renderNewsSummary(content, details, articles, "依本批新聞標題整理，金額及漲幅以各自來源與適用方案為準。");
}

async function showNewsSummary(heading, content, reply, signal) {
  const {articles, summarySignature} = reply;
  heading.textContent = "價格與續訂重點";
  showNewsHighlights(content, reply);
  const supplement = document.createElement("div");
  supplement.className = "subtle";
  supplement.dataset.newsPending = "";
  supplement.textContent = "Gemini 正在補充重點…";
  content.append(supplement);
  try {
    const response = await fetch("/api/public-news/summary", {
      method: "POST", headers: {"Content-Type": "application/json"}, signal,
      body: JSON.stringify({titles: articles.map(article => article.title), signature: summarySignature}),
    });
    if (!response.ok) throw new Error("News summary unavailable");
    const {points} = await response.json();
    if (signal.aborted) return;
    if (!points.length) {
      supplement.remove();
      return;
    }
    supplement.className = "";
    delete supplement.dataset.newsPending;
    renderNewsSummary(supplement, points, articles, "Gemini 補充");
  } catch {
    if (!signal.aborted) {
      delete supplement.dataset.newsPending;
      supplement.textContent = "Gemini 暫時無法補充，以上重點已依新聞標題整理。";
    }
  }
}

function publicNewsResult(brand, range, reply) {
  const historical = Object.hasOwn(cancellationReports, brand) ? cancellationReports[brand] : [];
  return `<p><strong>${escapeHtml(brand)}</strong> · ${escapeHtml(range)}</p>
    ${renderNewsMatches(brand, reply)}
    ${historical.length ? `<details class="terms-finding"><summary>另查已整理的監管紀錄與官方說明</summary>
      ${historical.map(record => `<p><strong>${escapeHtml(record.type)}</strong> · ${escapeHtml(record.region)}${record.date ? ` · ${escapeHtml(record.date)}` : ""}
      <br>${escapeHtml(record.summary)} <a href="${escapeHtml(record.url)}" target="_blank" rel="noreferrer">查看來源 ↗</a></p>`).join("")}</details>` : ""}`;
}

function setupPublicNews(subscriptionList) {
  const form = document.getElementById("public-news-form");
  const input = document.getElementById("report-service");
  const result = document.getElementById("public-report-results");
  const summary = document.getElementById("public-news-summary");
  const summaryHeading = document.getElementById("public-news-summary-title");
  const summaryContent = document.getElementById("public-news-summary-content");
  const note = document.getElementById("public-news-note");
  const initialNote = note.textContent;
  const button = form.querySelector('button[type="submit"]');
  const options = document.getElementById("public-brand-options");
  const run = document.getElementById("csv-news-run");
  const cancel = document.getElementById("csv-news-cancel");
  const scope = document.getElementById("csv-news-scope");
  const status = document.getElementById("csv-news-status");
  const choices = document.getElementById("news-brand-choices");
  const confirmation = document.getElementById("news-confirmation");
  const skippedList = document.getElementById("news-skipped");
  const selection = () => [...choices.querySelectorAll("input:checked")].map(box => box.value);
  for (const brand of [...publicNewsBrands].sort()) options.append(new Option(brand));
  let newsRequest = null;
  let batchRunning = false;

  function updateSelection() {
    const selected = selection();
    run.disabled = batchRunning || !selected.length;
    cancel.hidden = !batchRunning;
    for (const box of choices.querySelectorAll("input")) box.disabled = batchRunning;
    confirmation.textContent = selected.length ? `將送出 ${selected.length} 個公開品牌及固定關鍵字 · ${selected.join("、")}`
      : "請先勾選你要查詢的公開品牌。";
  }

  function endSearch() {
    newsRequest?.abort();
    newsRequest = null;
    batchRunning = false;
    button.disabled = false;
    updateSelection();
  }

  function clearNews() {
    endSearch();
    status.textContent = "";
    result.replaceChildren();
    summary.hidden = true;
    summaryContent.replaceChildren();
    note.textContent = initialNote;
  }

  async function searchSingle(brand, range, request) {
    result.textContent = `正在向 Google 新聞查詢 ${brand} 近 90 天的公開報導…`;
    button.disabled = true;
    const reply = await queryPublicNews(brand, request.signal);
    if (request.signal.aborted) return;
    button.disabled = false;
    result.innerHTML = publicNewsResult(brand, range, reply);
    if (reply.articles.length) {
      summary.hidden = false;
      await showNewsSummary(summaryHeading, summaryContent, reply, request.signal);
    }
  }

  async function searchBatch(brands, range, request) {
    const entries = brands.map(brand => {
      const entry = document.createElement("details");
      const title = document.createElement("summary");
      title.textContent = `${brand} · 等待查詢`;
      title.dataset.pending = brand;
      entry.className = "terms-finding";
      entry.append(title);
      return {brand, entry, title};
    });
    result.replaceChildren(...entries.map(({entry}) => entry));
    let next = 0, completed = 0, failed = 0;
    const updateProgress = () => {
      status.textContent = `${range} · 已查 ${completed}／${brands.length} 個品牌 · ${failed} 個查詢失敗。`;
    };
    async function checkNext() {
      while (next < entries.length && !request.signal.aborted) {
        const {brand, entry, title} = entries[next++];
        const reply = await queryPublicNews(brand, request.signal);
        if (request.signal.aborted) return;
        completed++;
        if (reply.error) failed++;
        const label = reply.error ? "查詢失敗" : reply.articles.length ? `${reply.articles.length} 則報導` : "未找到相關報導";
        title.textContent = `${brand} · ${label}`;
        delete title.dataset.pending;
        entry.insertAdjacentHTML("beforeend", renderNewsMatches(brand, reply));
        entry.open = reply.articles.length > 0;
        updateProgress();
      }
    }
    updateProgress();
    await Promise.all([checkNext(), checkNext()]);
  }

  async function lookUp(brands, fromBatch = false) {
    clearNews();
    if (!brands.length) return;
    const request = new AbortController();
    const range = newsWindowLabel();
    newsRequest = request;
    batchRunning = fromBatch;
    updateSelection();
    if (fromBatch) {
      input.value = brands.length === 1 ? brands[0] : "";
      if (brands.length > 1) note.textContent = `已帶入 ${brands.length} 個公開品牌，下方會依品牌顯示結果。`;
      input.focus({preventScroll: true});
      form.scrollIntoView({block: "center"});
    }
    if (brands.length === 1) await searchSingle(brands[0], range, request);
    else await searchBatch(brands, range, request);
    if (newsRequest === request) endSearch();
  }

  input.addEventListener("input", clearNews);
  choices.addEventListener("change", updateSelection);
  run.addEventListener("click", () => lookUp(selection(), true));
  cancel.addEventListener("click", () => {
    endSearch();
    for (const title of result.querySelectorAll("summary[data-pending]")) {
      title.textContent = `${title.dataset.pending} · 已停止`;
      delete title.dataset.pending;
    }
    if (!result.children.length) result.replaceChildren();
    summaryContent.querySelector("[data-news-pending]")?.remove();
    status.textContent += " 已停止查詢，保留已完成的結果。";
  });
  window.addEventListener("pagehide", () => {
    clearNews();
    input.value = "";
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    const brand = input.value.trim();
    lookUp(brand ? [brand] : []);
  });
  subscriptionList.addEventListener("click", event => {
    const link = event.target.closest("[data-public-report-brand]");
    if (!link) return;
    clearNews();
    input.value = link.dataset.publicReportBrand;
    if (input.value) {
      note.textContent = "已帶入公開品牌名稱。確認後可按下方按鈕查詢。";
      input.focus();
    } else note.textContent = "請填入此商家的公開品牌名稱，再開始查詢。";
  });

  return analysis => {
    if (batchRunning) clearNews();
    const {brands, skipped} = subscriptionNewsScope(analysis);
    choices.replaceChildren(...brands.map(brand => {
      const label = document.createElement("label");
      label.className = "feedback-button";
      const box = document.createElement("input");
      box.type = "checkbox";
      box.value = brand;
      label.append(box, brand);
      return label;
    }));
    choices.hidden = confirmation.hidden = !brands.length;
    skippedList.hidden = !skipped.length;
    skippedList.open = false;
    document.getElementById("news-skipped-title").textContent = `未列入批次的 ${skipped.length} 項訂閱`;
    document.getElementById("news-skipped-list").textContent = skipped.length
      ? `${skipped.join("、")}。這些名稱未確認為可批次查詢的公開品牌，可自行確認公開名稱後單查。` : "";
    updateSelection();
    scope.textContent = !analysis?.subscriptions ? "先分析帳單或載入範例。"
      : brands.length ? `可查詢 ${brands.length} 個公開品牌。`
      : "本次資料沒有可自動查詢的已知公開品牌。可在下方輸入商家的公開名稱。";
  };
}
