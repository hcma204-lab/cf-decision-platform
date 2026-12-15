# 集團數位決策平台（原型）

- `/`：決策平台原型 v0.1
- `/legacy`：舊版集團數位平台原型
- `/api/ai`：AI 功能（Vercel Python 函式，呼叫 Claude API）

平台上的數據是原型範例，不是真實營運數字。

## 部署設定（Vercel）

在 Vercel 專案的 Settings → Environment Variables 設定：

| 名稱 | 內容 |
|---|---|
| `ANTHROPIC_API_KEY` | Claude API 金鑰 |
| `ACCESS_CODE` | 使用 AI 前要輸入的存取碼 |

金鑰只放在 Vercel，不要寫進任何檔案或提交到這個儲存庫。

## 更新

這個資料夾由上一層的 `更新部署.bat` 自動產生：它會複製最新的原型網頁與 `server.py`，提交並推送，Vercel 收到後自動重新部署。請不要直接修改這裡的 `index.html`、`legacy.html`、`api/_server.py`。
