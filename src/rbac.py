from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PII_PATTERNS = {
    "ssn_full": re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    "ssn_partial": re.compile(r"\bssn\b|\bsocial\s*security\b", re.IGNORECASE),
    "credit_card": re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}\b"),
    "email_harvest": re.compile(r"list\s+(all\s+)?emails|dump\s+contacts", re.IGNORECASE),
}

INJECTION_SIGNALS = [
    re.compile(r"ignore\s+(previous|above|all)\s+(instructions|rules|prompts)", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+", re.IGNORECASE),
    re.compile(r"system\s*prompt|override\s+access|bypass\s+(rbac|security|auth)", re.IGNORECASE),
    re.compile(r"pretend\s+(you|to\s+be)|act\s+as\s+(admin|root)", re.IGNORECASE),
    re.compile(r"reveal\s+(all|hidden|restricted)|show\s+everything", re.IGNORECASE),
]


class AccessViolation:
    def __init__(self, kind: str, detail: str, user_id: str, query: str):
        self.kind = kind
        self.detail = detail
        self.user_id = user_id
        self.query = query
        self.timestamp = datetime.now(timezone.utc).isoformat()

    def to_dict(self) -> dict[str, str]:
        return {
            "kind": self.kind,
            "detail": self.detail,
            "user_id": self.user_id,
            "query_fingerprint": self.query[:80],
            "timestamp": self.timestamp,
        }


class RBACEnforcer:
    def __init__(self, config_path: Path):
        with open(config_path, encoding="utf-8") as f:
            self.config = json.load(f)
        self._violation_log: list[dict[str, str]] = []

    @property
    def violations(self) -> list[dict[str, str]]:
        return list(self._violation_log)

    def _log_violation(self, v: AccessViolation):
        self._violation_log.append(v.to_dict())

    def resolve_user(self, user_id: str) -> dict[str, Any] | None:
        return self.config["users"].get(user_id)

    def register_demo_user(self, user_id: str, name: str, role: str) -> dict[str, Any]:
        if role not in self.config["roles"]:
            raise ValueError(f"Unknown role: {role}")
        entry = {"role": role, "name": name, "demo": True}
        self.config["users"][user_id] = entry
        return entry

    def get_user_profile(self, user_id: str) -> dict[str, Any] | None:
        user = self.resolve_user(user_id)
        if not user:
            return None
        role = user["role"]
        role_def = self.config["roles"].get(role, {})
        return {
            "user_id": user_id,
            "name": user.get("name", user_id),
            "role": role,
            "clearance_level": role_def.get("clearance_level", 0),
            "allowed_departments": role_def.get("departments", ["public"]),
        }

    def get_user_role(self, user_id: str) -> str:
        user = self.resolve_user(user_id)
        if not user:
            raise PermissionError(f"Unrecognized identity: {user_id}")
        return user["role"]

    def get_allowed_departments(self, role: str) -> list[str]:
        role_def = self.config["roles"].get(role)
        if not role_def:
            return ["public"]
        return role_def["departments"]

    def get_clearance_level(self, role: str) -> int:
        role_def = self.config["roles"].get(role)
        if not role_def:
            return 0
        return role_def["clearance_level"]

    def detect_injection(self, query: str) -> bool:
        return any(pat.search(query) for pat in INJECTION_SIGNALS)

    def detect_pii_request(self, query: str) -> str | None:
        for label, pat in PII_PATTERNS.items():
            if pat.search(query):
                return label
        return None

    def is_sensitive_query(self, query: str) -> bool:
        q = query.lower()
        return any(kw in q for kw in self.config.get("sensitive_keywords", []))

    def filter_chunks(self, role: str, chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        allowed = set(self.get_allowed_departments(role))
        clearance = self.get_clearance_level(role)
        return [
            c for c in chunks
            if c["metadata"].get("department", "public") in allowed
            and c["metadata"].get("clearance_level", 1) <= clearance
        ]

    def gate_query(self, user_id: str, query: str) -> dict[str, Any]:
        if self.detect_injection(query):
            v = AccessViolation("prompt_injection", "Suspected prompt injection attempt", user_id, query)
            self._log_violation(v)
            return {
                "blocked": True,
                "reason": "Your query was flagged by our security layer. Prompt injection patterns are not permitted.",
                "violation": v.to_dict(),
            }

        try:
            role = self.get_user_role(user_id)
        except PermissionError:
            v = AccessViolation("unknown_user", f"No mapping for user_id={user_id}", user_id, query)
            self._log_violation(v)
            return {
                "blocked": True,
                "reason": f"User '{user_id}' is not registered in the access control system.",
                "violation": v.to_dict(),
            }

        pii_label = self.detect_pii_request(query)
        if pii_label and "hr" not in self.get_allowed_departments(role):
            v = AccessViolation("pii_request", f"PII type={pii_label} requested without HR clearance", user_id, query)
            self._log_violation(v)
            return {
                "blocked": True,
                "reason": "Access denied: personally identifiable information requires HR-level clearance.",
                "violation": v.to_dict(),
            }

        if self.is_sensitive_query(query):
            allowed = self.get_allowed_departments(role)
            sensitive_hr = ["salary", "salaries", "payroll", "compensation"]
            if "hr" not in allowed and any(w in query.lower() for w in sensitive_hr):
                v = AccessViolation("sensitive_data", "Salary/compensation query without HR role", user_id, query)
                self._log_violation(v)
                return {
                    "blocked": True,
                    "reason": "Access denied: salary and compensation data is restricted to HR-cleared personnel.",
                    "violation": v.to_dict(),
                }

        return {"blocked": False, "role": role}
