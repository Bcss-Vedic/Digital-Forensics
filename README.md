# Local AI-Powered Digital Forensics Investigation Platform

A locally hosted, privacy-preserving digital forensics investigation platform built to ingest authorized mobile forensic extractions (XRY/XAMN-compatible exports), preserve original evidence integrity, run specialist local AI agents, correlate evidence across artefacts, and produce traceable, examiner-reviewed investigation reports.

> **Core Forensic Principle**: This platform **never** sends case data to cloud APIs, **never** overwrites original evidence, **never** fabricates source references, and **never** determines guilt. Every AI observation is treated as a draft until reviewed and decided by an authorized human examiner.

---

## 1. Architectural Approach & Design Philosophy

1. **100% Local & Air-Gapped Ready**:
   - All LLM inference runs locally through a configurable gateway (`LocalLLMGateway` in `backend/app/services/ai/llm_gateway.py`) supporting **Ollama** and **vLLM**.
   - All vector embeddings (`MultilingualEmbeddingService`) and semantic searches (`CaseVectorStore` on **Qdrant**) run locally with mandatory `case_id` isolation filters.
2. **Forensic Chain-of-Custody First**:
   - Original uploaded files are streamed to `storage/originals/<case_id>/<extraction_id>/`, hashed with **SHA-256**, and locked read-only (`0o444`).
   - Derivatives (unpacked archives, video keyframes, extracted audio, reports, manifests) are stored in separate directories (`storage/derivatives/`, `storage/thumbnails/`, `storage/reports/`, `storage/manifests/`).
   - Original timestamps (`original_timestamp_raw`, `source_timezone`) are stored **separately** from normalized UTC timestamps (`normalized_timestamp_utc`), and timeline events preserve their exact `timestamp_type` (`message_sent_time`, `call_time`, `media_recording_time`, etc.).
3. **Honest, Version-Aware Parsing**:
   - Proprietary binary `.xry` files are **not** guessed or reverse-engineered. The parser registry (`ParserAdapterRegistry`) resolves verified adapters (`SyntheticXamnJsonAdapter` for `synthetic_xamn_v1` fixtures today), while unrecognized formats or unsupported artefact types are preserved in PostgreSQL (`processing_status = "unsupported"`) and surfaced in the Extraction Inventory rather than silently dropped.
4. **Bounded Specialist Agents + Mandatory Evidence Validation**:
   - Rather than one monolithic prompt, specialized agents handle distinct forensic tasks (Text & Conversations, Contextual Terminology, Image/OCR, Audio, Video, Documents, Contacts & Calls, Entities & Events, Correlation).
   - Every AI output passes through `EvidenceValidatorAgent` before persistence to verify that every cited `evidence_record_id` and `original_source_record_id` actually exists in the case database.

---

## 2. System Architecture (What Is Happening)

```text
┌───────────────────────────────────────────────────────────────────────────┐
│                 React + TypeScript Investigation Dashboard                │
│  Dashboard │ Cases │ Import │ Explorer │ AI Chat │ Terms │ Graph │ Report │
└─────────────────────────────────────┬─────────────────────────────────────┘
                                      │ REST API (/api/v1/*)
┌─────────────────────────────────────▼─────────────────────────────────────┐
│                          FastAPI Backend (Uvicorn)                        │
│  • Auth & RBAC (PBKDF2 + HMAC Bearer)   • Prometheus Metrics (/metrics)   │
│  • Case / Extraction / Explorer APIs    • Investigation / Graph / Report  │
└──┬───────────────────────┬──────────────────────────┬─────────────────────┘
   │                       │                          │
   ▼                       ▼                          ▼
┌──────────────┐   ┌───────────────────┐   ┌────────────────────────────────┐
│ PostgreSQL   │   │ Redis + Celery    │   │ Local AI & Retrieval Layer     │
│ (SQLAlchemy  │   │ Background        │   │ • LocalLLMGateway (Ollama/vLLM)│
│  + Alembic)  │   │ Workers           │   │ • Multilingual Embeddings      │
│ • Cases/Jobs │   │ • Ingestion parse │   │ • Qdrant (case_id filtered)    │
│ • Evidence   │   │ • Multimodal OCR, │   │ • Specialist AI Agents +       │
│ • Artefacts  │   │   Audio, Video    │   │   EvidenceValidatorAgent       │
│ • Findings   │   └───────────────────┘   │ • KnowledgeGraphEngine &       │
│ • AuditLogs  │                           │   TimelineService              │
└──────────────┘                           └────────────────────────────────┘
```

---

## 3. End-to-End Workflow (How It Is Happening)

### Step 1: Case Creation & Authorization
- An investigator creates a case via `POST /api/v1/cases` (stored in `cases` with an `AuditLog` entry).
- Users authenticate via `/api/v1/auth/register` and `/api/v1/auth/login` using **PBKDF2-HMAC-SHA256** password hashes and **HMAC-SHA256** signed bearer tokens with role-based access control (`require_roles` in `backend/app/core/security.py`).

### Step 2: Evidence Ingestion & Integrity Preservation
- Uploading an export (`POST /api/v1/cases/{case_id}/extractions`) triggers `IngestionService.ingest_files()`:
  1. Streams each file in 1 MiB chunks to `storage/originals/<case_id>/<extraction_id>/`.
  2. Computes the SHA-256 digest and sets file permissions to read-only (`0o444`).
  3. Writes an immutable JSON manifest to `storage/manifests/<extraction_id>.json`.
  4. Records `EvidenceFile` and `ProcessingJob` rows in PostgreSQL.

### Step 3: Version-Aware Parsing & Normalization
- Triggering `POST /api/v1/extractions/{extraction_id}/process` (synchronously or via Celery worker `ingestion.process_extraction`) runs `IngestionService.process_extraction()`:
  1. If a `.zip` archive was uploaded, `ImmutableStorageService.extract_archive_to_derivatives()` safely unpacks it while rejecting ZipSlip (`..` or absolute path) traversal.
  2. `ParserAdapterRegistry.resolve()` selects the matching adapter. If none matches, the extraction is marked `unsupported_format` while preserving all original files.
  3. Parsed records are persisted idempotently into `evidence_records` (preserving `original_source_record_id`, raw timestamps, and `raw_metadata_json`).
  4. `ArtefactNormalizer` populates domain tables: `conversations`, `messages`, `contacts`, `phone_numbers`, `call_logs`, `media_assets`, and `documents`.
  5. `GET /api/v1/extractions/{extraction_id}/inventory` reports processed, pending, failed, corrupt, and unsupported counts.

### Step 4: Non-AI Investigation & Exact Search
- Investigators can immediately browse reconstructed conversation threads (`GET /api/v1/conversations/{id}`), contacts, call logs, media, documents, and run exact keyword/identifier searches (`GET /api/v1/evidence?case_id=...&q=...`) with full source provenance.

### Step 5: Multimodal Processing (Background / On-Demand)
- `POST /api/v1/cases/{case_id}/analyze-multimodal` (or Celery task `multimodal.analyze_case`) runs:
  - **ImageOCRAgent**: Extracts dimensions/EXIF (Pillow), runs OCR (PaddleOCR when installed), and computes content hashes.
  - **AudioAgent**: Transcribes audio locally with `faster-whisper` into `audio_transcripts` with segment timestamps and uncertainty notes.
  - **VideoAgent**: Samples keyframes with OpenCV (`video_frames`) and extracts audio tracks via FFmpeg for `AudioAgent`.
  - **DocumentAgent**: Extracts page/sheet-level text from TXT, PDF (`pypdf`), DOCX (`python-docx`), and XLSX (`openpyxl`) into `document_pages` without ever executing embedded macros.
  - **ContactCallAgent**: Matches normalized phone numbers to call logs while explicitly warning that saved contact names are device-local labels, not verified legal identities.

### Step 6: AI Investigation, Terminology Discovery & Validation (LangGraph)
- Submitting a question to `POST /api/v1/investigations/ask` executes a compiled **LangGraph `StateGraph`** (`build_investigation_graph()` in `backend/app/workflows/investigation_graph.py`):
  1. **Coordinator Plan (`coordinator_plan`)**: Inspects the question and dynamically routes through the relevant specialist agent nodes via conditional edges (`text_agent`, `terminology_agent`, `multimodal_agent`, `contact_call_agent`, `entity_correlation_agent`).
  2. **TextConversationAgent** reviews complete conversation threads (using `LocalLLMGateway` if Ollama/vLLM is reachable, or a deterministic source-backed summary fallback) and cites exact message IDs and quotes.
  3. **ContextualTerminologyAgent** flags recurring, slang, or code-switched terms (e.g., `bhai`, `packet`, `ledger`) into `terminology_candidates` with possible meanings **and benign alternative interpretations**—never treating keywords as proof of criminal activity.
  4. **Multimodal, Contact/Call & Correlation Nodes** analyze images/audio/video/documents, phone/call associations, and entity relationships when requested.
  5. **EvidenceValidatorAgent (`evidence_validator`)** checks every cited `evidence_record_id` and `original_source_record_id` against PostgreSQL for that `case_id`, marking any untraceable output as `unverified`.
  6. **Persist Findings (`persist_findings`)** saves `Finding` rows (`examiner_decision = "pending"`) alongside `AgentRun` and `AuditLog` snapshots.

### Step 7: Correlation, Knowledge Graph & Timeline
- `POST /api/v1/cases/{case_id}/correlate` runs:
  - **EntityEventAgent**: Extracts source-backed entities (`entities`) and timestamp-typed `events`.
  - **CorrelationAgent**: Creates provenance-backed `entity_relationships` for explicit attachments (`message -> media/document`) and exact identifier matches (`contact <-> phone_number <-> call_log`), never merging identities by similar name alone or confirming links from timestamp proximity alone.
- `GET /api/v1/graph`, `GET /api/v1/graph/explain`, and `GET /api/v1/timeline` power the interactive Relationship Graph and Chronological Timeline views.

### Step 8: Examiner Review & Report Generation
- Examiners review AI findings via `POST /api/v1/findings/{finding_id}/review` (`accepted`, `rejected`, `amended`, `further_examination_required`) and terminology via `POST /api/v1/terminology/{term_id}/review`.
- `POST /api/v1/reports/generate` builds traceable draft reports in Markdown, JSON, and optional DOCX in `storage/reports/<case_id>/`, including source references, alternative explanations, limitations, and examiner decisions.

---

## 4. Project Folder Structure

```text
.
├── backend/
│   ├── app/
│   │   ├── main.py                  # FastAPI app, CORS, lifespan, Prometheus /metrics
│   │   ├── core/                    # Config (.env), structlog logging, PBKDF2/HMAC security
│   │   ├── api/v1/                  # health, auth, cases, extractions, jobs, explorer, ai, investigations, graph, reports
│   │   ├── database/                # PortableUUID/PortableJSON types, SQLAlchemy Base & SessionLocal
│   │   ├── models/                  # auth, case, evidence, artefacts, investigation, graph, job
│   │   ├── schemas/                 # Pydantic v2 request/response & AgentOutput schemas
│   │   ├── services/                # integrity, ingestion, parsing, normalization, ai, search, graph, reporting
│   │   ├── agents/                  # text, terminology, image, audio, video, document, contact_call, entity_event, correlation, validator
│   │   ├── workflows/               # InvestigationWorkflow orchestrator
│   │   └── workers/                 # Celery app, ingestion_tasks, multimodal_tasks
│   ├── migrations/                  # Alembic migrations (0001 through 0004)
│   ├── tests/                       # 25 pytest tests + synthetic XAMN fixture
│   ├── requirements.txt
│   └── Dockerfile
├── frontend/
│   ├── src/
│   │   ├── api/client.ts            # Typed REST API client
│   │   ├── layouts/DashboardLayout.tsx
│   │   ├── pages/                   # Dashboard, Cases, Import, Explorer, Investigation, Terminology, Graph, Timeline, Findings
│   │   └── types/                   # TypeScript interfaces
│   ├── package.json
│   └── Dockerfile
├── infrastructure/
│   ├── docker-compose.yml           # Postgres, Redis, Qdrant, Ollama, Backend, Celery, Frontend, Prometheus, Grafana
│   └── monitoring/prometheus.yml
├── storage/                         # originals/, derivatives/, thumbnails/, transcripts/, reports/, manifests/
├── docs/supported_formats.md
├── .env.example
└── README.md
```

---

## 5. Running & Testing the Platform

### Environment Setup
```bash
cp .env.example .env
```

### Option A: Docker Compose (Full Stack)
```bash
docker compose -f infrastructure/docker-compose.yml up --build -d
docker compose -f infrastructure/docker-compose.yml exec backend alembic upgrade head
```

### Option B: Local Development
**Backend API:**
```bash
cd backend
source .venv/bin/activate
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

**Celery Worker (optional, requires Redis):**
```bash
cd backend
source .venv/bin/activate
celery -A app.workers.celery_app:celery_app worker --loglevel=info
```

**Frontend Dashboard:**
```bash
cd frontend
npm install
npm run dev
```

### Verification Commands
```bash
# Backend unit & integration tests (25 tests covering Phases 1–10)
cd backend && .venv/bin/pytest -v

# Frontend TypeScript check & Vite production bundle
cd frontend && npm run build
```

### Service Endpoints
- **Dashboard UI**: `http://localhost:5173`
- **Swagger API Docs**: `http://localhost:8000/docs`
- **Health & Dependency Probe**: `http://localhost:8000/api/v1/health`
- **Prometheus Metrics**: `http://localhost:8000/metrics`
