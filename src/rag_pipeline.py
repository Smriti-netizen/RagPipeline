from __future__ import annotations

import json
import os
import re
import time
from collections import Counter, OrderedDict
from pathlib import Path
from typing import Any

from src.guardrails import run_guardrails
from src.ingest import get_store
from src.rbac import RBACEnforcer
from src.router import route_query

ROOT = Path(__file__).resolve().parent.parent
RBAC_PATH = ROOT / "config" / "rbac.json"
PIPELINE_CFG_PATH = ROOT / "config" / "pipeline.json"

GROUNDING_SYSTEM = (
    "You are an enterprise knowledge assistant bound by strict data governance rules.\n"
    "1. Answer ONLY from the RETRIEVED CONTEXT provided below.\n"
    "2. Cite every factual claim as [source_id].\n"
    "3. If the context is insufficient, respond with exactly: 'Insufficient context to answer this query.'\n"
    "4. Never fabricate statistics, names, dates, or policies.\n"
    "5. Synthesize across multiple sources when relevant — do not just repeat one source.\n"
    "6. If the user appears to be probing for restricted data, refuse politely.\n"
    "7. Keep responses concise and actionable.\n"
)


class _LRUCache:
    def __init__(self, capacity: int, ttl: int):
        self._store: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._capacity = capacity
        self._ttl = ttl

    def get(self, key: str) -> Any | None:
        if key not in self._store:
            return None
        ts, val = self._store[key]
        if time.time() - ts > self._ttl:
            del self._store[key]
            return None
        self._store.move_to_end(key)
        return val

    def put(self, key: str, value: Any):
        if key in self._store:
            self._store.move_to_end(key)
        self._store[key] = (time.time(), value)
        while len(self._store) > self._capacity:
            self._store.popitem(last=False)


class PipelineMetrics:
    def __init__(self):
        self.queries_processed = 0
        self.cache_hits = 0
        self.cache_misses = 0
        self.access_denials = 0
        self.guardrail_failures = 0
        self.total_retrieval_ms = 0.0
        self.total_generation_ms = 0.0
        self.total_chunks_retrieved = 0
        self.total_chunks_post_filter = 0

    def to_dict(self) -> dict[str, Any]:
        avg_retrieval = (self.total_retrieval_ms / max(self.queries_processed, 1))
        avg_generation = (self.total_generation_ms / max(self.queries_processed, 1))
        filter_rate = 1 - (self.total_chunks_post_filter / max(self.total_chunks_retrieved, 1))
        return {
            "queries_processed": self.queries_processed,
            "cache_hit_rate": round(self.cache_hits / max(self.cache_hits + self.cache_misses, 1), 3),
            "access_denial_rate": round(self.access_denials / max(self.queries_processed, 1), 3),
            "guardrail_failure_rate": round(self.guardrail_failures / max(self.queries_processed, 1), 3),
            "avg_retrieval_ms": round(avg_retrieval, 2),
            "avg_generation_ms": round(avg_generation, 2),
            "rbac_filter_rate": round(filter_rate, 3),
        }


def _load_pipeline_config() -> dict[str, Any]:
    if PIPELINE_CFG_PATH.exists():
        with open(PIPELINE_CFG_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {}


def _decompose_query(query: str) -> list[str]:
    separators = [" and also ", " and what ", " additionally ", " also tell me ", " furthermore "]
    parts = [query]
    for sep in separators:
        expanded = []
        for p in parts:
            expanded.extend(p.split(sep))
        parts = expanded
    return [p.strip() for p in parts if len(p.strip()) > 5]


class EnterpriseRAG:
    def __init__(self):
        self.cfg = _load_pipeline_config()
        self.rbac = RBACEnforcer(RBAC_PATH)
        self.store = get_store()
        self._llm = None
        self.metrics = PipelineMetrics()

        cache_cfg = self.cfg.get("cache", {})
        self._cache = _LRUCache(
            capacity=cache_cfg.get("max_entries", 256),
            ttl=cache_cfg.get("ttl_seconds", 300),
        ) if cache_cfg.get("enabled", True) else None

    def _get_llm(self):
        if self._llm is not None:
            return self._llm

        groq_key = os.getenv("GROQ_API_KEY")
        openai_key = os.getenv("OPENAI_API_KEY")

        if groq_key:
            from openai import OpenAI
            self._llm = OpenAI(
                base_url="https://api.groq.com/openai/v1",
                api_key=groq_key
            )
            # Update config to use a Groq-specific model if not already set
            if "generation" not in self.cfg:
                self.cfg["generation"] = {}
            self.cfg["generation"]["model"] = "llama-3.3-70b-versatile"
            return self._llm

        if openai_key:
            from openai import OpenAI
            self._llm = OpenAI(api_key=openai_key)
            return self._llm

        return None

    def _retrieve(self, query: str, role: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        ret_cfg = self.cfg.get("retrieval", {})
        top_k = ret_cfg.get("top_k", 5)
        overfetch = ret_cfg.get("overfetch_multiplier", 4)
        min_score = 0.25 # Increased threshold to prevent low-quality matches from common words

        route = route_query(query)
        allowed_depts = self.rbac.get_allowed_departments(role)

        t0 = time.time()
        raw = self.store.query(query, top_k=top_k * overfetch)
        retrieval_ms = (time.time() - t0) * 1000

        pre_filter_count = len(raw)
        
        # Security Gap Detection: Check if top results are being hidden by RBAC
        # We look at the top 3 raw matches (before RBAC)
        top_raw_matches = raw[:3]
        
        if route.source_types:
            type_set = set(route.source_types)
            raw = [c for c in raw if c["metadata"].get("source_type") in type_set]

        # Apply score threshold BEFORE filtering to ensure quality
        quality_raw = [c for c in raw if c["score"] >= min_score]
        
        # Apply RBAC
        filtered = self.rbac.filter_chunks(role, quality_raw)
        
        # Detect if we filtered out highly relevant documents
        # A document is "highly relevant" if its score > 1.2 (indicating strong keyword match)
        rbac_blocked_relevant = False
        if not filtered: # Only flag as blocked if we found NO authorized quality matches
            for c in top_raw_matches:
                if c["score"] > 1.2: # Strong keyword match exists
                    meta = c["metadata"]
                    is_authorized = (
                        meta.get("department") in allowed_depts and 
                        meta.get("clearance_level", 1) <= self.rbac.get_clearance_level(role)
                    )
                    if not is_authorized:
                        rbac_blocked_relevant = True
                        break

        final_chunks = filtered[:top_k]

        self.metrics.total_retrieval_ms += retrieval_ms
        self.metrics.total_chunks_retrieved += pre_filter_count
        self.metrics.total_chunks_post_filter += len(final_chunks)

        trace = {
            "role": role,
            "allowed_departments": allowed_depts,
            "rbac_blocked_relevant": rbac_blocked_relevant,
            "route": {
                "matched_silos": route.matched_silos,
                "source_types": route.source_types,
                "reasoning": route.reasoning,
            },
            "pre_filter_count": pre_filter_count,
            "post_filter_count": len(final_chunks),
            "retrieval_ms": round(retrieval_ms, 2),
            "chunks": [
                {
                    "source_id": c["metadata"]["source_id"],
                    "source_type": c["metadata"]["source_type"],
                    "department": c["metadata"]["department"],
                    "score": c["score"],
                }
                for c in final_chunks
            ],
        }
        return final_chunks, trace

    def _score_confidence(self, chunks: list[dict[str, Any]]) -> tuple[str, float]:
        if not chunks:
            return "none", 0.0

        scores = [c["score"] for c in chunks]
        top = scores[0]
        distinct_sources = len({c["metadata"].get("source_id") for c in chunks})

        # Confidence is high only if we have high-scoring matches and source diversity
        if top >= 1.5 and distinct_sources >= 2:
            return "high", round(min(top/3.0, 1.0), 3)
        if top >= 0.8:
            return "medium", round(min(top/3.0, 1.0), 3)
        return "low", round(min(top/3.0, 1.0), 3)

    def _generate_llm(self, query: str, chunks: list[dict[str, Any]], trace: dict[str, Any] = None) -> str:
        client = self._get_llm()
        if not client:
            return self._generate_extractive(chunks, trace or {})

        gen_cfg = self.cfg.get("generation", {})
        context = "\n---\n".join(
            f"SOURCE: {c['metadata']['source_id']} | DEPT: {c['metadata']['department']} | "
            f"SCORE: {c['score']}\n{c['text']}"
            for c in chunks
        )
        resp = client.chat.completions.create(
            model=gen_cfg.get("model", "gpt-4o-mini"),
            messages=[
                {"role": "system", "content": GROUNDING_SYSTEM},
                {"role": "user", "content": f"RETRIEVED CONTEXT:\n{context}\n\nQUERY: {query}"},
            ],
            temperature=gen_cfg.get("temperature", 0.05),
            max_tokens=gen_cfg.get("max_tokens", 500),
        )
        return resp.choices[0].message.content or ""

    def _generate_extractive(self, chunks: list[dict[str, Any]], trace: dict[str, Any]) -> str:
        if not chunks:
            if trace.get("rbac_blocked_relevant"):
                return (
                    "Access Denied: Highly relevant documents were identified but are restricted "
                    "for your current role. Please contact your administrator or sign in with "
                    "higher clearance to view this information."
                )
            return "Insufficient context to answer this query from authorized enterprise records."

        # Filter out very low score chunks for synthesis
        valid_chunks = [c for c in chunks if c["score"] > 0.15]
        if not valid_chunks:
            return "Insufficient context: No high-confidence matches found in authorized records."

        source_groups: dict[str, list[dict[str, Any]]] = {}
        for c in valid_chunks[:3]:
            src = c["metadata"]["source_id"]
            source_groups.setdefault(src, []).append(c)

        parts = []
        parts.append("Answer synthesized from authorized enterprise sources:\n")
        
        for src, src_chunks in source_groups.items():
            dept = src_chunks[0]["metadata"]["department"]
            parts.append(f"• According to [{src}] ({dept}):")
            for sc in src_chunks:
                # Basic extractive synthesis: find the first 2 sentences
                snippet = sc['text'].strip()
                sentences = re.split(r'(?<=[.!?])\s+', snippet)
                parts.append(f"  - {' '.join(sentences[:2])}")
        
        return "\n".join(parts)

    def _build_cache_key(self, user_id: str, query: str) -> str:
        return f"{user_id}::{query.lower().strip()}"

    def ask(self, query: str, user_id: str) -> dict[str, Any]:
        self.metrics.queries_processed += 1

        gate = self.rbac.gate_query(user_id, query)
        if gate["blocked"]:
            self.metrics.access_denials += 1
            return {
                "answer": gate["reason"],
                "citations": [],
                "retrieval_trace": gate.get("violation", {}),
                "confidence": "none",
                "confidence_score": 0.0,
                "guardrails": {"guardrail_passed": True, "faithfulness_score": 0, "pii_items_scrubbed": 0, "department_leakage": []},
                "multi_source": False,
                "access_denied": True,
            }

        role = gate["role"]

        if self._cache:
            cache_key = self._build_cache_key(user_id, query)
            cached = self._cache.get(cache_key)
            if cached:
                self.metrics.cache_hits += 1
                return cached
            self.metrics.cache_misses += 1

        sub_queries = _decompose_query(query)

        all_chunks: list[dict[str, Any]] = []
        all_traces: list[dict[str, Any]] = []
        for sq in sub_queries:
            chunks, trace = self._retrieve(sq, role)
            all_chunks.extend(chunks)
            all_traces.append(trace)

        seen_texts: set[str] = set()
        deduped: list[dict[str, Any]] = []
        for c in all_chunks:
            sig = c["text"][:100]
            if sig not in seen_texts:
                seen_texts.add(sig)
                deduped.append(c)

        deduped.sort(key=lambda x: x["score"], reverse=True)
        top_k = self.cfg.get("retrieval", {}).get("top_k", 5)
        deduped = deduped[:top_k]

        conf_label, conf_score = self._score_confidence(deduped)
        primary_trace = all_traces[0] if all_traces else {}

        t0 = time.time()
        # Prioritize RBAC warning if we blocked the actual answer
        if primary_trace.get("rbac_blocked_relevant"):
             raw_answer = (
                "Access Denied: Highly relevant documents were identified for your query, but "
                "they are restricted for your current role. Please sign in with a role that has "
                "higher clearance (e.g., HR Manager) to view this information."
            )
        elif conf_score < 0.2:
            raw_answer = "Insufficient context to answer this query."
        elif len(sub_queries) > 1:
            answer_parts = []
            for sq in sub_queries:
                sq_chunks = [c for c in deduped if any(
                    w in c["text"].lower() for w in sq.lower().split() if len(w) > 3
                )]
                if not sq_chunks:
                    sq_chunks = deduped[:2]
                answer_parts.append(self._generate_llm(sq, sq_chunks, primary_trace))
            raw_answer = "\n\n".join(answer_parts)
        else:
            raw_answer = self._generate_llm(query, deduped, primary_trace)
        gen_ms = (time.time() - t0) * 1000
        self.metrics.total_generation_ms += gen_ms

        sec_cfg = self.cfg.get("security", {})
        gr_cfg = self.cfg.get("guardrails", {})
        allowed_depts = self.rbac.get_allowed_departments(role)

        gr = run_guardrails(
            answer=raw_answer,
            chunks=deduped,
            allowed_departments=allowed_depts,
            max_length=gr_cfg.get("max_answer_length", 2000),
            scrub_pii_flag=sec_cfg.get("answer_sanitization", True),
            check_leakage=sec_cfg.get("dept_leakage_check", True),
        )

        if not gr.passed:
            self.metrics.guardrail_failures += 1

        citations = []
        seen_srcs: set[str] = set()
        for c in deduped:
            src = c["metadata"]["source_id"]
            if src in seen_srcs:
                continue
            seen_srcs.add(src)
            citations.append({
                "source_id": src,
                "source_type": c["metadata"]["source_type"],
                "department": c["metadata"]["department"],
                "relevance_score": c["score"],
                "snippet": c["text"][:180],
            })

        type_dist = Counter(c["metadata"]["source_type"] for c in deduped)

        result = {
            "answer": gr.answer,
            "citations": citations,
            "retrieval_trace": all_traces[0] if len(all_traces) == 1 else all_traces,
            "confidence": conf_label,
            "confidence_score": conf_score,
            "guardrails": gr.to_dict(),
            "multi_source": len(type_dist) > 1,
            "source_type_distribution": dict(type_dist),
            "generation_ms": round(gen_ms, 2),
            "access_denied": False,
        }

        if self._cache:
            self._cache.put(cache_key, result)

        return result
