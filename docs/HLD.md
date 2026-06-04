# Enterprise RAG Pipeline - High Level Design

## System Overview

A production-grade Retrieval-Augmented Generation pipeline for enterprise knowledge silos. Users submit natural language queries with a user ID. The system enforces RBAC, retrieves authorized context from heterogeneous sources, generates grounded answers with citations, and returns full audit traces.

Enterprise documents are stored as plain text files (`.txt`) under `data/documents/`. The ingestion layer treats them the same as PDFs: read, chunk, embed metadata, and index. No PDF parser dependency is required for the demo; the pipeline is format-agnostic and can swap in PDF parsing without changing retrieval or security logic.

## Architecture Diagram

```mermaid
flowchart TB
    subgraph Input
        U[User Query + User ID]
    end

    subgraph SecurityGate["Layer 1: Security Gate"]
        INJ[Prompt Injection Detection]
        PII[PII Request Scanner]
        SENS[Sensitive Keyword Block]
        USER[User Identity Lookup]
    end

    subgraph Routing["Layer 2: Query Router"]
        EXP[Query Expansion / Synonyms]
        SILO[Weighted Silo Scoring]
        RT[Route Decision]
    end

    subgraph Retrieval["Layer 3: Hybrid Retrieval"]
        BM25[BM25 Okapi Scoring]
        TFIDF[TF-IDF Cosine Similarity]
        FUSE[Fusion 0.6 BM25 + 0.4 TF-IDF]
        RBAC[RBAC Metadata Filter]
        DEDUP[Source Diversity Re-rank]
    end

    subgraph Generation["Layer 4: Answer Generation"]
        LLM[OpenAI LLM optional]
        EXT[Extractive Fallback]
    end

    subgraph Guardrails["Layer 5: Post-Generation Guardrails"]
        FAITH[Faithfulness Scoring]
        SCRUB[PII Output Scrubbing]
        LEAK[Department Leakage Check]
    end

    subgraph Output
        RESP[Structured Response]
        CITE[Citations]
        TRACE[Retrieval Trace]
        CONF[Confidence Score]
        AUDIT[Audit Log]
    end

    subgraph DataSources["Enterprise Data Silos"]
        DOC[Plain Text Documents<br/>16 files in data/documents/]
        CSV[Structured CSV<br/>7 files]
        JSON[JSON Logs and Alerts<br/>4 files]
        SQL[SQL Dump<br/>schema.sql]
        META[Metadata<br/>access_policies.json<br/>document_registry.json]
    end

    subgraph Config
        RBAC_CFG[config/rbac.json]
        PIPE_CFG[config/pipeline.json]
    end

    U --> INJ
    INJ --> PII --> SENS --> USER
    USER -->|blocked| AUDIT
    USER -->|allowed| EXP
    EXP --> SILO --> RT
    RT --> BM25
    RT --> TFIDF
    BM25 --> FUSE
    TFIDF --> FUSE
    FUSE --> RBAC
    RBAC --> DEDUP
    RBAC_CFG -.-> RBAC
    PIPE_CFG -.-> FUSE
    DOC --> BM25
    CSV --> BM25
    JSON --> BM25
    SQL --> BM25
    META --> BM25
    DEDUP --> LLM
    DEDUP --> EXT
    LLM --> FAITH
    EXT --> FAITH
    FAITH --> SCRUB --> LEAK
    LEAK --> RESP
    LEAK --> CITE
    LEAK --> TRACE
    LEAK --> CONF
    INJ -.-> AUDIT
    PII -.-> AUDIT
    SENS -.-> AUDIT
```

## Data Flow

```mermaid
sequenceDiagram
    participant User
    participant Gate as Security Gate
    participant Router as Query Router
    participant Index as Hybrid Index
    participant RBAC as RBAC Filter
    participant Gen as Answer Generator
    participant GR as Guardrails
    participant Audit as Audit Log

    User->>Gate: query + user_id
    Gate->>Gate: check injection, PII, sensitive keywords
    alt blocked
        Gate->>Audit: log violation
        Gate-->>User: access denied
    else allowed
        Gate->>Router: forward query
        Router->>Router: expand synonyms, score silos
        Router->>Index: retrieve top-k x 4
        Index-->>RBAC: scored chunks
        RBAC->>RBAC: filter by dept + clearance
        RBAC->>Gen: authorized chunks only
        Gen->>GR: raw answer
        GR->>GR: faithfulness, PII scrub, leakage check
        GR-->>User: answer + citations + trace + confidence
    end
```

## Component Summary

| Component | File | Responsibility |
|-----------|------|----------------|
| Ingestion | `src/ingest.py` | Multi-format indexing: plain text docs, CSV, JSON, SQL, metadata |
| RBAC | `src/rbac.py` | User-role mapping, clearance gating, violation audit log |
| Router | `src/router.py` | Weighted silo routing with query expansion |
| Pipeline | `src/rag_pipeline.py` | Orchestration, caching, metrics, query decomposition |
| Guardrails | `src/guardrails.py` | Faithfulness scoring, PII scrubbing, leakage detection |
| Config | `config/rbac.json`, `config/pipeline.json` | Roles, thresholds, fusion weights |
| Demo | `demo.py` | 18 end-to-end validation scenarios |

## Dataset Layout

```
data/
├── documents/          # 16 plain text enterprise documents (.txt)
├── employees.csv       # 27 employee records (HR, clearance 3)
├── sales_q1.csv        # Q1 regional revenue
├── sales_q2.csv        # Q2 regional revenue
├── projects.csv        # 10 engineering projects
├── expense_claims.csv  # 12 finance expense records
├── vendors.csv         # 12 vendor contracts
├── access_reviews.csv  # 12 security access reviews
├── schema.sql          # DDL + INSERT rows (departments, services, incidents)
├── audit_logs.json     # 30 authentication and access events
├── alerts.json         # 15 security alerts
├── api_access_logs.json# 15 API request logs
├── system_events.json  # 15 operational system events
├── access_policies.json# Data classification and department access matrix
└── document_registry.json # Catalog of all indexed documents with metadata
```

## Security Model

```mermaid
flowchart LR
    subgraph Roles
        HR[hr_manager<br/>hr, public]
        ENG[engineer<br/>engineering, public]
        FIN[finance_analyst<br/>finance, public]
        SEC[security_analyst<br/>security, public]
        OPS[ops_manager<br/>operations, public]
        LEG[legal_officer<br/>legal, public]
        EMP[employee<br/>public only]
    end

    subgraph Enforcement
        PRE[Pre-gate: injection + PII + sensitive keywords]
        RET[Retrieval filter: department + clearance level]
        POST[Post-gate: faithfulness + leakage check]
    end

    HR --> PRE
    ENG --> PRE
    FIN --> PRE
    SEC --> PRE
    OPS --> PRE
    LEG --> PRE
    EMP --> PRE
    PRE --> RET --> POST
```

## Scale

| Metric | Value |
|--------|-------|
| Indexed chunks | 226 |
| Source files | 30 |
| Data formats | 5 (document, csv, json, sql, metadata) |
| Departments | 7 |
| Users / Roles | 7 / 7 |
| Test scenarios | 18 (all passing) |
