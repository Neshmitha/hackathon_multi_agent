# Multi-Agent Task & Calendar Synchronization System

A hierarchical multi-agent conversational assistant built with **Google Agent Development Kit (ADK)** and **Gemini** that manages session-isolated private tasks/notes and calendar events in a local **SQLite** database (via **SQLAlchemy**), while supporting explicit, user-triggered synchronization to **Google Calendar API v3**.

> **Project Status & Transparency Note:** This repository is a hackathon prototype (`google-adk==1.14.0`). All architectural descriptions below reflect the actual implementation in [`agent.py`](agent.py). Where components are partially scaffolded (such as MCP SSE imports and `psycopg2-binary`) or unverified without external credentials (live Google Calendar sync and Cloud Run deployment), this document explicitly distinguishes **implemented** behavior from **fallback** or **planned** capabilities.

---

## Table of Contents

1. [Project Title and Overview](#1-project-title-and-overview)
2. [Problem Statement](#2-problem-statement)
3. [Key Features](#3-key-features)
4. [Multi-Agent Architecture](#4-multi-agent-architecture)
5. [Architecture Workflow](#5-architecture-workflow)
6. [Technology Stack](#6-technology-stack)
7. [Project Folder Structure](#7-project-folder-structure)
8. [Individual Agent Responsibilities](#8-individual-agent-responsibilities)
9. [Tools and Tool Integrations](#9-tools-and-tool-integrations)
10. [Database Architecture](#10-database-architecture)
11. [Google Calendar MCP Integration](#11-google-calendar-mcp-integration)
12. [Installation and Setup](#12-installation-and-setup)
13. [Environment Variables](#13-environment-variables)
14. [How to Run Locally](#14-how-to-run-locally)
15. [Google Cloud Run Deployment](#15-google-cloud-run-deployment)
16. [Sample Usage](#16-sample-usage)
17. [Challenges Faced and Solutions](#17-challenges-faced-and-solutions)
18. [Limitations](#18-limitations)
19. [Future Enhancements](#19-future-enhancements)
20. [Learning Outcomes](#20-learning-outcomes)

---

## 1. Project Title and Overview

**Multi-Agent Task & Calendar Synchronization System** (`hackathon_multi_agent`) is an AI productivity assistant designed around separation of concerns. Instead of relying on a single monolithic prompt to reason, call database tools, hit external APIs, and format responses, the system decomposes responsibilities across specialized ADK agents:

- A **Primary Coordinator Agent** (`root_agent` / `primary_coordinator`) that handles session greetings, injects the current date, and delegates task requests.
- A **Sequential Workflow Orchestrator** (`assistant_workflow` via `SequentialAgent`) that chains execution from tool invocation to response presentation.
- A **Task Specialist Agent** (`task_specialist`) that interacts with SQLite/SQLAlchemy tools and the Google Calendar v3 API.
- A **Response Formatter Agent** (`response_formatter`) that converts raw tool outputs into clean, user-friendly responses.

---

## 2. Problem Statement

Building a conversational task and calendar assistant introduces four practical engineering problems:

1. **Tool Reliability vs. Conversational Polish:** Asking a single LLM agent to execute structured database/API calls *and* craft warm, formatted prose in one step can cause inconsistent tool arguments or leaks of raw JSON/dictionary payloads into user replies.
2. **Multi-Session Data Isolation:** Multiple users or chat sessions interacting with the same backend must not read or overwrite each other's private notes and draft events.
3. **Controlled External Side Effects:** Every casual "remind me" or draft event should not immediately mutate a user's live Google Calendar. Draft/private storage should remain isolated in an internal database unless the user explicitly asks to sync externally.
4. **Environment & Transport Fragility:** Hackathon and cloud environments frequently surface credential differences (service accounts vs. OAuth tokens vs. ADC), read-only container filesystems (requiring `/tmp/` writes on Cloud Run), and MCP endpoint/TLS issues.

---

## 3. Key Features

### Implemented Features

- **Hierarchical Multi-Agent Orchestration:** Uses `Agent` and `SequentialAgent` from `google-adk==1.14.0` to separate routing, tool execution, and formatting.
- **Session-Scoped Private Storage:** Automatically extracts the active ADK `session_id` from `ToolContext` and isolates all `events` and `notes` rows per session in SQLite.
- **Private Task & Note Management:** Create and retrieve session-specific notes/tasks (`store_task_in_database`, `get_tasks_from_database`).
- **Private Calendar Event Management:** Create and list session-specific draft/private calendar events (`create_calendar_event`, `list_calendar_events`).
- **Explicit Real Calendar Sync:** Separate `sync_to_google_calendar` tool guarded by agent instructions so Google Calendar API v3 (`primary` calendar) is only called on explicit user request.
- **Multi-Tier Google Credential Resolution:** `get_calendar_service()` checks for `service-account-key.json`, falls back to `GOOGLE_OAUTH_ACCESS_TOKEN` / `gcloud auth print-access-token`, and finally falls back to Application Default Credentials (ADC).
- **Dynamic Date Awareness:** Injects the current server date (`datetime.now().strftime('%a, %b %d, %Y')`) into the coordinator's system instruction at startup.
- **Resilient Fallbacks:** Falls back directly to `task_specialist` if `SequentialAgent` initialization raises an exception, and falls back to `"default_session"` if session metadata is unavailable on `ToolContext`.

### Scaffolded / Not Yet Active

- **Google Calendar MCP Toolset:** `McpToolset` and `SseServerParams` are imported in `agent.py` alongside an `httpx` SSL verification workaround, but are not wired into `task_specialist` due to a `404` fallback to native Google Calendar API calls.
- **PostgreSQL Support:** `psycopg2-binary` is included in `requirements.txt`, though the active database engine in `agent.py` is SQLite.

---

## 4. Multi-Agent Architecture

The system follows a **Coordinator -> Sequential Pipeline (Specialist -> Formatter)** pattern powered by Google ADK:

1. **`primary_coordinator` (`root_agent`)**: The entry point exposed to ADK (`adk run .` / `adk web`). It greets the user and delegates operational requests to `assistant_workflow`.
2. **`assistant_workflow` (`SequentialAgent`)**: Deterministic two-step sub-agent pipeline that guarantees `task_specialist` completes database/API tool calls *before* `response_formatter` crafts the final message.
   - *Resilience note:* Wrapped in a `try/except Exception` block in `agent.py` that falls back to `assistant_workflow = task_specialist` if `SequentialAgent` construction fails under ADK `1.14.0` field constraints.
3. **`task_specialist` (`Agent`)**: Pure execution agent with access to all 5 tools. Instructed to return raw tool results clearly so the downstream agent can parse them reliably.
4. **`response_formatter` (`Agent`)**: Tool-free presentation agent that receives the output of `task_specialist` and formats it into readable bullet points and friendly language.

---

## 5. Architecture Workflow

```mermaid
flowchart TD
    User(["User Prompt"]) --> Coordinator["primary_coordinator (root_agent)"]
    Coordinator -->|"Greets user or delegates task"| Seq{"assistant_workflow (SequentialAgent)"}

    Seq -->|"Step 1"| Specialist["task_specialist (Agent + 5 Tools)"]

    Specialist -->|"Notes / Tasks"| NoteTools["store_task_in_database / get_tasks_from_database"]
    Specialist -->|"Private Events"| EventTools["create_calendar_event / list_calendar_events"]
    Specialist -->|"Explicit Real Sync"| SyncTool["sync_to_google_calendar"]

    NoteTools -->|"Filter by session_id"| SQLite[("SQLite DB: /tmp/assistant.db")]
    EventTools -->|"Filter by session_id"| SQLite

    SyncTool --> Creds["get_calendar_service()"]
    Creds -->|"1. service-account-key.json\n2. OAuth Token / gcloud\n3. ADC"| GCal["Google Calendar API v3 (primary)"]

    NoteTools --> RawOut["Raw Structured Tool Output"]
    EventTools --> RawOut
    SyncTool --> RawOut

    RawOut -->|"Step 2"| Formatter["response_formatter (Agent)"]
    Formatter --> Reply(["Formatted User Response"])
```

---

## 6. Technology Stack

| Layer | Technology / Library | Purpose in This Project | Status |
| :--- | :--- | :--- | :--- |
| **Agent Framework** | `google-adk==1.14.0` | `Agent`, `SequentialAgent`, `ToolContext`, `McpToolset`, `SseServerParams` | Active (`McpToolset` imported only) |
| **LLM** | Gemini (`gemini-2.5-flash` default) | Powers coordinator, specialist, and formatter agents via `MODEL` env var | Active |
| **ORM & Database** | `SQLAlchemy` + `SQLite` | Defines `DBEvent` & `DBNote` models stored at `sqlite:////tmp/assistant.db` | Active |
| **Google Calendar API** | `google-api-python-client`, `google-auth`, `google-auth-oauthlib`, `google-auth-httplib2` | Builds `calendar` `v3` service and inserts events into `primary` calendar | Active fallback (unverified without live creds) |
| **HTTP / TLS Workaround** | `httpx`, `urllib3` | Monkey-patches `httpx` clients (`verify=False`) for MCP SSL mismatch | Active at import time |
| **Configuration** | `python-dotenv` | Loads environment variables from `.env` via `load_dotenv()` | Active |
| **PostgreSQL Driver** | `psycopg2-binary` | Listed in `requirements.txt` for potential Cloud SQL/Postgres migration | Listed only (unused in `agent.py`) |

---

## 7. Project Folder Structure

```text
hackathon_multi_agent/
├── __init__.py          # Package entry point exposing `agent` for Google ADK CLI discovery
├── agent.py             # Core application: SSL patch, DB models, tools, and multi-agent definitions
├── requirements.txt     # Python dependencies pinned for Google ADK 1.14.0 and supporting libraries
├── .gitignore           # Excludes service-account-key.json from version control
├── .env                 # Local environment configuration (do not commit secrets)
├── assistant.db         # Pre-existing SQLite file in repo root (runtime uses /tmp/assistant.db)
└── README.md            # Project documentation
```

> **Note:** In the current repository snapshot, `__pycache__/` and `assistant.db` are also tracked, and `.gitignore` only excludes `service-account-key.json`. Ensure `.env` and any credential files are never populated with real secrets if committed.

---

## 8. Individual Agent Responsibilities

| Agent Variable | ADK `name` | Type | Model | Tools / Sub-Agents | Core Responsibility |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `root_agent` | `primary_coordinator` | `Agent` | `MODEL` (`gemini-2.5-flash`) | `sub_agents=[assistant_workflow]` | Greets user with today's date context and delegates all task/calendar requests to `assistant_workflow`. |
| `assistant_workflow` | `assistant_workflow` | `SequentialAgent` | N/A (Orchestrator) | `sub_agents=[task_specialist, response_formatter]` | Executes `task_specialist` followed by `response_formatter` in deterministic order (falls back to `task_specialist` on init error). |
| `task_specialist` | `task_specialist` | `Agent` | `MODEL` (`gemini-2.5-flash`) | 5 Python function tools | Executes SQLite CRUD operations for notes/events and triggers `sync_to_google_calendar` only when explicitly requested; outputs clear raw results. |
| `response_formatter` | `response_formatter` | `Agent` | `MODEL` (`gemini-2.5-flash`) | None | Transforms `task_specialist`'s raw tool data into a warm, bulleted, emoji-enhanced user response. |

---

## 9. Tools and Tool Integrations

All tools are implemented as typed Python functions in [`agent.py`](agent.py) accepting `tool_context: ToolContext` and returning JSON-serializable `dict` responses.

### Helper Functions

- **`get_session_id(tool_context: ToolContext) -> str`**
  - Attempts `tool_context._invocation_context.session.id` (standard pattern in ADK `1.14.0`).
  - Falls back to `tool_context.session_id` if present.
  - Defaults to `"default_session"` if neither attribute exists.
- **`get_calendar_service()`**
  - Resolves Google Calendar API v3 credentials in three ordered fallbacks (scope: `https://www.googleapis.com/auth/calendar`):
    1. Service account JSON file at `service-account-key.json` (`google.oauth2.service_account.Credentials`).
    2. OAuth access token from `GOOGLE_OAUTH_ACCESS_TOKEN` environment variable, or by invoking `gcloud auth print-access-token`.
    3. Application Default Credentials via `google.auth.default(...)`.

### Agent Tools (Assigned to `task_specialist`)

| Tool Name | Signature | Behavior | Return Format |
| :--- | :--- | :--- | :--- |
| `store_task_in_database` | `(tool_context, task_details: str)` | Inserts a new `DBNote` row scoped to `session_id`. | `{"status": "success", "message": "Saved note: ..."}` |
| `get_tasks_from_database` | `(tool_context)` | Queries all `DBNote` rows matching `session_id`. | `{"status": "success", "notes": [...]}` |
| `create_calendar_event` | `(tool_context, summary: str, start_time: str, end_time: str, description: str = "")` | Inserts a new `DBEvent` row scoped to `session_id`. | `{"status": "success", "message": "Successfully saved '...' to your private events!"}` |
| `list_calendar_events` | `(tool_context)` | Queries all `DBEvent` rows matching `session_id`. | `{"status": "success", "events": [{"summary", "start", "end"}, ...]}` |
| `sync_to_google_calendar` | `(tool_context, summary: str, start_time: str, end_time: str)` | Calls `get_calendar_service()` and executes `service.events().insert(calendarId='primary', body=event)`. | `{"status": "success", "message": "Real Google Calendar Synced! Link: ..."}` or `{"status": "error", "message": "..."}` |

---

## 10. Database Architecture

Persistence is implemented using **SQLAlchemy** (`declarative_base`, `sessionmaker`) backed by **SQLite**:

- **Connection String:** `DATABASE_URL = "sqlite:////tmp/assistant.db"`
  - Chosen intentionally so the container can write to `/tmp/` when deployed to Cloud Run's ephemeral filesystem.
  - Tables are auto-created on startup via `Base.metadata.create_all(bind=engine)`.
- **Session Management:** Every tool opens a fresh `SessionLocal()` session and closes it inside a `try ... finally: db.close()` block.
- **Multi-User Isolation:** Every row includes a `session_id` string column, and all queries filter strictly by `session_id == get_session_id(tool_context)`.

### Schema

#### `events` (`DBEvent`)

| Column | SQLAlchemy Type | Constraints / Notes |
| :--- | :--- | :--- |
| `id` | `Integer` | Primary key |
| `session_id` | `String` | ADK session identifier |
| `summary` | `String` | Event title |
| `start_time` | `String` | Event start timestamp string |
| `end_time` | `String` | Event end timestamp string |
| `description` | `Text` | Optional event description |

#### `notes` (`DBNote`)

| Column | SQLAlchemy Type | Constraints / Notes |
| :--- | :--- | :--- |
| `id` | `Integer` | Primary key |
| `session_id` | `String` | ADK session identifier |
| `content` | `Text` | Task or note body |

---

## 11. Google Calendar MCP Integration

During development, the project explored connecting to a remote Google Calendar **Model Context Protocol (MCP)** server over Server-Sent Events (SSE):

- **What exists in the codebase:**
  - `McpToolset` and `SseServerParams` are imported from `google.adk.tools.mcp_tool` in [`agent.py`](agent.py).
  - Lines 6–25 of `agent.py` monkey-patch `httpx.AsyncClient.__init__` and `httpx.Client.__init__` to set `kwargs['verify'] = False` and disable `urllib3` `InsecureRequestWarning`, addressing an SSL hostname mismatch encountered by the `httpx`-based MCP transport.
- **Why the native fallback is active:**
  - As documented in `agent.py` (`# Fallback to the native Google Calendar API when the MCP endpoint returns 404.`), the MCP endpoint returned `404` during hackathon integration.
  - Consequently, `McpToolset` is **not instantiated or attached** to `task_specialist`. Instead, real calendar synchronization is routed through `sync_to_google_calendar()`, which calls Google Calendar API v3 directly via `google-api-python-client`.
- **Verification Status:**
  - Live Google Calendar API insertion (`calendarId='primary'`) requires valid external credentials (`service-account-key.json` shared with the target calendar, an OAuth access token, or ADC) and has **not** been independently verified in this documentation update.

---

## 12. Installation and Setup

### Prerequisites

- Python 3.11+ (Python 3.12 was used in the original development environment)
- `pip`
- (Optional, for real Google Calendar sync) A Google Cloud project with the **Google Calendar API** enabled and either a `service-account-key.json` file or `gcloud` CLI authentication

### Steps

1. **Clone the repository:**

   ```bash
   git clone https://github.com/Neshmitha/hackathon_multi_agent.git
   cd hackathon_multi_agent
   ```

2. **Create and activate a virtual environment:**

   - **macOS / Linux:**
     ```bash
     python3 -m venv .venv
     source .venv/bin/activate
     ```
   - **Windows (PowerShell):**
     ```powershell
     python -m venv .venv
     .venv\Scripts\Activate.ps1
     ```

3. **Install dependencies:**

   ```bash
   pip install -r requirements.txt
   ```

4. **Prepare the `/tmp` directory (Windows local runs only):**
   - `agent.py` configures SQLite at `sqlite:////tmp/assistant.db`. On Linux/macOS `/tmp` exists by default; on Windows, ensure `\tmp` exists on the drive from which you launch Python (e.g., `mkdir C:\tmp` if running on `C:`).

5. **Configure environment variables and optional credentials:**
   - Update `.env` with your own values (see [Environment Variables](#13-environment-variables)).
   - If using a service account for `sync_to_google_calendar`, place `service-account-key.json` in the repository root (it is ignored by `.gitignore`).

---

## 13. Environment Variables

Create or update `.env` in the project root using placeholders like the following (never commit real API keys, tokens, or credentials):

```dotenv
# Model & Google Cloud / Vertex AI Configuration
MODEL=gemini-2.5-flash
PROJECT_ID=your-gcp-project-id
PROJECT_NUMBER=your-gcp-project-number
GOOGLE_CLOUD_PROJECT=your-gcp-project-id
GOOGLE_CLOUD_LOCATION=us-central1
GOOGLE_GENAI_USE_VERTEXAI=TRUE

# Optional: Set if using Gemini Developer API instead of Vertex AI
# GOOGLE_GENAI_USE_VERTEXAI=FALSE
# GOOGLE_API_KEY=your-gemini-api-key

# Optional: Fallback OAuth token for Google Calendar API if no service-account-key.json
# GOOGLE_OAUTH_ACCESS_TOKEN=your-oauth-access-token

# Additional deployment/config metadata placeholders present in project config
SA_NAME=your-service-account-name
SERVICE_ACCOUNT=your-service-account-email@your-gcp-project-id.iam.gserviceaccount.com
DB_NAME=your-database-name
```

| Variable | Used By | Default in `agent.py` | Description |
| :--- | :--- | :--- | :--- |
| `MODEL` | `agent.py` | `"gemini-2.5-flash"` | Gemini model identifier passed to all ADK agents. |
| `PROJECT_ID` | `agent.py` | `"hackathon-multi-agent"` | GCP Project ID loaded at startup. |
| `PROJECT_NUMBER` | `agent.py` | `None` | GCP Project Number loaded via `os.getenv("PROJECT_NUMBER")`. |
| `GOOGLE_OAUTH_ACCESS_TOKEN` | `agent.py` | `None` | Optional OAuth bearer token fallback inside `get_calendar_service()`. |
| `GOOGLE_GENAI_USE_VERTEXAI` | `google-adk` / `google-genai` | — | Set `TRUE` for Vertex AI or `FALSE` for Gemini API key auth. |
| `GOOGLE_CLOUD_PROJECT` | `google-adk` / `google-genai` | — | GCP project used by Vertex AI backend. |
| `GOOGLE_CLOUD_LOCATION` | `google-adk` / `google-genai` | — | Vertex AI region (e.g., `us-central1`). |
| `SA_NAME`, `SERVICE_ACCOUNT`, `DB_NAME` | `.env` metadata | — | Deployment/service-account/DB placeholders; not directly read by `agent.py`. |

---

## 14. How to Run Locally

Because [`__init__.py`](__init__.py) exports `from . import agent` and [`agent.py`](agent.py) defines `root_agent`, the project is structured for the **Google ADK CLI**:

### Option 1: Interactive Terminal CLI (Documented in `agent.py`)

Run from inside the `hackathon_multi_agent/` directory:

```bash
adk run .
```

### Option 2: ADK Web UI

Run from the **parent directory** containing `hackathon_multi_agent/` so ADK discovers the folder as an agent package:

```bash
cd ..
adk web
```

Then select `hackathon_multi_agent` in the ADK web interface (typically `http://localhost:8000`).

---

## 15. Google Cloud Run Deployment

The codebase includes explicit readiness patterns for **Google Cloud Run**:

1. **Ephemeral Writable SQLite Path:** `DATABASE_URL = "sqlite:////tmp/assistant.db"` ensures SQLite writes succeed in Cloud Run's writable `/tmp` memory-backed filesystem.
2. **Application Default Credentials (ADC):** `get_calendar_service()` falls back to `google.auth.default(scopes=['https://www.googleapis.com/auth/calendar'])`, allowing seamless authentication via the Cloud Run service's attached IAM service account.
3. **Vertex AI Environment Variables:** `.env` includes `GOOGLE_GENAI_USE_VERTEXAI`, `GOOGLE_CLOUD_PROJECT`, and `GOOGLE_CLOUD_LOCATION` for serverless execution without static API keys.

> **Important:** No `Dockerfile`, `cloudbuild.yaml`, or deployment script is currently committed in this repository, and Cloud Run deployment has not been independently verified from this snapshot.

When deploying a `google-adk` agent package directly with the ADK CLI, the standard pattern is:

```bash
adk deploy cloud_run \
  --project=your-gcp-project-id \
  --region=us-central1 \
  --service_name=hackathon-multi-agent \
  .
```

*(Ensure the Cloud Run runtime service account has Vertex AI User permissions and, if using real calendar sync, Google Calendar access/delegation configured.)*

---

## 16. Sample Usage

The following **illustrative prompts** demonstrate how user requests route through `primary_coordinator` -> `assistant_workflow` (`task_specialist` -> `response_formatter`):

1. **Saving a Private Task / Note**
   - **Prompt:** `"Save a task: Finish system architecture slides before Friday."`
   - **Expected Agent Path:** `task_specialist` invokes `store_task_in_database` -> writes to `notes` table for current `session_id` -> `response_formatter` confirms with formatted bullet points.

2. **Listing Private Tasks**
   - **Prompt:** `"What notes or tasks have I saved today?"`
   - **Expected Agent Path:** `task_specialist` invokes `get_tasks_from_database` -> queries `notes` for current `session_id` -> `response_formatter` lists saved items.

3. **Creating a Private Draft Calendar Event**
   - **Prompt:** `"Schedule a private event called 'Mock Interview Prep' from 2026-04-10T10:00:00Z to 2026-04-10T11:00:00Z."`
   - **Expected Agent Path:** `task_specialist` invokes `create_calendar_event` -> writes to `events` table in SQLite without touching external Google Calendar -> `response_formatter` summarizes the saved event.

4. **Viewing Private Calendar Events**
   - **Prompt:** `"Show my private calendar events."`
   - **Expected Agent Path:** `task_specialist` invokes `list_calendar_events` -> returns `summary`, `start`, and `end` from `events` for current `session_id`.

5. **Explicitly Syncing to Real Google Calendar**
   - **Prompt:** `"Sync to my real Google Calendar: 'Hackathon Demo' from 2026-04-10T15:00:00+05:30 to 2026-04-10T15:30:00+05:30."`
   - **Expected Agent Path:** `task_specialist` invokes `sync_to_google_calendar` -> `get_calendar_service()` authenticates -> inserts event into `calendarId='primary'` -> `response_formatter` presents the returned event `htmlLink` (or surfaces credential errors if unconfigured).

---

## 17. Challenges Faced and Solutions

| Challenge | Observed Cause in Codebase | Solution Implemented |
| :--- | :--- | :--- |
| **MCP Server 404 Errors** | Remote Google Calendar MCP SSE endpoint was unavailable / returned `404`. | Built a native fallback (`get_calendar_service()` + `sync_to_google_calendar()`) using `google-api-python-client`. |
| **SSL Hostname Mismatch in `httpx`** | `httpx` used by ADK's MCP transport ignored global `ssl` context settings. | Monkey-patched `httpx.AsyncClient.__init__` and `httpx.Client.__init__` to force `verify=False` and suppressed `InsecureRequestWarning` *(hackathon workaround only)*. |
| **ADK `1.14.0` `SequentialAgent` & `ToolContext` Quirks** | Constructor sensitivity in `SequentialAgent` and internal `_invocation_context` structure in `ToolContext`. | Wrapped `SequentialAgent` in a `try/except` fallback to `task_specialist`, and checked `_invocation_context.session.id` before `session_id` in `get_session_id()`. |
| **Cloud Run Write Permissions** | Container root filesystems are read-only in Cloud Run. | Pointed SQLAlchemy to `sqlite:////tmp/assistant.db` for ephemeral write access. |
| **Cross-Environment Google Auth** | Local dev, CLI `gcloud`, and Cloud Run use different credential mechanisms. | Implemented a 3-tier credential chain: local key file -> env token / `gcloud` CLI -> ADC. |

---

## 18. Limitations

- **Ephemeral Persistence:** Because SQLite resides in `/tmp/assistant.db`, all stored notes and private events are lost when a Cloud Run instance scales down, restarts, or routes across multiple container instances.
- **Create & Read Only:** There are currently no tools to update, delete, search, or check scheduling conflicts for notes or events.
- **No Date/Time Validation:** `start_time` and `end_time` are stored as raw `String` columns. Calling `sync_to_google_calendar` will fail unless the LLM supplies valid RFC 3339 timestamps with timezone offsets/UTC `Z`.
- **Global TLS Verification Disabled:** The `httpx` monkey-patch (`verify=False`) disables SSL certificate verification process-wide, which is insecure for production deployments.
- **Blocking `os.popen` Auth Fallback:** If neither `service-account-key.json` nor `GOOGLE_OAUTH_ACCESS_TOKEN` is present, `get_calendar_service()` invokes `os.popen('gcloud auth print-access-token')`, which blocks and assumes `gcloud` is installed.
- **Repository Hygiene & Missing Artifacts:** No `Dockerfile`, unit tests, or CI workflow exist yet, and `.env` / `assistant.db` / `__pycache__` are currently tracked in git.

---

## 19. Future Enhancements

- **Re-enable MCP Toolset Safely:** Once a valid Calendar MCP server with proper TLS certificates is available, wire `McpToolset(connection_params=SseServerParams(...))` into `task_specialist` and remove the `httpx` `verify=False` monkey-patch.
- **Managed PostgreSQL / Cloud SQL Migration:** Replace `/tmp/assistant.db` with Cloud SQL for PostgreSQL (leveraging `psycopg2-binary` already listed in `requirements.txt`) and add Alembic schema migrations.
- **Full CRUD & Conflict Detection:** Add `update_calendar_event`, `delete_calendar_event`, `delete_task`, and free/busy overlap checks before syncing.
- **Strict Input Schemas:** Validate ISO-8601/RFC 3339 timestamps and user timezones using Pydantic models or helper parsers before persisting or calling Google Calendar.
- **Containerization & Testing:** Add a `Dockerfile`, `pytest` unit tests (mocking SQLAlchemy and Google Calendar API), and clean `.gitignore` rules for `.env`, `*.db`, and `__pycache__/`.

---

## 20. Learning Outcomes

- **Designing Multi-Agent Pipelines with Google ADK:** Learned how separating orchestration (`primary_coordinator`), deterministic sequencing (`SequentialAgent`), tool execution (`task_specialist`), and presentation (`response_formatter`) improves modularity and response consistency.
- **Session-Scoped Tool Design:** Practiced inspecting ADK's `ToolContext` lifecycle to isolate multi-user database state without exposing session IDs to prompt-injection errors.
- **Defensive Engineering Under Constraints:** Built layered fallbacks across agent construction (`SequentialAgent` fallback), tool transport (MCP 404 -> native Calendar API), and authentication (Key file -> OAuth -> ADC).
- **Prototype vs. Production Trade-Offs:** Gained hands-on clarity on why hackathon shortcuts (such as `/tmp` SQLite and SSL `verify=False` monkey-patches) must be explicitly documented and replaced before production release.
