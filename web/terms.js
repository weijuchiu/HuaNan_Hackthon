"use strict";

const MAX_CONTRACT_TEXT = 400000;
const generalTermsReference = "https://law.moj.gov.tw/LawClass/LawSingle.aspx?pcode=J0170001&flno=12";
const gymTermsReference = "https://law.sports.gov.tw/LawContent.aspx?id=FL042360";
const contractRules = [
  ["review_waiver", "預先放棄審閱權", "確認是否要求簽名時直接放棄審閱，或以簽名認定已審閱。健身中心規範禁止預先約定放棄審閱權。", /(?:會員|消費者|乙方|本人).{0,35}(?:放棄|拋棄|視為已|確認已|已完成).{0,13}(?:審閱權|審閱期間|契約審閱|審閱本契約|審閱期)|(?:簽署|簽約|付款).{0,14}視為.{0,12}(?:已審閱|放棄審閱)/, true],
  ["liability_waiver", "廣泛免除業者責任", "要求釐清設備瑕疵、管理疏失或教練指導造成損害時，業者應負的責任。", /(?:本館|業者|甲方|本公司|場館).{0,36}(?:概不|一概不|一律不|無須|免負).{0,8}(?:賠償|負責|責任)|(?:任何|一切|無論).{0,28}(?:傷害|損害|意外).{0,28}(?:概不負責|免責|不得請求賠償)|(?:營運方|業者|本館).{0,18}過失.{0,30}(?:概不負責|免責|不得請求賠償)/, true],
  ["one_sided_change", "業者可片面變更或調高費用", "確認何時通知、是否須取得同意，以及變更前能否解約。台灣健身中心契約另有不得片面變更或調高費用的規範。", /(?:片面|單方|逕行|隨時|保留[^。；;！？!?]{0,12}權利)[^。；;！？!?]{0,22}(?:調高|調整[^。；;！？!?]{0,10}(?:價格|收費|費用|月費)|變更[^。；;！？!?]{0,10}(?:規則|契約|合約|費用|服務內容))|保留[^。；;！？!?]{0,24}(?:調價|調整價格|調整費用|更改價格)|(?:may|reserve the right to) (?:change|increase)[^.!?;]{0,65}\b(?:prices?|fees|rates)\b|(?:可能|得|會)[^。；;！？!?]{0,14}(?:變更|變動|調整)[^。；;！？!?]{0,23}(?:價格|費用|收費)/i, true],
  ["silent_renewal", "到期自動續約且不另通知", "核對屆滿前的通知與同意流程。健身中心規範禁止預先約定到期自動續約且不通知。", /自動續[約訂].{0,40}(?:不另(?:行)?通知|無須通知|毋須通知|不需通知|不再通知)|(?:不另(?:行)?通知|無須通知|毋須通知|不需通知).{0,40}自動續[約訂]/, true],
  ["exit_denied", "限制提前終止或要求繳剩餘全額", "核對是否可在期限內終止，以及剩餘未使用期間和應補費用的計算。健身中心另有明定終止與費用規則。", /(?:不得|不准|不接受|禁止).{0,12}(?:提前|中途|期滿前).{0,8}(?:終止|解約|退會)|(?:未到期|剩餘|剩下|餘下).{0,12}(?:期數|月費|會費|合約費用).{0,14}(?:全數|全部|一次).{0,10}(?:付清|繳清|收取)|(?:提前解約|契約終止).{0,20}(?:全數付清|全數繳清|不接受退會)/, true],
  ["refund_forfeiture", "一律不退費或沒收未使用餘額", "核對未提供服務、業者違約、搬遷或停業時的退款例外，以及實際履約金額。", /(?:概不|一律不|一概不|任何(?:情況|理由).{0,12}不).{0,6}退(?:費|款|還)|(?:未使用|未到期|剩餘).{0,20}(?:不予退還|不退費|沒收|充作違約金)|no refunds under any circumstances/i, true],
  ["refund_scope", "退款或折抵範圍受限", "比對不予退款和折抵的範圍，以及誤扣、服務中斷或付款平台所規定的例外。", /\b(?:non[- ]?refundable|no refunds? or credits?|refunds? (?:will|are) not (?:offered|provided))\b|(?:不予退費|不提供退款|不予退款|不退還).{0,22}(?:剩餘|部分|會籍)|(?:部分使用|未使用的期間).{0,22}(?:不退|不予退)/i, false],
  ["notice_barrier", "解約須親辦或等候業者核准", "確認書面通知及生效時間。健身中心特定終止情形可依公告以書面或事先約定方式通知生效。", /(?:解約|退會|終止|退訂).{0,22}(?:僅限|只接受|必須|須).{0,12}(?:臨櫃|親(?:自|赴)|門市|電話|主管核准|經審核)|(?:經本館|經業者|經主管).{0,8}(?:核准|批准|同意)後.{0,6}(?:始|才)生效|must (?:call|visit|mail)/i, false],
  ["complaint_waiver", "要求放棄申訴或爭議權利", "檢查申訴、調解、訴訟或向發卡行查核扣款的權利是否受到限制。", /(?:放棄|拋棄|不得|禁止).{0,12}(?:提出|向.{0,10}提出)?(?:申訴|起訴|訴訟|申請調解|銀行爭議款)|不得.{0,15}(?:爭執|異議).{0,6}(?:扣款|收費)|waive.{0,22}(?:right to sue|right to dispute)/i, true],
  ["class_action", "集體或代表訴訟方式受限", "核對個人提起爭議的方式，以及集體或代表訴訟限制的適用地區和例外。", /(?:放棄|不得)[^。！？]{0,45}(?:集體|團體|代表)(?:或代表)?訴訟|class action waiver|waiv\w*[^.!?]{0,40}class action/i, false],
  ["gift_charge", "退會須退還贈品或由退款扣除", "健身中心規範對終止時的贈品及贈送會籍期間有專門規定，核對贈品價額是否從退款扣除。", /(?:退會|終止|解約).{0,28}(?:應|須|需|必須).{0,8}(?:返還|退還|買回).{0,6}贈品|(?:退款|退費).{0,18}(?:扣除|扣抵).{0,8}贈品/, true],
  ["contract_copy", "業者保管或收回消費者的契約", "確認你能保留一份簽署後的完整合約與附件。", /(?:契約|合約)(?:正本|副本|書)?.{0,22}(?:由本館保管|由業者保管|僅由業者保存|一律收回|須繳回|須交回)|(?:本館|業者).{0,12}(?:收回|收繳).{0,8}(?:契約|合約)(?:正本|副本)?/, true],
  ["fee", "提前解約或違約費用", "核對費用基礎、上限、是否另收多種費用及誰造成解約。數字或單一例外需與完整文件一起讀。", /(?:提前(?:終止|取消|解約)|early (?:termination|cancellation)).{0,28}(?:費(?:用)?|fee|charge)|(?:違約金|解約金|解約手續費)/i, false],
  ["renewal", "自動續費或試用轉付費", "核對續費金額、通知方式與關閉續約的期限。", /自動(?:續[約訂]|延長|扣款)|(?:免費試用|free trial).{0,32}(?:扣款|收費|付費|charged)|auto(?:matic(?:ally)?)?[\s-]*(?:renew|bill)|(?:renew\w*|bill\w*)\s+automatically|\b(?:membership|subscription) will continue[^.!?]{0,55}\buntil\b[^.!?]{0,36}\bcancel|(?:會籍|會員資格|訂閱).{0,25}持續.{0,32}(?:除非|直到).{0,14}取消/i, false],
  ["arbitration", "爭議可能須經仲裁", "確認條款的適用地區、例外、退出方式與期限。", /(?:binding arbitration|individual arbitration|resolve[^.!?]{0,55}disputes[^.!?]{0,55}(?:in|by|through) arbitration)|(?:應|必須|同意).{0,16}(?:提交|透過|採用).{0,12}仲裁/i, false],
  ["annex", "費用或規則另列於附件", "把附約、價目表和門市公告一起檢查，核對版本及是否有相互衝突的約定。", /(?:費用|退費|解約|續費|處理方式).{0,20}(?:依附件|以公告為準|以本館最新公告為準)|(?:附約|附件).{0,20}(?:優先於|優先適用|與主約不一致)/, false],
];

const generalContractActions = {
  review_waiver: "確認簽名前是否提供足夠時間審閱，以及簽名是否會被視為放棄審閱。",
  liability_waiver: "釐清服務中斷、故障或業者疏失造成損失時的賠償責任與例外。",
  one_sided_change: "確認何時通知、是否須取得同意，以及變更前能否解約。",
  silent_renewal: "核對屆滿前的通知、續約同意與關閉續約的期限。",
  exit_denied: "核對是否可在期限內終止，以及剩餘未使用期間和應補費用的計算。",
  notice_barrier: "確認可使用哪些退訂管道、是否需要業者核准，以及通知何時生效。",
  gift_charge: "核對贈品價額的計算，並確認是否須退回贈品或從退款中扣除。",
};

function contractClauses(section) {
  const entries = [];
  let start = 1;
  let article = "";
  let startsWithHeading = false;
  let parts = [];
  const joinWrappedLines = lines => lines.join("\n").replace(/([\u3400-\u9fff])\n(?=[\u3400-\u9fff])/g, "$1").replace(/\n/g, " ");
  function flush() {
    if (!parts.length) return;
    const text = startsWithHeading && parts.length > 1
      ? `${parts[0]} ${joinWrappedLines(parts.slice(1))}`
      : joinWrappedLines(parts);
    entries.push({text, line: start, article});
    parts = [];
  }
  section.text.split(/\r\n?|\n|\f/).forEach((raw, index) => {
    const text = raw.trim();
    const heading = text.match(/^(第\s*[一二三四五六七八九十百零〇\d]+\s*(?:條|點|節)|\d+(?:\.\d+)*[.．](?=\s|[\u3400-\u9fff]|$)|[一二三四五六七八九十百\d]+、)/);
    if (heading || !text) flush();
    if (heading) article = heading[1];
    if (!text || text === heading?.[1]) return;
    if (!parts.length) {
      start = index + 1;
      startsWithHeading = Boolean(heading);
    }
    parts.push(text);
    if (/[。；;！？!?]$/.test(text)) flush();
  });
  flush();
  return entries;
}

function firstContractRuleMatch(text, pattern, code) {
  const candidates = text.matchAll(new RegExp(pattern.source, pattern.flags + "g"));
  for (const match of candidates) {
    const before = text.slice(Math.max(0, match.index - 70), match.index);
    const context = before.split(/[。；;！？!?,，]/).at(-1);
    if (/(?:不得約定|不得要求|禁止業者|不得由業者|不得以契約).{0,45}$/.test(context)) continue;
    if (code === "one_sided_change") {
      const prefix = context + match[0];
      if (/(?:不得|禁止|不可以?|無權|不可|不得任意)\s*(?:(?:擅自|任意|自行|業者|本館)\s*){0,2}(?:(?:片面|單方|逕行|隨時)|調高|調整|更改|變更)|\b(?:may not|must not|cannot|does not reserve the right to)\s+(?:unilaterally\s+)?(?:change|increase)/i.test(prefix)) continue;
    }
    if (code === "notice_barrier" && /(?:毋須|無須|無需|不須|不必|無庸)\s*(?:親|到|致電|經|主管|臨櫃|電話)|\b(?:do|does) not (?:have|need) to (?:call|visit|mail)/i.test(context + match[0])) continue;
    return match;
  }
  return null;
}

function examineContractSections(sections, profile) {
  const findings = [];
  for (const section of sections) {
    for (const clause of contractClauses(section)) {
      const original = clause.text;
      const text = original.normalize("NFKC");
      const clauseFindings = [];
      const add = (code, title, action, match, priority, gym = false) => {
        const localHeading = [...original.slice(Math.max(0, match.index - 82), match.index).matchAll(/\b(\d+(?:\.\d+)+)\s+(?=[\p{L}])/gu)].at(-1);
        const start = localHeading ? Math.max(0, match.index - 82) + localHeading.index : Math.max(0, match.index - 82);
        const end = Math.min(original.length, match.index + match[0].length + 130);
        clauseFindings.push({code, title, action, priority, line: clause.line, article: localHeading?.[1] || clause.article, location: section.label,
          excerpt: `${start ? "…" : ""}${original.slice(start, end)}${end < original.length ? "…" : ""}`,
          reference: gym ? gymTermsReference : generalTermsReference});
      };
      for (const [code, title, action, pattern, priority] of contractRules) {
        const candidate = code === "renewal"
          ? text.replace(/(?:關閉|停止|取消)\s*自動續[約訂]|(?:turn off|disable) (?:automatic|auto)[ -]renewal/gi, match => " ".repeat(match.length))
          : text;
        if ((code === "fee" && /(?:免收|不收取|不得收取|不另收|無須支付|不需支付).{0,22}(?:費用|違約金|解約金)|no (?:termination|cancellation) fee/i.test(candidate))
          || (code === "renewal" && /(?:不會|不再|不予|不得|禁止)自動續|will not (?:automatically )?renew/i.test(candidate))) continue;
        const match = firstContractRuleMatch(candidate, pattern, code);
        if (!match) continue;
        add(code, title, profile === "gym" ? action : generalContractActions[code] || action, match, priority, profile === "gym");
      }
      if (profile === "gym") {
        const rate = text.match(/(?:解約|終止|退會|違約).{0,32}(?:手續費|違約金|解約金).{0,50}?(\d+(?:\.\d+)?)\s*[%％]/);
        if (rate && Number(rate[1]) > 20 && !/不得(?:超過|逾)|不超過|上限為\s*20\s*%/.test(text)) {
          add("gym_percentage", "健身房解約比例可能超過 20%", "第十點的不定額手續費有計算基礎及 20% 上限。請核對這個比例是否屬於該手續費，並確認以未到期時間計算的金額。", rate, true, true);
        }
        const flat = text.match(/(?:終止|解約|退會).{0,20}(?:固定|定額).{0,8}(?:手續費|解約金).{0,14}?(\d[\d,]*)\s*元/);
        if (flat && Number(flat[1].replace(/,/g, "")) > 600) {
          add("gym_flat_fee", "健身房定額解約費可能超過 600 元", "第十點的定額手續費為新臺幣 600 元。請分辨手續費與已使用期間的差額。", flat, true, true);
        }
      }
      const suppress = new Set();
      if (clauseFindings.some(item => item.code === "silent_renewal")) suppress.add("renewal");
      if (clauseFindings.some(item => item.code === "gym_percentage" || item.code === "gym_flat_fee")) suppress.add("fee");
      if (clauseFindings.some(item => item.code === "refund_forfeiture")) suppress.add("refund_scope");
      if (clauseFindings.some(item => item.code === "class_action")
          && !/(?:不得|放棄|拋棄).{0,14}(?:申訴|申請調解|銀行爭議款)/.test(text)) suppress.add("complaint_waiver");
      for (const finding of clauseFindings) {
        if (!suppress.has(finding.code)) findings.push(finding);
      }
    }
  }
  return findings;
}

function sampleLongContract() {
  const headings = ["會籍方案", "門禁", "預約取消", "入場刷卡", "安全設備", "運動服裝", "教練時段", "清潔維護", "聯絡資料",
    "更衣室", "置物櫃", "場館巡查", "課程提醒", "跨館", "尖峰使用", "會員轉讓", "緊急聯絡", "設備登記", "班表調整", "會員服務"];
  const notices = ["平日開館時段", "週末課程", "器材巡查", "團課名額", "會員櫃台", "淋浴設施", "節日營業", "候補通知", "新進會員", "場地整備"];
  const chapters = headings.map((heading, index) =>
    `第 ${index + 1} 條 ${heading}\n會員可於開館期間向服務櫃台查閱${heading}資訊及安排。若現場活動與個人運動計畫重疊，可依公告向櫃台確認替代時段。會員如發現設備故障，可通知工作人員進行紀錄與處理。`);
  const policies = headings.flatMap((subject, index) => notices.map((notice, part) =>
    `第 ${index * notices.length + part + 1} 條 ${subject}與${notice}\n會籍管理人員按當日班表處理${subject}，並應於開館前更新${notice}資訊。會員可於入場前查詢。現場公告應列出發布日期、館別及適用時段，以便會員向櫃台查證。因例行清潔暫停設備時，櫃台應列明預計恢復時間與可用替代設備。`));
  return [
    {name: "合成｜山岬健身會籍主契約", sections: [{label: "會籍主契約", text: chapters.join("\n") +
      "\n第 21 條 審閱\n會員簽署視為已審閱本契約，並同意放棄審閱期間。\n第 22 條 服務風險\n本館對設備故障造成的任何傷害概不負責。\n第 23 條 收費變動\n本館得單方調高月費，且不另行通知。\n第 24 條 附件效力\n解約費用依附件。"}]},
    {name: "合成｜場館管理附約與費用附件", sections: [{label: "場館管理附約", text: policies.join("\n") +
      "\n第 201 條 續會\n會籍到期自動續約，不另通知。\n第 202 條 解約費\n提前解約應支付手續費，為剩餘未到期會費的 35%。\n第 203 條 退款\n未使用之會籍費用一律不退費。\n第 204 條 爭議\n會員不得提出申訴。"}]},
  ];
}

const cancellationReports = {
  "Adobe": [{type: "監管案件 · 提議和解", region: "美國", date: "2026-03-13", summary: "美國司法部公布提議命令，所涉指控包括提前解約費揭露及阻礙取消。", url: "https://www.justice.gov/opa/pr/adobe-agrees-150-million-settlement-and-injunction-resolve-alleged-violations-restore-online"}],
  "Amazon Prime": [{type: "監管案件 · 和解", region: "美國", date: "2025-09-25", summary: "FTC 公布和解，涉及 Prime 註冊同意與難以取消的歷史流程。", url: "https://www.ftc.gov/enforcement/refunds/amazon-refunds"}],
  "Uber One": [{type: "監管案件 · 訴訟指控", region: "美國", date: "2026-05-04", summary: "FTC 案件頁記錄取消及扣款相關指控，所列狀態為待審。", url: "https://www.ftc.gov/legal-library/browse/cases-proceedings/2423092-uber-ftc-v"}],
  "Canva Pro": [{type: "商家疑難排解", region: "官方說明", summary: "官方列出沒有取消選項或取消後仍扣款的排查方式，包含帳戶、團隊及原付款平台。", url: "https://www.canva.com/help/cancel-canva-plan/"}],
  "Netflix": [{type: "商家疑難排解", region: "官方說明", summary: "官方提供取消後仍被收費的排查方式，包含帳戶重新啟用或付款合作夥伴。", url: "https://help.netflix.com/en/node/124418"}],
  "Disney+": [], "Spotify": [], "Notion": [], "YouTube Premium": [], "iCloud+": [], "myVideo": [], "foodpanda pro": [], "Switch Online": [],
};
