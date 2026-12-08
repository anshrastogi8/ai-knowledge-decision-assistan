import os
from fastapi import FastAPI, HTTPException, Depends, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

from backend.database import init_db, get_db
from backend.auth import (
    hash_password,
    verify_password,
    generate_assistant_token,
    create_access_token,
    get_current_org_id,
)
from backend.knowledge_base import process_and_store_pdf, retrieve_relevant_chunks
from backend.ai_pipeline import run_question_pipeline

app = FastAPI(title="AI Knowledge & Decision Assistant MVP")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.on_event("startup")
def startup():
    init_db()

class RegisterRequest(BaseModel):
    name: str
    email: str
    password: str

class LoginRequest(BaseModel):
    email: str
    password: str

class AskRequest(BaseModel):
    assistant_token: str
    question: str

@app.post("/api/auth/register")
def register(req: RegisterRequest):
    if not req.name.strip() or not req.email.strip() or len(req.password) < 4:
        raise HTTPException(status_code=400, detail="Name, valid email, and 4+ char password required.")
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id FROM organizations WHERE email = ?", (req.email.lower().strip(),))
    if cur.fetchone():
        conn.close()
        raise HTTPException(status_code=400, detail="Email already registered.")
    tok = generate_assistant_token()
    cur.execute(
        "INSERT INTO organizations (name, email, password_hash, assistant_token) VALUES (?, ?, ?, ?)",
        (req.name.strip(), req.email.lower().strip(), hash_password(req.password), tok),
    )
    org_id = cur.lastrowid
    conn.commit()
    conn.close()
    return {"access_token": create_access_token(org_id, req.email), "org_name": req.name}

@app.post("/api/auth/login")
def login(req: LoginRequest):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id, name, password_hash FROM organizations WHERE email = ?", (req.email.lower().strip(),))
    org = cur.fetchone()
    conn.close()
    if not org or not verify_password(req.password, org["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid credentials.")
    return {"access_token": create_access_token(org["id"], req.email), "org_name": org["name"]}

@app.get("/api/org/dashboard")
def dashboard(org_id: int = Depends(get_current_org_id)):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id, name, email, assistant_token FROM organizations WHERE id = ?", (org_id,))
    row = cur.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Organization not found.")
    org = dict(row)
    cur.execute("SELECT id, filename, file_size, page_count, uploaded_at FROM documents WHERE org_id = ? ORDER BY id DESC", (org_id,))
    docs = [dict(r) for r in cur.fetchall()]
    cur.execute("SELECT COUNT(*) AS total, SUM(answered) AS answered FROM query_logs WHERE org_id = ?", (org_id,))
    st = cur.fetchone()
    conn.close()
    total = st["total"] or 0
    ans = st["answered"] or 0
    return {
        "organization": org,
        "documents": docs,
        "limits": {"max_docs": 10, "max_pages": 20, "max_size_mb": 10},
        "usage": {"total_questions": total, "answered": ans, "unanswered": total - ans},
    }

@app.post("/api/org/regenerate-token")
def regen(org_id: int = Depends(get_current_org_id)):
    tok = generate_assistant_token()
    conn = get_db()
    cur = conn.cursor()
    cur.execute("UPDATE organizations SET assistant_token = ? WHERE id = ?", (tok, org_id))
    conn.commit()
    conn.close()
    return {"assistant_token": tok}

@app.post("/api/kb/upload")
async def upload_pdf(file: UploadFile = File(...), org_id: int = Depends(get_current_org_id)):
    try:
        return process_and_store_pdf(org_id, file.filename or "upload.pdf", await file.read())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.delete("/api/kb/documents/{doc_id}")
def delete_doc(doc_id: int, org_id: int = Depends(get_current_org_id)):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("DELETE FROM chunks WHERE doc_id = ? AND org_id = ?", (doc_id, org_id))
    cur.execute("DELETE FROM documents WHERE id = ? AND org_id = ?", (doc_id, org_id))
    conn.commit()
    conn.close()
    return {"status": "deleted"}

@app.get("/api/assistant/info/{token}")
def assistant_info(token: str):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT name FROM organizations WHERE assistant_token = ?", (token,))
    org = cur.fetchone()
    conn.close()
    if not org:
        raise HTTPException(status_code=404, detail="Invalid token")
    return {"org_name": org["name"]}

@app.post("/api/ask")
async def ask(req: AskRequest):
    if not req.question or not req.question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty.")
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id, name FROM organizations WHERE assistant_token = ?", (req.assistant_token.strip(),))
    org = cur.fetchone()
    if not org:
        conn.close()
        raise HTTPException(status_code=401, detail="Invalid assistant token.")
    chunks = retrieve_relevant_chunks(org["id"], req.question.strip())
    res = await run_question_pipeline(req.question.strip(), chunks)
    cur.execute(
        "INSERT INTO query_logs (org_id, question, answered, decision_summary) VALUES (?, ?, ?, ?)",
        (org["id"], req.question.strip(), 1 if res["answered"] else 0, str(res["pipeline_trace"].get("decisions"))),
    )
    conn.commit()
    conn.close()
    return {
        "organization": org["name"],
        "answer": res["answer"],
        "references": res["references"],
        "pipeline_trace": res["pipeline_trace"],
    }

FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "..", "frontend")
app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")

@app.get("/")
def index():
    return FileResponse(os.path.join(FRONTEND_DIR, "index.html"))

@app.get("/chat")
def chat():
    return FileResponse(os.path.join(FRONTEND_DIR, "chat.html"))

@app.get("/external-demo")
def ext_demo():
    return FileResponse(os.path.join(FRONTEND_DIR, "external_site.html"))
