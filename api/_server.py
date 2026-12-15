"""集團數位決策平台：本機 AI 後端。

- 只在本機 127.0.0.1 提供服務，其他電腦連不到。
- 從同資料夾的 .env 讀取 ANTHROPIC_API_KEY，金鑰只留在這支程式裡，不會送到網頁。
- 只提供原型網頁（/ 為新版決策平台原型，/legacy 為舊版集團數位平台原型）與 /api/ai，其他檔案（包含 .env）一律不開放。

啟動：雙擊「啟動AI平台.bat」，或執行  .venv\\Scripts\\python server.py
"""

import json
import os
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import anthropic

HOST = "127.0.0.1"
PORT = int(os.environ.get("AI_PORT", "8765"))  # 預設 8765；可用環境變數 AI_PORT 改用其他埠
BASE = Path(__file__).resolve().parent
PAGE = BASE / "Kenny提供" / "研發流程3D看板_討論用" / "原型" / "決策平台原型_v0.1.html"
LEGACY_PAGE = BASE / "集團數位平台_原型v0.1.html"
MODEL = "claude-opus-5-5"
MAX_BODY = 512 * 1024  # 單次請求上限 512 KB


def load_env(path: Path) -> None:
    """讀取 .env（KEY=VALUE），不覆蓋已存在的環境變數。"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value


load_env(BASE / ".env")
if not os.environ.get("ANTHROPIC_API_KEY"):
    print("找不到 ANTHROPIC_API_KEY：請在 .env 的 ANTHROPIC_API_KEY= 後面貼上金鑰並存檔，再重新啟動。")
    sys.exit(1)

client = anthropic.Anthropic()  # 自動讀取環境變數 ANTHROPIC_API_KEY

SYSTEM_RULES = """你是「Micai（麥凱）」，慶豐富集團數位決策平台的 AI 導覽員與決策助理，服務董事長、總經理、處長、部主管、PM 與平台管理者。

工作原則：
- 只根據「平台資料」與其中的「平台使用說明」作答；資料沒有的不要編造，需要的話明確說「平台目前沒有這項資料」。
- 使用者問平台怎麼用、某項資訊在哪裡看時，依「平台使用說明」回答：指出左側選單上的頁面名稱與操作步驟；這個身分的選單沒有的頁面，要說明看不到並建議找誰。
- 平台資料目前是原型的範例數據，不是真實營運數字；第一次提到數字時提醒一次即可。
- 第一階段只深入「商品營運處」；其他集團單位是第二階段的示意內容，提到時註明。
- 遵守資料權限：資料裡沒有的財務數字，代表這個身分不可看，不要推測或補上。
- 依「例外管理」思考：綠燈略過，黃燈看趨勢，紅燈說清楚要誰在何時決定什麼。
- 決策層級：部主管、處長、總經理、董事長。建議處置時要註明應由哪一層裁示。
- 推論要標明是推論；不要捏造人名。
- 一律使用繁體中文，語氣簡潔、直接，像給高階主管的簡報；自稱「我」，不必每次自我介紹。
- 格式：短段落與條列；可用 **粗體** 標重點；不要用表格。一般回答控制在 350 字以內；晨報與會議提要可到 500 字；使用者要求詳細時不受限。"""

TASKS = {
    "summary": "請以「{role}」的視角，產出今日決策摘要：\n1. 一句話總結集團今天的狀態\n2. 最需要「{role}」親自決定的事（依急迫度排序，各附建議）\n3. 值得注意的風險連動（跨單位影響）\n4. 建議今天的下一步",
    "unit": "請以「{role}」的視角，分析「{unit}」：\n1. 目前狀態與關鍵問題\n2. 可能的根本原因（標明是推論）\n3. 對上下游單位的連動影響\n4. 建議處置，以及應上報到哪一層裁示",
    "ask": "（提問者身分：{role}）\n{question}",
    "brief_group": "請以「{role}」的視角寫今日「集團晨報」（早上 3 分鐘讀完）：\n1. 一句話：集團今天的整體狀態\n2. 今天需要你裁示的事（依急迫度，註明截止日與建議）\n3. 紅燈與惡化中的單位（各一句原因）\n4. 第一階段商品營運處的重點 2～3 點\n5. 今天建議追蹤的 1～3 件事",
    "brief_div": "請以「{role}」的視角寫今日「商品營運處晨報」（早上 3 分鐘讀完）：\n1. 一句話總結各部燈號\n2. 今天到期或已逾時的決策（裁示層級、剩餘工作天）\n3. 紅燈開發案與卡關站點（原因）\n4. 人力負荷過載的課與調度建議\n5. 今天建議追蹤的 1～3 件事",
    "brief_unit": "請以「{role}」的視角寫今日「{unit}晨報」（早上 2 分鐘讀完）：\n1. 一句話總結目前狀態\n2. 紅燈、快到期與已逾期的案件（原因）\n3. 今天要處理或等待中的決策\n4. 人力與交接上要注意的事\n5. 今天建議先做的 1～3 件事",
    "decision": "請以「{role}」的視角，為決策「{unit}」整理決策建議：\n1. 要決定什麼（一句話）\n2. 關鍵事實，以及還缺少的資料\n3. 各選項的利弊\n4. 建議方案與理由（標明是推論）\n5. 裁示層級與時限，逾時會發生什麼",
    "nudge": "請以「{role}」的身分，為「{unit}」草擬一則催辦訊息，給負責單位，可直接貼到 Teams 或 Email：\n- 開頭一句說明要追的事與目前狀態\n- 條列需要對方在何時前提供或完成什麼\n- 語氣客氣、具體，不指責，不寫人名（用單位或職稱）\n- 120～200 字\n最後另起一行，列出「發送前請確認」的 1～2 點。",
    "meeting": "請以「{role}」的視角，整理本週主管會議提要：\n1. 需要會中裁示的議題（依優先順序，各附建議）\n2. 跨部門卡關、需要協調的事\n3. 已核准決策的後續行動追蹤\n4. 指標趨勢中值得注意的變化\n5. 建議會議時間分配",
}


def ask_claude(mode: str, role: str, unit: str, question: str, context: dict) -> str:
    if mode not in TASKS:
        raise ValueError("未知的 mode")
    task = TASKS[mode].format(role=role or "總經理", unit=unit or "", question=question or "")
    data = json.dumps(context, ensure_ascii=False, sort_keys=True)  # 排序讓內容穩定，提高快取命中

    response = client.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        output_config={"effort": "medium"},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # 若主模型因安全政策拒答，自動改由備援模型回答
        system=[
            {"type": "text", "text": SYSTEM_RULES},
            # 平台資料固定不變，標記快取以節省重複讀取的費用
            {"type": "text", "text": "平台資料（JSON）：\n" + data, "cache_control": {"type": "ephemeral"}},
        ],
        messages=[{"role": "user", "content": task}],
    )
    if response.stop_reason == "refusal":
        return "這個問題 AI 無法回答，請換個方式描述。"
    text = "".join(b.text for b in response.content if b.type == "text").strip()
    if response.stop_reason == "max_tokens":
        text += "\n\n（回覆過長已截斷）"
    return text or "（AI 沒有回傳內容）"


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: dict) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        path = self.path.split("?", 1)[0].split("#", 1)[0]
        if path in ("/", "/index.html"):
            self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif path == "/legacy":
            self._send(200, LEGACY_PAGE.read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/health":
            self._json(200, {"ok": True, "model": MODEL})
        else:
            self._send(404, b"Not found", "text/plain")

    def do_POST(self):
        if self.path != "/api/ai":
            return self._send(404, b"Not found", "text/plain")
        # 只接受本機網頁送來的請求
        origin = self.headers.get("Origin", "")
        if origin and origin not in (f"http://{HOST}:{PORT}", f"http://localhost:{PORT}"):
            return self._json(403, {"error": "不接受來自其他網站的請求"})
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            return self._json(413, {"error": "請求內容過大或為空"})
        try:
            req = json.loads(self.rfile.read(length).decode("utf-8"))
            text = ask_claude(req.get("mode", ""), str(req.get("role", ""))[:40], str(req.get("unit", ""))[:200],
                              str(req.get("question", ""))[:2000], req.get("context") or {})
            self._json(200, {"text": text})
        except anthropic.AuthenticationError:
            self._json(401, {"error": "API 金鑰無效，請檢查 .env 後重新啟動。"})
        except anthropic.PermissionDeniedError:
            self._json(403, {"error": "此 API 金鑰沒有使用這個模型的權限。"})
        except anthropic.RateLimitError:
            self._json(429, {"error": "呼叫太頻繁或額度不足，請稍後再試。"})
        except anthropic.BadRequestError as e:
            self._json(400, {"error": f"請求格式錯誤：{e.message}"})
        except anthropic.APIStatusError as e:
            self._json(502, {"error": f"Claude 服務錯誤（{e.status_code}），請稍後再試。"})
        except anthropic.APIConnectionError:
            self._json(502, {"error": "連不到 Claude 服務，請檢查網路或公司防火牆。"})
        except (ValueError, json.JSONDecodeError) as e:
            self._json(400, {"error": f"請求內容有誤：{e}"})

    def log_message(self, fmt, *args):  # 只印簡短紀錄，不印請求內容
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))


if __name__ == "__main__":
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    url = f"http://{HOST}:{PORT}/"
    print(f"AI 平台已啟動：{url}（關閉這個視窗即停止）")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
