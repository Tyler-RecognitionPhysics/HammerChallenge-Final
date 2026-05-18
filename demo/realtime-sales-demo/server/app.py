"""Backend for Hammer Realtime voice sales demo: wiki search + OpenAI client secrets."""

from __future__ import annotations

import json
import os
import sys
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from sales_chat import complete_sales_chat
from wiki_retrieval import ALLOWED_WIKI_FILES, WikiRetriever

_SERVER_DIR = Path(__file__).resolve().parent
_SHARED_DIR = _SERVER_DIR.parent.parent / "shared"
if str(_SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(_SHARED_DIR))
from site_copy import load_site_copy  # noqa: E402
DEMO_ROOT = _SERVER_DIR.parent


def _load_local_dotenv() -> None:
    """Load `server/.env` for local dev.

    `override=True` so a key in `.env` wins over an empty inherited `OPENAI_API_KEY`
    (common on Windows when the var exists but is blank).
    """
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    # utf-8-sig strips BOM so the first line is `OPENAI_API_KEY=...`, not `\ufeffOPENAI_API_KEY=...`
    load_dotenv(_SERVER_DIR / ".env", override=True, encoding="utf-8-sig")


_load_local_dotenv()


def _wiki_bundle_complete(wiki_dir: Path) -> bool:
    if not wiki_dir.is_dir():
        return False
    return all((wiki_dir / name).is_file() for name in ALLOWED_WIKI_FILES)


def _missing_allowlisted(wiki_dir: Path) -> list[str]:
    if not wiki_dir.is_dir():
        return [f"(missing wiki directory: {wiki_dir})"]
    return [name for name in ALLOWED_WIKI_FILES if not (wiki_dir / name).is_file()]


def _find_repo_root() -> Path:
    """Return repo root (folder that contains `wiki/`)."""

    wiki_env = os.environ.get("REALTIME_SALES_WIKI_DIR", "").strip()
    if wiki_env:
        wd = Path(wiki_env).expanduser().resolve()
        if _wiki_bundle_complete(wd):
            return wd.parent
        raise ImportError(
            f"REALTIME_SALES_WIKI_DIR={wd} is missing allowlisted files. Missing: {_missing_allowlisted(wd)}"
        )

    env_root = os.environ.get("REALTIME_SALES_REPO_ROOT", "").strip()
    if env_root:
        root = Path(env_root).expanduser().resolve()
        if _wiki_bundle_complete(root / "wiki"):
            return root
        raise ImportError(
            f"REALTIME_SALES_REPO_ROOT={root} does not have a complete wiki/. Missing: "
            f"{_missing_allowlisted(root / 'wiki')}"
        )

    # Standard layout: .../<repo>/demo/realtime-sales-demo/server  →  repo is 3 levels above `server/`
    candidates: list[Path] = [_SERVER_DIR.parent.parent.parent]
    candidates.extend(_SERVER_DIR.parents)

    seen: set[Path] = set()
    for anc in candidates:
        key = anc.resolve()
        if key in seen:
            continue
        seen.add(key)
        if _wiki_bundle_complete(key / "wiki"):
            return key

    likely_wiki = (_SERVER_DIR.parent.parent.parent / "wiki").resolve()
    miss = _missing_allowlisted(likely_wiki)
    raise ImportError(
        "Could not find a `wiki/` folder with all allowlisted markdown files "
        f"({', '.join(ALLOWED_WIKI_FILES)}).\n"
        f"First path checked: {likely_wiki}\n"
        f"Missing: {miss if miss else '(unexpected — report this)'}\n"
        "Fix: ensure those three files exist under your repo's `wiki/` folder, or set:\n"
        '  REALTIME_SALES_REPO_ROOT="C:\\\\...\\\\VibeVoice"   (folder that contains wiki\\\\)\n'
        '  REALTIME_SALES_WIKI_DIR="C:\\\\...\\\\VibeVoice\\\\wiki"   (wiki folder itself)'
    )


def _is_serverless() -> bool:
    return os.environ.get("REALTIME_SALES_SERVERLESS", "").strip() in ("1", "true", "yes")


REPO_ROOT = _find_repo_root()
wiki_env_post = os.environ.get("REALTIME_SALES_WIKI_DIR", "").strip()
DEFAULT_WIKI_DIR = (
    Path(wiki_env_post).expanduser().resolve()
    if wiki_env_post
    else (REPO_ROOT / "wiki")
)
DEFAULT_KB_DB = REPO_ROOT / "knowledge" / "data" / "company_kb.sqlite"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
from knowledge.kb_bootstrap import ensure_kb_database  # noqa: E402
from knowledge.learning.pipeline import schedule_after_turn  # noqa: E402
WEB_DIST = DEMO_ROOT / "web" / "dist"
OPENAI_URL = "https://api.openai.com/v1/realtime/client_secrets"


def _openai_api_key() -> str:
    """Resolve API key: prefer last non-empty `OPENAI_API_KEY=` in `server/.env`, else process env.

    File-first avoids Windows user/system env shadowing the demo `.env`.
    """
    key, _src = _openai_api_key_and_source()
    return key


def _openai_api_key_and_source() -> tuple[str, str]:
  # Vercel/serverless: only process env (no server/.env on disk).
    if _is_serverless():
        key = os.environ.get("OPENAI_API_KEY", "").strip()
        src = "process_environment"
    else:
        from_file = _parse_openai_key_from_dotenv_file()
        if from_file:
            key = from_file
            src = "server/.env"
        else:
            key = os.environ.get("OPENAI_API_KEY", "").strip()
            src = "process_environment"
    key = key.lstrip("\ufeff")
    if len(key) >= 2 and key[0] == key[-1] and key[0] in "\"'":
        key = key[1:-1].strip()
    key = _sanitize_openai_secret(key)
    return key, src


def _sanitize_openai_secret(value: str) -> str:
    """Strip accidental leading/trailing characters from pasted keys (NBSP, smart quotes, CR)."""
    v = value.strip().replace("\r", "").replace("\n", "")
    allowed = frozenset(
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
    )
    while v and v[0] not in allowed:
        v = v[1:]
    while v and v[-1] not in allowed:
        v = v[:-1]
    return v


def _parse_openai_key_from_dotenv_file() -> str | None:
    """Return last non-empty OPENAI_API_KEY value from `server/.env`, or None."""
    path = _SERVER_DIR / ".env"
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8-sig")
    last: str | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        name, _, val = line.partition("=")
        if name.strip() != "OPENAI_API_KEY":
            continue
        v = val.strip()
        if v.startswith('"') and v.endswith('"') and len(v) >= 2:
            v = v[1:-1].strip()
        elif v.startswith("'") and v.endswith("'") and len(v) >= 2:
            v = v[1:-1].strip()
        v = v.lstrip("\ufeff")
        if v:
            last = v
    return last


class WikiSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=4000)


class WikiChunk(BaseModel):
    doc_id: str
    chunk_id: int
    score: float
    text: str


class WikiSearchResponse(BaseModel):
    chunks: list[WikiChunk]


class ChatTurn(BaseModel):
    role: str = Field(..., pattern="^(user|assistant)$")
    text: str = Field(..., min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    history: list[ChatTurn] | None = None


class ChatResponse(BaseModel):
    reply: str


class LeadCaptureRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    phone: str = Field(..., min_length=5, max_length=32)
    email: str = Field(..., min_length=3, max_length=200)
    website: str = Field(..., min_length=4, max_length=300)
    role: str = Field(..., min_length=1, max_length=64)
    selected_plan: str | None = Field(None, max_length=200)
    lot_size: str | None = Field(None, max_length=64)


class LeadCaptureResponse(BaseModel):
    ok: bool = True


def _hammer_raw_dir_for_retrieval() -> Path | None:
    """Optional markdown corpus under `raw/hammer-data/` (repo-relative unless overridden)."""
    override = os.environ.get("REALTIME_SALES_HAMMER_RAW_DIR", "").strip()
    if override:
        p = Path(override).expanduser().resolve()
        return p if p.is_dir() else None
    if os.environ.get("REALTIME_SALES_INCLUDE_HAMMER_RAW", "1").strip().lower() in (
        "0",
        "false",
        "no",
    ):
        return None
    p = REPO_ROOT / "raw" / "hammer-data"
    return p if p.is_dir() else None


@lru_cache(maxsize=1)
def get_retriever() -> WikiRetriever:
    wiki_dir = Path(os.environ.get("REALTIME_SALES_WIKI_DIR", str(DEFAULT_WIKI_DIR))).resolve()
    db = Path(os.environ.get("REALTIME_SALES_KB_DB", str(DEFAULT_KB_DB))).resolve()
    pb_env = os.environ.get("REALTIME_SALES_PLAYBOOK_MD", "").strip()
    playbook_md_path = Path(pb_env).expanduser().resolve() if pb_env else None
    return WikiRetriever(
        wiki_dir,
        hammer_raw_dir=_hammer_raw_dir_for_retrieval(),
        db_path=db,
        playbook_md_path=playbook_md_path,
    )


def invalidate_realtime_sales_retriever_cache() -> None:
    get_retriever.cache_clear()


def _top_k() -> int:
    try:
        return max(1, min(12, int(os.environ.get("REALTIME_SALES_TOP_K", "8"))))
    except ValueError:
        return 8


def _max_tool_chars() -> int:
    try:
        return max(800, min(12000, int(os.environ.get("REALTIME_SALES_TOOL_MAX_CHARS", "6000"))))
    except ValueError:
        return 6000


def _cors_origins() -> list[str]:
    raw = os.environ.get(
        "REALTIME_SALES_CORS_ORIGINS",
        "http://127.0.0.1:5173,http://localhost:5173",
    )
    return [o.strip() for o in raw.split(",") if o.strip()]


@asynccontextmanager
async def _lifespan(_: FastAPI):
    if not _is_serverless():
        ensure_kb_database(REPO_ROOT)
        get_retriever()
    key, src = _openai_api_key_and_source()
    if key:
        suf = key[-4:].encode("ascii", "backslashreplace").decode("ascii")
        print(
            f"[realtime-sales-demo] OPENAI_API_KEY from {src}: "
            f"length={len(key)} last4=…{suf}",
            flush=True,
        )
    else:
        print("[realtime-sales-demo] OPENAI_API_KEY missing — add server/.env or set env var.", flush=True)
    yield


app = FastAPI(title="Hammer Realtime sales voice demo API", version="0.1.0", lifespan=_lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health() -> dict:
    raw = _hammer_raw_dir_for_retrieval()
    key, key_src = _openai_api_key_and_source()
    return {
        "ok": True,
        "openai_configured": bool(key),
        "openai_key_source": key_src if key else None,
        "wiki_dir": str(DEFAULT_WIKI_DIR),
        "hammer_raw_dir": str(raw) if raw else None,
        "kb_db": str(DEFAULT_KB_DB),
        "kb_db_exists": DEFAULT_KB_DB.is_file(),
    }


@app.get("/api/site_copy")
def site_copy() -> dict:
    try:
        return load_site_copy(DEFAULT_WIKI_DIR)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/debug/openai_key_fingerprint")
def openai_key_fingerprint() -> dict:
    """Local demo helper: which key is used (length + last 4) and whether it came from server/.env."""
    key, src = _openai_api_key_and_source()
    dotenv_path = _SERVER_DIR / ".env"
    lines_named = 0
    if dotenv_path.is_file():
        text = dotenv_path.read_text(encoding="utf-8-sig")
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.split("=", 1)[0].strip() == "OPENAI_API_KEY":
                lines_named += 1
    return {
        "dotenv_path": str(dotenv_path),
        "dotenv_exists": dotenv_path.is_file(),
        "OPENAI_API_KEY_lines_in_dotenv": lines_named,
        "key_source": src,
        "note": "Last non-empty OPENAI_API_KEY= line in server/.env wins over process env.",
        "key_length": len(key),
        "key_prefix7": key[:7] if len(key) >= 7 else key,
        "key_last4": key[-4:] if len(key) >= 4 else key,
    }


@app.post("/api/wiki_search", response_model=WikiSearchResponse)
def wiki_search(body: WikiSearchRequest) -> WikiSearchResponse:
    q = body.query.strip()
    retriever = get_retriever()
    pairs = retriever.top_k(q, k=_top_k())

    chunks: list[WikiChunk] = []
    total = 0
    cap = _max_tool_chars()
    for c, s in pairs:
        piece = c.text.strip()
        if total + len(piece) > cap:
            break
        chunks.append(WikiChunk(doc_id=c.doc_id, chunk_id=c.chunk_id, score=round(float(s), 4), text=piece))
        total += len(piece)
    return WikiSearchResponse(chunks=chunks)


@app.post("/api/chat", response_model=ChatResponse)
def chat(body: ChatRequest) -> ChatResponse:
    q = body.message.strip()
    key = _openai_api_key()
    if not key:
        raise HTTPException(status_code=503, detail="Server missing OPENAI_API_KEY")
    retriever = get_retriever()
    pairs = retriever.top_k(q, k=_top_k())
    history = [{"role": t.role, "text": t.text} for t in (body.history or [])]
    try:
        reply = complete_sales_chat(pairs, q, api_key=key, history=history or None)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"LLM error: {exc}") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    best_score = float(pairs[0][1]) if pairs else 0.0
    if not _is_serverless():
        schedule_after_turn(
            REPO_ROOT,
            user_text=q,
            assistant_text=reply,
            retrieval_best_score=best_score,
            channel="realtime-sales-chat",
            cache_clear=invalidate_realtime_sales_retriever_cache,
        )
    return ChatResponse(reply=reply)


@app.post("/api/lead", response_model=LeadCaptureResponse)
def capture_lead(body: LeadCaptureRequest) -> LeadCaptureResponse:
    """Demo endpoint: logs lead JSON to stdout (no storage). Wire to CRM in production."""
    print(
        "[realtime-sales-demo] lead capture:",
        json.dumps(body.model_dump(), ensure_ascii=False),
        flush=True,
    )
    return LeadCaptureResponse()


@app.post("/api/realtime/session")
async def realtime_session() -> Response:
    try:
        return await _mint_realtime_client_secret()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Realtime session failed ({type(exc).__name__}): {exc}",
        ) from exc


async def _mint_realtime_client_secret() -> Response:
    key = _openai_api_key()
    if not key:
        raise HTTPException(status_code=503, detail="Server missing OPENAI_API_KEY")

    model = os.environ.get("REALTIME_SALES_MODEL", "gpt-realtime-2").strip()

    payload: dict = {
        "session": {
            "type": "realtime",
            "model": model,
        }
    }

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.post(
                OPENAI_URL,
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Could not reach OpenAI (network): {exc}",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Unexpected error calling OpenAI client_secrets: {exc}",
        ) from exc

    if r.status_code >= 400:
        raise HTTPException(status_code=502, detail=r.text[:2000])
    try:
        data = r.json()
    except ValueError as exc:
        snippet = (r.text or "")[:800]
        raise HTTPException(
            status_code=502,
            detail=f"OpenAI returned non-JSON (status {r.status_code}): {snippet}",
        ) from exc
    if "value" not in data:
        raise HTTPException(status_code=502, detail="OpenAI response missing ephemeral secret")
    try:
        body = json.dumps(data, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Could not serialize OpenAI client_secrets JSON: {exc}",
        ) from exc
    return Response(
        content=body.encode("utf-8"),
        media_type="application/json; charset=utf-8",
    )


if not _is_serverless() and (WEB_DIST / "index.html").is_file():
    # Do NOT mount StaticFiles at "/" — that handler rejects POST and returns 405 for
    # /api/chat (the browser hits the same origin when using the built SPA). Serve
    # Vite output explicitly: /assets/* static files, everything else GET → index.html.
    _assets = WEB_DIST / "assets"
    if _assets.is_dir():
        app.mount("/assets", StaticFiles(directory=str(_assets)), name="spa_assets")

    @app.get("/")
    def spa_index() -> FileResponse:
        return FileResponse(WEB_DIST / "index.html")

    @app.get("/{full_path:path}")
    def spa_history_fallback(full_path: str) -> FileResponse:
        """Deep links / refresh: serve real files under dist/ when present, else SPA shell."""
        candidate = (WEB_DIST / full_path).resolve()
        root = WEB_DIST.resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            return FileResponse(WEB_DIST / "index.html")
        if candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(WEB_DIST / "index.html")

else:

    @app.get("/")
    def dev_stub() -> dict:
        return {
            "message": "API only — run Vite in web/ (npm run dev) or build (npm run build) then restart server.",
            "health": "/api/health",
        }
