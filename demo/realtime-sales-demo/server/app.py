"""Backend for Hammer Realtime voice sales demo: wiki search + OpenAI client secrets."""

from __future__ import annotations

import json
import os
import sys
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

import httpx
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from hammer_office import (
    HammerAccountRequest,
    HammerOfficeError,
    address_is_hammer_placeholder,
    create_hammer_account,
    hammer_office_configured,
)
from hammer_office_session import (
    account_already_created,
    fill_hammer_account_field,
    open_hammer_account_form,
    prewarm_hammer_account_form,
)
from lead_zapier import (
    AgreementApprovalRequest,
    LeadCaptureRequest,
    agreement_approval_status,
    build_zapier_payload,
    post_lead_to_zapier,
    record_agreement_approval_request,
    verify_approval_secret,
    zapier_webhook_url,
)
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


class LeadCaptureResponse(BaseModel):
    ok: bool = True
    zapier_delivered: bool = False
    event: str | None = None
    agreement_email_sent: bool = False
    agreement_approval_required: bool = False


class AgreementApprovalResponse(BaseModel):
    ok: bool = True
    approved: bool = False
    email: str
    approved_at: str | None = None
    pending: bool = False


class HammerCreateAccountRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=200)
    name: str = Field(..., min_length=1, max_length=120)
    legal_name: str = Field(
        default="",
        max_length=200,
        description="Optional — defaults to dealership_name from PHASE A",
    )
    display_name: str = Field(
        default="",
        max_length=200,
        description="Optional — defaults to dealership_name from PHASE A",
    )
    phone: str = Field(..., min_length=5, max_length=32)
    cell_phone: str = Field(
        default="",
        max_length=32,
        description="Optional — defaults to phone (one number for both fields)",
    )
    website: str = Field(..., min_length=4, max_length=300)
    address: str = Field(..., min_length=5, max_length=400)
    business_type: str = Field(..., min_length=1, max_length=120)
    timezone: str = Field(default="", max_length=120)
    currency: str = Field(..., min_length=3, max_length=8)
    dealership_name: str = Field(..., min_length=1, max_length=200)
    role: str = Field(..., min_length=1, max_length=64)
    selected_plan: str = Field(default="", max_length=200)
    gst_hst: str = Field(default="", max_length=64)
    qst: str = Field(default="", max_length=64)


class HammerCreateAccountResponse(BaseModel):
    ok: bool = True
    message: str
    account_url: str | None = None
    dry_run: bool = False
    configured: bool = True


class HammerOpenFormRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=200)
    dealership_name: str = Field(default="", max_length=200)
    display_name: str = Field(default="", max_length=200)
    name: str = Field(default="", max_length=120)


class HammerOpenFormResponse(BaseModel):
    ok: bool = True
    browser_open: bool = False
    prefilled: list[str] = Field(default_factory=list)
    message: str = ""


class HammerFillFieldRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=200)
    field: str = Field(..., min_length=1, max_length=64)
    value: str = Field(..., min_length=1, max_length=400)


class HammerFillFieldResponse(BaseModel):
    ok: bool = True
    field: str = ""
    message: str = ""
    timezone_set: str | None = None
    currency_set: str | None = None
    billing_country: str | None = None
    region_code: str | None = None
    is_quebec: bool | None = None
    tax_field: str | None = None
    account_created: bool = False
    account_url: str | None = None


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


_HAMMER_AGREEMENT_LOGO = _SERVER_DIR / "static" / "email" / "hammer-ai-logo.png"


@app.get("/api/email/hammer-ai-logo.png")
def hammer_agreement_logo() -> FileResponse:
    """Public logo for agreement emails (Gmail loads this over HTTPS)."""
    if not _HAMMER_AGREEMENT_LOGO.is_file():
        raise HTTPException(status_code=404, detail="hammer-ai-logo.png not found")
    return FileResponse(
        _HAMMER_AGREEMENT_LOGO,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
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
        "zapier_lead_webhook_configured": bool(zapier_webhook_url()),
        "zapier_approval_callback_secret_configured": bool(
            os.environ.get("ZAPIER_APPROVAL_CALLBACK_SECRET", "").strip()
        ),
        "zapier_payload_includes_html": _zapier_sample_has_html(),
        "agreement_logo_url": _agreement_logo_url_for_health(),
    }


def _agreement_logo_url_for_health() -> str:
    try:
        from hammer_agreement import agreement_logo_url_for_email

        return agreement_logo_url_for_email()
    except Exception:
        return ""


def _zapier_sample_has_html() -> bool:
    try:
        from hammer_agreement import build_agreement_email_html, resolve_agreement_pricing

        sample = resolve_agreement_pricing("Hammer Drive", "45", currency="USD")
        if not sample:
            return False
        html = build_agreement_email_html("Sample", sample, logo_src="https://example.com/logo.png")
        return bool(html and "<img" in html)
    except Exception:
        return False


@app.get("/api/debug/zapier-payload-keys")
def zapier_payload_keys() -> dict:
    """Local helper: field names sent to Zapier on voice Hammer Drive signup."""
    from lead_zapier import LeadCaptureRequest, build_zapier_payload

    sample = LeadCaptureRequest(
        name="Sample Dealer",
        phone="5125550100",
        email="sample@example.com",
        website="sampledealer.com",
        dealership_name="Sample Motors",
        role="general-manager",
        selected_plan="Hammer Drive 31-60",
        lot_size="45",
        channel="voice",
        currency="USD",
    )
    payload = build_zapier_payload(sample)
    return {
        "keys": sorted(payload.keys()),
        "agreementEmailHtml_length": len(payload.get("agreementEmailHtml", "")),
        "agreementEmailHtmlEmbedded_length": len(payload.get("agreementEmailHtmlEmbedded", "")),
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
    """Website lead modal + voice capture_lead → Zapier Catch Hook (send agreement email in Zap)."""
    zapier_payload = build_zapier_payload(body)
    print(
        "[realtime-sales-demo] lead capture:",
        json.dumps(zapier_payload, ensure_ascii=False),
        flush=True,
    )
    if not zapier_webhook_url():
        raise HTTPException(
            status_code=503,
            detail="Lead capture is not configured (set ZAPIER_LEAD_WEBHOOK_URL on the server).",
        )
    try:
        post_lead_to_zapier(zapier_payload)
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Zapier webhook returned HTTP {exc.response.status_code}",
        ) from exc
    except httpx.RequestError as exc:
        raise HTTPException(status_code=502, detail=f"Could not deliver lead to Zapier: {exc}") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Lead capture failed: {exc}") from exc
    event = str(zapier_payload.get("event", ""))
    agreement_sent = event == "agreement_email_request"
    return LeadCaptureResponse(
        zapier_delivered=True,
        event=event,
        agreement_email_sent=agreement_sent,
        agreement_approval_required=agreement_sent,
    )


@app.get("/api/zapier/approval-status", response_model=AgreementApprovalResponse)
def zapier_approval_status(
    email: str = Query(..., min_length=3),
    wait: int = Query(0, ge=0, le=60, description="Seconds to poll for Gmail→Zapier lag"),
) -> AgreementApprovalResponse:
    """Voice tool: check if visitor replied I approve to the agreement email (Zap 2 callback)."""
    if not email.strip():
        raise HTTPException(status_code=400, detail="email query parameter is required")
    status = agreement_approval_status(email, wait_seconds=wait)
    approved_at = status.get("approvedAt")
    return AgreementApprovalResponse(
        approved=bool(status.get("approved")),
        email=str(status.get("email", email.strip().lower())),
        approved_at=str(approved_at) if approved_at else None,
        pending=bool(status.get("pending")),
    )


@app.post("/api/hammer/prewarm", response_model=HammerOpenFormResponse)
def hammer_prewarm(body: HammerOpenFormRequest) -> HammerOpenFormResponse:
    """Start Hammer Office browser in the background (after capture_lead, before I approve)."""
    if not hammer_office_configured():
        raise HTTPException(
            status_code=503,
            detail="Hammer Office is not configured (HAMMER_OFFICE_EMAIL / HAMMER_OFFICE_PASSWORD).",
        )
    try:
        result = prewarm_hammer_account_form(
            body.email.strip(),
            dealership_name=body.dealership_name.strip(),
            display_name=body.display_name.strip(),
            name=body.name.strip(),
        )
    except HammerOfficeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return HammerOpenFormResponse(
        browser_open=bool(result.get("ok")),
        prefilled=[],
        message=str(result.get("message", "")),
    )


@app.post("/api/hammer/open-form", response_model=HammerOpenFormResponse)
def hammer_open_form(body: HammerOpenFormRequest) -> HammerOpenFormResponse:
    """Open Hammer Office /accounts/new and pre-fill PHASE A fields; keep browser open for incremental fill."""
    if not hammer_office_configured():
        raise HTTPException(
            status_code=503,
            detail="Hammer Office is not configured (HAMMER_OFFICE_EMAIL / HAMMER_OFFICE_PASSWORD).",
        )
    try:
        result = open_hammer_account_form(
            body.email.strip(),
            dealership_name=body.dealership_name.strip(),
            display_name=body.display_name.strip(),
            name=body.name.strip(),
        )
    except HammerOfficeError as exc:
        msg = str(exc)
        if "not approved" in msg.lower():
            raise HTTPException(status_code=403, detail=msg) from exc
        raise HTTPException(status_code=400, detail=msg) from exc
    return HammerOpenFormResponse(
        browser_open=bool(result.get("browser_open")),
        prefilled=list(result.get("prefilled") or []),
        message=str(result.get("message", "")),
    )


@app.post("/api/hammer/fill-field", response_model=HammerFillFieldResponse)
def hammer_fill_field(body: HammerFillFieldRequest) -> HammerFillFieldResponse:
    """Fill one Hammer Office field as the visitor answers (live browser)."""
    if not hammer_office_configured():
        raise HTTPException(status_code=503, detail="Hammer Office is not configured.")
    try:
        result = fill_hammer_account_field(body.email.strip(), body.field.strip(), body.value)
    except HammerOfficeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    tz = result.get("timezone_set")
    return HammerFillFieldResponse(
        field=str(result.get("field", body.field)),
        message=str(result.get("message", "filled")),
        timezone_set=str(tz) if tz else None,
        currency_set=str(result["currency_set"]) if result.get("currency_set") else None,
        billing_country=str(result["billing_country"]) if result.get("billing_country") else None,
        region_code=str(result["region_code"]) if result.get("region_code") else None,
        is_quebec=bool(result["is_quebec"]) if "is_quebec" in result else None,
        tax_field=str(result["tax_field"]) if result.get("tax_field") else None,
        account_created=bool(result.get("account_created")),
        account_url=str(result["account_url"]) if result.get("account_url") else None,
    )


@app.post("/api/hammer/create-account", response_model=HammerCreateAccountResponse)
def hammer_create_account(body: HammerCreateAccountRequest) -> HammerCreateAccountResponse:
    """Voice tool: create Hammer Office account after agreement email I approve is verified."""
    if not hammer_office_configured():
        raise HTTPException(
            status_code=503,
            detail=(
                "Hammer Office account creation is not configured "
                "(set HAMMER_OFFICE_EMAIL and HAMMER_OFFICE_PASSWORD on the server)."
            ),
        )
    dealership = body.dealership_name.strip()
    phone = body.phone.strip() or body.cell_phone.strip()
    address = body.address.strip()
    if address_is_hammer_placeholder(address):
        raise HTTPException(
            status_code=400,
            detail="address must be the dealer's real street address — ask on the call; do not use the form placeholder",
        )
    done, done_url = account_already_created(body.email.strip())
    if done:
        return HammerCreateAccountResponse(
            message="Hammer Office account already created",
            account_url=done_url,
        )
    req = HammerAccountRequest(
        email=body.email.strip(),
        name=body.name.strip(),
        legal_name=body.legal_name.strip() or dealership,
        display_name=body.display_name.strip() or dealership,
        phone=phone,
        cell_phone=body.cell_phone.strip() or phone,
        website=body.website.strip(),
        address=address,
        business_type=body.business_type.strip(),
        timezone=body.timezone.strip(),  # inferred from address in hammer_office when empty
        currency=body.currency.strip(),
        gst_hst=body.gst_hst.strip(),
        qst=body.qst.strip(),
        dealership_name=body.dealership_name.strip(),
        role=body.role.strip(),
        selected_plan=body.selected_plan.strip(),
    )
    try:
        result = create_hammer_account(req)
    except HammerOfficeError as exc:
        msg = str(exc)
        if "not approved" in msg.lower():
            raise HTTPException(status_code=403, detail=msg) from exc
        if "login failed" in msg.lower() or "not authenticated" in msg.lower():
            raise HTTPException(status_code=502, detail=msg) from exc
        raise HTTPException(status_code=400, detail=msg) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Hammer Office request failed: {exc}") from exc
    print(
        "[realtime-sales-demo] hammer account:",
        json.dumps(
            {
                "email": req.email,
                "dealership": req.dealership_name,
                "dry_run": result.dry_run,
                "account_url": result.account_url,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return HammerCreateAccountResponse(
        message=result.message,
        account_url=result.account_url,
        dry_run=result.dry_run,
        configured=True,
    )


@app.post("/api/zapier/approval", response_model=AgreementApprovalResponse)
def zapier_approval_callback(
    body: AgreementApprovalRequest,
    x_zapier_secret: str | None = Header(None, alias="X-Zapier-Secret"),
) -> AgreementApprovalResponse:
    """Zap 2 (Gmail 'I approve') should POST here to confirm approval for the voice demo."""
    if not verify_approval_secret(x_zapier_secret):
        raise HTTPException(status_code=401, detail="Invalid Zapier approval callback secret")
    entry = record_agreement_approval_request(body)
    print(
        "[realtime-sales-demo] agreement approved:",
        json.dumps({"email": body.email.strip().lower(), **entry}, ensure_ascii=False),
        flush=True,
    )
    approved_at = entry.get("approvedAt")
    return AgreementApprovalResponse(
        approved=bool(entry.get("approved")),
        email=body.email.strip().lower(),
        approved_at=str(approved_at) if approved_at else None,
        pending=not bool(entry.get("approved")),
    )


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


_EMAIL_ASSETS_DIR = _SERVER_DIR / "static" / "email"
if _EMAIL_ASSETS_DIR.is_dir():
    app.mount("/email", StaticFiles(directory=str(_EMAIL_ASSETS_DIR)), name="email_assets")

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
