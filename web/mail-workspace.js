"use strict";

const mailFeatures = [
  /\bsubscri(?:be|bed|ption)|\brenew(?:al|ed)?\b|訂閱|續約|續訂|自動扣款|recurring/i,
  /\b(?:receipt|invoice|billed|charged|payment|refund)\b|扣款|收據|發票|付款|退款/i,
  /\b(?:renewed|paid|processed|successful)\b|成功|已扣款|已付款|已續訂/i,
  /\b(?:offer|sale|deal|discount|newsletter|promo)\b|促銷|優惠|特價|折扣|電子報/i,
  /\b(?:one.time|shipping|delivered|retail purchase)\b|單次|已出貨|物流/i,
  /\b(?:will renew|upcoming renewal|renews on|expir(?:es|ing))\b|即將續約|即將續訂|即將到期/i,
  /\b(?:cancellation|cancelled|canceled)\b|取消訂閱|取消續約|解約/i,
];

// Bernoulli Naive Bayes trained at startup from labeled, synthetic signal patterns.
const trainingSignals = {
  subscription: ["1110000", "1100000", "1111000", "1100001", "1000010", "1000001", "1100010", "1000011"],
  other: ["1001000", "0001000", "0110100", "0000100", "0000000", "1101100", "0100000", "1001100", "1101000"],
};
const mailModel = Object.entries(trainingSignals).map(([type, examples]) => ({
  type,
  likelihoods: mailFeatures.map((_, index) =>
    (examples.filter(example => example[index] === "1").length + 1) / (examples.length + 2)),
}));

function classifyMailboxMessage(subject, snippet) {
  const text = `${subject}\n${snippet}`;
  const flags = mailFeatures.map(pattern => pattern.test(text));
  if (!flags[0] || flags[4]) return null;
  const ranked = mailModel.map(model => model.likelihoods.reduce((score, probability, index) =>
    score + Math.log(flags[index] ? probability : 1 - probability), 0));
  if (ranked[0] <= ranked[1]) return null;
  return flags[6] ? "取消或解約通知" : flags[5] ? "續約提醒" : "扣款或續訂收據";
}

const demoPlans = [
  ["iCloud+ 200 GB", 90], ["Apple Music", 165], ["Apple TV+", 250],
  ["Apple Arcade", 220], ["YouTube Premium", 199], ["Disney+", 270],
  ["Spotify Premium", 149], ["Notion Plus", 320], ["Canva Pro", 390],
  ["StudyFlow", 120], ["晨星日曆", 60], ["慢讀書房", 180],
  ["Focus Garden", 80], ["有聲日記", 150], ["Sketch Notes", 130],
  ["山海地圖", 100], ["小廚日常", 110], ["Film Lab", 210],
  ["Doodle Studio", 160], ["居家瑜珈", 200], ["晴雨天氣", 70],
  ["Recipe Vault", 140], ["樂器練習室", 190], ["Daily Journal", 95],
  ["跑步紀錄", 155], ["語言練習", 175], ["Cloud Gallery", 240],
  ["好眠時鐘", 85], ["Plant Journal", 105], ["Photo Deck", 230],
];

function demoMailbox(asOf, days) {
  const reference = Date.parse(`${asOf}T00:00:00Z`);
  const dateAt = offset => new Date(reference - offset * 86400000).toISOString().slice(0, 10);
  const receipts = demoPlans.map(([service, amount], index) => {
    const date = dateAt(1 + index % 27);
    return {
      subject: `${service} 訂閱已續訂`, snippet: "自動扣款成功。這是本期訂閱收據。", date,
      receipt: {service, cycle: "每月", date, currency: "TWD", amount: receiptAmountKey(amount), synthetic: true},
    };
  });
  const other = [
    ["有聲日記即將續訂", "即將續訂，請查看下一期帳單。", 2],
    ["Cloud Gallery subscription will renew soon", "Upcoming renewal for your plan.", 7],
    ["語言練習即將續約", "訂閱即將到期並自動續約。", 17],
    ["每日拼圖取消訂閱確認", "已取消續約，訂閱維持到本期結束。", 4],
    ["數位報刊取消訂閱", "已取消訂閱。", 12],
    ["Sketch Notes 取消訂閱確認", "取消續訂成功。", 35],
    ["手帳素材週末優惠", "限時促銷搶購和特價折扣。", 3],
    ["您的購物訂單已出貨", "一般購物付款收據，品項已出貨。", 6],
    ["語言電子報", "本週電子報含促銷與折扣。", 11],
    ["訂閱週報促銷", "訂閱優惠折扣，請參考本期電子報。", 20],
    ["年度創作工具取消訂閱", "已取消續約，會籍將維持到計費週期結束。", 120],
  ].map(([subject, snippet, offset]) => ({subject, snippet, date: dateAt(offset)}));
  const start = dateAt(days - 1);
  return receipts.concat(other).filter(message => message.date >= start)
    .sort((a, b) => b.date.localeCompare(a.date));
}

function setupMailboxWorkspace(importReceipts, readReferenceDate) {
  const status = document.getElementById("mail-status");
  const result = document.getElementById("mail-results");
  const connect = document.getElementById("gmail-connect");
  const disconnect = document.getElementById("gmail-disconnect");
  const search = document.getElementById("gmail-search");
  const demo = document.getElementById("mail-demo");
  const demoConsent = document.getElementById("mail-demo-consent");
  const demoAllow = document.getElementById("mail-demo-allow");
  const demoCancel = document.getElementById("mail-demo-cancel");
  const demoSearch = document.getElementById("mail-demo-search");
  const demoDisconnect = document.getElementById("mail-demo-disconnect");
  const demoStatus = document.getElementById("mail-demo-status");
  const windowSelect = document.getElementById("mail-window");
  let active = null;
  let demoAuthorized = false;
  let showingDemo = false;
  const failedConsent = new URLSearchParams(location.search).get("mail") === "unavailable";

  function clearResults() {
    active?.abort();
    active = null;
    showingDemo = false;
    result.replaceChildren();
    search.disabled = false;
  }
  async function refreshMailStatus() {
    try {
      const reply = await fetch("/api/mail/status", {cache: "no-store"});
      if (!reply.ok) throw new Error();
      const {configured, connected} = await reply.json();
      connect.hidden = !configured || connected;
      disconnect.hidden = search.hidden = !connected;
      status.textContent = connected ? "Gmail 已唯讀連結。可開始搜尋。"
        : configured ? (failedConsent ? "未完成 Gmail 授權，可重新連結。" : "請先由 Google 授權唯讀連結。")
        : "本機尚未設定 Gmail OAuth，可使用模擬信箱。";
    } catch {
      status.textContent = "目前無法讀取 Gmail 連線狀態，可使用模擬信箱。";
    }
  }
  function showMessages({messages, more, failed = 0}, synthetic) {
    showingDemo = synthetic;
    const candidates = messages.flatMap(message => {
      const type = classifyMailboxMessage(message.subject, message.snippet);
      return type ? [{message, type}] : [];
    });
    const summary = document.createElement("p");
    summary.textContent = `${synthetic ? "合成信箱" : "Gmail"} · 已檢查 ${messages.length} 封 · 找到 ${candidates.length} 封訂閱相關信。${more ? " 另有符合關鍵字的郵件，可縮短期間再查。" : ""}${failed ? ` ${failed} 封未能讀取。` : ""}`;
    const scroller = document.createElement("div");
    scroller.className = "mail-message-scroll";
    scroller.tabIndex = 0;
    scroller.setAttribute("role", "region");
    scroller.setAttribute("aria-label", "訂閱郵件搜尋結果");
    const list = document.createElement("ul");
    for (const {message, type} of candidates) {
      const row = document.createElement("li");
      const subject = document.createElement("strong");
      subject.textContent = message.subject || "無主旨";
      row.append(subject, ` · ${type}${message.date ? ` · ${message.date}` : ""}`);
      if (message.receipt) row.append(` · NT$ ${Number(message.receipt.amount)}`);
      list.append(row);
    }
    scroller.append(list);
    result.replaceChildren(summary);
    if (candidates.length) result.append(scroller);

    const receipts = candidates.flatMap(({message}) => message.receipt ? [message.receipt] : []);
    if (synthetic && receipts.length) {
      const actions = document.createElement("div");
      actions.className = "terms-actions";
      const button = document.createElement("button");
      button.type = "button";
      button.className = "button button-primary";
      button.textContent = `匯入 ${receipts.length} 封模擬收據`;
      const status = document.createElement("p");
      status.className = "subtle";
      status.setAttribute("role", "status");
      button.addEventListener("click", () => {
        if (!demoAuthorized) return;
        try {
          const added = importReceipts(receipts);
          status.textContent = added ? `已新增 ${added} 封至多來源比對。` : "本批收據已經匯入。";
        } catch (error) {
          status.textContent = error.message;
        }
      });
      actions.append(button);
      result.append(actions, status);
    }
  }

  function renderDemoAuthorization(message) {
    demo.hidden = demoAuthorized;
    demoSearch.hidden = demoDisconnect.hidden = !demoAuthorized;
    demoConsent.hidden = true;
    demo.setAttribute("aria-expanded", "false");
    demoStatus.textContent = message;
  }
  demo.addEventListener("click", () => {
    demoConsent.hidden = false;
    demo.setAttribute("aria-expanded", "true");
    demoAllow.focus();
  });
  demoCancel.addEventListener("click", () => {
    renderDemoAuthorization("已取消模擬授權。");
    demo.focus();
  });
  demoAllow.addEventListener("click", () => {
    if (demoConsent.hidden) return;
    demoAuthorized = true;
    renderDemoAuthorization("模擬信箱已取得 OAuth 2.0 唯讀授權，可以開始搜尋。");
    demoSearch.focus();
  });
  demoSearch.addEventListener("click", () => {
    if (!demoAuthorized) return;
    clearResults();
    const asOf = receiptDate(readReferenceDate());
    if (!asOf) {
      result.textContent = "請先設定有效的分析基準日。";
      return;
    }
    showMessages({messages: demoMailbox(asOf, Number(windowSelect.value))}, true);
  });
  demoDisconnect.addEventListener("click", () => {
    demoAuthorized = false;
    if (showingDemo) clearResults();
    renderDemoAuthorization("已撤銷模擬信箱的唯讀授權。");
    demo.focus();
  });
  disconnect.addEventListener("click", async () => {
    clearResults();
    try {
      const reply = await fetch("/api/mail/disconnect", {method: "POST"});
      if (!reply.ok) throw new Error();
      await refreshMailStatus();
    } catch {
      status.textContent = "中斷連線失敗，請重試。";
    }
  });
  search.addEventListener("click", async () => {
    clearResults();
    const request = new AbortController();
    active = request;
    search.disabled = true;
    result.textContent = "正在搜尋訂閱相關郵件…";
    try {
      const days = Number(windowSelect.value);
      const reply = await fetch("/api/mail/search", {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({days}), signal: request.signal,
      });
      const data = await reply.json();
      if (request.signal.aborted) return;
      if (!reply.ok) throw new Error(data.error || "搜尋失敗。");
      showMessages(data, false);
    } catch (error) {
      if (!request.signal.aborted) result.textContent = error.message;
    } finally {
      if (active === request) {
        active = null;
        search.disabled = false;
      }
    }
  });
  window.addEventListener("pagehide", () => {
    clearResults();
    demoAuthorized = false;
    renderDemoAuthorization("模擬信箱尚未授權。");
  });
  refreshMailStatus();
}
