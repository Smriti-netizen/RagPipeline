"""
Enterprise RAG web UI — run locally:
  pip install -r requirements.txt
  uvicorn app:app --reload --port 8000

Open http://localhost:8000
"""
from __future__ import annotations

import json
import os
import re
import secrets
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

# Load environment variables at the very beginning
load_dotenv()

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from src.ingest import get_store
from src.rag_pipeline import EnterpriseRAG

ROOT = Path(__file__).resolve().parent
RBAC_PATH = ROOT / "config" / "rbac.json"
STATIC_DIR = ROOT / "ui" / "static"

DEPARTMENTS: list[dict[str, Any]] = [
    {"id": "hr", "label": "HR", "role": "hr_manager", "role_label": "HR Manager"},
    {"id": "engineering", "label": "Engineering", "role": "engineer", "role_label": "Engineer"},
    {"id": "finance", "label": "Finance", "role": "finance_analyst", "role_label": "Finance Analyst"},
    {"id": "security", "label": "Security", "role": "security_analyst", "role_label": "Security Analyst"},
    {"id": "operations", "label": "Operations", "role": "ops_manager", "role_label": "Operations Manager"},
    {"id": "legal", "label": "Legal", "role": "legal_officer", "role_label": "Legal Officer"},
    {"id": "general", "label": "General / Other", "role": "employee", "role_label": "Employee"},
]

DEPT_BY_ID = {d["id"]: d for d in DEPARTMENTS}


def _json_safe(obj: Any) -> Any:
    """Convert numpy scalars and nested structures for JSON responses."""
    try:
        import numpy as np

        if isinstance(obj, (np.floating, np.integer)):
            return float(obj) if isinstance(obj, np.floating) else int(obj)
        if isinstance(obj, np.bool_):
            return bool(obj)
    except ImportError:
        pass
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, tuple):
        return [_json_safe(v) for v in obj]
    return obj


_rag: EnterpriseRAG | None = None
_index_info: dict[str, Any] = {}


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", name.lower().strip()).strip("_")[:32]
    return base or "user"


class SignInBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    department_id: str = Field(..., min_length=1, max_length=32)


class AskBody(BaseModel):
    query: str = Field(..., max_length=4000)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _rag, _index_info
    store = get_store()
    sources = {r["metadata"]["source_id"] for r in store.records}
    _index_info = {
        "chunks": len(store.records),
        "sources": len(sources),
        "semantic": store.semantic_status,
    }
    _rag = EnterpriseRAG()
    yield
    _rag = None


app = FastAPI(title="Enterprise RAG", lifespan=lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=os.getenv("SESSION_SECRET", "dev-only-change-in-production"),
    session_cookie="erag_session",
    max_age=86400 * 7,
    same_site="lax",
    https_only=os.getenv("SESSION_HTTPS_ONLY", "").lower() in ("1", "true", "yes"),
)

if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def _require_rag() -> EnterpriseRAG:
    if _rag is None:
        raise HTTPException(503, "RAG pipeline is still starting. Retry in a moment.")
    return _rag


def _session_user_id(request: Request) -> str | None:
    return request.session.get("user_id")


@app.get("/")
async def index():
    path = STATIC_DIR / "index.html"
    if not path.is_file():
        raise HTTPException(500, "UI not found")
    return FileResponse(path)


@app.get("/api/health")
async def health():
    store_ok = _index_info.get("chunks", 0) > 0
    return {
        "status": "ok" if store_ok and _rag is not None else "starting",
        "index": _index_info,
        "rag_ready": _rag is not None,
    }


@app.get("/api/departments")
async def list_departments():
    roles_cfg = {}
    if RBAC_PATH.is_file():
        with open(RBAC_PATH, encoding="utf-8") as f:
            roles_cfg = json.load(f).get("roles", {})
    out = []
    for d in DEPARTMENTS:
        role_def = roles_cfg.get(d["role"], {})
        out.append({
            **d,
            "clearance_level": role_def.get("clearance_level", 0),
            "allowed_departments": role_def.get("departments", ["public"]),
        })
    return {"departments": out}


@app.get("/api/auth/me")
async def auth_me(request: Request):
    user_id = _session_user_id(request)
    if not user_id:
        return JSONResponse({"authenticated": False}, status_code=401)
    rag = _require_rag()
    profile = rag.rbac.get_user_profile(user_id)
    if not profile:
        request.session.clear()
        return JSONResponse({"authenticated": False}, status_code=401)
    dept_id = request.session.get("department_id")
    dept = DEPT_BY_ID.get(dept_id, {})
    return {
        "authenticated": True,
        "profile": {
            **profile,
            "department_id": dept_id,
            "department_label": dept.get("label"),
            "role_label": dept.get("role_label"),
        },
    }


@app.post("/api/auth/signin")
async def auth_signin(body: SignInBody, request: Request):
    dept = DEPT_BY_ID.get(body.department_id)
    if not dept:
        raise HTTPException(400, "Invalid department")

    rag = _require_rag()
    slug = _slugify(body.name)
    user_id = f"demo_{slug}_{uuid.uuid4().hex[:8]}"
    rag.rbac.register_demo_user(user_id, body.name.strip(), dept["role"])

    request.session["user_id"] = user_id
    request.session["department_id"] = body.department_id

    profile = rag.rbac.get_user_profile(user_id)
    return {
        "profile": {
            **profile,
            "department_id": body.department_id,
            "department_label": dept["label"],
            "role_label": dept["role_label"],
        },
    }


@app.post("/api/auth/signout")
async def auth_signout(request: Request):
    request.session.clear()
    return {"ok": True}


@app.post("/api/ask")
async def ask(body: AskBody, request: Request):
    user_id = _session_user_id(request)
    if not user_id:
        raise HTTPException(401, "Sign in required")

    rag = _require_rag()
    if not rag.rbac.get_user_profile(user_id):
        request.session.clear()
        raise HTTPException(401, "Session expired. Please sign in again.")

    query = body.query.strip()
    if not query:
        raise HTTPException(400, "Query cannot be empty")

    result = rag.ask(query, user_id)
    return _json_safe(result)


@app.get("/api/examples")
async def examples(department_id: str | None = None):
    samples: dict[str, list[str]] = {
        "hr": [
            "What is the maternity leave policy?",
            "What is Bob Martinez salary?",
        ],
        "engineering": [
            "How do I rollback a deployment in production?",
            "What is the maternity leave policy?",
        ],
        "finance": [
            "What was Q1 revenue in the North region?",
            "What is the annual budget approval process?",
        ],
        "security": [
            "List all high severity security alerts",
            "Show failed login attempts from external IPs",
        ],
        "operations": [
            "What is in the IT inventory?",
            "What is the business continuity plan?",
        ],
        "legal": [
            "What are the NDA key terms?",
            "What is the data retention policy?",
        ],
        "general": [
            "What are the office hours?",
            "Are we GDPR compliant?",
        ],
    }
    if department_id and department_id in samples:
        return {"examples": samples[department_id]}
    return {"examples": samples.get("general", [])}
