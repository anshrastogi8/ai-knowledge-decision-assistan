import os
import re
import json
import asyncio
import httpx
from typing import List, Dict, Any

LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")

async def understand_and_decompose(question: str, context_snippets: str) -> Dict[str, Any]:
    if LLM_API_KEY:
        prompt = (
            "Analyze the user question and return ONLY JSON with keys: "
            "question_type, requires_structured_decision, extracted_entities, sub_conditions.\n"
            f"Context:\n{context_snippets[:2200]}\nQuestion: {question}"
        )
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    f"{LLM_BASE_URL}/chat/completions",
                    headers={"Authorization": f"Bearer {LLM_API_KEY}"},
                    json={
                        "model": LLM_MODEL,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.0,
                        "response_format": {"type": "json_object"},
                    },
                )
                if resp.status_code == 200:
                    return json.loads(resp.json()["choices"][0]["message"]["content"])
        except Exception:
            pass

    q_lower = question.lower()
    entities: Dict[str, Any] = {}

    if m := re.search(r"gpa\s*(?:of|is|=|:)?\s*(\d+\.\d+|\d+)", q_lower):
        entities["gpa"] = float(m.group(1))
    if m := re.search(r"(?:year|semester)\s*(\d+)|(\d+)(?:st|nd|rd|th)\s*year", q_lower):
        entities["year"] = int(m.group(1) or m.group(2))
    if m := re.search(r"\$(\d+(?:\.\d+)?)", q_lower):
        entities["amount"] = float(m.group(1))
    if m := re.search(r"(\d+)\s*(?:months|month)", q_lower):
        entities["tenure_months"] = int(m.group(1))
    if "sports scholarship" in q_lower:
        entities["has_sports_scholarship"] = not (
            "no sports" in q_lower
            or "without sports" in q_lower
            or "don't have" in q_lower
            or "do not have" in q_lower
        )

    triggers = ["eligible", "qualify", "can i", "am i", "approved", "allowed", "tier", "category"]
    requires_decision = any(t in q_lower for t in triggers) or bool(entities)
    if "compare" in q_lower or "vs" in q_lower or "difference" in q_lower:
        q_type = "COMPARISON"
    elif requires_decision:
        q_type = "ELIGIBILITY_DECISION"
    elif "policy" in q_lower or "rule" in q_lower:
        q_type = "POLICY_CHECK"
    else:
        q_type = "DIRECT_INFO"

    return {
        "question_type": q_type,
        "requires_structured_decision": requires_decision,
        "extracted_entities": entities,
        "sub_conditions": ["Evaluate policy thresholds", "Check exclusions"] if requires_decision else [],
    }

async def system1_classification_model(question: str, context: str) -> Dict[str, Any]:
    await asyncio.sleep(0.01)
    txt = (question + " " + context).lower()
    if "scholarship" in txt or "gpa" in txt or "tuition" in txt:
        cat = "ACADEMIC_FINANCIAL_AID"
    elif "remote" in txt or "pto" in txt or "expense" in txt or "leave" in txt:
        cat = "HR_OPERATIONS_POLICY"
    else:
        cat = "GENERAL_KNOWLEDGE"
    return {"model": "System1-PolicyClassifier", "decision_type": "CHOICE", "policy_category": cat}

async def system1_boolean_eligibility_model(entities: Dict[str, Any], context: str) -> Dict[str, Any]:
    await asyncio.sleep(0.01)
    ctx = context.lower()
    checks = []
    eligible = True

    if "gpa" in entities:
        req = 3.5
        if m := re.search(r"minimum gpa of (\d+\.\d+)", ctx):
            req = float(m.group(1))
        ok = entities["gpa"] >= req
        checks.append({"rule": f"GPA >= {req}", "input": entities["gpa"], "passed": ok})
        eligible = eligible and ok

    if "year" in entities:
        ok = entities["year"] >= 2
        checks.append({"rule": "Academic Year >= 2", "input": entities["year"], "passed": ok})
        eligible = eligible and ok

    if "has_sports_scholarship" in entities and "cannot hold an existing sports scholarship" in ctx:
        ok = not entities["has_sports_scholarship"]
        checks.append({"rule": "No conflicting sports scholarship", "input": entities["has_sports_scholarship"], "passed": ok})
        eligible = eligible and ok

    if "tenure_months" in entities and "6 months" in ctx:
        ok = entities["tenure_months"] >= 6
        checks.append({"rule": "Tenure >= 6 months", "input": entities["tenure_months"], "passed": ok})
        eligible = eligible and ok

    if "amount" in entities and "$150" in ctx:
        ok = entities["amount"] <= 150.0
        checks.append({"rule": "Expense <= $150", "input": entities["amount"], "passed": ok})
        eligible = eligible and ok

    return {
        "model": "System1-BooleanRuleEngine",
        "decision_type": "BOOLEAN",
        "evaluated": bool(checks),
        "is_eligible": eligible if checks else None,
        "condition_breakdown": checks,
    }

async def system1_confidence_scoring_model(chunks: List[Dict], boolean_res: Dict[str, Any]) -> Dict[str, Any]:
    await asyncio.sleep(0.01)
    if not chunks:
        return {"model": "System1-SupportScorer", "decision_type": "SCORE", "support_score": 0.0, "confidence_band": "LOW"}
    score = min(1.0, round(chunks[0]["score"] * 1.4, 2))
    if boolean_res.get("evaluated"):
        score = min(1.0, round(score * 0.6 + 0.4, 2))
    band = "HIGH" if score >= 0.65 else ("MEDIUM" if score >= 0.35 else "LOW")
    return {"model": "System1-SupportScorer", "decision_type": "SCORE", "support_score": score, "confidence_band": band}

async def synthesize_grounded_answer(
    question: str,
    chunks: List[Dict],
    decomposition: Dict[str, Any],
    decisions: Dict[str, Any],
) -> str:
    citations = list(dict.fromkeys([c["citation"] for c in chunks]))
    context_text = "\n\n".join([f"[{c['citation']}]\n{c['content']}" for c in chunks])

    if LLM_API_KEY:
        prompt = (
            "Answer strictly from the retrieved documents and System 1 decision results below. "
            "Do not invent facts. Include inline citations like File.pdf - Page 1.\n\n"
            f"Documents:\n{context_text}\n\n"
            f"Decisions:\n{json.dumps(decisions, indent=2)}\n\n"
            f"Question: {question}"
        )
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    f"{LLM_BASE_URL}/chat/completions",
                    headers={"Authorization": f"Bearer {LLM_API_KEY}"},
                    json={
                        "model": LLM_MODEL,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.1,
                    },
                )
                if resp.status_code == 200:
                    return resp.json()["choices"][0]["message"]["content"].strip()
        except Exception:
            pass

    lines = []
    b = decisions.get("boolean_decision", {})
    if b.get("evaluated"):
        verdict = "ELIGIBLE / APPROVED" if b["is_eligible"] else "NOT ELIGIBLE / REJECTED"
        lines.append(f"**Decision:** {verdict} (Category: {decisions['choice_decision']['policy_category']})")
        for chk in b["condition_breakdown"]:
            status = "PASS" if chk["passed"] else "FAIL"
            lines.append(f"- [{status}] {chk['rule']} (Input: {chk['input']})")
    for c in chunks[:2]:
        lines.append(f"- {c['content']} ({c['citation']})")
    lines.append(f"Sources: {', '.join(citations)}")
    return "\n".join(lines)

async def run_question_pipeline(question: str, chunks: List[Dict]) -> Dict[str, Any]:
    if not chunks:
        return {
            "answered": False,
            "answer": "I could not find relevant information in this organization's knowledge base to answer your question.",
            "references": [],
            "pipeline_trace": {"retrieval_count": 0, "decisions": None},
        }

    ctx = "\n".join([c["content"] for c in chunks])
    decomp = await understand_and_decompose(question, ctx)
    choice_res, bool_res = await asyncio.gather(
        system1_classification_model(question, ctx),
        system1_boolean_eligibility_model(decomp.get("extracted_entities", {}), ctx),
    )
    score_res = await system1_confidence_scoring_model(chunks, bool_res)
    decisions = {
        "question_type": decomp.get("question_type"),
        "choice_decision": choice_res,
        "boolean_decision": bool_res,
        "score_decision": score_res,
    }
    ans = await synthesize_grounded_answer(question, chunks, decomp, decisions)
    refs = list(dict.fromkeys([c["citation"] for c in chunks]))
    return {
        "answered": True,
        "answer": ans,
        "references": refs,
        "pipeline_trace": {"decomposition": decomp, "decisions": decisions},
    }
