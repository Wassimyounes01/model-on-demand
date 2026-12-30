"""Local test double. Echo plain data and never load a model."""
import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import time


class Echo(BaseHTTPRequestHandler):
    def respond(self, body, status=200):
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path != "/health":
            return self.respond({}, 404)
        if self.server.scenario == "starting":
            return self.respond({"status": "loading"}, 503)
        self.respond({"status": "ok"})

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            return self.respond({}, 404)
        size = int(self.headers.get("Content-Length", 0))
        if not 0 < size <= 1048576:
            return self.respond({}, 400)
        packet = json.loads(self.rfile.read(size))
        prompt = packet["messages"][0]["content"]
        mode = self.server.scenario
        if mode == "stall":
            time.sleep(20)
        if mode == "bad":
            return self.respond({"choices": []})
        if mode == "error":
            return self.respond({}, 500)
        self.respond({"choices": [{"finish_reason": "length" if mode == "cut" else "stop",
                                   "message": {"content": "mock " + prompt}}]})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=["127.0.0.1"], required=True)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--alias", choices=["local"], required=True)
    parser.add_argument("--offline", action="store_true", required=True)
    parser.add_argument("--scenario", default="normal")
    args = parser.parse_args()
    with HTTPServer((args.host, args.port), Echo) as server:
        server.scenario = args.scenario
        server.serve_forever()
