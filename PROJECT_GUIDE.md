# SubSight 專案導覽

> **一句話介紹**  
> SubSight 訂閱健檢從交易紀錄找出疑似訂閱、固定支出、重複扣款與價格變動，並提供交易證據，讓使用者自行確認與決定。

## 💡 方案在解決什麼問題？

定期扣款分散在不同帳戶和交易紀錄中，不容易看出哪些支出會重複發生、哪些服務可能重疊，也可能錯過試用轉付費或價格變動。

SubSight 將交易整理成容易檢視的資訊：**發現支出線索 → 說明判斷依據 → 提醒使用者核對**。它不會代替使用者取消服務、轉帳或付款。

## 🔄 系統如何運作

```text
虛構銀行的模擬授權 ─┐
                    ├→ 標準化交易 → 商家分組 → 週期與金額分析
本機 CSV 匯入 ──────┘                     ↓
                        訂閱分類 → 旗標、建議、提醒與證據
                                           ↓
                                  使用者檢視並自行決定
```

### 目前可以展示

- **兩種資料入口：** 匯入 CSV，或操作虛構銀行的模擬 Open Finance 授權、撤銷與交易彙整流程。
- **訂閱健檢：** 分析商家、週期、金額變化、重複扣款、服務重疊、綑綁方案與固定支出。
- **訂閱組合最佳化：** 使用者輸入每月預算並評分服務重視度；系統依功能標籤餘弦相似度扣除重疊效用，再搜尋預算內組合。介面呈現支出比較圖與服務相似度矩陣；受保護項目固定納入，未選入不代表建議取消。
- **可查的結果：** 顯示提醒、下次扣款、建議與相關交易證據；結果可在介面展開檢查。
- **本機處理：** 模擬 API 不連真實銀行；CSV 在本機分析，分析後刪除暫存檔。

## 🧠 引擎的判斷方式

目前引擎使用可重現的規則、統計與商家文字相似度，不呼叫 LLM。商家資料不足或證據不夠時，會保留為未知或待確認，而不是假裝已確定。

| 步驟 | 負責內容 |
|---|---|
| Step 1 | 清理商家描述、套用別名與知識庫、建立商家群組 |
| Step 2 | 在符合條件的群組中標記可能的重複扣款 |
| Step 3 | 依交易日期間隔推論月、季、年週期 |
| Step 4 | 比較金額穩定度，辨識價格變動 |
| Step 5 | 綜合線索計分，分類訂閱或非訂閱並標示信心 |
| Step 6 | 判斷訂閱狀態、年化金額及預估下次扣款日 |
| Step 7 | 標記試用轉付費、漲價、重疊、綑綁等事件 |
| Step 8 | 產生保留／檢視／取消建議與省錢試算 |
| Step 9 | 整理近期提醒與未來扣款 |

## 🗂️ 檔案地圖

### 專案入口與說明

| 檔案 | 用途 |
|---|---|
| [README.md](./README.md) | 專案總覽、模擬資料產生方式、檔案字典與假設 |
| [README_engine.md](./README_engine.md) | 引擎與 UI 的執行方式、輸入輸出、規則假設 |
| [run_ui.py](./run_ui.py) | 啟動本機網頁服務 |
| [ui_server.py](./ui_server.py) | 處理本機 UI、CSV 分析、模擬銀行授權與 API 請求 |
| [run_engine.py](./run_engine.py) | 從命令列執行引擎並寫出分析結果 |
| [evaluate.py](./evaluate.py) | 將引擎結果與模擬資料的預期標籤比較 |
| [requirements.txt](./requirements.txt) | Python 套件需求；核心引擎以標準函式庫為主 |
| [.gitignore](./.gitignore) | 指定不納入版本控制的本機檔案 |

### 核心引擎：[`engine/`](./engine)

| 檔案 | 用途 |
|---|---|
| [config.py](./engine/config.py) | 引擎門檻、分類與日期等設定 |
| [__init__.py](./engine/__init__.py) | 標記 `engine` 為 Python 套件 |
| [loader.py](./engine/loader.py) | 載入並檢查交易欄位，處理日期、金額與缺漏欄位 |
| [rules_loader.py](./engine/rules_loader.py) | 載入別名、訂閱目錄、重疊與綑綁規則 |
| [knowledge.py](./engine/knowledge.py) | 知識庫比對、商家相似度、候選建議與相關證據 |
| [pipeline.py](./engine/pipeline.py) | 串接前段交易整理與分析流程 |
| [full_pipeline.py](./engine/full_pipeline.py) | 串接完整 Step 1–9 流程 |
| [step1_normalize.py](./engine/step1_normalize.py) | 商家描述正規化與交易分組 |
| [step2_duplicates.py](./engine/step2_duplicates.py) | 可能重複扣款偵測 |
| [step3_cycle.py](./engine/step3_cycle.py) | 扣款週期判斷 |
| [step4_amount.py](./engine/step4_amount.py) | 金額穩定度及價格變動分析 |
| [step5_classify.py](./engine/step5_classify.py) | 訂閱分類、信心分數與可操作性 |
| [step6_lifecycle.py](./engine/step6_lifecycle.py) | 訂閱狀態與下次扣款日期 |
| [step7_flags.py](./engine/step7_flags.py) | 異常、試用、重疊、綑綁等旗標 |
| [step8_verdict.py](./engine/step8_verdict.py) | 建議、保守省錢彙總及省錢試算 |
| [step9_reminders.py](./engine/step9_reminders.py) | 到期提醒與未來扣款整理 |
| [templates.py](./engine/templates.py) | 依結構化結果產生說明文字 |
| [datefn.py](./engine/datefn.py) | 日期計算輔助函式 |
| [llm_stub.py](./engine/llm_stub.py) | 未知商家的預留介面；目前不呼叫 LLM，回傳 unknown |

### 模擬資料：[`mock_data/`](./mock_data)

| 檔案或資料夾 | 用途 |
|---|---|
| [config.py](./mock_data/config.py) | 固定亂數種子、日期、帳戶、商家規則與測試案例 |
| [generate.py](./mock_data/generate.py) | 可重複產生虛構交易、知識庫與 ground truth 檔案 |
| [validate.py](./mock_data/validate.py) | 檢查資料結構、案例與預期數字 |
| [output/](./mock_data/output) | 產生的 CSV／JSON：交易、帳戶、商家別名、目錄、規則與 ground truth |

`mock_data/output/` 內各檔用途：

- `accounts.csv`：模擬帳戶清單。
- `transactions_mock.csv`、`transactions_mock.json`：引擎分析的模擬交易。
- `merchant_alias.csv`：商家別名、分類與訂閱提示。
- `subscription_catalog.csv`：訂閱方案、價格與促銷知識。
- `overlap_groups.csv`、`bundle_rules.csv`：服務重疊與方案涵蓋規則。
- `ground_truth_transactions.csv`、`ground_truth_subscriptions.csv`：測試與評估用預期標籤，不是引擎輸入。

### 介面、測試與結果

| 檔案或資料夾 | 用途 |
|---|---|
| [web/index.html](./web/index.html) | SubSight 網頁介面與互動流程 |
| [tests/](./tests) | 單元、整合、引擎結果與 UI API 測試 |
| [test_units.py](./tests/test_units.py) | loader、正規化、重複扣款、週期及金額分析的單元測試 |
| [test_ground_truth.py](./tests/test_ground_truth.py) | 前段引擎與模擬交易 ground truth 的整合測試 |
| [test_step5_to_9_units.py](./tests/test_step5_to_9_units.py) | 分類、生命週期、旗標、建議與提醒的單元測試 |
| [test_step5_to_9_ground_truth.py](./tests/test_step5_to_9_ground_truth.py) | Step 5–9 對照模擬訂閱預期結果的整合測試 |
| [test_engine_knowledge.py](./tests/test_engine_knowledge.py) | 知識庫、文字相似度、未知商家與跨來源分組測試 |
| [test_ui_server.py](./tests/test_ui_server.py) | 模擬授權、CSV 上傳、本機 API 與回饋規則測試 |
| [engine_output/](./engine_output) | 引擎執行後輸出的分組、訂閱、提醒、省錢與標註結果 |
| [PITCH.md](./PITCH.md) | 1 分鐘介紹、3 分鐘 Demo 流程、一頁簡報文案與 Q&A |
| [PITCH_OnePage.pdf](./PITCH_OnePage.pdf) | 一頁橫式方案介紹 PDF 草稿 |

## 📚 規格與設計參考

| 檔案 | 主要內容 |
|---|---|
| [CompetitionDetail.txt](./CompetitionDetail.txt) | 競賽時程、AWS 環境、繳交內容與出席規則 |
| [Prompt1.txt](./Prompt1.txt) | 模擬金融交易資料產生器規格 |
| [Prompt2.txt](./Prompt2.txt) | 引擎 Step 1–4 與相關測試規格 |
| [Prompt3.txt](./Prompt3.txt) | 引擎 Step 5–9 與相關測試規格 |
| [Prompt4_hackathon_prompts.txt](./Prompt4_hackathon_prompts.txt) | 黑客松後續工作包提示詞，包含資料轉接、模擬 API、隱私、代理與 UI 等構想 |
| [模擬資料設計表.pdf](./模擬資料設計表.pdf) | 虛構訂閱案例、金額、扣款日與陷阱情境設計 |
| [內部資料格式與轉接層設計.pdf](./內部資料格式與轉接層設計.pdf) | 標準交易格式與未來資料轉接層的設計 |
| [辨識引擎規則設計.pdf](./辨識引擎規則設計.pdf) | 週期、分類、旗標、省錢及提醒規則的設計稿 |
| [Agent 工具與提示詞設計.pdf](<./Agent 工具與提示詞設計.pdf>) | 唯讀工具、對話範圍與防止編造內容的 Agent 設計稿；屬於設計構想 |
| [UI.pdf](./UI.pdf) | 儀表板、證據檢視與 Demo 動線的介面設計稿 |
| [PPT&Demo.pdf](<./PPT&Demo.pdf>) | 舊版 pitch／Demo 設計稿；部分 LLM／Agent 內容尚未實作，請以新版 [PITCH.md](./PITCH.md) 為準 |

其他設計 PDF 和 [Prompt4_hackathon_prompts.txt](./Prompt4_hackathon_prompts.txt) 中列出的後續工作包屬於規劃參考，不代表每項功能都已實作；目前狀態以 [README_engine.md](./README_engine.md) 和實際程式為準。

## ▶️ 常用指令

在專案根目錄執行：

```powershell
python mock_data\generate.py
python mock_data\validate.py
python -m unittest discover -s tests -v
python evaluate.py
python run_engine.py
python run_ui.py
```

## ⚠️ 目前範圍與限制

- 所有銀行、交易與帳戶資料都是虛構；沒有華南銀行專屬 API，也沒有連接真實銀行。
- 核心判斷是規則、統計與文字相似度；目前不是 LLM／生成式 AI Agent。
- 測試驗證的是合成案例是否符合預期，不能當成真實金融資料的準確率。
- 任何疑似訂閱、異常或省錢建議都需要使用者核對；系統不會自動取消訂閱、轉帳或付款。
