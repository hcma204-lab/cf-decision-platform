"""Vercel 雲端函式：/api/ai（AI 功能）與 /api/health（連線狀態）。

- 提示詞與呼叫 Claude 的邏輯來自 _server.py（本機 server.py 的同步副本），兩邊永遠一致。
- API 金鑰與存取碼都設在 Vercel 的 Environment Variables，不在程式碼裡。
  ANTHROPIC_API_KEY：Claude API 金鑰
  ACCESS_CODE：使用 AI 前要輸入的存取碼（沒設定就一律拒絕，避免額度被盜用）
"""

import hmac
import json
import os
import sys
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import anthropic  # noqa: E402
from _server import MAX_BODY, MODEL, ask_claude  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def _json(self, code: int, obj: dict) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._json(200, {"ok": True, "model": MODEL})

    def do_POST(self):
        expected = os.environ.get("ACCESS_CODE", "")
        if not expected:
            return self._json(503, {"error": "管理者尚未在 Vercel 設定 ACCESS_CODE，AI 功能暫停使用。"})
        given = self.headers.get("X-Access-Code", "")
        if not hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8")):
            return self._json(401, {"error": "存取碼錯誤，請重新整理頁面後再輸入一次。"})
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            return self._json(413, {"error": "請求內容過大或為空"})
        try:
            req = json.loads(self.rfile.read(length).decode("utf-8"))
            text = ask_claude(req.get("mode", ""), str(req.get("role", ""))[:40], str(req.get("unit", ""))[:200],
                              str(req.get("question", ""))[:2000], req.get("context") or {})
            self._json(200, {"text": text})
        except anthropic.AuthenticationError:
            self._json(401, {"error": "雲端的 API 金鑰無效，請管理者檢查 Vercel 的 ANTHROPIC_API_KEY。"})
        except anthropic.PermissionDeniedError:
            self._json(403, {"error": "此 API 金鑰沒有使用這個模型的權限。"})
        except anthropic.RateLimitError:
            self._json(429, {"error": "呼叫太頻繁或額度不足，請稍後再試。"})
        except anthropic.BadRequestError as e:
            self._json(400, {"error": f"請求格式錯誤：{e.message}"})
        except anthropic.APIStatusError as e:
            self._json(502, {"error": f"Claude 服務錯誤（{e.status_code}），請稍後再試。"})
        except anthropic.APIConnectionError:
            self._json(502, {"error": "雲端連不到 Claude 服務，請稍後再試。"})
        except (ValueError, json.JSONDecodeError) as e:
            self._json(400, {"error": f"請求內容有誤：{e}"})
