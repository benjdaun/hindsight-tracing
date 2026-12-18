"""Serve the demo flow UI and bridge to the existing loopback ports."""

import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

PORT = 19100
STATIC = {
    "/": ("index.html", "text/html"),
    "/flow.css": ("flow.css", "text/css"),
    "/flow.js": ("flow.js", "text/javascript"),
}
TARGETS = {
    "compose": (18000, 19090, 16686),
    "kind": (28000, 29090, 26686),
}
HTTP = build_opener(ProxyHandler({}))


def fetch(port, path, method="GET"):
    request = Request(f"http://127.0.0.1:{port}{path}", method=method)
    with HTTP.open(request, timeout=4) as response:
        return json.load(response)


def snapshot(hub, jaeger, trace):
    observations = fetch(hub, f"/observations?trace={trace}")
    try:
        data = fetch(jaeger, f"/api/traces/{trace}")["data"]
    except HTTPError as error:
        if error.code != 404:
            raise
        data = []
    return {
        "control": observations,
        "trace": data[0] if data else None,
        "jaeger": f"http://127.0.0.1:{jaeger}/trace/{trace}",
    }


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, body, content_type="application/json"):
        if content_type == "application/json":
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.serve()

    def do_POST(self):
        self.serve()

    def serve(self):
        if self.headers.get("Host") not in {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}:
            return self.reply(403, {"error": "Open this dashboard on localhost."})
        if self.command == "GET" and self.path in STATIC:
            name, mime = STATIC[self.path]
            return self.reply(200, Path(__file__).with_name(name).read_bytes(), mime)
        if self.headers.get("X-Hindsight-Demo") != "1":
            return self.reply(403, {"error": "Use the dashboard to call the demo."})
        route = re.fullmatch(
            r"/api/(compose|kind)/(run|trigger|trace)/([a-z0-9]+)", self.path
        )
        if not route:
            return self.reply(404, {"error": "Unknown demo route."})
        target, action, value = route.groups()
        gateway, hub, jaeger = TARGETS[target]
        is_trace = re.fullmatch(r"[0-9a-f]{32}", value)
        try:
            if (
                self.command == "POST"
                and action == "run"
                and value in {"normal", "error", "slow", "fanout"}
            ):
                health = fetch(gateway, "/healthz")
                if not health["agent"] or not health["tracing"] or health["head"] != 0:
                    return self.reply(
                        409,
                        {"error": "Run the demo with an agent and 0% head sampling."},
                    )
                result = fetch(gateway, f"/demo/{value}")
            elif self.command == "POST" and action == "trigger" and is_trace:
                result = fetch(gateway, f"/collect/{value}", "POST")
            elif self.command == "GET" and action == "trace" and is_trace:
                result = snapshot(hub, jaeger, value)
            else:
                return self.reply(404, {"error": "Unknown demo route."})
        except (OSError, ValueError) as error:
            return self.reply(502, {"error": f"{target} demo request failed: {error}"})
        self.reply(200, result)

    def log_request(self, code="-", size="-"):
        # Keep repetitive trace polling out of the terminal.
        if (
            self.command != "GET"
            or not self.path.startswith("/api/")
            or int(code) >= 400
        ):
            super().log_request(code, size)


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", PORT), Handler) as server:
        print(f"Hindsight flow: http://127.0.0.1:{PORT}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
