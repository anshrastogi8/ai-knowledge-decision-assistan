from backend.database import init_db, get_db
from backend.auth import hash_password, generate_assistant_token
from backend.knowledge_base import process_and_store_pdf

def make_pdf(pages):
    try:
        from fpdf import FPDF
        pdf = FPDF()
        pdf.set_auto_page_break(auto=True, margin=15)
        for p in pages:
            pdf.add_page()
            pdf.set_font("Helvetica", size=12)
            pdf.multi_cell(0, 8, p)
        return bytes(pdf.output())
    except Exception:
        objs = []
        kids = []
        nid = 4
        streams = []
        for p in pages:
            pid, cid = nid, nid + 1
            nid += 2
            kids.append(f"{pid} 0 R")
            safe = p.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")[:300]
            cmd = f"BT /F1 12 Tf 1 0 0 1 50 740 Tm ({safe}) Tj ET".encode("latin-1", "replace")
            streams.append((cid, f"<< /Length {len(cmd)} >>\nstream\n".encode("latin-1") + cmd + b"\nendstream"))
            objs.append((pid, f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {cid} 0 R >>".encode("latin-1")))
        all_o = [(1, b"<< /Type /Catalog /Pages 2 0 R >>"), (2, f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode("latin-1")), (3, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")] + objs + streams
        out = bytearray(b"%PDF-1.4\n")
        offs = {}
        for oid, body in all_o:
            offs[oid] = len(out)
            out.extend(f"{oid} 0 obj\n".encode("latin-1") + body + b"\nendobj\n")
        xp = len(out)
        mx = max(o for o, _ in all_o)
        out.extend(f"xref\n0 {mx + 1}\n0000000000 65535 f \n".encode("latin-1"))
        for i in range(1, mx + 1):
            out.extend(f"{offs.get(i, 0):010d} 00000 n \n".encode("latin-1"))
        out.extend(f"trailer\n<< /Size {mx + 1} /Root 1 0 R >>\nstartxref\n{xp}\n%%EOF\n".encode("latin-1"))
        return bytes(out)

def seed():
    init_db()
    conn = get_db()
    cur = conn.cursor()
    for tbl in ["chunks", "documents", "query_logs", "organizations"]:
        cur.execute(f"DELETE FROM {tbl}")
    tok_a = generate_assistant_token()
    tok_b = generate_assistant_token()
    cur.execute("INSERT INTO organizations (name, email, password_hash, assistant_token) VALUES (?, ?, ?, ?)", ("Apex University", "admin@apexuni.edu", hash_password("pass123"), tok_a))
    org_a = cur.lastrowid
    cur.execute("INSERT INTO organizations (name, email, password_hash, assistant_token) VALUES (?, ?, ?, ?)", ("NovaTech Corp", "hr@novatech.io", hash_password("pass123"), tok_b))
    org_b = cur.lastrowid
    conn.commit()
    conn.close()

    process_and_store_pdf(org_a, "Scholarship_Rules.pdf", make_pdf([
        "Academic Merit Scholarship Rules: Requires minimum GPA of 3.5, Year 2 or higher, and student cannot hold an existing sports scholarship.",
        "Annual award amount is $5,000 subject to maintaining good academic standing."
    ]))
    process_and_store_pdf(org_b, "Remote_Work_Policy.pdf", make_pdf([
        "Remote Work Policy: Requires at least 6 months tenure. Equipment stipends up to $150 are auto-approved. Annual PTO is 20 days."
    ]))
    print("Seed complete!")
    print("Org A (Apex University):", "admin@apexuni.edu / pass123", "Token:", tok_a)
    print("Org B (NovaTech Corp):  ", "hr@novatech.io / pass123", "Token:", tok_b)

if __name__ == "__main__":
    seed()
