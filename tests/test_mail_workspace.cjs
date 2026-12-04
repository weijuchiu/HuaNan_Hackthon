const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const browser = vm.createContext({});
for (const name of ["receipt.js", "mail-workspace.js"]) {
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../web", name), "utf8"), browser);
}
const {demoMailbox, classifyMailboxMessage} = vm.runInContext("({demoMailbox, classifyMailboxMessage})", browser);

const asOf = "2026-12-04";
const month = demoMailbox(asOf, 30);
const quarter = demoMailbox(asOf, 90);
const semester = demoMailbox(asOf, 180);
const payable = quarter.filter(message => message.receipt);

assert.equal(payable.length, 30);
assert.equal(month.filter(message => message.receipt).length, 30);
assert.ok(month.length < quarter.length && quarter.length < semester.length);
assert.ok(month.every(message => message.date >= "2026-11-05" && message.date <= asOf));
assert.equal(new Set(payable.map(({receipt}) => JSON.stringify(receipt))).size, 30);
for (const message of payable) {
  assert.equal(classifyMailboxMessage(message.subject, message.snippet), "扣款或續訂收據");
  assert.equal(message.receipt.date, message.date);
  assert.equal(message.receipt.synthetic, true);
  assert.match(message.receipt.amount, /^\d+\.\d{2}$/);
}
assert.equal(classifyMailboxMessage("您的購物訂單已出貨", "一般購物付款收據，品項已出貨。"), null);
assert.equal(classifyMailboxMessage("訂閱週報促銷", "訂閱優惠折扣，請參考本期電子報。"), null);
