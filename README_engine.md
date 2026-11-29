# SubSight 訂閱與固定支出辨識引擎（Step 1–9）

本引擎依序執行商家歸一化與分組、重複扣款偵測、週期判斷、金額穩定度分析、訂閱分類與計分、生命週期判斷、事件偵測、建議與省錢彙總，以及提醒與未來扣款整理。核心判斷使用規則、統計與商家文字相似度，不呼叫 LLM；未命中商家交由 `llm_stub` 回傳 `unknown`。本機 Open Finance 入口使用虛構銀行及模擬資料，不是實際銀行串接。

## 執行

在專案根目錄執行：

請先依 [README.md](README.md) 在目前電腦建立並啟用 `.venv`，再執行以下命令；`.venv` 是電腦專屬資料夾，不需複製或提交。

```powershell
python run_engine.py
python run_ui.py
python evaluate.py
python evaluate.py --rolling
python -m unittest discover -s tests -v
```

`python run_ui.py` 會啟動僅限本機存取的網頁並嘗試自動開啟瀏覽器。主要入口是「模擬 Open Finance」：從三家虛構銀行中選擇帳戶、檢視唯讀交易明細的授權範圍與資料期間、同意後取得 15 分鐘有效的本機 token；可連結多家銀行、彙整授權資料後交給同一條分析管線，亦可隨時撤銷。`GET /api/banks`、`POST /api/consents`、帶 Bearer token 的 `GET /api/transactions` 和 `GET/DELETE /api/consent`，以及 `POST /api/open-finance/analyze` 是本機模擬 API，使用 `mock_data\output\transactions_mock.csv`，不連接真實銀行、不會要求銀行帳密或進行真實金融授權。token 不放在 URL 中，僅在伺服器記憶體有效；停止或重啟服務會使其失效。

CSV 上傳是備用入口；自備 CSV 需有 `amount_twd`、`raw_description` 及 `txn_date` 或 `posted_date`。網頁將它交給本機服務在記憶體解析，分析請求不寫交易暫存檔。停止服務請回到終端機按 `Ctrl+C`。

「條文與風評」在瀏覽器分頁以可解釋規則找出續費、試用轉付費、解約費、提前期限、退款與退訂限制，附上命中原文。條文不呼叫分析 API，離開頁面時會清除輸入。本機附帶少量已整理的公開來源。點擊即時搜尋時只用下拉選單裡的公開品牌和固定關鍵詞。使用者可自行開啟公開來源，連結不帶帳務或條文資料。

「訂閱明細 → 用 Email 收據核對 Apple 扣款」支援貼上單封純文字收據的欄位。訂閱訊號、單一品項、付款平台、交易日期、幣別和總額都能辨識後，才比對 Apple 扣款。有多筆符合時需先選交易，只有入帳日的候選另需人工核對。確認後只替選中的交易補名，訂閱明細可移除補名。原始交易與分類保留；郵件和補名都只在目前分頁記憶體處理，重新分析或整理頁面會清除補名。可用 `node tests/test_email_receipt.cjs` 重跑合成案例。

週期判斷也會參考同來源及帳戶的一致性與常見日常消費類別代碼。CSV 如含支付方提供的 `recurring_indicator`，可填 `true` 或 `false`。陌生商家帶有週期標記可進待確認名單，仍保留原始證據；無週期標記也可能是訂閱。

可選欄位 `source_id`、`account_id`、`txn_id` 可辨識資料來源與重匯紀錄。相同來源及帳戶的同一交易 ID，重複列會合併，內容衝突會回報錯誤。`subscription_ref` 可區分同商家的不同訂閱。`authorization_id` 可比對同一帳戶下的同額授權，`reversal_of` 可填原交易的 `txn_id` 連結退款，`txn_at` 接受含時區的 ISO 日期時間。缺少這些欄位時，原有 CSV 仍可匯入。

自訂輸入、alias、日期欄、資料基準日、規則目錄及輸出目錄：

```powershell
python run_engine.py --input mock_data\output\transactions_mock.csv `
  --alias mock_data\output\merchant_alias.csv --date-field posted_date `
  --as-of 2026-11-05 --rules-dir mock_data\output --out engine_output
python run_engine.py --minimal
```

`--minimal` 僅依日期、臺幣金額及原始描述進行推論；缺少交易識別碼時以資料列序號建立 `R00001` 格式識別碼。所有規則門檻集中於 `engine\config.py`。

## 訂閱防火牆

分析 API 回傳 `renewal_firewall`。`triage` 將優惠到期、價格變動、試用轉付費和疑似重複扣款分流，附上對應交易 ID。`cancellation_reviews` 比對同商家、同帳戶的交易與取消憑證，優先使用含時區的實際交易時間並保留入帳日。只有日期且交易發生在取消當日，或同帳戶下有多個可能訂閱時，需人工核對。相連的全額退款會標記 `refund_observed`。部分退款仍列入證據，並顯示尚未沖銷的金額。證據包與申訴草稿供使用者核對後自行提交。

`POST /api/analyze` 與 `POST /api/open-finance/analyze` 接受可選的 `renewal_firewall` 欄位。命令列使用 `--firewall-options` 讀取同一個物件，並輸出 `renewal_firewall.json`。以下是該物件的格式，兩個區塊都可省略。

```json
{
  "cancellation_receipts": [
    {
      "service": "Netflix",
      "account_id": "card_a",
      "status": "confirmed",
      "effective_at": "2026-11-01T12:00:00+08:00",
      "receipt_id": "SYN-NFLX-CANCEL-001"
    }
  ],
  "budget": {
    "amount_twd": 2000,
    "deadline": "2026-11-18",
    "renewal_answers": {}
  }
}
```

取消紀錄需要已辨識的標準服務名稱、輸入資料的帳戶識別值，以及含時區的生效時間。取消紀錄與授權條件均可附 `subscription_ref` 來指定同商家的某項訂閱。使用者只有自述而尚無憑證時，可填 `status: "reported"` 並省略 `receipt_id`。預算截止日可設在分析基準日起 30 天內。若 `budget_review.next_question` 傳回候選，重新提交時可在 `renewal_answers` 放入其 `candidate_id` 與 `true` 或 `false`。確認結果只用於本次試算。

網頁的「扣款規則」可以登錄授權條件和取消憑證。同一分頁已選擇 CSV 時，可直接「套用規則並分析」並前往「扣款待辦」。符合取證條件的交易可展開「準備申訴信」，核對原始憑證與帳單後產生草稿。授權條件也可透過 `authorization_rules` 傳入，每筆需有 `service`、`account_id`、`limit_twd`、`cycle`、`effective_from` 及 `valid_through`。週期接受 `monthly`、`quarterly` 或 `yearly`。`authorization_reviews` 會回報超過金額、週期過早、授權逾期、交易日缺失或訂閱範圍需確認的原因。

個人交易基線按來源與帳戶用較早的週期交易比對最近 30 天。既有商家單次調價會走價格檢視，同日集中出現多筆，超過個人歷史基線時會另列查核。`transaction_risk` 回傳每個來源的觀測日期範圍、線索和交易證據。缺少 `account_id` 時，畫面會標註帳戶未知。查核優先分只用於排序，尚待獨立的真實標籤資料校準。

在 2026-11-05 的模擬資料中，三家銀行都授權 365 天時，11/18 前 NT$2,000 的預算會詢問 Switch Online 是否續扣。提高到 NT$2,500 則略過。短授權、缺少銀行來源或一般 CSV 匯入時，若觀察到的預計扣款未明確超支，預算結果會標示 `coverage_limited`。這個涵蓋判斷適用於目前的合成驗證範圍。

`renewal_firewall.subscription_preferences` 可帶 `required_services`（標準名稱陣列）與 `equivalent_groups`（已確認可互換的重疊規則 ID 陣列）。`renewal_firewall.savings_plan` 可帶 `target_twd`、`deadline`，以及按訂閱 ID 指定取消期限的 `cancel_by`。回傳的 `savings_plan` 分開列出潛在省下的金額與仍待確認的訂閱。網頁的組合試算則可切換月均支出或未來 30 天預計扣款，並指定必留服務或必留功能。

## 輸出

訂閱明細與分析 API 的 `cancellation_difficulty` 按取消管道顯示可查證的步驟與分數。暫無資料的服務標為待查證。資料維護於 `mock_data/output/cancellation_paths.json`，各流程可附官方說明、查閱日與適用限制。分數上限 100。從第 3 步起每步加 5 分（最多 30 分），書面聯絡加 25 分、電話加 45 分、臨櫃加 55 分，取消回饋加 10 分，須在續約前提前辦理加 5 分。合成電話案例只在範例與完整模擬情境出現。分數衡量流程成本，僅供比較已查證的管道。

同一付款管道的 `signup_step_count`、`cancellation_step_count` 依資料表記錄的操作段落計算。同側只有公開步驟下限或缺少流程時，`step_difference` 為 `null`。UI 依使用者從收據確認的管道切換入口，未確認電信業者時以帳單上的收費方為準。App Store 與 Apple Pay 是不同的付款情況。

- `engine_output\groups.json`：商家/聚合金額子群組、匿名來源、逐筆扣款、週期及金額變化。
- `engine_output\transactions_annotated.csv`：逐筆商家、重複、退款、零元狀態及原始描述。
- `engine_output\unresolved_merchants.json`：未命中 alias 的 fallback key 與筆數。
- `engine_output\subscriptions.json`、`overview.json`、`savings.json`：訂閱分類、狀態、旗標、建議與彙總。
- `engine_output\reminders.json`、`upcoming_charges.json`、`anomalies.json`：提醒、未來 30 天扣款與異常。
- `engine_output\cashflow_forecast.json`：涵蓋同服務多次預計扣款，含日期區間與估價依據。分析 API 同時提供 `rule_revision`、`stable_sub_id`、`merchant_match_score`、`recurrence_evidence` 與 `observation_state`。
- `engine_output\regular_expenses.json`、`classification_debug.json`：固定支出清單與分類計分明細。
- `engine_output\knowledge_suggestions.json`：未知／通用商家依名稱、金額與週期產生的知識庫候選。

## 知識庫、信心與本機回饋

`mock_data\output\subscription_catalog.csv` 是版本化的模擬知識庫，包含標準名稱、別名、帳單描述、類別、常見臺幣金額、週期、取消連結、重疊／綑綁關係及目錄版本；未查證的取消連結會留空。舊版目錄欄位仍可載入。

引擎用正規化及字元 n-gram 比對帳單描述。模糊比對需同時達到最低分與前兩名分差才套用標準商家名稱。APPLE.COM/BILL、GOOGLE 等通用描述會依常見金額與週期列出候選。未知商家需至少三筆交易且週期與金額穩定，才標示為「未知商家，疑似訂閱」。商家比對分、週期證據和交易 ID 分開回傳。跨帳戶交易以 `SOURCE_XX` 匿名代號顯示。

`evaluate.py --rolling` 在六個歷史基準日各用當時可取得的資料預測後續 14 天，以同一服務與 ±3 天交易日容差配對。報表列出符合、多報、漏報與日期誤差。結果適用於隨附的合成資料。

UI 的「這不是訂閱／這是某服務」回饋只儲存在目前瀏覽器的 localStorage，下次分析時套用；可匯出或刪除，伺服器不會保存回饋規則。

輸出排序固定，相同輸入、規則及 `--as-of` 會產生相同檔案內容。`--date-field` 可指定 `txn_date` 或 `posted_date`；`--rules-dir` 指向含有手動規則 CSV 的資料夾。

## 假設清單

- 輸入金額允許整數或小數，載入後以浮點數處理；零元授權不計入扣款統計，負數或退款旗標交易不參與重複、週期與金額分析。
- CSV 的布林值接受 `true/false`、`1/0`、`yes/no`；無法辨識的可選布林值視為 false。
- 重複扣款以每群組每金額計數；符合最低出現次數才比對日期。重複標記以最近一筆保留的同金額交易為基準，重複交易不更新基準。
- 週期類別若票數相同，依設定表順序選擇；所有間隔都不符合週期範圍時回傳 `irregular`。
- 原幣比較要求該群組每一筆有效扣款都有相同且非空的原幣別與原幣金額；否則整組以新臺幣比較。
- `latest_change` 的方向按變動比例正負判斷；年化影響只在已識別的月、季、年週期計算，其他週期回傳 null。
- `LINGUAGO*SUBSCR` 的 `*SUBSCR` 視為扣款描述中的通用訂閱尾綴，fallback key 會移除它，與同商家其他描述合併為 `LINGUAGO`。
- 最小模式仍由 loader 產生穩定的列序號交易識別碼，但不保留來源交易 ID；因此不同模式的交易 ID 不保證相同。
- 別名表的 `source` 欄位若缺漏則採用 `manual`；未命中 alias 的標準名稱採 fallback key，分類結果採 stub 的 `unknown`。

## Step 5–9 假設清單

- 訂閱分數由扣款出現次數、週期規律、金額穩定度、alias hint、扣款管道及試用訊號依設定加總，上限為 100；false hint 與 irregular 週期套用設定的 49 分上限。分類門檻與 actionability 對照表集中在 `engine\config.py`。
- 週期狀態以傳入的 `--as-of` 為準，不讀取系統日期。最後扣款距基準日超過週期長度 1.5 倍時標記 ended；unknown 週期有試用訊號時假設為 monthly，否則不推算下次扣款日。
- 價格、試用、促銷、低使用量、重複扣款及年費提醒依逐筆證據與手動規則表判斷；低使用量採最近 30 天訊號，重複扣款提醒保留 30 天。證據交易 ID 最多列出 6 筆。
- `overlap_groups.csv` 的 rotate 模式按最近扣款金額最高者選 keeper；同額時按 canonical name 排序決定。partial 模式的成員一律建議 review。Bundle 規則只有在涵蓋服務仍 active 時套用。
- verdict 僅由旗標嚴重度、actionability、狀態及 overlap 角色決定；protected 項目固定建議 keep，limited 與 suspected 項目不會直接給 cancel。
- 保守省錢只納入 active 且建議取消或 overlap candidate 的訂閱；低使用量未知項目列為 needs_confirmation，不併入保守金額。試算會排除 ended 與 protected 項目，未知 ID 以 errors 回報。
- reminders 僅處理尚未到期且在設定提前天數內的事件；upcoming charges 預設涵蓋基準日起 30 天（含首尾），促銷項目使用促銷結束後的預計金額。排序使用日期及設定中的事件順序。
- 固定支出清單只列出非訂閱、至少三筆有效扣款且金額穩定的群組；不以商家名稱特例排除規律雜訊。

## 輸出欄位補充

`groups.json` 的週期摘要提供 `type`、相鄰間隔、符合數、是否全符合、樣本量與月扣款日偏差；金額摘要提供事件、穩定度、最新變化與新臺幣統計。`subscriptions.json` 含逐旗標的 `flag_details`、`evidence_txn_ids`、`reasons`、`explanation`、`overlap_role` 與省錢 tier。`transactions_annotated.csv` 額外保留 `raw_description`，以便檢視來源文字並確認它不會因分組而遺失。
