const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const {performance} = require("node:perf_hooks");

const code = fs.readFileSync(path.join(__dirname, "../web/portfolio.js"), "utf8");
const {optimize, category, summarize} = vm.runInNewContext(code +
  "\n({optimize: optimizePortfolio, category: portfolioCategory, summarize: summarizePortfolioCategories})");

assert.equal(category("保險"), "醫療與保險");
assert.equal(category("影音串流"), "娛樂");
assert.equal(category("SaaS"), "工作與工具");
assert.equal(category("__proto__"), "其他");

const items = [
  {key: "health", budgetCategory: "醫療與保險", fixed: true, cost: 500, features: new Set(["coverage"])},
  {key: "video", budgetCategory: "娛樂", cost: 300, features: new Set(["video", "exclusive"])},
  {key: "value", budgetCategory: "娛樂", cost: 200, features: new Set(["video", "library"])},
  {key: "music", budgetCategory: "娛樂", cost: 100, features: new Set(["music"])},
];
const scores = {health: 3, video: 5, value: 4, music: 3};
const plan = optimize(items, 800, "video", scores);
assert.equal(plan.approximate, false);
assert.deepEqual(Array.from(plan.indices), [0, 2, 3]);
assert.equal(plan.utility, 10);
assert.equal(optimize(items, 650, "video", scores).cost, 700);
assert.equal(optimize(items, 800, "unknown", scores).missingFeature, true);
const totals = summarize(items, new Set(plan.indices));
assert.equal(totals.reduce((sum, row) => sum + row.kept, 0), plan.cost);
assert.equal(totals.find(row => row.category === "醫療與保險").kept, 500);
const capped = optimize(items, 1000, "video", scores, new Map([["娛樂", 200]]));
assert.deepEqual(Array.from(capped.indices), [0, 2]);
assert.equal(optimize(items, 1000, "video", scores, new Map([["娛樂", 100]])).blockedFeature, true);
const fixedConflict = optimize(items, 1000, "", scores, new Map([["醫療與保險", 499]]));
assert.equal(fixedConflict.category, "醫療與保險");
assert.equal(fixedConflict.cost, 500);

const sameFeatures = [items[0], {key: "a", cost: 100, features: new Set(["shared", "a"])},
  {key: "b", cost: 100, features: new Set(["shared", "b"])}];
const joint = optimize(sameFeatures, 700, "", {health: 3, a: 4, b: 2});
assert.ok(Math.abs(joint.utility - (9 - 0.55)) < 1e-9);

const large = Array.from({length: 10000}, (_, index) => ({
  key: String(index), cost: 100, fixed: index === 0, budgetCategory: index % 2 ? "娛樂" : "工作與工具",
  features: new Set(index % 2 ? ["common", `exclusive:${index}`] : [`unique:${index}`]),
}));
large[9999].features.add("required");
const started = performance.now();
const preview = optimize(large, 500000, "required");
const largeTotals = summarize(large, new Set(preview.indices));
assert.ok(preview.approximate && preview.cost <= 500000);
assert.ok(preview.indices.includes(0) && preview.indices.includes(9999));
assert.equal(largeTotals.reduce((sum, row) => sum + row.kept, 0), preview.cost);
assert.equal(largeTotals.reduce((sum, row) => sum + row.count, 0), 10000);
const cappedLarge = optimize(large, 500000, "required", {}, new Map([["娛樂", 100], ["工作與工具", 300]]));
assert.ok(cappedLarge.approximate && cappedLarge.indices.includes(9999));
const cappedTotals = summarize(large, new Set(cappedLarge.indices));
assert.equal(cappedTotals.find(row => row.category === "娛樂").kept, 100);
assert.equal(cappedTotals.find(row => row.category === "工作與工具").kept, 300);
console.log(`Category summaries and both optimization modes passed. 10,000-entry trial: ${(performance.now() - started).toFixed(0)} ms.`);
