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

const sampleMailbox = [
  {subject: "iCloud+ 訂閱已續訂", snippet: "自動扣款成功。這是本期訂閱收據。", date: "2026-11-05"},
  {subject: "Your Notion subscription will renew soon", snippet: "Upcoming renewal for your workspace.", date: "2026-11-04"},
  {subject: "Netflix 取消訂閱確認", snippet: "已取消續約，會籍將維持到計費週期結束。", date: "2026-11-03"},
  {subject: "Subscribe today for a 40% discount", snippet: "Our best sale offer ends this week.", date: "2026-11-03"},
  {subject: "您的購物訂單已出貨", snippet: "一般購物付款收據，品項已出貨。", date: "2026-11-02"},
];

function setupMailboxWorkspace() {
  const status = document.getElementById("mail-status");
  const result = document.getElementById("mail-results");
  const connect = document.getElementById("gmail-connect");
  const disconnect = document.getElementById("gmail-disconnect");
  const search = document.getElementById("gmail-search");
  const demo = document.getElementById("mail-demo");
  let active = null;
  const failedConsent = new URLSearchParams(location.search).get("mail") === "unavailable";

  function clearResults() {
    active?.abort();
    active = null;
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
        : "本機尚未設定 Gmail OAuth。可先試跑合成信箱。";
    } catch {
      status.textContent = "目前無法讀取連線狀態，可先試跑合成信箱。";
    }
  }
  function showMessages({messages, more, failed = 0}, synthetic) {
    const candidates = messages.flatMap(message => {
      const type = classifyMailboxMessage(message.subject, message.snippet);
      return type ? [{message, type}] : [];
    });
    const summary = document.createElement("p");
    summary.textContent = `${synthetic ? "合成信箱" : "Gmail"} · 已檢查 ${messages.length} 封 · 找到 ${candidates.length} 封訂閱相關信。${more ? " 另有符合關鍵字的郵件，可縮短期間再查。" : ""}${failed ? ` ${failed} 封未能讀取。` : ""}`;
    const list = document.createElement("ul");
    for (const {message, type} of candidates) {
      const row = document.createElement("li");
      const subject = document.createElement("strong");
      subject.textContent = message.subject || "無主旨";
      row.append(subject, ` · ${type}${message.date ? ` · ${message.date}` : ""}`);
      list.append(row);
    }
    result.replaceChildren(summary, list);
  }
  demo.addEventListener("click", () => {
    clearResults();
    showMessages({messages: sampleMailbox}, true);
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
      const days = Number(document.getElementById("mail-window").value);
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
  window.addEventListener("pagehide", clearResults);
  refreshMailStatus();
}
