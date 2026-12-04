"use strict";

function mergeChargeReviews(events) {
  const cards = [];
  const byTransaction = new Map();
  for (const event of events) {
    if (!event.txnId || event.kind === "upcoming") {
      cards.push(event);
      continue;
    }
    if (!byTransaction.has(event.txnId)) {
      const group = [];
      byTransaction.set(event.txnId, group);
      cards.push(group);
    }
    byTransaction.get(event.txnId).push(event);
  }
  return cards.map(card => {
    if (!Array.isArray(card)) return card;
    const sorted = card.slice().sort((a, b) => Number(Boolean(a.resolved)) - Number(Boolean(b.resolved)) ||
      Number(b.kind === "check") - Number(a.kind === "check") ||
      (b.priority || 0) - (a.priority || 0));
    const primary = sorted[0];
    const dispute = sorted.find(event => event.draftEligible && !event.resolved);
    const extraReasons = sorted.slice(1).reduce((reasons, {title, note}) => {
      if (![primary, ...reasons].some(reason => reason.title === title && reason.note === note)) {
        reasons.push({title, note});
      }
      return reasons;
    }, []);
    return {
      ...primary,
      ids: [...new Set([primary.txnId, ...sorted.flatMap(event => event.ids || [])].filter(Boolean))],
      categories: [...new Set(sorted.filter(event => !event.resolved).map(event => event.category).filter(Boolean))],
      relatedCharges: sorted.flatMap(event => event.relatedCharges || []),
      receipt: sorted.find(event => event.receipt)?.receipt,
      disputeEvidence: sorted.find(event => event.disputeEvidence)?.disputeEvidence,
      draftEligible: Boolean(dispute),
      draftTitle: dispute?.title,
      draftIds: dispute?.draftIds || dispute?.ids,
      extraReasons,
    };
  });
}

function groupReviewTimeline(events) {
  const groups = {charged: [], upcoming: [], resolved: []};
  for (const event of events) {
    const key = event.resolved ? "resolved" : event.kind === "upcoming" ? "upcoming" : "charged";
    groups[key].push(event);
  }
  for (const [key, cards] of Object.entries(groups)) {
    const direction = key === "upcoming" ? 1 : -1;
    cards.sort((a, b) => {
      if (!a.displayDate || !b.displayDate) return Number(Boolean(b.displayDate)) - Number(Boolean(a.displayDate));
      return direction * a.displayDate.localeCompare(b.displayDate) || (b.priority || 0) - (a.priority || 0);
    });
  }
  return groups;
}

function reviewDates(events, reference) {
  const groups = new Map();
  const anchor = Date.parse(`${reference}T00:00:00Z`);
  for (const event of events) {
    const date = event.displayDate || "";
    if (!groups.has(date)) {
      const day = date ? Date.parse(`${date}T00:00:00Z`) : NaN;
      groups.set(date, {date, offset: Number.isFinite(day) ? (day - anchor) / 86400000 : null, events: []});
    }
    groups.get(date).events.push(event);
  }
  return [...groups.values()].sort((a, b) => (a.offset ?? Infinity) - (b.offset ?? Infinity));
}

function timelineDayTheme(offset) {
  if (offset === null) return "";
  const phase = offset < 0 ? "past" : offset > 0 ? "future" : "today";
  return ` data-day-phase="${phase}"`;
}

function forecastReviewEvents(forecasts, reminders, subscriptions) {
  const eventKey = (subId, date) => `${subId}:${date}`;
  const byDateAndSubscription = new Map();
  for (const event of reminders) {
    const key = eventKey(event.subId, event.date);
    if (!byDateAndSubscription.has(key)) byDateAndSubscription.set(key, event);
  }
  for (const row of forecasts) {
    const key = eventKey(row.sub_id, row.date);
    const reminder = byDateAndSubscription.get(key);
    const conditional = row.status === "conditional_renewal";
    const evidence = subscriptions.get(row.sub_id)?.classification_evidence_txn_ids || [];
    byDateAndSubscription.set(key, {
      ...reminder, kind: "upcoming", subId: row.sub_id, service: row.canonical_name,
      title: reminder?.title || (conditional ? "可能續扣，請確認" : "預計續扣"),
      date: row.date, dateLabel: "預計扣款日", amount: row.expected_amount_twd,
      note: [reminder?.note, conditional ? "依有限的歷史紀錄推估，請核對是否仍會續扣。" : "依歷史扣款週期估算，實際日期與金額可能變動。"].filter(Boolean).join(" "),
      ids: reminder?.ids?.length ? reminder.ids : evidence.slice(-3),
    });
  }
  return [...byDateAndSubscription.values()];
}

function matchesReviewFilter(event, filter) {
  if (filter === "forecast") return event.kind === "upcoming";
  return filter === "all" || (event.categories || [event.category]).includes(filter);
}

function todayInTaipei(now = new Date()) {
  const parts = new Intl.DateTimeFormat("en", {
    timeZone: "Asia/Taipei", year: "numeric", month: "2-digit", day: "2-digit"
  }).formatToParts(now);
  return ["year", "month", "day"].map(type => parts.find(part => part.type === type).value).join("-");
}

function reviewWindow(center, days = 7) {
  const anchor = Date.parse(`${center}T00:00:00Z`);
  const flank = days === 11 ? 5 : 3;
  return Array.from({length: flank * 2 + 1}, (_, index) =>
    new Date(anchor + (index - flank) * 86400000).toISOString().slice(0, 10));
}

function setupReviewCalendar(panel, summary, today, days, state) {
  const title = panel.querySelector("#timeline-title");
  const track = panel.querySelector(".timeline-track");
  const range = panel.querySelector("[data-timeline-range]");
  const earlier = panel.querySelector("[data-timeline-earlier]");
  const later = panel.querySelector("[data-timeline-later]");
  const reset = panel.querySelector("[data-timeline-reset]");
  const picker = panel.querySelector("[data-timeline-picker]");
  const dateInput = picker.elements.namedItem("date");
  const spanInput = picker.elements.namedItem("span");
  const emptyDate = panel.querySelector("[data-timeline-empty-date]");
  const undated = panel.querySelector("[data-timeline-undated]");
  const filters = summary.querySelectorAll("[data-review-filter]");
  const byDate = new Map(days.map(day => [day.date, day]));
  const pendingCount = day => day?.events.filter(event => matchesReviewFilter(event, state.filter)).length || 0;

  function render() {
    const dates = reviewWindow(state.center, state.span);
    spanInput.value = String(state.span);
    track.dataset.span = state.span;
    const first = dates[0], last = dates.at(-1);
    dateInput.value = state.center;
    range.textContent = `顯示 ${first} 至 ${last}`;
    track.innerHTML = dates.map(date => {
      const count = pendingCount(byDate.get(date));
      const pivot = date === state.center;
      const phase = timelineDayTheme(date < today ? -1 : date > today ? 1 : 0);
      const mark = date === today ? "今天" : pivot ? "中心日" : "";
      return `<button class="timeline-node${pivot ? " timeline-pivot" : ""}"
        type="button" data-review-date="${date}" aria-pressed="${date === state.selected}"
        aria-controls="review-date-details" aria-label="${date} ${count} 項需檢查"${phase}>
        <time datetime="${date}">${date.slice(-5).replace("-", "/")}</time>
        <small>${count} 項</small>${mark ? `<small class="timeline-pivot-label">${mark}</small>` : ""}
      </button>`;
    }).join("");

    for (const filter of filters) {
      filter.setAttribute("aria-pressed", String(filter.dataset.reviewFilter === state.filter));
    }
    const older = days.filter(day => day.date && day.date < first && pendingCount(day));
    const newer = days.filter(day => day.date > last && pendingCount(day));
    for (const [button, label, available, target] of [
      [earlier, "查看更早", older, older.at(-1)], [later, "查看更晚", newer, newer[0]],
    ]) {
      button.hidden = !target;
      if (target) {
        button.dataset.jumpDate = target.date;
        button.textContent = `${label} · ${available.reduce((sum, day) => sum + pendingCount(day), 0)} 項`;
      }
    }
    reset.hidden = state.center === today && state.selected === today;
    const undatedCount = pendingCount(byDate.get(""));
    undated.hidden = !undatedCount;
    undated.setAttribute("aria-pressed", String(state.selected === ""));
    undated.textContent = `日期待核對 · ${undatedCount} 項`;

    const current = byDate.get(state.selected);
    const count = pendingCount(current);
    for (const day of days) day.element.hidden = day !== current || !count;
    emptyDate.hidden = Boolean(count);
    emptyDate.textContent = `${state.selected || "日期待核對"} · 0 項需檢查。`;
    if (count) {
      current.element.querySelector("[data-review-day-count]").textContent = `${count} 項`;
      for (const section of current.element.querySelectorAll("[data-review-period]")) {
        const periodCount = current.groups[section.dataset.reviewPeriod]
          .filter(event => matchesReviewFilter(event, state.filter)).length;
        section.hidden = !periodCount;
        for (const card of section.querySelectorAll("[data-review-categories]")) {
          const categories = card.dataset.reviewCategories.split(" ");
          card.hidden = !matchesReviewFilter({categories, kind: card.dataset.reviewKind}, state.filter);
        }
      }
    }
  }

  function selectDate(date, recenter = false) {
    if (date && (recenter || !reviewWindow(state.center, state.span).includes(date))) state.center = date;
    state.selected = date;
    render();
  }

  for (const filter of filters) {
    filter.addEventListener("click", () => {
      state.filter = filter.dataset.reviewFilter;
      render();
    });
  }
  track.addEventListener("click", event => {
    const button = event.target.closest("[data-review-date]");
    if (!button) return;
    selectDate(button.dataset.reviewDate);
    track.querySelector('[aria-pressed="true"]').focus({preventScroll: true});
  });
  title.addEventListener("review-date", event => selectDate(event.detail));
  title.addEventListener("review-day", event => {
    const day = days.find(item => item.id === event.detail);
    if (!day) return;
    state.filter = "all";
    selectDate(day.date);
  });
  picker.addEventListener("submit", event => {
    event.preventDefault();
    const date = dateInput.value;
    if (dateInput.validity.valid && date) selectDate(date, true);
  });
  spanInput.addEventListener("change", () => {
    state.span = Number(spanInput.value);
    if (!reviewWindow(state.center, state.span).includes(state.selected)) state.selected = state.center;
    render();
  });
  for (const button of [earlier, later, reset]) {
    button.addEventListener("click", () => {
      selectDate(button === reset ? today : button.dataset.jumpDate, true);
      range.focus({preventScroll: true});
    });
  }
  undated.addEventListener("click", () => selectDate(""));
  for (const day of days) day.element = document.getElementById(day.id);
  render();
}

function composeReviewDispute({event, rows, simulated, recipient, intent, tone, notes}, formatAmount) {
  const merchant = recipient === "merchant";
  const evidence = event.disputeEvidence;
  const charge = evidence?.charge;
  const cancellation = evidence?.cancellation;
  const amounts = rows.map(row => {
    const when = row.txn_date ? `交易日 ${row.txn_date}`
      : row.posted_date ? `入帳日 ${row.posted_date}` : `帳單日期 ${row.date}`;
    const posting = row.txn_date && row.posted_date && row.txn_date !== row.posted_date ? ` · 入帳日 ${row.posted_date}` : "";
    return `- 交易 ${row.txn_id} · ${formatAmount(row.amount_twd)} · ${when}${posting}`;
  });
  const person = merchant ? `${event.service} 客服您好：` : "發卡銀行您好：";
  const requests = {
    verify: merchant ? "請核對收費原因、對應的方案及交易紀錄，並告知後續處理方式。"
      : "請協助查核帳單上的收費原因與對應服務，並告知後續處理方式。",
    refund: merchant ? "如查核確認有誤扣，請退款並告知退款金額與入帳時間。"
      : "如查核確認有誤扣，請告知如何申請爭議款，以及所需文件和期限。",
    future: merchant ? "請查核目前續約狀態，並告知如何停止後續定期扣款。"
      : "請告知是否有可阻止後續扣款的處理方式，以及我應採取的步驟。",
  };
  const lines = [
    ...(simulated ? ["【模擬申訴草稿】"] : []),
    `主旨：${intent === "refund" ? "請查核並協助處理退款" : intent === "future" ? "請查核並協助處理後續續扣" : "請協助查核扣款"}｜${event.service}`,
    "", person,
    tone === "concise" ? `請協助核對「${event.draftTitle || event.title}」。` : `我想請貴方釐清下列帳單紀錄。這次需要核對的是「${event.draftTitle || event.title}」。`,
    ...(cancellation ? [`取消確認憑證為 ${cancellation.receipt_id}，生效時間 ${cancellation.effective_at}。`] : []),
    ...amounts,
    ...(charge?.transaction_time ? [`爭議扣款交易時間 ${charge.transaction_time}。`] : []),
    ...(evidence?.refunds?.length ? [`相關沖銷交易 ${evidence.refunds.map(row => row.txn_id).join("、")}。尚未沖銷金額為 ${formatAmount(evidence.unreversed_amount_twd)}。`] : []),
    ...(notes.trim() ? ["", "補充經過：", notes.trim()] : []),
    "", requests[intent],
    ...(tone === "formal" ? ["請回覆查核結果及可供追蹤的案件編號，謝謝。"] : []),
    `附件：上述帳單紀錄${cancellation ? "與取消確認憑證" : ""}。`,
  ];
  return lines.join("\n");
}

function planDisputeRewrite(draft, evidenceIds) {
  const segments = draft.split(/(\r?\n)/);
  const locked = /\p{N}|https?:\/\/|@|金額|憑證|入帳日|交易日|生效時間|交易編號|交易時間|帳單日期|[零〇一二三四五六七八九十百千萬億兩]+(?:元|月\s*[一二三四五六七八九十]+\s*日)|星期[一二三四五六日天]/iu;
  const positions = [];
  for (let index = 0; index < segments.length; index += 2) {
    const line = segments[index].trim();
    if (line && !locked.test(line) && !/^(?:【|附件[：:]|補充經過[：:])|您好[：:]$/.test(line)
        && !evidenceIds.some(identifier => line.includes(identifier))) positions.push(index);
  }
  return {
    lines: positions.map(index => segments[index].trim()),
    apply(lines) {
      const revised = segments.slice();
      positions.forEach((index, offset) => { revised[index] = lines[offset]; });
      return revised.join("");
    }
  };
}

function reviseDisputeTone(instruction, lines) {
  if (/強硬|強烈|堅定|嚴正|明確|有力/i.test(instruction)) {
    return lines.map(line => line
      .replace(/我想請貴方釐清/g, "我要求貴方查核")
      .replace(/請協助(?:核對|查核)/g, "請務必查核")
      .replace(/請核對/g, "請務必核對")
      .replace(/請告知/g, "請以書面說明")
      .replace(/請回覆/g, "請以書面回覆")
      .replace(/如查核確認有誤扣，請退款/g, "如查核確認有誤扣，請儘速辦理退款"));
  }
  if (/簡潔|精簡|縮短|簡短|簡明/.test(instruction)) {
    return lines.map(line => line.replace(/^我想請貴方釐清下列帳單紀錄。這次需要核對的是/g, "請核對")
      .replace(/可供追蹤的/g, "").replace(/，謝謝。$/g, "。").replace(/請協助/g, "請"));
  }
  if (/禮貌|委婉|客氣|正式|柔和/.test(instruction)) {
    return lines.map(line => line.replace(/我要求貴方/g, "敬請貴方協助")
      .replace(/請務必(?:核對|查核)/g, "敬請協助查核")
      .replace(/^請協助/g, "敬請協助").replace(/^請回覆/g, "敬請回覆"));
  }
  return null;
}
