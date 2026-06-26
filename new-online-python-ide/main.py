"""
Online Python IDE - Backend
FastAPI server that:
  - Serves the frontend (index.html + static assets)
  - POST /run   → executes Python code in a subprocess sandbox
  - POST /share → saves code and returns a shareable ID
  - GET  /s/{id} → loads shared code
"""

import os
import sys
import uuid
import json
import time
import signal
import hashlib
import textwrap
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# ── Constants ────────────────────────────────────────────────
MAX_CODE_BYTES   = 64 * 1024          # 64 KB max code
MAX_STDIN_BYTES  = 4  * 1024          # 4 KB max stdin
MAX_OUTPUT_BYTES = 128 * 1024         # 128 KB max output
TIMEOUT_SECONDS  = 10                 # hard kill after 10 s
SHARE_DIR        = Path("/tmp/shares") # where shared snippets live

SHARE_DIR.mkdir(exist_ok=True)

# ── App ──────────────────────────────────────────────────────
app = FastAPI(title="Online Python IDE", docs_url=None, redoc_url=None)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

# ── Pydantic models ──────────────────────────────────────────
class RunRequest(BaseModel):
    code: str
    stdin: Optional[str] = ""

class ShareRequest(BaseModel):
    code: str
    expiry: Optional[int] = 0   # seconds from now; 0 = never

class RunResponse(BaseModel):
    output: str
    error: str
    elapsed: float

class ShareResponse(BaseModel):
    id: str
    url: str

# ── Blocklist (basic safety) ─────────────────────────────────
BLOCKED_IMPORTS = [
    "os.system", "subprocess", "shutil.rmtree",
    "__import__('os').system", "pty", "socket",
    "ctypes", "cffi", "multiprocessing",
]

def check_code_safety(code: str) -> Optional[str]:
    """Return an error string if the code looks dangerous, else None."""
    for bad in BLOCKED_IMPORTS:
        if bad in code:
            return f"Use of '{bad}' is not allowed in the online IDE."
    return None


# ── /run ─────────────────────────────────────────────────────
@app.post("/run", response_model=RunResponse)
async def run_code(req: RunRequest):
    # Size guards
    if len(req.code.encode()) > MAX_CODE_BYTES:
        raise HTTPException(400, "Code exceeds 64 KB limit.")
    if len((req.stdin or "").encode()) > MAX_STDIN_BYTES:
        raise HTTPException(400, "stdin exceeds 4 KB limit.")

    # Safety check
    safety_err = check_code_safety(req.code)
    if safety_err:
        return RunResponse(output="", error=safety_err, elapsed=0)

    # Write code to a temp file
    with tempfile.NamedTemporaryFile(
        suffix=".py", mode="w", encoding="utf-8", delete=False
    ) as f:
        f.write(req.code)
        tmp_path = f.name

    start = time.perf_counter()
    stdout_data = ""
    stderr_data = ""

    try:
        proc = subprocess.Popen(
            [sys.executable, "-u", tmp_path],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={
                **os.environ,
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONUNBUFFERED": "1",
            },
        )
        stdin_bytes = (req.stdin or "").encode("utf-8", errors="replace")
        try:
            out, err = proc.communicate(
                input=req.stdin or "",
                timeout=TIMEOUT_SECONDS,
            )
            stdout_data = out
            stderr_data = err
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            stderr_data = (
                f"TimeoutError: Program exceeded the {TIMEOUT_SECONDS}-second time limit.\n"
                "Tip: avoid infinite loops, or break large computations into smaller steps."
            )
    except Exception as exc:
        stderr_data = f"Execution error: {exc}"
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    elapsed = round(time.perf_counter() - start, 3)

    # Truncate huge outputs
    if len(stdout_data) > MAX_OUTPUT_BYTES:
        stdout_data = stdout_data[:MAX_OUTPUT_BYTES] + "\n... (output truncated)"

    return RunResponse(output=stdout_data, error=stderr_data, elapsed=elapsed)


# ── /share ───────────────────────────────────────────────────
@app.post("/share", response_model=ShareResponse)
async def share_code(req: ShareRequest, request: Request):
    if len(req.code.encode()) > MAX_CODE_BYTES:
        raise HTTPException(400, "Code exceeds 64 KB limit.")

    share_id = uuid.uuid4().hex[:10]
    payload = {
        "code": req.code,
        "created": int(time.time()),
        "expiry": req.expiry,
    }
    (SHARE_DIR / f"{share_id}.json").write_text(
        json.dumps(payload), encoding="utf-8"
    )

    base = str(request.base_url).rstrip("/")
    return ShareResponse(id=share_id, url=f"{base}/s/{share_id}")


# ── /s/{id} ──────────────────────────────────────────────────
@app.get("/s/{share_id}")
async def load_share(share_id: str):
    # Sanitise
    if not share_id.isalnum() or len(share_id) > 20:
        raise HTTPException(404, "Share not found.")

    path = SHARE_DIR / f"{share_id}.json"
    if not path.exists():
        raise HTTPException(404, "Share not found or expired.")

    payload = json.loads(path.read_text(encoding="utf-8"))

    # Check expiry
    expiry = payload.get("expiry", 0)
    if expiry and (time.time() - payload["created"]) > expiry:
        path.unlink(missing_ok=True)
        raise HTTPException(404, "Share link has expired.")

    # Return the frontend with code pre-loaded via fragment redirect
    code = payload["code"]
    import base64
    encoded = base64.b64encode(code.encode("utf-8")).decode()
    # Redirect to /#code=<base64>
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url=f"/#code={encoded}", status_code=302)


# ── /health ──────────────────────────────────────────────────
@app.get("/health")
async def health():
    return {"status": "ok", "python": sys.version}


# ── Serve frontend static files ───────────────────────────────
FRONTEND_DIR = Path(__file__).parent.parent / "frontend"

if FRONTEND_DIR.exists():
    # Serve everything inside /frontend as static, but handle / specially
    @app.get("/", response_class=HTMLResponse)
    async def serve_index():
        index = FRONTEND_DIR / "index.html"
        if index.exists():
            return HTMLResponse(index.read_text(encoding="utf-8"))
        return HTMLResponse("<h1>Frontend not found</h1>", status_code=404)

    # Mount other static assets (CSS, JS, images, etc.)
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="static")
