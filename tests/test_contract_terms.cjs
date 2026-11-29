const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../web/terms.js"), "utf8");
const {scan, sample} = vm.runInNewContext(source + ";({scan: examineContractSections, sample: sampleLongContract})");
const [, annex] = sample();
const findings = scan(annex.sections, "gym");
assert.ok(annex.sections[0].text.length > 16000);
assert.ok(findings.some(row => row.article === "第 202 條" && row.code === "gym_percentage" && row.excerpt.includes("35%")));
assert.ok(findings.some(row => row.article === "第 204 條" && row.code === "complaint_waiver"));
assert.ok(!scan(annex.sections, "general").some(row => row.code === "gym_percentage"));
const nearMatches = scan([{label: "第 2 頁", text: "第 2 條\n提前解約不收取任何違約金。\n不會自動續約。\n業者不得約定消費者放棄審閱權。"}], "gym");
assert.equal(nearMatches.length, 0);
const wrapped = scan([{label: "第 9 頁", text: "第 14 條\n會籍到期自動續\n約，不另通知。"}], "gym");
assert.ok(wrapped.some(row => row.location === "第 9 頁" && row.line === 2 && row.code === "silent_renewal"));
console.log("Long clauses, split lines, legal profile boundaries, and protective wording passed.");
