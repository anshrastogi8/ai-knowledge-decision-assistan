import io
import re
from collections import Counter
from typing import List, Dict
from pypdf import PdfReader
from backend.database import get_db

MAX_DOCS_PER_ORG = 10
MAX_PAGES_PER_PDF = 20
MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB

STOPWORDS = {
    "what", "is", "the", "a", "an", "of", "to", "in", "for", "on", "do",
    "does", "how", "many", "much", "are", "am", "my", "and", "or",
    "with", "if", "can", "be", "it", "this", "that", "have", "has",
    "annual", "policy", "rules", "rule"
}

def _tokenize(text: str) -> List[str]:
    tokens = []
    for t in re.findall(r"[a-z0-9]+", text.lower()):
        if len(t) <= 1 or t in STOPWORDS:
            continue
        tokens.append(t)
        if len(t) > 4 and t.endswith("s"):
            tokens.append(t[:-1])
    return tokens

def process_and_store_pdf(org_id: int, filename: str, file_bytes: bytes) -> dict:
    if not filename or not filename.lower().endswith(".pdf"):
        raise ValueError("Only PDF files are supported.")
    if len(file_bytes) == 0:
        raise ValueError("Uploaded PDF file is empty.")
    if len(file_bytes) > MAX_FILE_SIZE_BYTES:
        raise ValueError("File exceeds maximum allowed size of 10 MB.")

    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) AS cnt FROM documents WHERE org_id = ?", (org_id,))
    if cur.fetchone()["cnt"] >= MAX_DOCS_PER_ORG:
        conn.close()
        raise ValueError(f"Maximum limit of {MAX_DOCS_PER_ORG} PDF documents per organization reached.")

    try:
        reader = PdfReader(io.BytesIO(file_bytes))
    except Exception as e:
        conn.close()
        raise ValueError(f"Invalid or corrupted PDF file: {str(e)}")

    page_count = len(reader.pages)
    if page_count == 0:
        conn.close()
        raise ValueError("PDF contains 0 pages.")
    if page_count > MAX_PAGES_PER_PDF:
        conn.close()
        raise ValueError(f"PDF has {page_count} pages, exceeding the limit of {MAX_PAGES_PER_PDF} pages.")

    extracted_pages = []
    for idx, page in enumerate(reader.pages):
        text = (page.extract_text() or "").strip()
        if text:
            words = text.split()
            chunk_size = 130
            overlap = 30
            if len(words) <= chunk_size:
                extracted_pages.append((idx + 1, text))
            else:
                for start in range(0, len(words), chunk_size - overlap):
                    extracted_pages.append((idx + 1, " ".join(words[start:start + chunk_size])))

    if not extracted_pages:
        conn.close()
        raise ValueError("No readable text could be extracted from this PDF.")

    cur.execute(
        "INSERT INTO documents (org_id, filename, file_size, page_count) VALUES (?, ?, ?, ?)",
        (org_id, filename, len(file_bytes), page_count),
    )
    doc_id = cur.lastrowid

    for page_num, content in extracted_pages:
        cur.execute(
            "INSERT INTO chunks (org_id, doc_id, filename, page_num, content) VALUES (?, ?, ?, ?, ?)",
            (org_id, doc_id, filename, page_num, content),
        )

    conn.commit()
    conn.close()
    return {
        "id": doc_id,
        "filename": filename,
        "page_count": page_count,
        "chunks_indexed": len(extracted_pages),
    }

def retrieve_relevant_chunks(org_id: int, query: str, top_k: int = 4) -> List[Dict]:
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id, filename, page_num, content FROM chunks WHERE org_id = ?", (org_id,))
    rows = cur.fetchall()
    conn.close()

    if not rows:
        return []

    doc_tokens = [_tokenize(r["content"]) for r in rows]
    q_tokens = _tokenize(query)
    if not q_tokens:
        return []

    q_set = set(q_tokens)
    scored = []
    for i, toks in enumerate(doc_tokens):
        matched_terms = q_set.intersection(toks)
        if not matched_terms:
            continue
        tf = Counter(toks)
        score = sum(min(tf[term], 3) for term in matched_terms) / max(len(q_set), 1)
        if score > 0:
            scored.append((score, rows[i]))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [
        {
            "filename": r["filename"],
            "page_num": r["page_num"],
            "content": r["content"],
            "score": round(float(sc), 3),
            "citation": f"{r['filename']} - Page {r['page_num']}",
        }
        for sc, r in scored[:top_k]
    ]
