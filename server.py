#!/usr/bin/env python3
"""Bible Archive AI backend. Keep provider credentials on the server only."""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse
import json, os, urllib.request, urllib.error, time, threading, hmac

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)
RATE = {}
RATE_LOCK = threading.Lock()
RATE_LIMIT = 20
RATE_WINDOW = 60

class Handler(SimpleHTTPRequestHandler):
    def cors_origin(self):
        raw = os.environ.get("ALLOWED_ORIGINS", "https://appassets.androidplatform.net,http://localhost:8000,http://127.0.0.1:8000")
        allowed = [x.strip() for x in raw.split(",") if x.strip()]
        origin = self.headers.get("Origin", "")
        if "*" in allowed:
            return "*"
        # Permit same-origin browser requests without needing to know the
        # Render-assigned hostname before deployment.
        host = self.headers.get("Host", "")
        if origin and host:
            parsed = urlparse(origin)
            if parsed.netloc.lower() == host.lower() and parsed.scheme in ("http", "https"):
                return origin
        return origin if origin in allowed else ""

    def end_headers(self):
        origin = self.cors_origin()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        super().end_headers()

    def do_GET(self):
        if urlparse(self.path).path == "/health":
            self.reply(200, {
                "status": "ok",
                "openai_configured": bool(os.environ.get("OPENAI_API_KEY")),
                "access_token_required": bool(os.environ.get("BA_API_TOKEN"))
            })
            return
        super().do_GET()

    def do_OPTIONS(self):
        if not self.cors_origin():
            self.send_error(403, "Origin not allowed")
            return
        self.send_response(204)
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Max-Age", "600")
        self.end_headers()

    def do_POST(self):
        if urlparse(self.path).path != "/api/ask":
            self.send_error(404)
            return
        if not self.cors_origin() and self.headers.get("Origin"):
            self.reply(403, {"error": "허용되지 않은 접속 주소입니다."})
            return
        required_token = os.environ.get("BA_API_TOKEN", "")
        if required_token:
            supplied = self.headers.get("Authorization", "")
            supplied = supplied[7:] if supplied.startswith("Bearer ") else ""
            if not hmac.compare_digest(supplied, required_token):
                self.reply(401, {"error": "서버 접근 코드가 올바르지 않습니다. 자료 관리에서 확인해 주세요."})
                return
        ip = self.client_address[0]
        now = time.time()
        with RATE_LOCK:
            recent = [t for t in RATE.get(ip, []) if now - t < RATE_WINDOW]
            if len(recent) >= RATE_LIMIT:
                RATE[ip] = recent
                self.reply(429, {"error": "질문 요청이 잠시 많습니다. 1분 뒤 다시 시도해 주세요."})
                return
            recent.append(now)
            RATE[ip] = recent
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n <= 0 or n > 12000:
                self.reply(413, {"error": "요청 크기가 올바르지 않습니다."})
                return
            body = json.loads(self.rfile.read(n) or b"{}")
            question = str(body.get("question", "")).strip()[:3000]
            if not question:
                self.reply(400, {"error": "질문을 입력해 주세요."})
                return
            key = os.environ.get("OPENAI_API_KEY")
            if not key:
                self.reply(503, {"error": "서버에 OpenAI API 키가 아직 설정되지 않았습니다."})
                return
            model = os.environ.get("OPENAI_MODEL", "gpt-4.1-mini")
            payload = {
                "model": model,
                "max_output_tokens": 700,
                "instructions": (
                    "당신은 한국어 성경 연구 도우미다. 성경 본문에 근거한 설명과 역사적 연구를 구분한다. "
                    "확실하지 않은 연대·장소·고고학적 주장을 확정 사실처럼 말하지 않는다. "
                    "가능하면 관련 성경 책과 장을 제시하고, 교파별 해석 차이가 있으면 여러 관점을 공정하게 설명한다. "
                    "성경 구절을 길게 인용하지 말고 요약한다. 친절하고 이해하기 쉬운 한국어로 답한다."
                ),
                "input": question
            }
            req = urllib.request.Request(
                "https://api.openai.com/v1/responses",
                data=json.dumps(payload).encode(),
                headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=45) as resp:
                result = json.loads(resp.read().decode())
            answer = ""
            for item in result.get("output", []):
                for part in item.get("content", []):
                    if part.get("type") == "output_text":
                        answer += part.get("text", "")
            self.reply(200, {"answer": answer or "답변을 생성하지 못했습니다."})
        except urllib.error.HTTPError as e:
            self.reply(502, {"error": "AI 제공 서비스에서 오류가 발생했습니다. 서버 설정과 사용량을 확인해 주세요. (HTTP " + str(e.code) + ")"})
        except (ValueError, json.JSONDecodeError):
            self.reply(400, {"error": "요청 데이터 형식이 올바르지 않습니다."})
        except Exception:
            self.reply(500, {"error": "서버 내부 오류가 발생했습니다."})

    def reply(self, status, data):
        raw = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    print(f"Bible Archive running on 0.0.0.0:{port}")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
