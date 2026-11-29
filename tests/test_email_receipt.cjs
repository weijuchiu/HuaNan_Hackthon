const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const browser = vm.createContext({});
const code = fs.readFileSync(path.join(__dirname, "../web/receipt.js"), "utf8");
const { parse, match, confirm, examples, candidates } = vm.runInContext(`${code}\n({
  parse: parseEmailReceipt, match: matchEmailReceipt, confirm: confirmedReceiptName,
  examples: emailReceiptExamples, candidates: emailReceiptExampleTransactions
})`, browser);

const receipt = parse(examples.apple);
assert.equal(receipt.service, "iCloud+ 200 GB");
assert.equal(receipt.cycle, "每月");
assert.equal(match(receipt, candidates).status, "matched");
assert.equal(match(receipt, candidates).matches[0].txn_id, "SYN-APPLE-01");

const purchase = match(parse(examples.purchase), candidates);
assert.equal(purchase.status, "not_subscription");
assert.equal(purchase.matches.length, 0);
assert.equal(parse(examples.purchase.replace("類型：單次購買\n", "")).status, "not_subscription");
assert.equal(parse(examples.purchase + "\n計費週期：每月").status, "insufficient");
assert.equal(parse(examples.apple + "\n品項：另一種應用程式").status, "insufficient");
assert.equal(parse(examples.apple.replace("11-05", "11-31")).status, "insufficient");
assert.equal(parse(examples.apple.replace("付款平台：APPLE.COM/BILL", "付款平台：其他平台")).status, "unsupported_payment");
const ambiguous = match(receipt, [...candidates, {...candidates[0], txn_id: "OTHER", source_id: "SOURCE_02"}]);
assert.equal(ambiguous.status, "ambiguous");
assert.equal(confirm(receipt, ambiguous.matches, null), null);
assert.equal(confirm(receipt, ambiguous.matches, "SYN-APPLE-02"), null);
const chosen = confirm(receipt, ambiguous.matches, "OTHER");
assert.equal(chosen.txn_id, "OTHER");
assert.equal(chosen.source_id, "SOURCE_02");
assert.equal(chosen.service, "iCloud+ 200 GB");
assert.equal(confirm(parse(examples.purchase), ambiguous.matches, "OTHER"), null);
const postingOnly = match(receipt, [{...candidates[0], txn_date: null}]);
assert.equal(postingOnly.status, "posting_only");
assert.equal(confirm(receipt, postingOnly.matches, "SYN-APPLE-01"), null);
assert.equal(confirm(receipt, postingOnly.matches, "SYN-APPLE-01", true).txn_id, "SYN-APPLE-01");
assert.equal(match(receipt, [{...candidates[0], txn_date: "2026-11-06"}]).status, "unmatched");
assert.equal(match(parse(examples.apple.replace("NT$90", "US$90")), candidates).status, "unmatched");
assert.equal(match(parse(examples.apple.replace("NT$90", "US$90")),
  [{...candidates[0], orig_currency: "USD", orig_amount: "90.00"}]).status, "matched");
console.log("Email receipt matched Apple, rejected a one-time purchase, and required selection or posting verification where appropriate.");
