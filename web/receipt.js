"use strict";

const receiptMoney = {
  "NT$": "TWD", "NT＄": "TWD", "TWD": "TWD", "新臺幣": "TWD", "新台幣": "TWD",
  "US$": "USD", "USD": "USD", "HK$": "HKD", "HKD": "HKD", "JPY": "JPY", "EUR": "EUR", "€": "EUR",
};

function receiptAmountKey(value) {
  const match = String(value ?? "").match(/^(\d{1,12}|\d{1,3}(?:,\d{3}){1,3})(?:\.(\d{1,2}))?$/);
  if (!match) return null;
  const integer = match[1].replace(/,/g, "").replace(/^0+(?=\d)/, "");
  return `${integer}.${(match[2] || "").padEnd(2, "0")}`;
}

function receiptDate(value) {
  const parts = String(value || "").trim().match(/^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?$/);
  if (!parts) return null;
  const iso = `${parts[1]}-${parts[2].padStart(2, "0")}-${parts[3].padStart(2, "0")}`;
  const date = new Date(`${iso}T00:00:00Z`);
  return Number.isFinite(date.getTime()) && date.toISOString().startsWith(iso) ? iso : null;
}

function parseReceiptMoney(text) {
  const parts = text.toUpperCase().match(/^(?:(NT[$＄]|US\$|HK\$|TWD|USD|HKD|JPY|EUR|€|新臺幣|新台幣)\s*)?([\d,.]+)(?:\s*(TWD|USD|HKD|JPY|EUR|新臺幣|新台幣))?$/);
  if (!parts || (!parts[1] && !parts[3])) return null;
  const currency = receiptMoney[parts[1] || parts[3]];
  const amount = receiptAmountKey(parts[2]);
  return amount && amount !== "0.00" && (!parts[3] || receiptMoney[parts[3]] === currency) ? {amount, currency} : null;
}

function parseEmailReceipt(text) {
  const fields = [];
  for (const line of String(text || "").slice(0, 16000).split(/\r?\n/)) {
    const match = line.trim().match(/^([^:：]{1,35})[:：]\s*(.{1,150})$/);
    if (match) fields.push([match[1].trim(), match[2].trim()]);
  }
  const values = pattern => [...new Set(fields.filter(([key]) => pattern.test(key)).map(([, value]) => value))];
  const types = values(/^(?:類型|交易類型|購買類型|Type|Purchase type|Transaction type)$/i);
  const periods = values(/^(?:計費週期|訂閱週期|Billing period|Billing cycle)$/i);
  const explicitSubscription = types.some(value => /^(?:訂閱|定期扣款|自動續訂|subscription(?: renewal)?|recurring(?: payment)?)$/i.test(value));
  const oneTime = types.some(value => /一次性|單次|單筆|一般購物|one[- ]time|single purchase|retail purchase/i.test(value));
  const cycle = periods.length === 1 ? periods[0] : null;
  const explicitCycle = /^(?:每[週周月季年]|月繳|季繳|年繳|monthly|quarterly|annually|yearly|weekly)$/i.test(cycle || "");
  if (oneTime && (explicitSubscription || explicitCycle)) return {status: "insufficient"};
  if (!explicitSubscription && !explicitCycle) return {status: "not_subscription"};
  const names = values(/^(?:品項|項目|商品名稱|服務名稱|訂閱項目|方案名稱|Item|Product|Subscription|Plan|Service)$/i);
  const payers = values(/^(?:付款平台|收款方|帳單商家|Billed by|Billing descriptor|Paid via|Payment platform)$/i);
  const dates = values(/^(?:交易日期|購買日期|付款日期|收據日期|Date|Purchase date|Transaction date)$/i);
  const totals = values(/^(?:總額|總計|實付金額|Total|Amount paid)$/i);
  const date = dates.length === 1 ? receiptDate(dates[0]) : null;
  const money = totals.length === 1 ? parseReceiptMoney(totals[0]) : null;
  if (names.length !== 1 || names[0].includes("@") || payers.length !== 1 || !date || !money) return {status: "insufficient"};
  if (!/^(?:apple(?:\.com\/bill| app store| billing)?|app store)$/i.test(payers[0])) return {status: "unsupported_payment"};
  return {status: "subscription", service: names[0], cycle: explicitCycle ? cycle : null, date, ...money};
}

function matchEmailReceipt(receipt, transactions) {
  if (receipt.status !== "subscription") return {status: receipt.status, matches: []};
  const matches = transactions.filter(transaction => {
    const key = receipt.currency === "TWD" ? receiptAmountKey(transaction.amount_twd)
      : transaction.orig_currency === receipt.currency ? receiptAmountKey(transaction.orig_amount) : null;
    if (key !== receipt.amount) return false;
    if (transaction.txn_date) return receipt.date === transaction.txn_date;
    const posted = receiptDate(transaction.posted_date);
    const delay = posted ? (Date.parse(posted) - Date.parse(receipt.date)) / 86400000 : Infinity;
    return delay >= 0 && delay <= 3;
  });
  return {status: matches.length > 1 ? "ambiguous" : !matches.length ? "unmatched" : matches[0].txn_date ? "matched" : "posting_only", matches};
}

function confirmedReceiptName(receipt, candidates, selection, postingVerified = false) {
  if (receipt.status !== "subscription" || !selection) return null;
  const selected = candidates.find(row => row.txn_id === selection);
  if (!selected || (!selected.txn_date && !postingVerified)) return null;
  return {
    txn_id: selected.txn_id,
    service: receipt.service,
    cycle: receipt.cycle,
    txn_date: selected.txn_date,
    posted_date: selected.posted_date,
    amount_twd: selected.amount_twd,
    source_id: selected.source_id,
  };
}

const emailReceiptExamples = {
  apple: "Apple 收據（合成）\n付款平台：APPLE.COM/BILL\n類型：訂閱\n訂閱項目：iCloud+ 200 GB\n計費週期：每月\n交易日期：2026-11-05\n總額：NT$90",
  purchase: "Apple 購物收據（合成）\n付款平台：APPLE.COM/BILL\n類型：單次購買\n品項：益智遊戲買斷版\n交易日期：2026-11-05\n總額：NT$90\n在帳戶中管理訂閱或查看購買紀錄。",
};
const emailReceiptExampleTransactions = [
  {txn_id: "SYN-APPLE-01", txn_date: "2026-11-05", posted_date: "2026-11-06", amount_twd: "90"},
  {txn_id: "SYN-APPLE-02", txn_date: "2026-11-05", posted_date: "2026-11-06", amount_twd: "150"},
];
