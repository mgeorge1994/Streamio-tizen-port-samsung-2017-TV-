#!/usr/bin/env python3
"""Bridge between the native Tizen widget, diagnostics and Home Assistant.

POST /log     -> append a diagnostic event to the log file
POST /state   -> store the latest playback state (called by the TV)
GET  /state   -> latest playback state as JSON (polled by HA)
POST /command -> queue one command for the TV (called by HA)
GET  /command -> consume the queued command (polled by the TV)
GET  /log     -> full diagnostic log
GET  /health  -> ok
"""
import json
import os
import sys
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Lock

LOG = os.environ.get(
    "TV_LOG_FILE",
    "/private/var/folders/38/1wf8qrc966b70tt8gk33qfk00000gn/T/opencode/tv-live.log",
)
STATE_FILE = os.environ.get(
    "TV_STATE_FILE",
    "/private/var/folders/38/1wf8qrc966b70tt8gk33qfk00000gn/T/opencode/tv-state.json",
)
PORT = int(os.environ.get("TV_LOG_PORT", "8877"))
# Optional shared secret for HA -> bridge commands. Set HA_COMMAND_TOKEN on the
# machine running this bridge, then send X-Token or {"token": "..."} from HA.
COMMAND_TOKEN = os.environ.get("HA_COMMAND_TOKEN", "")

LOCK = Lock()
pending_command = None
STATE = {
    "kind": "state",
    "app": "stremio-native",
    "state": "idle",
    "title": "",
    "stream": "",
    "hash": "",
    "fileIdx": -1,
    "type": "",
    "mediaType": "",
    "mediaId": "",
    "position": 0,
    "duration": 0,
    "bufferedPct": -1,
    "lastCommand": None,
    "received": None,
}

try:
    with open(STATE_FILE, "r", encoding="utf-8", errors="replace") as f:
        saved = json.load(f)
    if isinstance(saved, dict):
        STATE.update(saved)
except Exception:
    pass


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def append_log(obj):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, sort_keys=True) + "\n")
        f.flush()


def write_state_file(snapshot):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(snapshot, f, sort_keys=True)
        f.write("\n")
        f.flush()


def store_state(obj):
    obj["received"] = now_iso()
    with LOCK:
        last_command = STATE.get("lastCommand")
        STATE.clear()
        STATE.update(obj)
        if last_command is not None:
            STATE["lastCommand"] = last_command
        snapshot = dict(STATE)
    write_state_file(snapshot)
    append_log(obj)
    return snapshot


def queue_command(obj, supplied_token=""):
    cmd = str(obj.get("cmd", "")).strip().lower()
    if not cmd:
        return None, "missing cmd"
    if COMMAND_TOKEN and supplied_token != COMMAND_TOKEN and obj.get("token") != COMMAND_TOKEN:
        return None, "unauthorized"
    command = {
        "id": int(time.time() * 1000),
        "cmd": cmd,
        "value": obj.get("value"),
        "ts": int(time.time() * 1000),
        "received": now_iso(),
    }
    global pending_command
    with LOCK:
        pending_command = command
        STATE["lastCommand"] = command
        snapshot = dict(STATE)
    write_state_file(snapshot)
    append_log({"kind": "command", **command})
    return command, None


def consume_command():
    global pending_command
    with LOCK:
        command = pending_command
        pending_command = None
    return command or {"cmd": "", "ts": 0}


class Handler(BaseHTTPRequestHandler):
    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Token")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")

    def _json(self, obj, status=200):
        body = json.dumps(obj, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self._cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        # Old Samsung Chromium caches plain GETs; state/commands must be fresh.
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _path(self):
        return self.path.split("?", 1)[0]

    def _supplied_token(self):
        header = self.headers.get("X-Token", "")
        if not header:
            auth = self.headers.get("Authorization", "")
            if auth.lower().startswith("bearer "):
                header = auth[7:].strip()
        return header

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        path = self._path()
        if path == "/health":
            body = b"ok\n"
            self.send_response(200)
            self._cors()
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/state":
            with LOCK:
                snapshot = dict(STATE)
            self._json(snapshot)
            return
        if path == "/command":
            self._json(consume_command())
            return
        try:
            with open(LOG, "r", encoding="utf-8", errors="replace") as f:
                body = f.read().encode("utf-8", errors="replace")
        except FileNotFoundError:
            body = b""
        self.send_response(200)
        self._cors()
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            obj = json.loads(raw.decode("utf-8", errors="replace"))
            if not isinstance(obj, dict):
                raise ValueError("JSON object expected")
        except Exception:
            obj = {"kind": "raw", "body": raw.decode("utf-8", errors="replace")}
        obj["received"] = now_iso()
        path = self._path()
        if path == "/command":
            command, error = queue_command(obj, self._supplied_token())
            if error:
                self._json({"ok": False, "error": error}, 401 if error == "unauthorized" else 400)
                return
            self._json({"ok": True, "command": command})
            return
        if path == "/state":
            snapshot = store_state(obj)
            self._json({"ok": True, "state": snapshot})
            return
        append_log(obj)
        self._json({"ok": True})

    def log_message(self, fmt, *args):
        sys.stderr.write("[tv-log] " + (fmt % args) + "\n")


if __name__ == "__main__":
    print("listening on 0.0.0.0:%d -> %s" % (PORT, LOG), flush=True)
    print("playback state -> %s" % STATE_FILE, flush=True)
    print("commands: POST /command, TV polls GET /command", flush=True)
    if COMMAND_TOKEN:
        print("command token: required", flush=True)
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
