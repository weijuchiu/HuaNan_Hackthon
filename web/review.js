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

function setupReviewCalendar(panel, reference, dated, undated, next) {
  const title = panel.querySelector("#timeline-title");
  const track = panel.querySelector(".timeline-track");
  title.addEventListener("review-period", event => {
    const dates = dated.filter(day => day.groups[event.detail].length);
    const match = (event.detail === "charged" ? dates.at(-1) : dates[0]) ||
      undated.find(day => day.groups[event.detail].length);
    if (match) jumpToDay(match);
    else title.focus({preventScroll: true});
  });
  if (!track) return;

  const range = panel.querySelector("[data-timeline-range]");
  const earlier = panel.querySelector("[data-timeline-earlier]");
  const later = panel.querySelector("[data-timeline-later]");
  const reset = panel.querySelector("[data-timeline-reset]");
  const picker = panel.querySelector("[data-timeline-picker]");
  const dateInput = picker.elements.namedItem("date");
  const emptyDate = panel.querySelector("[data-timeline-empty-date]");
  const daysByOffset = new Map(dated.map(day => [day.offset, day]));
  const daysPerPage = 9;
  const defaultStart = -3;
  const anchor = Date.parse(`${reference}T00:00:00Z`);
  let start = defaultStart;
  let opened = null;

  function dateAt(offset) {
    return new Date(anchor + offset * 86400000).toISOString().split("T")[0];
  }

  function renderDate(offset) {
    const date = dateAt(offset);
    const day = daysByOffset.get(offset);
    const className = offset === 0 ? "timeline-node timeline-pivot" : "timeline-node";
    const dateLabel = `<time datetime="${date}">${date.slice(-5).replace("-", "/")}</time>`;
    const pivot = offset === 0 ? '<small class="timeline-pivot-label">基準日</small>' : "";
    const theme = timelineDayTheme(offset);
    if (!day) return `<div class="${className}" data-empty-offset="${offset}" tabindex="-1"${theme}>${dateLabel}${pivot}</div>`;
    const types = [day.groups.charged.length && "已扣款", day.groups.upcoming.length && "預計扣款"].filter(Boolean).join("與");
    return `<button class="${className}" type="button" aria-expanded="false" aria-controls="${day.id}"
      aria-label="${date} ${offset === 0 ? "基準日 " : ""}${types} ${day.events.length} 項"${theme}>
      ${dateLabel}${pivot}<small>${day.events.length} 項</small></button>`;
  }

  function setExpanded(button) {
    track.querySelector("[data-picked-date]")?.removeAttribute("data-picked-date");
    emptyDate.hidden = true;
    if (opened) {
      opened.setAttribute("aria-expanded", "false");
      document.getElementById(opened.getAttribute("aria-controls")).hidden = true;
    }
    opened = button;
    if (opened) {
      opened.setAttribute("aria-expanded", "true");
      document.getElementById(opened.getAttribute("aria-controls")).hidden = false;
    }
  }

  function renderWindow(newStart) {
    setExpanded(null);
    start = newStart;
    const end = start + daysPerPage - 1;
    track.innerHTML = Array.from({length: daysPerPage}, (_, index) => renderDate(start + index)).join("");
    range.textContent = `顯示 ${dateAt(start)} 至 ${dateAt(end)}`;
    const older = dated.filter(day => day.offset < start);
    const newer = dated.filter(day => day.offset > end);
    for (const [button, label, days, target] of [
      [earlier, "顯示更早的扣款", older, older.at(-1)], [later, "顯示更晚的扣款", newer, newer[0]],
    ]) {
      button.hidden = !target;
      if (target) {
        button.textContent = `${label} · ${days.reduce((sum, day) => sum + day.events.length, 0)} 項`;
        button.dataset.offset = target.offset;
      }
    }
    reset.hidden = start === defaultStart;
  }

  function pageStart(offset) {
    return defaultStart + Math.floor((offset - defaultStart) / daysPerPage) * daysPerPage;
  }

  function showDatePage(offset) {
    if (offset === null) return;
    const targetStart = pageStart(offset);
    if (targetStart !== start) renderWindow(targetStart);
  }

  function jumpToDay(day, focus = true) {
    showDatePage(day.offset);
    const button = panel.querySelector(`button[aria-controls="${day.id}"]`);
    setExpanded(button);
    if (day.date) dateInput.value = day.date;
    if (focus) button.focus({preventScroll: true});
  }

  function showDate(date, focus = true) {
    dateInput.value = date;
    const offset = (dateInput.valueAsNumber - anchor) / 86400000;
    if (!Number.isFinite(offset)) return;
    const day = daysByOffset.get(offset);
    if (day) {
      jumpToDay(day, focus);
      return;
    }
    showDatePage(offset);
    setExpanded(null);
    emptyDate.hidden = false;
    emptyDate.textContent = `${date} 沒有待確認的扣款。`;
    const node = track.querySelector(`[data-empty-offset="${offset}"]`);
    node.setAttribute("data-picked-date", "");
    if (focus) node.focus({preventScroll: true});
  }

  title.addEventListener("review-date", event => showDate(event.detail, false));
  title.addEventListener("review-day", event => {
    const day = [...dated, ...undated].find(item => item.id === event.detail);
    if (day) jumpToDay(day, false);
  });
  picker.addEventListener("submit", event => {
    event.preventDefault();
    showDate(dateInput.value);
  });

  track.parentElement.addEventListener("click", event => {
    const button = event.target.closest("button[aria-controls^='timeline-day-']");
    if (!button) return;
    setExpanded(opened === button ? null : button);
    const date = button.querySelector("time")?.dateTime;
    if (date) dateInput.value = date;
  });
  for (const button of [earlier, later, reset]) {
    button.addEventListener("click", () => {
      renderWindow(button === reset ? defaultStart : pageStart(Number(button.dataset.offset)));
      if (button === reset) dateInput.value = reference;
      range.focus({preventScroll: true});
    });
  }
  panel.querySelector("[data-timeline-next]")?.addEventListener("click", () => jumpToDay(next));
  renderWindow(defaultStart);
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
