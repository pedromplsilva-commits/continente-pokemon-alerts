"""European fetcher for the stock watcher.

Toys"R"Us Portugal answers HTTP 451 to visitors outside its region, and
GitHub's free runners are in the US. This function runs in Paris (see
vercel.json) and fetches Toys"R"Us pages on the watcher's behalf, with the
watcher's own honest User-Agent. It only ever fetches www.toysrus.pt pages
and only for callers holding RELAY_TOKEN, so it is not an open proxy.
"""
from http.server import BaseHTTPRequestHandler
import hmac
import os
import urllib.error
import urllib.parse
import urllib.request

ALLOWED_HOSTS = {"www.toysrus.pt"}
USER_AGENT = "ContinentePokemonWatcher/1.0 (personal stock notifications)"
MAX_BYTES = 8 * 1024 * 1024


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        token = os.environ.get("RELAY_TOKEN", "")
        given = self.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        if len(token) < 20 or not hmac.compare_digest(given, token):
            return self.reply(401, b"unauthorized")
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        target = (query.get("url") or [""])[0]
        parts = urllib.parse.urlsplit(target)
        if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS or parts.port or parts.username:
            return self.reply(400, b"url not allowed")
        request = urllib.request.Request(target, headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,text/plain",
            "Accept-Language": "pt-PT,pt;q=0.9",
        })
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                final = urllib.parse.urlsplit(response.geturl())
                if final.hostname not in ALLOWED_HOSTS:
                    return self.reply(502, b"redirected off-site")
                body = response.read(MAX_BYTES + 1)
                status, final_url = response.status, response.geturl()
        except urllib.error.HTTPError as exc:
            body, status, final_url = exc.read(MAX_BYTES + 1), exc.code, target
        except Exception as exc:
            return self.reply(502, f"fetch failed: {type(exc).__name__}".encode())
        if len(body) > MAX_BYTES:
            return self.reply(502, b"page too large")
        self.reply(status, body, {"X-Final-Url": final_url})

    def reply(self, status, body, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8" if status == 200 else "text/plain")
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)
