from __future__ import annotations

from dataclasses import dataclass, field


SYNONYMS: dict[str, list[str]] = {
    "deploy": ["deployment", "release", "ship", "push to prod"],
    "rollback": ["revert", "undo", "roll back"],
    "salary": ["pay", "wages", "compensation", "earnings"],
    "revenue": ["income", "sales figures", "top line"],
    "leave": ["vacation", "time off", "pto", "absence"],
    "alert": ["warning", "notification", "alarm"],
    "login": ["sign in", "sign-in", "authentication", "logon"],
    "compliance": ["regulatory", "regulation", "gdpr", "hipaa"],
}


@dataclass
class SiloProfile:
    name: str
    source_types: list[str]
    departments: list[str]
    triggers: list[str]
    weight: float = 1.0


SILO_REGISTRY: list[SiloProfile] = [
    SiloProfile(
        name="security_logs",
        source_types=["json"],
        departments=["security", "public"],
        triggers=["audit", "login", "alert", "security", "failed", "intrusion", "mfa", "brute", "vpn", "breach"],
        weight=1.2,
    ),
    SiloProfile(
        name="financial_data",
        source_types=["csv"],
        departments=["finance", "public"],
        triggers=["revenue", "sales", "budget", "q1", "q2", "q3", "q4", "quarter", "growth", "region", "units"],
        weight=1.1,
    ),
    SiloProfile(
        name="hr_records",
        source_types=["document", "csv"],
        departments=["hr", "public"],
        triggers=["salary", "employee", "leave", "maternity", "paternity", "hr", "policy", "sick", "annual", "hire", "termination", "benefits", "payroll", "vacation"],
        weight=1.2,
    ),
    SiloProfile(
        name="engineering_docs",
        source_types=["document", "sql"],
        departments=["engineering", "public"],
        triggers=["deploy", "rollback", "incident", "kubernetes", "on-call", "engineering", "kubectl", "canary", "staging", "microservice", "architecture", "postmortem", "outage", "slo"],
        weight=1.0,
    ),
    SiloProfile(
        name="compliance_docs",
        source_types=["document", "metadata"],
        departments=["public"],
        triggers=["compliance", "gdpr", "audit", "regulatory", "encryption", "retention", "soc2", "disposal", "classification"],
        weight=0.9,
    ),
    SiloProfile(
        name="operations_docs",
        source_types=["document", "csv", "json"],
        departments=["operations", "public"],
        triggers=["inventory", "hardware", "laptop", "office", "facilities", "continuity", "disaster", "backup", "rto", "vendor", "license"],
        weight=0.9,
    ),
    SiloProfile(
        name="legal_docs",
        source_types=["document"],
        departments=["legal", "public"],
        triggers=["nda", "contract", "legal", "arbitration", "confidential", "governing law", "intellectual property"],
        weight=0.9,
    ),
]


@dataclass
class RouteDecision:
    matched_silos: list[str]
    source_types: list[str]
    departments_hint: list[str]
    reasoning: str
    scores: dict[str, float] = field(default_factory=dict)


def _expand_query(query: str) -> str:
    expanded = query.lower()
    for canonical, syns in SYNONYMS.items():
        for syn in syns:
            if syn in expanded:
                expanded += f" {canonical}"
                break
    return expanded


def route_query(query: str) -> RouteDecision:
    expanded = _expand_query(query)
    scores: dict[str, float] = {}
    
    for silo in SILO_REGISTRY:
        score = 0.0
        for trigger in silo.triggers:
            if trigger in expanded:
                score += 1.0
        
        # Boost for exact matches on multi-word triggers
        for trigger in silo.triggers:
            if f" {trigger} " in f" {expanded} ":
                score += 0.5
                
        scores[silo.name] = score * silo.weight

    # Filter out silos with no matches
    active_silos = {name: s for name, s in scores.items() if s > 0}
    
    if not active_silos:
        # Default to public documents if no triggers match
        return RouteDecision(
            matched_silos=["compliance_docs"],
            source_types=["document"],
            departments_hint=["public"],
            reasoning="No specific domain triggers found. Routing to public compliance records by default.",
            scores=scores
        )

    # Sort and pick top matches
    sorted_silos = sorted(active_silos.items(), key=lambda x: x[1], reverse=True)
    top_silos = [s[0] for s in sorted_silos[:2]] # Take top 2 most relevant silos
    
    source_types = []
    departments = []
    reasoning_parts = []
    
    for silo_name in top_silos:
        silo = next(s for s in SILO_REGISTRY if s.name == silo_name)
        source_types.extend(silo.source_types)
        departments.extend(silo.departments)
        reasoning_parts.append(f"Matched {silo_name} (score: {scores[silo_name]:.1f})")

    return RouteDecision(
        matched_silos=top_silos,
        source_types=list(set(source_types)),
        departments_hint=list(set(departments)),
        reasoning="; ".join(reasoning_parts),
        scores=scores
    )
