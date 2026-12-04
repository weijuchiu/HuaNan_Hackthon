# SubSight 訂閱健檢｜訂閱與固定支出辨識

SubSight 協助使用者從交易紀錄中整理疑似訂閱與固定支出，查看可能重複扣款、服務重疊、價格變動和下次扣款等線索。系統提供本機 CSV 分析，以及使用虛構銀行與交易資料的模擬 Open Finance 授權流程。

辨識引擎以可重現的規則、統計與商家文字相似度分析為主，並呈現判斷依據；目前不使用生成式 AI，也沒有連接真實銀行 API。模擬資料、銀行及 API 均為虛構，分析結果僅供使用者核對，不會代替使用者取消或變更任何服務。

## 方案定位、資料與限制

- **主要價值：** 將零散交易整理成可檢視的訂閱與固定支出線索，協助使用者發現疑似重複扣款、方案重疊及可能節省項目。
- **訂閱組合試算：** 使用者可設定月預算及各服務重視度，依功能標籤餘弦相似度與組合效用試算預算內方案，並檢視預算圖及相似度矩陣；未納入組合不代表建議取消。
- **資料入口：** 可分析符合欄位要求的 CSV；模擬 Open Finance 流程可示範唯讀授權、撤銷及多個虛構來源的交易彙整。
- **隱私設計：** 示範銀行與交易資料為虛構。CSV 在本機分析，僅於分析期間暫存，完成後刪除；本機模擬 API 不連接真實銀行或雲端服務。
- **判斷方式：** 規則與統計判斷搭配商家文字相似度；結果提供證據與待確認線索，不把疑似異常直接視為詐騙或自動採取行動。
- **驗證範圍：** `evaluate.py` 與測試使用本專案產生的模擬情境和預期標籤；目前不能據此宣稱已達到真實銀行交易的準確率。

簡報口頭稿、Demo 流程、一頁投影片文案與 Q&A 請見 [PITCH.md](PITCH.md)；可直接提交的一頁橫式 PDF 為 [PITCH_OnePage.pdf](PITCH_OnePage.pdf)。舊版 `PPT&Demo.pdf` 含有尚未實作的 LLM／Agent 構想，與目前產品不符；簡報或 Demo 請以新版文案為準。

各資料夾與檔案的用途，請見 [PROJECT_GUIDE.md](PROJECT_GUIDE.md)。

## 模擬資料產生器

使用 Python 3.10 以上標準庫產生可重現的測試資料。人名、商號與帳戶識別值均為虛構；資料使用固定亂數種子 `20261105`，在相同 Python 版本下重複產生會得到相同內容。

## 執行方式

本專案只使用 Python 標準函式庫，無須安裝第三方套件。每台電腦請在專案目錄建立自己的虛擬環境（不要複製其他電腦的 `.venv`）。

### Gmail 唯讀搜尋

在 Google Cloud 啟用 Gmail API，建立「桌面應用程式」類型的 OAuth 用戶端。若專案處於外部測試模式，將要授權的 Google 帳號加入測試使用者。透過本機環境變數 `SUBSIGHT_GMAIL_CLIENT_ID` 與 `SUBSIGHT_GMAIL_CLIENT_SECRET` 提供用戶端設定，再啟動 `python run_ui.py --port 8766`。用系統瀏覽器開啟 `http://127.0.0.1:8766/#email-receipt`，按「連結 Gmail（唯讀）」完成 Google 授權。請勿把用戶端設定提交到版本庫。

搜尋會依所選期間向 Gmail 查詢固定關鍵字，再在本機用主旨及可取得的摘要分類。存取權杖僅在本機服務的記憶體保存。未設定 OAuth 時，「試跑合成信箱」仍可用。

### 客訴信本機 AI 改寫

以 `OLLAMA_NO_CLOUD=1` 啟動本機 Ollama，並在啟動網站的環境設定 `SUBSIGHT_LOCAL_REWRITE_MODEL` 為已下載模型的完整名稱。改寫介面只連到 `127.0.0.1:11434`。日期、金額、帳單識別與憑證行由瀏覽器保留，其餘文字才交給模型。尚未設定模型時，可以用內建語氣規則預覽常見的強硬、精簡或禮貌改寫。

### 公開新聞 AI 摘要

啟動前設定環境變數 `GEMINI_API_KEY`，即可優先以 Gemini 產生摘要。預設模型為 `gemini-3.6-flash`，可用 `SUBSIGHT_GEMINI_MODEL` 指定其他支援結構化輸出的 Gemini 模型。只有本次搜尋取得的公開新聞標題與來源編號會傳送給 Gemini，金鑰由後端讀取。Gemini 尚未設定或暫時無法使用時，頁面會依新聞分類顯示帶來源的主題整理。

### Windows PowerShell

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python mock_data\generate.py
python mock_data\validate.py
python -m unittest discover -s tests -v
```

若 PowerShell 阻擋啟用腳本，也可不啟用環境，直接使用虛擬環境的 Python：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe mock_data\generate.py
.\.venv\Scripts\python.exe mock_data\validate.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### macOS / Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python mock_data/generate.py
python mock_data/validate.py
python -m unittest discover -s tests -v
```

需安裝 Python 3.10 以上。`requirements.txt` 刻意不固定作業系統專屬套件，因引擎、UI 與測試均僅使用標準函式庫。若要在 VS Code 使用，開啟 Python 解譯器選擇器並選取專案 `.venv` 內的 Python。

輸出預設寫入 `mock_data\output\`。可用 `--output-dir` 指定其他輸出目錄：

```powershell
python mock_data\generate.py --output-dir mock_data\output
python mock_data\validate.py --output-dir mock_data\output
```

`validate.py` 會逐項列出 PASS/FAIL；任一驗證失敗時以非零狀態碼結束。

## 檔案字典

| 檔案                                                | 內容                                                         |
| --------------------------------------------------- | ------------------------------------------------------------ |
| `mock_data\config.py`                             | 固定種子、日期、帳戶、商家規則、案例及 ground truth 參考資料 |
| `mock_data\generate.py`                           | 確定性產生資料檔案                                           |
| `mock_data\validate.py`                           | 驗證交易結構、案例、比例、金額及摘要                         |
| `mock_data\output\accounts.csv`                   | 虛構帳戶資料                                                 |
| `mock_data\output\transactions_mock.csv`          | 模擬交易；UTF-8 BOM 編碼                                     |
| `mock_data\output\transactions_mock.json`         | 與交易 CSV 對應的 JSON                                       |
| `mock_data\output\merchant_alias.csv`             | 商家辨識 regex、標準名稱、類別與訂閱提示                     |
| `mock_data\output\overlap_groups.csv`             | 影音串流及音樂服務重疊群組                                   |
| `mock_data\output\bundle_rules.csv`               | 電信方案涵蓋 myVideo 的規則                                  |
| `mock_data\output\subscription_catalog.csv`       | 版本化訂閱知識庫、方案價格與促銷資料                         |
| `mock_data\output\ground_truth_transactions.csv`  | 逐筆交易的情境標籤                                           |
| `mock_data\output\ground_truth_subscriptions.csv` | 訂閱、固定支出及非訂閱案例的預期結果                         |

## 假設清單

- 每個月份（包含 11 月）都依各雜訊類別指定範圍抽取筆數；交易日只會落在 `DATA_START` 至 `DEMO_TODAY`，因此 11 月資料只分布在 11 月 1 日至 5 日。
- 可調日期、金額範圍、帳戶、類別與案例規則集中在 `mock_data\config.py`；特殊案例和訂閱定義是交易產生模板，不是手寫逐筆輸出資料。
- 明確指定為 2026-09-20 的 Canva 零元試用授權是唯一非退款的零元交易；其餘支出為正數，退款為負數。
- 銀行自動扣款遇週末順延至下一個工作日；房租轉帳不順延。保險下次扣款日按 ground truth 指定的 2026-11-28 呈現。
- 為遵守按入帳日、帳戶排序編號的規則，`txn_id` 由排序結果自動產生；規格提及的 T 編號例子作為情境標記/案例描述，不強制指定具體交易序號。
- 「非訂閱交易比例」按 ground truth 中非訂閱、固定支出、使用訊號、注入測試、退款及一般雜訊等類型計算；歷史訂閱仍計為訂閱交易。
- 15 項訂閱的年化總額為 71,144 元，除以 12 為 5,928.67 元，摘要四捨五入顯示為每月約 5,929 元。
- ground truth 額外使用 `GT16` 表示已終止的 LinguaGo，並以 `GT_RENT`、`GT_TOPUP`、`GT_T9` 表示規格要求的非訂閱/固定支出列；這些列不納入 15 項訂閱摘要。
- `LINGUAGO` 與「阿財滷味」刻意不出現在商家別名表；其他通用商家使用對應的虛構/通用分類。
- CSV 使用 `utf-8-sig`，JSON 使用 UTF-8。排序鍵依入帳日、帳戶、交易日、原始描述及金額決定，避免隨機資料同日排序不穩定。
