from __future__ import annotations

import re
from typing import Any


PII_SCRUB_RULES = [
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[SSN-REDACTED]"),
    (re.compile(r"\bssn[_\s:]*\d{4}\b", re.IGNORECASE), "[SSN-REDACTED]"),
    (re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}\b"), "[CC-REDACTED]"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b"), "[EMAIL-REDACTED]"),
]

DEPT_VOCABULARY = {
    "hr": {"salary", "salaries", "compensation", "payroll", "ssn", "termination", "hire"},
    "finance": {"revenue", "profit", "loss", "budget", "forecast", "margin"},
    "security": {"breach", "intrusion", "vulnerability", "exploit", "malware"},
    "engineering": {"deploy", "rollback", "kubectl", "kubernetes", "pipeline", "staging"},
}


def compute_faithfulness(answer: str, chunks: list[dict[str, Any]]) -> float:
    if not answer or not chunks:
        return 0.0

    answer_tokens = set(re.findall(r"[a-z0-9]+", answer.lower()))
    stopwords = {
        "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
        "have", "has", "had", "do", "does", "did", "will", "would", "could",
        "should", "may", "might", "shall", "can", "need", "dare", "ought",
        "used", "to", "of", "in", "for", "on", "with", "at", "by", "from",
        "as", "into", "through", "during", "before", "after", "above", "below",
        "between", "out", "off", "over", "under", "again", "further", "then",
        "once", "here", "there", "when", "where", "why", "how", "all", "both",
        "each", "few", "more", "most", "other", "some", "such", "no", "nor",
        "not", "only", "own", "same", "so", "than", "too", "very", "just",
        "because", "but", "and", "or", "if", "while", "that", "this", "it",
    }
    meaningful = answer_tokens - stopwords
    if not meaningful:
        return 1.0

    context_pool = set()
    for c in chunks:
        context_pool.update(re.findall(r"[a-z0-9]+", c["text"].lower()))

    grounded = meaningful & context_pool
    return len(grounded) / len(meaningful)


def scrub_pii(text: str) -> tuple[str, int]:
    scrub_count = 0
    for pattern, replacement in PII_SCRUB_RULES:
        matches = pattern.findall(text)
        scrub_count += len(matches)
        text = pattern.sub(replacement, text)
    return text, scrub_count


def detect_dept_leakage(answer: str, allowed_departments: list[str]) -> list[str]:
    answer_lower = answer.lower()
    allowed_set = set(allowed_departments)
    leaked = []
    for dept, terms in DEPT_VOCABULARY.items():
        if dept in allowed_set or dept == "public":
            continue
        hits = [t for t in terms if t in answer_lower]
        if len(hits) >= 2:
            leaked.append(dept)
    return leaked


def validate_answer_length(answer: str, max_length: int = 2000) -> str:
    if len(answer) <= max_length:
        return answer
    truncated = answer[:max_length]
    last_period = truncated.rfind(".")
    if last_period > max_length * 0.6:
        return truncated[:last_period + 1] + " [Response truncated for brevity]"
    return truncated + "... [Response truncated for brevity]"


class GuardrailResult:
    __slots__ = ("answer", "faithfulness", "pii_scrubbed", "dept_leaks", "passed")

    def __init__(self, answer: str, faithfulness: float, pii_scrubbed: int, dept_leaks: list[str]):
        self.answer = answer
        self.faithfulness = faithfulness
        self.pii_scrubbed = pii_scrubbed
        self.dept_leaks = dept_leaks
        self.passed = faithfulness >= 0.12 and not dept_leaks

    def to_dict(self) -> dict[str, Any]:
        return {
            "faithfulness_score": round(self.faithfulness, 3),
            "pii_items_scrubbed": self.pii_scrubbed,
            "department_leakage": self.dept_leaks,
            "guardrail_passed": self.passed,
        }


def run_guardrails(
    answer: str,
    chunks: list[dict[str, Any]],
    allowed_departments: list[str],
    max_length: int = 2000,
    scrub_pii_flag: bool = True,
    check_leakage: bool = True,
) -> GuardrailResult:
    answer = validate_answer_length(answer, max_length)

    pii_count = 0
    if scrub_pii_flag:
        answer, pii_count = scrub_pii(answer)

    faithfulness = compute_faithfulness(answer, chunks)

    leaks: list[str] = []
    if check_leakage:
        leaks = detect_dept_leakage(answer, allowed_departments)

    if leaks:
        answer = (
            "The generated response was blocked because it referenced restricted departments "
            f"({', '.join(leaks)}). Please refine your query."
        )

    if faithfulness < 0.12 and chunks:
        answer = (
            "The system could not produce a sufficiently grounded answer. "
            "The retrieved context did not align well with the generated response. "
            "Please try rephrasing your question."
        )

    return GuardrailResult(answer, faithfulness, pii_count, leaks)
