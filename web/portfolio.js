"use strict";

const portfolioCategoryLabels = new Map([
  ["影音串流", "娛樂"], ["影音", "娛樂"], ["音樂", "娛樂"], ["遊戲", "娛樂"],
  ["保險", "醫療與保險"], ["醫療", "醫療與保險"], ["運動", "運動與健康"], ["健康", "運動與健康"],
  ["saas", "工作與工具"], ["雲端", "工作與工具"], ["軟體", "工作與工具"],
  ["外送會員", "生活與消費"], ["新聞", "新聞與閱讀"], ["電信", "電信"], ["捐款", "公益"],
]);

function portfolioCategory(category) {
  return portfolioCategoryLabels.get(String(category || "").trim().toLowerCase()) || "其他";
}

function summarizePortfolioCategories(items, selected) {
  const categories = new Map();
  items.forEach((item, index) => {
    if (!categories.has(item.budgetCategory)) {
      categories.set(item.budgetCategory, {category: item.budgetCategory, count: 0, total: 0, kept: 0, keptCount: 0, indices: []});
    }
    const row = categories.get(item.budgetCategory);
    row.count += 1;
    row.indices.push(index);
    row.total += item.cost;
    if (selected?.has(index)) {
      row.kept += item.cost;
      row.keptCount += 1;
    }
  });
  return [...categories.values()].sort((a, b) => b.total - a.total || a.category.localeCompare(b.category, "zh-TW"));
}

function optimizePortfolio(items, budget, requiredFeature = "", scores = {}, categoryCaps = new Map()) {
  const penalty = 0.55;
  const ratings = items.map(item => Number.isFinite(scores[item.key]) ? Math.max(1, Math.min(5, Math.round(scores[item.key]))) : 3);
  const weights = items.map(item => item.features.size ? 1 / Math.sqrt(item.features.size) : 0);
  const featureTotals = new Map();
  const selected = [];
  const optional = [];
  const categoryCosts = new Map();
  let fixedCost = 0;
  let fixedUtility = 0;
  let fixedHasFeature = !requiredFeature;
  let provider = null;

  function fitsCategory(item) {
    const cap = categoryCaps.get(item.budgetCategory);
    return cap === undefined || (categoryCosts.get(item.budgetCategory) || 0) + item.cost <= cap;
  }

  // Aggregate weighted ratings by feature to compute the original pair penalty without storing pairs.
  function changeTotals(index, direction) {
    const item = items[index];
    if (categoryCaps.has(item.budgetCategory)) {
      categoryCosts.set(item.budgetCategory, (categoryCosts.get(item.budgetCategory) || 0) + direction * item.cost);
    }
    for (const feature of item.features) {
      if (!featureTotals.has(feature)) featureTotals.set(feature, new Float64Array(6));
      featureTotals.get(feature)[ratings[index]] += direction * weights[index];
    }
  }

  function marginalUtility(index) {
    let overlap = 0;
    for (const feature of items[index].features) {
      const totals = featureTotals.get(feature);
      if (!totals) continue;
      for (let rating = 1; rating <= 5; rating += 1) {
        overlap += totals[rating] * Math.min(ratings[index], rating);
      }
    }
    return ratings[index] - penalty * weights[index] * overlap;
  }

  items.forEach((item, index) => {
    if (item.fixed) {
      fixedCost += item.cost;
      fixedUtility += marginalUtility(index);
      changeTotals(index, 1);
      selected.push(index);
      fixedHasFeature ||= item.features.has(requiredFeature);
    } else {
      optional.push(index);
    }
  });
  for (const [category, cost] of categoryCosts) {
    if (cost > categoryCaps.get(category)) return {infeasible: true, category, cost};
  }
  if (!fixedHasFeature) {
    const providers = optional.filter(index => items[index].features.has(requiredFeature));
    if (!providers.length) return {infeasible: true, missingFeature: true};
    for (const index of providers) {
      const item = items[index];
      if (fitsCategory(item) && (provider === null || item.cost < items[provider].cost)) provider = index;
    }
    if (provider === null) return {infeasible: true, blockedFeature: true};
  }
  const minCost = fixedCost + (fixedHasFeature ? 0 : items[provider].cost);
  if (minCost > budget) return {infeasible: true, cost: minCost};

  if (optional.length <= 16) {
    let best = null;
    const fixedCount = selected.length;
    function search(position, cost, utility, hasFeature) {
      if (position === optional.length) {
        if (hasFeature && (!best || utility > best.utility + 1e-9 ||
            (Math.abs(utility - best.utility) <= 1e-9 && cost < best.cost))) {
          best = {utility, cost, indices: selected.slice(fixedCount)};
        }
        return;
      }
      search(position + 1, cost, utility, hasFeature);
      const index = optional[position];
      const item = items[index];
      if (cost + item.cost > budget || !fitsCategory(item)) return;
      const gain = marginalUtility(index);
      changeTotals(index, 1);
      selected.push(index);
      search(position + 1, cost + item.cost, utility + gain, hasFeature || item.features.has(requiredFeature));
      selected.pop();
      changeTotals(index, -1);
    }
    search(0, fixedCost, fixedUtility, fixedHasFeature);
    return {...best, indices: [...selected, ...best.indices], approximate: false};
  }

  let cost = fixedCost;
  let utility = fixedUtility;
  if (!fixedHasFeature) {
    utility += marginalUtility(provider);
    changeTotals(provider, 1);
    selected.push(provider);
    cost = minCost;
  }
  const ranked = optional.filter(index => fixedHasFeature || index !== provider).map(index => ({
    index, rank: marginalUtility(index) / Math.max(0.01, items[index].cost),
  })).sort((a, b) => b.rank - a.rank);
  for (const {index} of ranked) {
    if (cost + items[index].cost > budget || !fitsCategory(items[index])) continue;
    const gain = marginalUtility(index);
    if (gain <= 1e-9) continue;
    utility += gain;
    cost += items[index].cost;
    selected.push(index);
    changeTotals(index, 1);
  }
  return {utility, cost, indices: selected, approximate: true};
}
