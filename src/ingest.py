from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any

import pandas as pd

from src.embeddings import LocalEmbedder

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
INDEX_PATH = ROOT / "outputs" / "chunk_index.json"
PIPELINE_CFG_PATH = ROOT / "config" / "pipeline.json"

DOC_METADATA: dict[str, dict[str, Any]] = {
    "hr_leave_policy.txt": {"department": "hr", "clearance_level": 3, "source_type": "document"},
    "hr_onboarding_handbook.txt": {"department": "hr", "clearance_level": 2, "source_type": "document"},
    "hr_performance_review.txt": {"department": "hr", "clearance_level": 3, "source_type": "document"},
    "engineering_runbook.txt": {"department": "engineering", "clearance_level": 2, "source_type": "document"},
    "engineering_architecture.txt": {"department": "engineering", "clearance_level": 2, "source_type": "document"},
    "engineering_incident_postmortem.txt": {"department": "engineering", "clearance_level": 2, "source_type": "document"},
    "finance_budget_policy.txt": {"department": "finance", "clearance_level": 2, "source_type": "document"},
    "finance_quarterly_report.txt": {"department": "finance", "clearance_level": 3, "source_type": "document"},
    "security_policy.txt": {"department": "security", "clearance_level": 2, "source_type": "document"},
    "security_penetration_test.txt": {"department": "security", "clearance_level": 3, "source_type": "document"},
    "compliance_audit.txt": {"department": "public", "clearance_level": 2, "source_type": "document"},
    "compliance_data_retention.txt": {"department": "public", "clearance_level": 2, "source_type": "document"},
    "operations_it_inventory.txt": {"department": "operations", "clearance_level": 2, "source_type": "document"},
    "operations_business_continuity.txt": {"department": "operations", "clearance_level": 2, "source_type": "document"},
    "public_faq.txt": {"department": "public", "clearance_level": 1, "source_type": "document"},
    "legal_nda_template.txt": {"department": "legal", "clearance_level": 2, "source_type": "document"},
}

CSV_REGISTRY: list[dict[str, Any]] = [
    {"filename": "employees.csv", "department": "hr", "clearance_level": 3, "row_template": "Employee record: {name} (ID {employee_id}) department={department}, title={role_title}, annual_salary=${salary}, ssn_last4={ssn_last4}, hired={hire_date}, location={location}."},
    {"filename": "sales_q1.csv", "department": "finance", "clearance_level": 2, "row_template": "Q1 sales for {region} region ({quarter}): revenue=${revenue_usd}, units_sold={units_sold}, yoy_growth={growth_pct}%, top_deal=${top_deal_usd} by {rep_name}."},
    {"filename": "sales_q2.csv", "department": "finance", "clearance_level": 2, "row_template": "Q2 sales for {region} region ({quarter}): revenue=${revenue_usd}, units_sold={units_sold}, yoy_growth={growth_pct}%, top_deal=${top_deal_usd} by {rep_name}."},
    {"filename": "projects.csv", "department": "engineering", "clearance_level": 2, "row_template": "Project {project_name} (ID {project_id}): department={department}, status={status}, lead={lead}, start={start_date}, target={target_date}, budget=${budget_usd}."},
    {"filename": "expense_claims.csv", "department": "finance", "clearance_level": 2, "row_template": "Expense claim {claim_id}: {employee_name} ({department}) spent ${amount_usd} on {category} on {date}. Status: {status}. Approved by: {approved_by}."},
    {"filename": "vendors.csv", "department": "operations", "clearance_level": 2, "row_template": "Vendor {vendor_name} (ID {vendor_id}): category={category}, contract=${contract_value_usd}, period={contract_start} to {contract_end}, risk_tier={risk_tier}, owner={department_owner}."},
    {"filename": "access_reviews.csv", "department": "security", "clearance_level": 2, "row_template": "Access review {review_id}: {employee_name} (ID {employee_id}) has {access_level} access to {system}. Reviewed by {reviewer} on {review_date}. Status: {status}. {notes}"},
]

JSON_REGISTRY: list[dict[str, Any]] = [
    {"filename": "audit_logs.json", "department": "security", "clearance_level": 2},
    {"filename": "alerts.json", "department": "security", "clearance_level": 2},
    {"filename": "api_access_logs.json", "department": "engineering", "clearance_level": 2},
    {"filename": "system_events.json", "department": "operations", "clearance_level": 2},
]

BM25_K1 = 1.5
BM25_B = 0.75


def _load_fusion_weights() -> dict[str, float]:
    if PIPELINE_CFG_PATH.exists():
        with open(PIPELINE_CFG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
        weights = cfg.get("retrieval", {}).get("fusion_weights", {})
        if weights:
            return {
                "bm25": float(weights.get("bm25", 0.35)),
                "tfidf": float(weights.get("tfidf", 0.25)),
                "semantic": float(weights.get("semantic", 0.40)),
            }
    return {"bm25": 0.35, "tfidf": 0.25, "semantic": 0.40}


STOPWORDS = {
    "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "do", "does", "did", "will", "would", "could",
    "should", "may", "might", "shall", "can", "to", "of", "in", "for", "on", 
    "with", "at", "by", "from", "as", "into", "through", "during", "before", 
    "after", "above", "below", "between", "out", "off", "over", "under", "again", 
    "further", "then", "once", "here", "there", "when", "where", "why", "how", 
    "all", "both", "each", "few", "more", "most", "other", "some", "such", "no", 
    "nor", "not", "only", "own", "same", "so", "than", "too", "very", "just", 
    "because", "but", "and", "or", "if", "while", "that", "this", "it", "what",
    "which", "who", "whom", "whose"
}

# Critical Enterprise Terms that should not dominate scoring
COMMON_ENTERPRISE_TERMS = {"policy", "document", "corp", "acme", "employee", "standard", "office", "id", "department"}

def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _bigrams(tokens: list[str]) -> list[str]:
    return [f"{tokens[i]}_{tokens[i+1]}" for i in range(len(tokens) - 1)]


def _fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def chunk_text(text: str, target_size: int = 300, overlap: int = 60) -> list[str]:
    sentences = re.split(r"(?<=[.!?\n])\s+", text.strip())
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for sent in sentences:
        words = sent.split()
        if current_len + len(words) > target_size and current:
            chunks.append(" ".join(current))
            keep = []
            keep_len = 0
            for s in reversed(current):
                sw = s.split()
                if keep_len + len(sw) > overlap:
                    break
                keep.insert(0, s)
                keep_len += len(sw)
            current = keep
            current_len = keep_len
        current.append(sent)
        current_len += len(words)

    if current:
        chunks.append(" ".join(current))
    return chunks


class HybridRetriever:
    def __init__(self):
        self.records: list[dict[str, Any]] = []
        self._doc_freq: dict[str, int] = {}
        self._avg_dl: float = 0.0
        self._idf_cache: dict[str, float] = {}
        self._dirty = True
        self._embedder = LocalEmbedder()
        self._fusion_weights = _load_fusion_weights()
        self._semantic_dirty = True

    @property
    def semantic_status(self) -> dict[str, str | bool]:
        return self._embedder.status()

    def _build_semantic_index(self):
        if not self._embedder.available:
            self._semantic_dirty = False
            return
        texts = [rec["text"] for rec in self.records]
        vectors = self._embedder.encode(texts)
        for rec, vec in zip(self.records, vectors):
            rec["_embedding"] = vec
        self._semantic_dirty = False

    def _rebuild_index(self):
        df: dict[str, int] = {}
        total_len = 0
        for rec in self.records:
            # For IDF, use filtered tokens to make significant terms more powerful
            tokens = set([t for t in rec["_tokens"] if t not in STOPWORDS])
            total_len += len(rec["_tokens"])
            for t in tokens:
                df[t] = df.get(t, 0) + 1
        n = len(self.records)
        self._avg_dl = total_len / max(n, 1)
        self._doc_freq = df
        
        # Penalize common enterprise terms in IDF
        self._idf_cache = {}
        for t, count in df.items():
            idf = math.log((n - count + 0.5) / (count + 0.5) + 1)
            if t in COMMON_ENTERPRISE_TERMS:
                idf *= 0.5 # De-prioritize common structural terms
            self._idf_cache[t] = idf
            
        self._dirty = False

    def add(self, record_id: str, text: str, metadata: dict[str, Any]):
        tokens = _tokenize(text)
        bigrams = _bigrams(tokens)
        self.records.append({
            "id": record_id,
            "text": text,
            "metadata": metadata,
            "_tokens": tokens + bigrams,
            "_fingerprint": _fingerprint(text),
            "_embedding": None,
        })
        self._dirty = True
        self._semantic_dirty = True

    def _bm25_score(self, query_tokens: list[str], doc_tokens: list[str]) -> float:
        dl = len(doc_tokens)
        tf_map: dict[str, int] = {}
        for t in doc_tokens:
            tf_map[t] = tf_map.get(t, 0) + 1
        
        score = 0.0
        # Only score non-stopwords from query
        significant_q = [t for t in query_tokens if t not in STOPWORDS]
        if not significant_q: # Fallback if query is ONLY stopwords
            significant_q = query_tokens

        for qt in significant_q:
            if qt not in self._idf_cache:
                continue
            tf = tf_map.get(qt, 0)
            idf = self._idf_cache[qt]
            numerator = tf * (BM25_K1 + 1)
            denominator = tf + BM25_K1 * (1 - BM25_B + BM25_B * dl / max(self._avg_dl, 1))
            score += idf * (numerator / denominator)
        return score

    def _tfidf_cosine(self, query_tokens: list[str], doc_tokens: list[str]) -> float:
        # Filter stopwords for TF-IDF to avoid matching on noise
        q_filtered = [t for t in query_tokens if t not in STOPWORDS]
        d_filtered = [t for t in doc_tokens if t not in STOPWORDS]
        
        if not q_filtered: q_filtered = query_tokens
        
        q_tf: dict[str, float] = {}
        for t in q_filtered:
            q_tf[t] = q_tf.get(t, 0) + 1
        d_tf: dict[str, float] = {}
        for t in d_filtered:
            d_tf[t] = d_tf.get(t, 0) + 1

        vocab = set(q_tf) | set(d_tf)
        if not vocab:
            return 0.0

        q_vec = {t: (q_tf.get(t, 0) / max(len(q_filtered), 1)) * self._idf_cache.get(t, 0) for t in vocab}
        d_vec = {t: (d_tf.get(t, 0) / max(len(d_filtered), 1)) * self._idf_cache.get(t, 0) for t in vocab}

        dot = sum(q_vec[t] * d_vec[t] for t in vocab)
        norm_q = math.sqrt(sum(v * v for v in q_vec.values()))
        norm_d = math.sqrt(sum(v * v for v in d_vec.values()))
        if norm_q == 0 or norm_d == 0:
            return 0.0
        return dot / (norm_q * norm_d)

    def query(self, query_text: str, top_k: int = 20) -> list[dict[str, Any]]:
        if self._dirty:
            self._rebuild_index()
        if self._semantic_dirty:
            self._build_semantic_index()

        # Query expansion and tokenization
        base_tokens = _tokenize(query_text)
        q_tokens = base_tokens + _bigrams(base_tokens)
        
        # Hard constraint: Check for specific high-value terms (like 'maternity')
        required_terms = [t for t in base_tokens if t not in STOPWORDS and t not in COMMON_ENTERPRISE_TERMS]
        
        w = self._fusion_weights
        use_semantic = self._embedder.available and any(rec.get("_embedding") for rec in self.records)

        q_vec: list[float] = []
        if use_semantic:
            encoded = self._embedder.encode([query_text])
            q_vec = encoded[0] if encoded else []

        raw_scores: list[dict[str, Any]] = []
        seen_fps: set[str] = set()

        for rec in self.records:
            fp = rec["_fingerprint"]
            if fp in seen_fps:
                continue
            seen_fps.add(fp)

            # Calculate BM25 and TF-IDF
            bm25 = self._bm25_score(q_tokens, rec["_tokens"])
            tfidf = self._tfidf_cosine(q_tokens, rec["_tokens"])
            semantic = 0.0
            if use_semantic and q_vec and rec.get("_embedding"):
                semantic = LocalEmbedder.cosine(q_vec, rec["_embedding"])
                semantic = max(semantic, 0.0)

            # Boost if required terms are present
            doc_text_lower = rec["text"].lower()
            term_bonus = 0.0
            if required_terms:
                matches = sum(1 for t in required_terms if t in doc_text_lower)
                if matches > 0:
                    term_bonus = (matches / len(required_terms)) * 2.0 # Significant boost for keyword presence
                else:
                    # Penalize documents that lack the core keywords entirely
                    bm25 *= 0.1
                    tfidf *= 0.1
                    semantic *= 0.5

            raw_scores.append({
                "rec": rec,
                "bm25": bm25,
                "tfidf": tfidf,
                "semantic": semantic,
                "bonus": term_bonus
            })

        if not raw_scores:
            return []

        max_bm25 = max((r["bm25"] for r in raw_scores), default=0.0) or 1.0

        scored: list[dict[str, Any]] = []
        for raw in raw_scores:
            rec = raw["rec"]
            if use_semantic:
                score = (
                    w["bm25"] * (raw["bm25"] / max_bm25)
                    + w["tfidf"] * raw["tfidf"]
                    + w["semantic"] * raw["semantic"]
                    + raw["bonus"]
                )
            else:
                lexical_total = w["bm25"] + w["tfidf"]
                score = (
                    (w["bm25"] / lexical_total) * (raw["bm25"] / max_bm25)
                    + (w["tfidf"] / lexical_total) * raw["tfidf"]
                    + raw["bonus"]
                )
            
            scored.append({
                "text": rec["text"],
                "metadata": rec["metadata"],
                "score": round(score, 4),
            })

        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:top_k]

    def persist(self, path: Path = INDEX_PATH):
        path.parent.mkdir(parents=True, exist_ok=True)
        exportable = []
        for r in self.records:
            entry = {"id": r["id"], "text": r["text"], "metadata": r["metadata"]}
            if r.get("_embedding") is not None:
                # Convert list of floats to list for JSON serialization
                entry["_embedding"] = list(r["_embedding"])
            exportable.append(entry)
            
        with open(path, "w", encoding="utf-8") as f:
            json.dump(exportable, f) # No indent to keep file smaller

    def load_from_disk(self, path: Path = INDEX_PATH) -> bool:
        if not path.exists():
            return False
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
            for item in raw:
                # Optimized add to skip set _dirty if we are loading
                tokens = _tokenize(item["text"])
                bigrams = _bigrams(tokens)
                self.records.append({
                    "id": item["id"],
                    "text": item["text"],
                    "metadata": item["metadata"],
                    "_tokens": tokens + bigrams,
                    "_fingerprint": _fingerprint(item["text"]),
                    "_embedding": item.get("_embedding"),
                })
            
            # Only build semantic index if it wasn't loaded from disk
            if not any(r.get("_embedding") for r in self.records):
                self._build_semantic_index()
            else:
                self._semantic_dirty = False
                
            self._dirty = True # Lexical index still needs rebuild
            return True
        except Exception:
            return False


def _ingest_documents(store: HybridRetriever):
    docs_dir = DATA_DIR / "documents"
    for path in sorted(docs_dir.glob("*")):
        if path.suffix.lower() not in {".txt", ".pdf", ".md"}:
            continue
        text = path.read_text(encoding="utf-8")
        meta = DOC_METADATA.get(
            path.name,
            {"department": "public", "clearance_level": 1, "source_type": "document"},
        )
        for i, chunk in enumerate(chunk_text(text)):
            store.add(
                f"doc-{path.stem}-{i}",
                chunk,
                {
                    "source_id": path.name,
                    "source_type": meta["source_type"],
                    "department": meta["department"],
                    "clearance_level": meta["clearance_level"],
                    "chunk_index": i,
                },
            )


def _ingest_csv(store: HybridRetriever):
    for entry in CSV_REGISTRY:
        path = DATA_DIR / entry["filename"]
        if not path.exists():
            continue
        df = pd.read_csv(path)
        for idx, row in df.iterrows():
            row_dict = {k: str(v) for k, v in row.to_dict().items()}
            try:
                text = entry["row_template"].format(**row_dict)
            except KeyError:
                text = " | ".join(f"{k}: {v}" for k, v in row_dict.items())
            store.add(f"{path.stem}-{idx}", text, {
                "source_id": entry["filename"],
                "source_type": "csv",
                "department": entry["department"],
                "clearance_level": entry["clearance_level"],
                "chunk_index": idx,
            })


def _ingest_json(store: HybridRetriever):
    for entry in JSON_REGISTRY:
        path = DATA_DIR / entry["filename"]
        if not path.exists():
            continue
        items = json.loads(path.read_text(encoding="utf-8"))
        for i, record in enumerate(items):
            text = f"[{entry['filename']}] " + " | ".join(f"{k}: {v}" for k, v in record.items())
            store.add(f"{path.stem}-{i}", text, {
                "source_id": entry["filename"],
                "source_type": "json",
                "department": entry["department"],
                "clearance_level": entry["clearance_level"],
                "chunk_index": i,
            })


def _ingest_sql(store: HybridRetriever):
    sql_path = DATA_DIR / "schema.sql"
    if not sql_path.exists():
        return
    text = sql_path.read_text(encoding="utf-8")

    insert_pattern = re.compile(
        r"INSERT\s+INTO\s+(\w+)\s+VALUES\s*\((.+?)\)\s*;",
        re.IGNORECASE,
    )
    for i, match in enumerate(insert_pattern.finditer(text)):
        table = match.group(1)
        values = match.group(2)
        row_text = f"[schema.sql] SQL record in table '{table}': {values}"
        store.add(f"sql-{table}-{i}", row_text, {
            "source_id": "schema.sql",
            "source_type": "sql",
            "department": "engineering",
            "clearance_level": 2,
            "chunk_index": i,
        })

    create_pattern = re.compile(
        r"(CREATE\s+TABLE\s+\w+\s*\([^;]+\))\s*;",
        re.IGNORECASE | re.DOTALL,
    )
    for i, match in enumerate(create_pattern.finditer(text)):
        ddl_text = f"[schema.sql] Database schema: {match.group(1).strip()}"
        store.add(f"sql-ddl-{i}", ddl_text, {
            "source_id": "schema.sql",
            "source_type": "sql",
            "department": "engineering",
            "clearance_level": 2,
            "chunk_index": 100 + i,
        })


def _ingest_metadata(store: HybridRetriever):
    policies_path = DATA_DIR / "access_policies.json"
    if policies_path.exists():
        policies = json.loads(policies_path.read_text(encoding="utf-8"))

        for level, info in policies.get("data_classification_levels", {}).items():
            text = (
                f"[access_policies.json] Data classification level {level} ({info['label']}): "
                f"{info['description']}. Examples: {', '.join(info.get('examples', []))}."
            )
            store.add(f"policy-class-{level}", text, {
                "source_id": "access_policies.json",
                "source_type": "metadata",
                "department": "public",
                "clearance_level": 1,
                "chunk_index": int(level),
            })

        for dept, rules in policies.get("department_access_matrix", {}).items():
            text = (
                f"[access_policies.json] Access policy for {dept}: "
                f"can access {rules['can_access']}, restricted from {rules['restricted_from']}. "
                f"{rules.get('notes', '')}"
            )
            store.add(f"policy-dept-{dept}", text, {
                "source_id": "access_policies.json",
                "source_type": "metadata",
                "department": "public",
                "clearance_level": 1,
                "chunk_index": 10,
            })

    registry_path = DATA_DIR / "document_registry.json"
    if registry_path.exists():
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
        for i, doc in enumerate(registry):
            text = (
                f"[document_registry.json] Document: {doc['title']} (ID: {doc['doc_id']}) "
                f"file={doc['filename']}, department={doc['department']}, clearance={doc['clearance_level']}, "
                f"owner={doc['owner']}, updated={doc['last_updated']}, tags={doc.get('tags', [])}."
            )
            store.add(f"registry-{doc['doc_id']}", text, {
                "source_id": "document_registry.json",
                "source_type": "metadata",
                "department": "public",
                "clearance_level": 1,
                "chunk_index": i,
            })


def ingest_all() -> HybridRetriever:
    store = HybridRetriever()
    _ingest_documents(store)
    _ingest_csv(store)
    _ingest_json(store)
    _ingest_sql(store)
    _ingest_metadata(store)
    store._build_semantic_index()
    store.persist()
    return store


def get_store() -> HybridRetriever:
    store = HybridRetriever()
    if not store.load_from_disk():
        return ingest_all()
    return store


if __name__ == "__main__":
    s = ingest_all()
    sources = {r["metadata"]["source_id"] for r in s.records}
    types = {r["metadata"]["source_type"] for r in s.records}
    depts = {r["metadata"]["department"] for r in s.records}
    print(f"Indexed {len(s.records)} chunks | {len(sources)} sources | types={types} | departments={depts}")
