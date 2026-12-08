import asyncio
from backend.database import get_db
from backend.knowledge_base import retrieve_relevant_chunks
from backend.ai_pipeline import run_question_pipeline

async def main():
    conn = get_db()
    orgs = conn.execute("SELECT id, name FROM organizations").fetchall()
    chunks_count = conn.execute("SELECT org_id, COUNT(*) AS cnt FROM chunks GROUP BY org_id").fetchall()
    conn.close()

    print("Orgs:", [dict(o) for o in orgs])
    print("Chunks per org:", [dict(c) for c in chunks_count])

    apex = [o for o in orgs if "Apex" in o["name"]][0]

    c1 = retrieve_relevant_chunks(apex["id"], "What is the annual PTO policy?")
    r1 = await run_question_pipeline("What is the annual PTO policy?", c1)
    print("Test 1 (cross-tenant PTO -> Apex) answered:", r1["answered"])
    assert r1["answered"] is False, f"Cross-tenant leak detected! Got: {r1}"

    q2 = "I am in year 3 with gpa 3.8 and no sports scholarship, am I eligible?"
    c2 = retrieve_relevant_chunks(apex["id"], q2)
    print("Test 2 retrieved chunks:", len(c2))
    r2 = await run_question_pipeline(q2, c2)
    print("Test 2 result:", r2)
    assert r2["answered"] is True, f"Expected answered=True, got: {r2}"

    print("PASS: Multi-tenant isolation & System 1 decision test succeeded!")

if __name__ == "__main__":
    asyncio.run(main())
