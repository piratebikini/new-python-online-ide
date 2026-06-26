# Online Python IDE

A free, browser-based Python IDE. Users write and run Python 3 code directly in the browser — no install needed.

Live demo: https://online-python-ide-eight.vercel.app (update this once deployed on Render)

## Project Structure

```
online-python-ide/
├── backend/
│   ├── main.py           ← FastAPI app (runs code, handles share, serves frontend)
│   └── requirements.txt
├── frontend/
│   └── index.html        ← The entire UI (Monaco editor, tabs, terminal)
├── render.yaml           ← One-click Render deployment
├── .gitignore
└── README.md
```

## How it Works

1. User writes Python in Monaco editor in the browser
2. Clicks **Run** → browser POSTs `{ code, stdin }` to `/run`
3. Backend runs the code in a sandboxed subprocess (10s timeout)
4. Output streams back to the terminal panel

## Local Development

```bash
# Install dependencies
pip install -r backend/requirements.txt

# Start server (serves frontend + API at http://localhost:8000)
uvicorn backend.main:app --reload --port 8000

# Open browser
open http://localhost:8000
```

## Deploy to Render (Free)

1. Push this repo to GitHub
2. Go to [render.com](https://render.com) → **New Web Service**
3. Connect your GitHub repo
4. Render auto-detects `render.yaml` — just click **Deploy**
5. Free tier: spins down after 15 min idle, wakes in ~30 sec

Settings if you configure manually:
- **Build command:** `pip install -r backend/requirements.txt`
- **Start command:** `uvicorn backend.main:app --host 0.0.0.0 --port $PORT`
- **Instance type:** Free

## API Endpoints

| Method | Path        | Description                        |
|--------|-------------|------------------------------------|
| GET    | `/`         | Serves the frontend (index.html)   |
| POST   | `/run`      | Execute Python code                |
| POST   | `/share`    | Save code, get shareable URL       |
| GET    | `/s/{id}`   | Load shared code (redirects to /#) |
| GET    | `/health`   | Health check                       |

### POST /run

```json
// Request
{ "code": "print('hello')", "stdin": "optional input" }

// Response
{ "output": "hello\n", "error": "", "elapsed": 0.042 }
```

## Security Notes

- Code runs in a subprocess with a **10-second timeout**
- `os.system`, `subprocess`, `socket`, and other dangerous modules are blocked
- Output is capped at 128 KB
- No user data is stored (shared snippets go to /tmp and are ephemeral on Render free tier)

For a more secure public deployment, consider wrapping execution in Docker or using a sandboxed executor.
