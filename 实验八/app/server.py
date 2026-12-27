"""WebBoundary（表示层网关与会话服务）：py -3 -B server.py"""
from http.cookies import SimpleCookie
import json
from pathlib import Path
import secrets
from wsgiref.simple_server import make_server

from domain import BizError, UseCaseCoord
from store import SQLiteStore

ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
HOST = "127.0.0.1"
PORT = 8765
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
}


class WebBoundary:
    def __init__(self, db_path: str | Path):
        self.store = SQLiteStore(db_path)
        self.coord = UseCaseCoord(self.store)
        self.sessions: dict[str, int] = {}

    def _get_session_token(self, env: dict) -> str | None:
        raw = env.get("HTTP_COOKIE", "")
        if not raw:
            return None
        cookie = SimpleCookie()
        cookie.load(raw)
        if "shop_sid" in cookie:
            return cookie["shop_sid"].value
        return None

    def _parse_json_body(self, env: dict) -> dict:
        ctype = env.get("CONTENT_TYPE", "").partition(";")[0].strip().lower()
        if ctype != "application/json":
            raise BizError("VALIDATION_ERROR", "请求内容类型必须为 application/json。")
        try:
            length = int(env.get("CONTENT_LENGTH") or "0")
        except ValueError:
            raise BizError("VALIDATION_ERROR", "Content-Length 格式错误。")
        if length <= 0 or length > 131072:
            raise BizError("VALIDATION_ERROR", "请求体长度超出允许范围。")
        raw = env["wsgi.input"].read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise BizError("VALIDATION_ERROR", "JSON 请求解析失败。")
        if not isinstance(data, dict) or not isinstance(data.get("action"), str):
            raise BizError("VALIDATION_ERROR", "请求必须包含字符串类型的 action。")
        payload = data.get("payload")
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            raise BizError("VALIDATION_ERROR", "payload 必须为对象。")
        return {"action": data["action"], "payload": payload}

    def __call__(self, env: dict, start_response):
        path = env.get("PATH_INFO", "/")
        method = env.get("REQUEST_METHOD", "GET")
        headers = [
            ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"),
        ]

        # 静态资源分发
        if method == "GET" and not path.startswith("/api/"):
            rel = "index.html" if path in ("/", "") else path.lstrip("/")
            target = (STATIC_DIR / rel).resolve()
            if target.parent == STATIC_DIR.resolve() and target.is_file() and target.suffix in CONTENT_TYPES:
                headers.append(("Content-Type", CONTENT_TYPES[target.suffix]))
                start_response("200 OK", headers)
                return [target.read_bytes()]
            headers.append(("Content-Type", "text/plain; charset=utf-8"))
            start_response("404 Not Found", headers)
            return ["页面或资源不存在".encode("utf-8")]

        token = self._get_session_token(env)
        uid = self.sessions.get(token) if token else None

        try:
            if path == "/api/state" and method == "GET":
                state = self.coord.get_state(uid)
                return self._json_resp(start_response, "200 OK", headers, {"ok": True, "state": state})

            if path == "/api/action" and method == "POST":
                body = self._parse_json_body(env)
                action = body["action"]
                payload = body["payload"]

                if action == "logout":
                    if token:
                        self.sessions.pop(token, None)
                    headers.append(("Set-Cookie", "shop_sid=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict"))
                    state = self.coord.get_state(None)
                    return self._json_resp(start_response, "200 OK", headers, {"ok": True, "message": "已退出登录。", "state": state})

                msg, extra = self.coord.execute_action(uid, action, payload)
                active_uid = uid
                if action == "login" and extra and "loginUserId" in extra:
                    active_uid = extra["loginUserId"]
                    new_token = secrets.token_urlsafe(24)
                    self.sessions[new_token] = active_uid
                    headers.append(("Set-Cookie", f"shop_sid={new_token}; Path=/; HttpOnly; SameSite=Strict"))
                state = self.coord.get_state(active_uid)
                resp = {"ok": True, "message": msg, "state": state}
                if extra:
                    resp["data"] = {k: v for k, v in extra.items() if k != "loginUserId"}
                return self._json_resp(start_response, "200 OK", headers, resp)

            return self._json_resp(
                start_response, "404 Not Found", headers,
                {"ok": False, "errorCode": "NOT_FOUND", "message": "未知接口路径或请求方法。"},
            )
        except BizError as exc:
            status = {
                "UNAUTHORIZED": "401 Unauthorized",
                "FORBIDDEN": "403 Forbidden",
                "NOT_FOUND": "404 Not Found",
                "CONFLICT": "409 Conflict",
            }.get(exc.code, "400 Bad Request")
            return self._json_resp(
                start_response,
                status,
                headers,
                {"ok": False, "errorCode": exc.code, "message": exc.message},
            )
        except Exception:
            return self._json_resp(
                start_response,
                "500 Internal Server Error",
                headers,
                {"ok": False, "errorCode": "INTERNAL_ERROR", "message": "服务器内部错误，事务已回滚。"},
            )

    @staticmethod
    def _json_resp(start_response, status: str, headers: list, obj: dict):
        headers.append(("Content-Type", "application/json; charset=utf-8"))
        start_response(status, headers)
        return [json.dumps(obj, ensure_ascii=False).encode("utf-8")]


def create_app(db_path: str | Path | None = None) -> WebBoundary:
    target = Path(db_path) if db_path else (ROOT / "shop.sqlite3")
    return WebBoundary(target)


if __name__ == "__main__":
    app = create_app()
    print(f"电竞服务订单管理系统已启动：http://{HOST}:{PORT}")
    with make_server(HOST, PORT, app) as httpd:
        httpd.serve_forever()
