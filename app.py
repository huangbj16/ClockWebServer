"""
app.py — Emerlie Clock Web Server
==================================
Stage 1: local Flask server.

Routes
------
GET  /              Recorder page (User A)
GET  /panel         Control panel (User B / debug)
POST /upload        Receive WAV blob; validate RIFF header; save to uploads/
GET  /poll          ESP32 polls for newest undownloaded WAV → JSON or 204
GET  /audio/<name>  Serve WAV file
GET  /files         JSON list of all files + download status
GET  /logs          JSON list of recent server events
POST /command       Panel actions: clear_queue | delete
"""

import os
import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

from flask import (
    Flask, abort, jsonify, render_template, request, send_from_directory
)

# ── Configuration ─────────────────────────────────────────────────────────────
UPLOAD_DIR = Path("uploads")
STATE_FILE  = Path("state.json")
MAX_LOGS    = 200          # keep last N log entries in memory / on disk

UPLOAD_DIR.mkdir(exist_ok=True)

app  = Flask(__name__)
lock = threading.Lock()     # guards `state` for thread-safe reads/writes


# ── State helpers ─────────────────────────────────────────────────────────────
#
# state = {
#   "files": [
#     {"filename": str, "uploaded_at": ISO-8601-Z, "downloaded": bool},
#     ...
#   ],
#   "logs": [
#     {"ts": ISO-8601-Z, "event": "upload|poll|command", "detail": str},
#     ...
#   ]
# }

def _load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"files": [], "logs": []}


def _save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _log(state: dict, event: str, detail: str = "") -> None:
    state["logs"].insert(0, {"ts": _now(), "event": event, "detail": detail})
    if len(state["logs"]) > MAX_LOGS:
        state["logs"] = state["logs"][:MAX_LOGS]


def _unique_name(filename: str) -> str:
    """Return filename that doesn't collide with anything in UPLOAD_DIR."""
    if not (UPLOAD_DIR / filename).exists():
        return filename
    stem, ext = os.path.splitext(filename)
    i = 1
    while (UPLOAD_DIR / f"{stem}_{i}{ext}").exists():
        i += 1
    return f"{stem}_{i}{ext}"


# Load state once at startup (before first request)
state = _load_state()


# ── Routes ────────────────────────────────────────────────────────────────────

@app.route("/")
def recorder():
    return render_template("recorder.html")


@app.route("/panel")
def panel():
    return render_template("panel.html")


@app.route("/upload", methods=["POST"])
def upload():
    f = request.files.get("audio")
    if not f:
        return "No audio file in request", 400

    data = f.read()

    # Validate WAV: must start with RIFF magic bytes
    if len(data) < 4 or data[:4] != b"RIFF":
        return "Invalid WAV: missing RIFF header (got non-WAV data)", 400

    # Sanitise filename (prevent path traversal, remove special chars)
    raw  = f.filename or f"rec_{_now().replace(':', '-')}.wav"
    safe = re.sub(r"[^a-zA-Z0-9._\-]", "_", os.path.basename(raw))
    if not safe.lower().endswith(".wav"):
        safe = os.path.splitext(safe)[0] + ".wav"
    if not safe or safe == ".wav":
        safe = f"rec_{_now().replace(':', '-')}.wav"

    with lock:
        safe = _unique_name(safe)
        (UPLOAD_DIR / safe).write_bytes(data)
        state["files"].append({
            "filename":    safe,
            "uploaded_at": _now(),
            "downloaded":  False,
        })
        _log(state, "upload", safe)
        _save_state(state)

    return safe, 200


@app.route("/poll")
def poll():
    """
    ESP32 calls GET /poll.
    Returns the latest undownloaded WAV as JSON:
        {"filename": "...", "url": "/audio/..."}
    Returns 204 (No Content) when nothing is pending.
    """
    client_ip = request.headers.get("X-Real-IP", request.remote_addr)

    with lock:
        pending = [f for f in state["files"] if not f["downloaded"]]
        if not pending:
            _log(state, "poll", f"no pending files ({client_ip})")
            _save_state(state)
            return "", 204

        # Latest by upload timestamp
        latest = max(pending, key=lambda x: x["uploaded_at"])
        latest["downloaded"] = True
        _log(state, "poll", f"served {latest['filename']} → {client_ip}")
        _save_state(state)
        result = {
            "filename": latest["filename"],
            "url":      f"/audio/{latest['filename']}",
        }

    return jsonify(result), 200


@app.route("/audio/<path:filename>")
def audio(filename):
    """Serve a WAV file.  send_from_directory prevents path traversal."""
    return send_from_directory(UPLOAD_DIR, filename, as_attachment=False)


@app.route("/files")
def files():
    with lock:
        return jsonify(list(state["files"]))


@app.route("/logs")
def logs():
    with lock:
        return jsonify(list(state["logs"]))


@app.route("/command", methods=["POST"])
def command():
    body     = request.get_json(force=True, silent=True) or {}
    action   = body.get("action", "")
    filename = body.get("filename", "")

    with lock:
        if action == "clear_queue":
            for f in state["files"]:
                f["downloaded"] = False
            _log(state, "command", "clear_queue")
            _save_state(state)
            return "ok", 200

        if action == "delete" and filename:
            # Prevent path traversal by stripping directory components
            safe = os.path.basename(filename)
            state["files"] = [f for f in state["files"] if f["filename"] != safe]
            p = UPLOAD_DIR / safe
            if p.exists():
                p.unlink()
            _log(state, "command", f"delete {safe}")
            _save_state(state)
            return "ok", 200

    return "unknown action", 400


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    # threaded=True so the auto-refresh panel doesn't block the recorder
    app.run(debug=False, host="0.0.0.0", port=port, threaded=True)
