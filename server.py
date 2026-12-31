#!/usr/bin/env python3
"""
Termux Voice Bar — Real Android File Manager Server
Run inside Termux:
  1. termux-setup-storage   (only once)
  2. python server.py
Then open http://127.0.0.1:8080 in Chrome and Install App!
"""
import http.server
import json
import mimetypes
import os
import shlex
import socketserver
import subprocess
import urllib.parse
from datetime import datetime

PORT = 8080
HOME_DIR = os.path.expanduser("~")
SHARED_DIR = os.path.expanduser("~/storage/shared")
ALLOWED_PREFIXES = ("find ", "ls ", "ls", "df ", "df", "pwd")

def safe_expand_path(raw_path):
    p = os.path.expanduser(raw_path)
    return os.path.realpath(p)

class TermuxVoiceHandler(http.server.SimpleHTTPRequestHandler):
    def send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/ping":
            self.send_json({
                "ok": True,
                "mode": "termux-live",
                "shared_exists": os.path.isdir(SHARED_DIR),
                "base": "~/storage/shared" if os.path.isdir(SHARED_DIR) else "~"
            })
            return

        if parsed.path == "/api/file":
            qs = urllib.parse.parse_qs(parsed.query)
            req_path = (qs.get("path") or [""])[0]
            real = safe_expand_path(req_path)
            if not req_path or not os.path.isfile(real):
                self.send_json({"ok": False, "error": "File not found"}, 404)
                return
            mime = mimetypes.guess_type(real)[0] or "application/octet-stream"
            try:
                with open(real, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Content-Disposition", f'inline; filename="{os.path.basename(real)}"')
                self.end_headers()
                self.wfile.write(data)
            except Exception as exc:
                self.send_json({"ok": False, "error": str(exc)}, 500)
            return

        return super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
        try:
            payload = json.loads(raw_body)
        except Exception:
            payload = {}

        if parsed.path == "/api/open":
            req_path = payload.get("path", "")
            real = safe_expand_path(req_path)
            if os.path.isfile(real):
                subprocess.Popen(["termux-open", real], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.send_json({"ok": True})
            else:
                self.send_json({"ok": False, "error": "File not found"}, 404)
            return

        if parsed.path == "/api/run":
            cmd = (payload.get("command") or "").strip()
            if not cmd or not cmd.startswith(ALLOWED_PREFIXES):
                self.send_json({"ok": False, "error": "Only find, ls, df, pwd commands are allowed"}, 400)
                return
            # Block dangerous shell chaining
            for bad in (";", "&&", "||", "`", "$(", "rm ", "mv ", ">"):
                if bad in cmd and not bad == ">" and "2>/dev/null" not in cmd:
                    self.send_json({"ok": False, "error": "Unsupported shell operator"}, 400)
                    return

            try:
                proc = subprocess.run(
                    cmd,
                    shell=True,
                    capture_output=True,
                    text=True,
                    timeout=15,
                    cwd=HOME_DIR
                )
                stdout = (proc.stdout or "").strip()
                lines = [ln.strip() for ln in stdout.splitlines() if ln.strip()][:120]

                files = []
                if cmd.startswith("find ") or cmd.startswith("ls"):
                    target_dir = SHARED_DIR if os.path.isdir(SHARED_DIR) else HOME_DIR
                    if cmd.startswith("ls"):
                        parts = shlex.split(cmd)
                        for p in parts[1:]:
                            if not p.startswith("-"):
                                target_dir = safe_expand_path(p)
                                break
                        if os.path.isdir(target_dir):
                            for entry in sorted(os.listdir(target_dir))[:120]:
                                full = os.path.join(target_dir, entry)
                                if os.path.isfile(full):
                                    st = os.stat(full)
                                    ext = os.path.splitext(entry)[1].lstrip(".").lower()
                                    files.append({
                                        "id": full,
                                        "name": entry,
                                        "folder": os.path.basename(target_dir),
                                        "path": full.replace(HOME_DIR, "~", 1),
                                        "ext": ext,
                                        "sizeBytes": st.st_size,
                                        "modifiedLabel": datetime.fromtimestamp(st.st_mtime).strftime("%d %b %Y"),
                                        "serverPath": full
                                    })
                    else:
                        for ln in lines:
                            real = safe_expand_path(ln)
                            if os.path.isfile(real):
                                st = os.stat(real)
                                name = os.path.basename(real)
                                ext = os.path.splitext(name)[1].lstrip(".").lower()
                                files.append({
                                    "id": real,
                                    "name": name,
                                    "folder": os.path.basename(os.path.dirname(real)),
                                    "path": real.replace(HOME_DIR, "~", 1),
                                    "ext": ext,
                                    "sizeBytes": st.st_size,
                                    "modifiedLabel": datetime.fromtimestamp(st.st_mtime).strftime("%d %b %Y"),
                                    "serverPath": real
                                })

                self.send_json({
                    "ok": True,
                    "stdout": stdout or "0 files found.",
                    "files": files
                })
            except subprocess.TimeoutExpired:
                self.send_json({"ok": False, "error": "Search timed out (15s)"}, 504)
            except Exception as exc:
                self.send_json({"ok": False, "error": str(exc)}, 500)
            return

        self.send_json({"ok": False, "error": "Not found"}, 404)

if __name__ == "__main__":
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    with socketserver.TCPServer(("127.0.0.1", PORT), TermuxVoiceHandler) as httpd:
        print(f"Termux Voice Bar LIVE at: http://127.0.0.1:{PORT}")
        print(f"Storage folder: {SHARED_DIR} (exists={os.path.isdir(SHARED_DIR)})")
        httpd.serve_forever()
