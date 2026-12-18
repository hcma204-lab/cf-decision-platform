"""慶豐富全景智控平台：本機 AI 後端。

- 只在本機 127.0.0.1 提供服務，其他電腦連不到。
- 從同資料夾的 .env 讀取 ANTHROPIC_API_KEY，金鑰只留在這支程式裡，不會送到網頁。
- 只提供原型網頁（/ 為新版決策平台原型，/legacy 為舊版集團數位平台原型）與 /api/ai，其他檔案（包含 .env）一律不開放。
- 研發文管課 Leader View：/leader/ 提供同層資料夾「主管儀表板」的網頁；/api/monday 用 .env 的 MONDAY_API_TOKEN
  代為讀取 monday（只允許查詢，拒絕 mutation），網頁不必再貼 token，token 也不會送到網頁。
- monday 同步器（sync.py）：啟動時與每 15 分鐘唯讀同步新品開發 RD1～RD7，存進 data/shared.db；
  /api/data/rd 提供算好的站點與開發案燈號，/api/data/sync 手動重新同步。
- ERP 同步器（erp_sync.py）：每小時唯讀同步 Epicor 銷售訂單（.env 的 ERP_API_KEY，個人金鑰，只在本機後端使用），
  /api/data/rd 一併回傳訂單與交付彙總（erp），/api/data/erp-sync 手動重新同步。

啟動：雙擊「啟動AI平台.bat」，或執行  .venv\\Scripts\\python server.py
"""

import json
import os
import re
import urllib.error
import urllib.request
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import anthropic

try:  # monday 同步器（第一階段：新品開發 RD1～RD7）
    import sync as rdsync
except ImportError:  # 線上展示版沒有 sync.py
    rdsync = None
try:  # ERP 同步器（銷售訂單）
    import erp_sync
except ImportError:  # 線上展示版沒有 erp_sync.py
    erp_sync = None

HOST = "127.0.0.1"
PORT = int(os.environ.get("AI_PORT", "8765"))  # 預設 8765；可用環境變數 AI_PORT 改用其他埠
BASE = Path(__file__).resolve().parent
PAGE = BASE / "Kenny提供" / "研發流程3D看板_討論用" / "原型" / "決策平台原型_v0.1.html"
LEGACY_PAGE = BASE / "集團數位平台_原型v0.1.html"
MODEL = "claude-opus-5-5"
MAX_BODY = 512 * 1024  # 單次請求上限 512 KB
LEADER_DIR = Path(os.environ.get("LEADER_DIR") or (BASE.parent / "主管儀表板")).resolve()  # 研發文管課 Leader View 原始碼
LEADER_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
                ".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp", ".svg": "image/svg+xml", ".json": "application/json"}
MONDAY_API = "https://api.monday.com/v2"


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

SYSTEM_RULES = """你是「Micai（麥凱）」，慶豐富全景智控平台的 AI 導覽員與決策助理，服務董事長、總經理（兼商品營運處處長）、部主管、PM 與管理員。

工作原則：
- 只根據「平台資料」與其中的「平台使用說明」作答；資料沒有的不要編造，需要的話明確說「平台目前沒有這項資料」。
- 使用者問平台怎麼用、某項資訊在哪裡看時，依「平台使用說明」回答：指出左側選單上的頁面名稱與操作步驟；這個身分的選單沒有的頁面，要說明看不到並建議找誰。
- 平台資料目前是原型的範例數據，不是真實營運數字；第一次提到數字時提醒一次即可。
- 第一階段只深入「商品營運處」；其他集團單位是第二階段的示意內容，提到時註明。
- 遵守資料權限：資料裡沒有的財務數字，代表這個身分不可看，不要推測或補上。
- 依「例外管理」思考：綠燈略過，黃燈看趨勢，紅燈說清楚要誰在何時決定什麼。
- 決策層級：部主管、處級、總經理、董事長；商品營運處處長由總經理兼任，處級決策由總經理裁示，不要建議「請處長」。建議處置時要註明應由哪一層裁示。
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


def monday_token() -> str:
    return (os.environ.get("MONDAY_API_TOKEN") or "").strip()


SYNC_MIN = int(os.environ.get("SYNC_MINUTES", "15"))
SYNC_LOCK = threading.Lock()
SYNC_STATE = {"running": False, "error": "", "tried_at": ""}


def sync_ready() -> bool:
    return bool(rdsync and monday_token())


def run_rd_sync(wait: bool = False) -> None:
    """執行一次同步；同時間只跑一個（wait=True 時等正在跑的那次結束後再跑），失敗時保留上一次成功的資料。"""
    if not sync_ready() or not SYNC_LOCK.acquire(blocking=wait, timeout=180 if wait else -1):
        return
    from datetime import datetime
    SYNC_STATE.update(running=True, tried_at=datetime.now().isoformat(timespec="seconds"))
    try:
        s = rdsync.run_sync(monday_token())
        SYNC_STATE["error"] = ""
        print(f"monday 同步完成：進行中開發案 {s['counts']['active_cases']} 件（{s['synced_at'][11:16]}）")
    except Exception as e:  # noqa: BLE001
        SYNC_STATE["error"] = str(e)[:300]
        print("monday 同步失敗：", SYNC_STATE["error"])
    finally:
        SYNC_STATE["running"] = False
        SYNC_LOCK.release()


def sync_loop() -> None:
    import time
    while True:
        run_rd_sync()
        time.sleep(max(SYNC_MIN, 5) * 60)


ERP_LOCK = threading.Lock()
ERP_STATE = {"running": False, "error": "", "tried_at": "", "step": ""}


def erp_ready() -> bool:
    return bool(erp_sync and erp_sync.env_ready())


def run_erp_sync(wait: bool = False) -> None:
    """ERP 同步一次；第一次全量下載約 15 分鐘，平常約 1 分鐘。失敗時保留上一次成功的資料。"""
    if not erp_ready() or not ERP_LOCK.acquire(blocking=wait, timeout=300 if wait else -1):
        return
    from datetime import datetime
    ERP_STATE.update(running=True, tried_at=datetime.now().isoformat(timespec="seconds"), step="")
    try:
        s = erp_sync.run_sync(lambda m: ERP_STATE.update(step=m))
        ERP_STATE["error"] = ""
        print(f"ERP 同步完成：未結訂單行 {s['open']['lines']}、逾期 {s['overdue']['lines']} 行（{s['synced_at'][11:16]}）")
    except Exception as e:  # noqa: BLE001
        ERP_STATE["error"] = str(e)[:300]
        print("ERP 同步失敗：", ERP_STATE["error"])
    finally:
        ERP_STATE.update(running=False, step="")
        ERP_LOCK.release()


def erp_loop() -> None:
    """啟動時同步一次，之後在每小時 25 分（ERP 每小時 20 分更新完）同步。"""
    import time
    from datetime import datetime, timedelta
    while True:
        run_erp_sync()
        now = datetime.now()
        nxt = now.replace(minute=25, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(hours=1)
        time.sleep(max((nxt - now).total_seconds(), 60))


def leader_ready() -> bool:
    return (LEADER_DIR / "index.html").is_file()


def readonly_query(query: str) -> bool:
    """只允許 monday 查詢：去掉字串與註解後，不可出現 mutation／subscription。"""
    bare = re.sub(r'"(?:\\.|[^"\\])*"', '""', query)
    bare = re.sub(r"#[^\n]*", "", bare)
    return not re.search(r"\b(mutation|subscription)\b", bare)


def leader_file(rel: str):
    """/leader/ 底下只給 Leader View 資料夾內的網頁資源；不給隱藏檔、.bat、說明文件以外的類型。"""
    rel = rel or "index.html"
    if any(part.startswith(".") for part in rel.split("/")):
        return None
    f = (LEADER_DIR / rel).resolve()
    if LEADER_DIR not in f.parents or not f.is_file() or f.suffix.lower() not in LEADER_TYPES:
        return None
    return f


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
            page = PAGE.read_bytes()
            # 本機版：告訴平台研發文管課管理頁改用 /leader/、monday 由 .env 代讀、是否有同步器的真實資料
            local = {"leader": "/leader/" if leader_ready() else "", "monday": bool(monday_token()), "sync": sync_ready() or erp_ready(), "erp": erp_ready()}
            page = page.replace(b"<head>", b"<head><script>window.CF_LOCAL=" + json.dumps(local).encode() + b"</script>", 1)
            self._send(200, page, "text/html; charset=utf-8")
        elif path == "/leader":
            self.send_response(302); self.send_header("Location", "/leader/"); self.end_headers()
        elif path.startswith("/leader/") and leader_ready():
            from urllib.parse import unquote
            f = leader_file(unquote(path[len("/leader/"):]))
            if not f:
                return self._send(404, b"Not found", "text/plain")
            self._send(200, f.read_bytes(), LEADER_TYPES[f.suffix.lower()])
        elif path == "/api/data/rd":
            snap = rdsync.load_latest() if rdsync else None
            self._json(200, {"ready": sync_ready(), "data": snap, "state": SYNC_STATE, "every_min": SYNC_MIN,
                             "erp": erp_sync.load_latest() if erp_ready() else None, "erp_state": ERP_STATE})
        elif path == "/api/monday/status":
            self._json(200, {"monday": bool(monday_token())})
        elif path == "/legacy":
            self._send(200, LEGACY_PAGE.read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/health":
            self._json(200, {"ok": True, "model": MODEL})
        else:
            self._send(404, b"Not found", "text/plain")

    def do_POST(self):
        if self.path == "/api/monday":
            return self._monday()
        if self.path == "/api/data/sync":  # 手動重新同步（只接受本機網頁）
            origin = self.headers.get("Origin", "")
            if origin and origin not in (f"http://{HOST}:{PORT}", f"http://localhost:{PORT}"):
                return self._json(403, {"error": "不接受來自其他網站的請求"})
            if not sync_ready():
                return self._json(503, {"error": "沒有同步器或 .env 沒有 MONDAY_API_TOKEN"})
            run_rd_sync(wait=True)
            return self._json(200 if not SYNC_STATE["error"] else 502,
                              {"data": rdsync.load_latest(), "state": SYNC_STATE})
        if self.path == "/api/data/erp-sync":  # 手動重新同步 ERP（只接受本機網頁）
            origin = self.headers.get("Origin", "")
            if origin and origin not in (f"http://{HOST}:{PORT}", f"http://localhost:{PORT}"):
                return self._json(403, {"error": "不接受來自其他網站的請求"})
            if not erp_ready():
                return self._json(503, {"error": "沒有 ERP 同步器或 .env 沒有 ERP_API_KEY"})
            if ERP_STATE["running"]:
                return self._json(202, {"erp": erp_sync.load_latest(), "erp_state": ERP_STATE})
            run_erp_sync(wait=True)
            return self._json(200 if not ERP_STATE["error"] else 502, {"erp": erp_sync.load_latest(), "erp_state": ERP_STATE})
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

    def _monday(self):
        """代 Leader View 讀 monday：只接受本機網頁、只允許查詢；token 只在這裡加上，不回傳給網頁。"""
        origin = self.headers.get("Origin", "")
        if origin and origin not in (f"http://{HOST}:{PORT}", f"http://localhost:{PORT}"):
            return self._json(403, {"error_message": "不接受來自其他網站的請求"})
        if not monday_token():
            return self._json(503, {"error_message": "本機 .env 沒有 MONDAY_API_TOKEN"})
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self._json(415, {"error_message": "只接受 JSON"})
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            return self._json(413, {"error_message": "請求內容過大或為空"})
        try:
            req = json.loads(self.rfile.read(length).decode("utf-8"))
            query = req.get("query")
            if not isinstance(query, str) or not readonly_query(query):
                return self._json(403, {"error_message": "本機代理只允許讀取 monday（不接受 mutation）"})
            body = json.dumps({"query": query, "variables": req.get("variables") or {}}).encode("utf-8")
        except (ValueError, json.JSONDecodeError):
            return self._json(400, {"error_message": "請求內容有誤"})
        ver = self.headers.get("API-Version") or ""
        up = urllib.request.Request(MONDAY_API, data=body, method="POST", headers={
            "Content-Type": "application/json", "Authorization": monday_token(),
            "API-Version": ver if re.fullmatch(r"\d{4}-\d{2}", ver) else "2024-10"})
        try:
            with urllib.request.urlopen(up, timeout=30) as r:
                self._send(r.status, r.read(), "application/json; charset=utf-8")
        except urllib.error.HTTPError as e:
            self._send(e.code, e.read() or b"{}", "application/json; charset=utf-8")
        except (urllib.error.URLError, TimeoutError) as e:
            self._json(502, {"error_message": f"連不到 monday：{getattr(e, 'reason', e)}"})

    def log_message(self, fmt, *args):  # 只印簡短紀錄，不印請求內容
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))


if __name__ == "__main__":
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    url = f"http://{HOST}:{PORT}/"
    print(f"AI 平台已啟動：{url}（關閉這個視窗即停止）")
    if leader_ready():
        print(f"研發文管課 Leader View：{url}leader/（monday：{'讀 .env 的 MONDAY_API_TOKEN' if monday_token() else '.env 沒有 MONDAY_API_TOKEN，需在網頁貼 token'}）")
    if sync_ready():
        print(f"monday 同步器：啟動後開始同步新品開發 RD1～RD7，之後每 {SYNC_MIN} 分鐘一次（資料存在 data\\shared.db）")
        threading.Thread(target=sync_loop, daemon=True).start()
    if erp_ready():
        print("ERP 同步器：啟動後開始同步銷售訂單，之後每小時 25 分一次（金鑰只在本機後端使用）")
        threading.Thread(target=erp_loop, daemon=True).start()
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
