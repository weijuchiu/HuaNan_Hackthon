const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const {review, timeline, matches, todayInTaipei, reviewWindow, forecastReviewEvents} = vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web/review.js"), "utf8") +
  "\n({review: mergeChargeReviews, timeline: groupReviewTimeline, matches: matchesReviewFilter, todayInTaipei, reviewWindow, forecastReviewEvents})");
const cancel = {txnId: "current", priority: 40, kind: "check", title: "cancellation", ids: ["current", "refund"],
  receipt: {receipt_id: "R1"}, disputeEvidence: {charge: {txn_id: "current"}}, relatedCharges: [{txn_id: "refund"}]};
const authorization = {txnId: "current", priority: 30, kind: "check", title: "authorization", note: "over limit", ids: ["current", "baseline"]};
const risk = {txnId: "current", priority: 10, kind: "check", title: "risk", ids: ["current", "baseline"]};
const past = {txnId: "baseline", kind: "past", title: "earlier charge", ids: ["baseline"]};
const forecast = {txnId: "current", kind: "upcoming", title: "forecast", ids: ["current"]};
const batch = {kind: "check", title: "multi-charge batch", ids: ["current", "baseline"]};
const cards = review([risk, past, authorization, cancel, forecast, batch, authorization]);
const copy = value => JSON.parse(JSON.stringify(value));
assert.equal(cards.length, 4);
assert.equal(cards[0].title, "cancellation");
assert.deepEqual(copy(cards[0].ids), ["current", "refund", "baseline"]);
assert.deepEqual(copy(cards[0].extraReasons.map(reason => reason.title)), ["authorization", "risk"]);
assert.equal(cards[0].disputeEvidence, cancel.disputeEvidence);
assert.equal(cards[0].receipt, cancel.receipt);
assert.equal(cards[1].txnId, "baseline");
assert.equal(cards[2], forecast);
assert.equal(cards[3], batch);
const duplicate = {txnId: "current", kind: "past", title: "duplicate", draftEligible: true, ids: ["current", "original"]};
const combined = review([risk, duplicate])[0];
assert.equal(combined.title, "risk");
assert.equal(combined.draftTitle, "duplicate");
assert.equal(combined.draftEligible, true);
assert.deepEqual(copy(combined.draftIds), ["current", "original"]);
assert.deepEqual(copy(combined.ids), ["current", "baseline", "original"]);
assert.equal(review([risk, {...duplicate, resolved: true}])[0].draftEligible, false);
const resolved = {txnId: "baseline", kind: "past", priority: 40, resolved: true, title: "refunded"};
const stillActionable = review([resolved, past]);
assert.equal(stillActionable[0].title, "earlier charge");
assert.equal(stillActionable[0].extraReasons[0].title, "refunded");
const grouped = timeline([
  {...past, displayDate: "2026-11-02"},
  {...cancel, displayDate: "2026-11-05"},
  {...forecast, title: "later", displayDate: "2026-12-01"},
  {...forecast, title: "nearer", displayDate: "2026-11-10"},
  {...resolved, displayDate: "2026-11-03"},
  batch,
]);
assert.deepEqual(copy(grouped.charged.map(item => item.title)), ["cancellation", "earlier charge", "multi-charge batch"]);
assert.deepEqual(copy(grouped.upcoming.map(item => item.title)), ["nearer", "later"]);
assert.deepEqual(copy(grouped.resolved.map(item => item.title)), ["refunded"]);
console.log("Same-charge cards merge with evidence intact; forecast, baseline and batch remain separate.");

const mixed = review([
  {...authorization, category: "error"},
  {...risk, title: "Trial became paid", category: "amount"},
])[0];
assert.equal(matches(mixed, "amount"), true);
assert.equal(matches(mixed, "error"), true);
assert.equal(matches(review([{...resolved, txnId: "current", category: "error"}, {...risk, category: "amount"}])[0], "error"), false);
assert.equal(matches({...forecast}, "all"), true);
assert.equal(matches({...forecast}, "amount"), false);
assert.equal(todayInTaipei(new Date("2026-12-03T16:01:00Z")), "2026-12-04");
assert.deepEqual(copy(reviewWindow("2026-12-04")), [
  "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04",
  "2026-12-05", "2026-12-06", "2026-12-07",
]);
assert.deepEqual(copy(reviewWindow("2027-01-01")), [
  "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-01",
  "2027-01-02", "2027-01-03", "2027-01-04",
]);

const december = reviewWindow("2026-12-04", 11);
assert.equal(december.length, 11);
assert.equal(december[0], "2026-11-29");
assert.equal(december.at(-1), "2026-12-09");
const promo = {subId: "a", date: "2026-12-05", kind: "upcoming", title: "優惠期將結束", category: "amount", ids: ["PAST"]};
const plans = forecastReviewEvents([
  {sub_id: "a", canonical_name: "Netflix", date: "2026-12-05", status: "conditional_renewal", expected_amount_twd: 330},
  {sub_id: "b", canonical_name: "Spotify", date: "2026-12-08", status: "estimated_recurring", expected_amount_twd: 149},
], [promo, {...promo, title: "年費即將續扣"}], new Map([
  ["b", {classification_evidence_txn_ids: ["B1", "B2"]}],
]));
assert.equal(plans.length, 2);
assert.equal(plans[0].title, "優惠期將結束");
assert.match(plans[0].note, /依有限的歷史紀錄/);
assert.equal(plans[0].amount, 330);
assert.equal(matches(plans[0], "amount"), true);
assert.equal(matches(plans[1], "forecast"), true);
assert.equal(matches(plans[1], "error"), false);
assert.equal(plans[1].title, "預計續扣");
assert.deepEqual(copy(plans[1].ids), ["B1", "B2"]);
