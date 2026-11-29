"use strict";

const publicNewsBrands = new Set([...Object.keys(cancellationReports),
  "World Gym", "健身工廠", "中華電信", "台灣大哥大", "遠傳電信", "KKBOX", "Microsoft 365",
  "Google One", "Apple Music", "ChatGPT Plus", "Uber Eats", "Nintendo Switch Online"]);
const maxContractFiles = 8;
const maxContractFileBytes = 8 * 1024 * 1024;
const maxContractTotalText = 1200000;
const contractTypes = {pdf: "application/pdf", docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document"};

function setupTermsWorkspace(subscriptionList) {
  const input = document.getElementById("terms-input");
  const files = document.getElementById("contract-files");
  const profile = document.getElementById("contract-profile");
  const fileStatus = document.getElementById("contract-files-status");
  const result = document.getElementById("terms-result");
  const scan = document.getElementById("examine-terms");
  const initialStatus = fileStatus.textContent;
  let sample = [];
  let scanRequest = null;

  function resetScan() {
    scanRequest?.abort();
    scanRequest = null;
    result.replaceChildren();
    scan.disabled = false;
  }
  function clearContracts() {
    resetScan();
    input.value = "";
    files.value = "";
    sample = [];
    fileStatus.textContent = initialStatus;
  }
  function summarizeFiles() {
    sample = [];
    resetScan();
    const count = files.files.length;
    fileStatus.textContent = count ? `已選擇 ${count} 份文件` : initialStatus;
  }
  files.addEventListener("change", summarizeFiles);
  profile.addEventListener("change", resetScan);
  input.addEventListener("input", resetScan);
  document.getElementById("clear-terms").addEventListener("click", () => {
    clearContracts();
    input.focus();
  });
  document.getElementById("example-terms").addEventListener("click", () => {
    clearContracts();
    sample = sampleLongContract();
    profile.value = "gym";
    fileStatus.textContent = `已帶入 ${sample.length} 份合成文件。含長篇附約，疑點分布在不同條號。`;
    scan.focus();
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

  scan.addEventListener("click", async () => {
    const selected = [...files.files];
    if (!selected.length && !sample.length && !input.value.trim()) {
      result.textContent = "請先選擇文件、貼上整份條文，或帶入長約範例。";
      return;
    }
    if (selected.length > maxContractFiles) {
      result.textContent = "每次最多讀取 8 份檔案，請分批檢查。";
      return;
    }
    resetScan();
    const request = new AbortController();
    scanRequest = request;
    scan.disabled = true;
    result.textContent = "正在本機讀取文件並逐條檢查…";
    const documents = [...sample];
    const warnings = [];
    if (input.value.trim()) documents.push({name: "貼上的條文", sections: [{label: "全文", text: input.value}]});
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
      renderContractReport(result, documents, warnings, chars, profile.value);
    } finally {
      if (scanRequest === request) {
        scanRequest = null;
        scan.disabled = false;
      }
    }
  });

  window.addEventListener("pagehide", clearContracts);
  const updateOfficialTerms = setupOfficialTerms();
  const updateTermsSearch = setupTermsSearch();
  setupPublicNews(subscriptionList);
  return {
    updateCsvNews: setupCsvNews(),
    updateTermsSubscriptions(subscriptions) {
      const names = [...new Set(subscriptions.map(item => item.canonical_name))]
        .sort((a, b) => a.localeCompare(b, "zh-TW"));
      updateTermsSearch(names);
      updateOfficialTerms(names);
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
    const data = await response.json();
    if (!response.ok) {
      const error = new Error(data.error || "目前無法取得資料。");
      error.status = response.status;
      throw error;
    }
    return data;
  }
  const updateBatch = setupTermsBatch(send);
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
      showFallback = true;
      candidates = data.results;
      results.innerHTML = candidates.length ? candidates.map((candidate, index) => `<article class="terms-finding">
        <strong>${escapeHtml(candidate.title)}</strong><p>${escapeHtml(candidate.host)}</p>
        <div class="terms-actions"><a href="${escapeHtml(candidate.url)}" target="_blank" rel="noreferrer">開啟來源 ↗</a>
        <button class="button button-secondary" type="button" data-terms-candidate="${index}">確認來源並擷取</button></div>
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

  return names => {
    reset();
    field.value = "";
    updateBatch(names);
  };
}

function setupTermsBatch(send) {
  const form = document.getElementById("terms-batch-form");
  const services = document.getElementById("terms-services-list");
  const note = document.getElementById("terms-services-note");
  const selection = document.getElementById("terms-batch-selection");
  const submit = document.getElementById("terms-batch-submit");
  const stop = document.getElementById("terms-batch-stop");
  const status = document.getElementById("terms-batch-status");
  const results = document.getElementById("terms-batch-results");
  const clock = new Intl.DateTimeFormat("zh-TW", {timeZone: "Asia/Taipei", dateStyle: "medium", timeStyle: "short"});
  let request = null;

  const checked = () => Array.from(services.querySelectorAll("input:checked"), box => box.value);
  function updateSelection() {
    const names = checked();
    selection.textContent = names.length ? `已勾選 ${names.length} 家 · ${names.join("、")}` : "尚未勾選品牌。";
    submit.disabled = Boolean(request) || !names.length;
    stop.hidden = !request;
    for (const box of services.querySelectorAll("input")) box.disabled = Boolean(request);
  }

  services.addEventListener("change", updateSelection);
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
          if (!active.signal.aborted) renderBatchTerms(body, data, clock);
        } catch (error) {
          if (!active.signal.aborted) body.textContent = error.message || "查詢失敗，可稍後重試。";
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

  return names => {
    request?.abort();
    request = null;
    status.hidden = true;
    results.replaceChildren();
    services.replaceChildren(...names.map(name => {
      const label = document.createElement("label");
      label.className = "feedback-button";
      const box = document.createElement("input");
      box.type = "checkbox";
      box.value = name;
      label.append(box, name);
      return label;
    }));
    form.hidden = !names.length;
    note.textContent = names.length ? `共辨識到 ${names.length} 個訂閱服務，含歷史訂閱。`
      : "目前沒有辨識到訂閱。也可自行輸入公開品牌搜尋。";
    updateSelection();
  };
}

function renderBatchTerms(body, data, clock) {
  if (data.status !== "checked") {
    const messages = {
      not_found: "找不到可確認為品牌官網的條款。",
      unreadable: "找到候選官網，但目前無法讀取條款正文。",
      unavailable: "搜尋服務暫時無法取得結果，可稍後重試。",
    };
    body.textContent = messages[data.status] || "目前無法完成查詢。";
    for (const url of data.sources || []) {
      body.insertAdjacentHTML("beforeend", `<p><a href="${escapeHtml(url)}" target="_blank" rel="noreferrer">${escapeHtml(new URL(url).hostname)} 原文 ↗</a></p>`);
    }
    return;
  }
  const document = data.document;
  const region = data.region === "taiwan" ? "台灣版優先結果" : "未確認為台灣版";
  body.innerHTML = `<p>${region} · <a href="${escapeHtml(document.source_url)}" target="_blank" rel="noreferrer">查看來源 ↗</a> · ${escapeHtml(clock.format(new Date(document.fetched_at)))}（台灣時間）</p><div></div>`;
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
      ${warnings.length ? `<ul class="contract-warnings">${warnings.map(message => `<li>${escapeHtml(message)}</li>`).join("")}</ul>` : ""}
      ${reports.map(report => {
        const visible = report.findings.slice(0, Math.max(0, remaining));
        remaining -= visible.length;
        return `<section class="contract-report"><h3>${escapeHtml(report.name)} <small>${report.findings.length} 項</small></h3>
          ${visible.map(finding => `<article class="terms-finding">
            <strong>${finding.priority ? "優先核對 · " : ""}${escapeHtml(finding.title)}</strong>
            <p class="subtle">${escapeHtml([finding.location, finding.article, `第 ${finding.line} 行`].filter(Boolean).join(" · "))}</p>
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
  const subscriptions = document.getElementById("official-terms-subscriptions");
  const searchField = document.getElementById("terms-search-brand");
  let request = null;

  function reset() {
    request?.abort();
    request = null;
    meta.replaceChildren();
    result.replaceChildren();
    button.disabled = !source.value;
    button.textContent = source.selectedOptions[0]?.hasAttribute("data-search-brand") ? "核對品牌名稱" : "擷取並檢查";
  }
  source.addEventListener("change", reset);
  window.addEventListener("pagehide", reset);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    reset();
    const picked = source.selectedOptions[0];
    if (!picked?.value) return;
    if (picked.hasAttribute("data-search-brand")) {
      searchField.closest("details").open = true;
      searchField.value = picked.dataset.searchBrand;
      searchField.dispatchEvent(new Event("input"));
      searchField.focus();
      return;
    }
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
        <p class="subtle">擷取時間 <time datetime="${escapeHtml(data.fetched_at)}">${escapeHtml(fetched)}（台灣時間）</time>
          ${data.source_dates.length ? ` · 官網標示日期 ${escapeHtml(data.source_dates.join("、"))}` : ""}</p>
        <p class="subtle">使用一般條文規則標出值得核對的段落。請依文件與交易所在地確認適用規定。</p>`;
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
  return names => {
    subscriptions.replaceChildren(...names.map((name, index) => {
      const option = new Option(name, `search-${index}`);
      option.dataset.searchBrand = name;
      return option;
    }));
    subscriptions.hidden = !names.length;
    source.value = "";
    reset();
  };
}

async function queryPublicNews(brand, signal) {
  try {
    const response = await fetch("/api/public-news", {
      method: "POST", headers: {"Content-Type": "application/json"}, signal,
      body: JSON.stringify({brand}),
    });
    const data = await response.json();
    return response.ok ? {articles: data.articles, error: "", searchLink: true}
      : {articles: [], error: data.error || "目前無法取得即時新聞。", searchLink: response.status === 502};
  } catch (error) {
    return {articles: [], error: error.message, searchLink: false};
  }
}

function renderNewsMatches(brand, {articles, error, searchLink}) {
  const url = `https://news.google.com/search?q=${encodeURIComponent(`"${brand}" (退訂 OR 解約 OR 扣款 OR 付款失敗) when:90d`)}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant`;
  return `${error ? `<p>${escapeHtml(error)}</p>` : articles.length ? articles.map(article => `<article class="terms-finding">
    <strong><a href="${escapeHtml(article.url)}" target="_blank" rel="noreferrer">${escapeHtml(article.title)}</a></strong>
    <p>${escapeHtml(article.date)} · ${escapeHtml(article.publisher)} · ${escapeHtml(article.topics.join("、"))}</p></article>`).join("")
    : "<p>目前沒有找到標題同時符合品牌與問題關鍵字的報導。</p>"}
    ${searchLink ? `<p><a href="${escapeHtml(url)}" target="_blank" rel="noreferrer">開啟 Google 新聞搜尋 ↗</a></p>` : ""}`;
}

function csvPublicNewsScope(analysis) {
  const brands = new Set();
  let skipped = 0;
  if (analysis?.source !== "uploaded_csv") return {brands: [], skipped};
  for (const item of analysis.subscriptions) {
    if (item.status === "ended") continue;
    if (publicNewsBrands.has(item.canonical_name)) brands.add(item.canonical_name);
    else skipped += 1;
  }
  return {brands: [...brands].sort(), skipped};
}

function setupCsvNews() {
  const run = document.getElementById("csv-news-run");
  const cancel = document.getElementById("csv-news-cancel");
  const scope = document.getElementById("csv-news-scope");
  const status = document.getElementById("csv-news-status");
  const result = document.getElementById("csv-news-results");
  let brands = [];
  let request = null;

  function stop() {
    request?.abort();
    request = null;
    run.disabled = brands.length === 0;
    cancel.hidden = true;
  }
  cancel.addEventListener("click", () => {
    stop();
    for (const title of result.querySelectorAll("summary[data-pending]")) {
      title.textContent = `${title.dataset.pending} · 已停止`;
      delete title.dataset.pending;
    }
    status.textContent += " 已停止查詢，保留已完成的結果。";
  });
  window.addEventListener("pagehide", stop);
  run.addEventListener("click", async () => {
    if (!brands.length || request) return;
    const active = new AbortController();
    const queue = [...brands];
    const slots = queue.map(brand => {
      const entry = document.createElement("details");
      const title = document.createElement("summary");
      title.textContent = `${brand} · 等待查詢`;
      title.dataset.pending = brand;
      entry.className = "terms-finding";
      entry.append(title);
      return entry;
    });
    request = active;
    run.disabled = true;
    cancel.hidden = false;
    result.replaceChildren(...slots);
    let next = 0, completed = 0, matched = 0, failed = 0;
    const progress = () => {
      status.textContent = `已查 ${completed}／${queue.length} 個品牌 · ${matched} 個有相關報導 · ${failed} 個查詢失敗。`;
    };
    async function checkNext() {
      while (next < queue.length && !active.signal.aborted) {
        const index = next++;
        const brand = queue[index];
        const reply = await queryPublicNews(brand, active.signal);
        if (active.signal.aborted) return;
        completed++;
        if (reply.error) failed++;
        else if (reply.articles.length) matched++;
        const label = reply.error ? "查詢失敗" : reply.articles.length ? `${reply.articles.length} 則報導` : "未找到相關報導";
        const title = slots[index].querySelector("summary");
        title.textContent = `${brand} · ${label}`;
        delete title.dataset.pending;
        slots[index].insertAdjacentHTML("beforeend", renderNewsMatches(brand, reply));
        slots[index].open = reply.articles.length > 0;
        progress();
      }
    }
    progress();
    await Promise.all([checkNext(), checkNext()]);
    if (request === active) stop();
  });

  return analysis => {
    stop();
    const selected = csvPublicNewsScope(analysis);
    brands = selected.brands;
    run.disabled = brands.length === 0;
    status.textContent = "";
    result.replaceChildren();
    scope.textContent = analysis.source !== "uploaded_csv" ? "先到資料來源匯入並分析交易 CSV。"
      : brands.length ? `將查詢 ${brands.length} 個可辨識的公開品牌：${brands.join("、")}。${selected.skipped ? `另有 ${selected.skipped} 項無法辨識為已知品牌，可在下方手動查詢。` : ""}`
      : "這份 CSV 沒有可自動查詢的已知公開品牌。可在下方輸入商家的公開名稱。";
  };
}

function setupPublicNews(subscriptionList) {
  const form = document.getElementById("public-news-form");
  const input = document.getElementById("report-service");
  const result = document.getElementById("public-report-results");
  const note = document.getElementById("public-news-note");
  const initialNote = note.textContent;
  const button = form.querySelector("button");
  const options = document.getElementById("public-brand-options");
  for (const brand of [...publicNewsBrands].sort()) options.append(new Option(brand));
  let newsRequest = null;

  function clearNews() {
    newsRequest?.abort();
    newsRequest = null;
    result.replaceChildren();
    note.textContent = initialNote;
    button.disabled = false;
  }
  input.addEventListener("input", clearNews);
  window.addEventListener("pagehide", () => {
    clearNews();
    input.value = "";
  });

  async function lookUp() {
    clearNews();
    const brand = input.value.trim();
    if (!brand) return;
    const request = new AbortController();
    newsRequest = request;
    button.disabled = true;
    result.textContent = `正在查詢 ${brand} 的近 90 天公開新聞…`;
    const reply = await queryPublicNews(brand, request.signal);
    if (request.signal.aborted) return;
    newsRequest = null;
    button.disabled = false;
    const historical = Object.hasOwn(cancellationReports, brand) ? cancellationReports[brand] : [];
    result.innerHTML = `<p><strong>${escapeHtml(brand)} · 近 90 天</strong></p>
      ${renderNewsMatches(brand, reply)}
      ${historical.length ? `<details class="terms-finding"><summary>另查已整理的監管紀錄與官方說明</summary>
        ${historical.map(record => `<p><strong>${escapeHtml(record.type)}</strong> · ${escapeHtml(record.region)}${record.date ? ` · ${escapeHtml(record.date)}` : ""}
        <br>${escapeHtml(record.summary)} <a href="${escapeHtml(record.url)}" target="_blank" rel="noreferrer">查看來源 ↗</a></p>`).join("")}</details>` : ""}`;
  }

  form.addEventListener("submit", event => {
    event.preventDefault();
    lookUp();
  });
  subscriptionList.addEventListener("click", event => {
    const link = event.target.closest("[data-public-report-brand]");
    if (!link) return;
    clearNews();
    input.value = link.dataset.publicReportBrand;
    if (input.value) lookUp();
    else note.textContent = "請填入此商家的公開品牌名稱，再開始查詢。";
  });
}
