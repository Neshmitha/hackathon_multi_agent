# Multi-Agent Task & Calendar Synchronization System

A lightweight multi-agent assistant built with **Google Agent Development Kit (`google-adk`)** and **Gemini**. It manages session-isolated private notes and draft calendar events in **SQLite** (via **SQLAlchemy**) and supports explicit, user-triggered syncing to **Google Calendar API v3**.

---

## 1. Overview

Instead of using a single prompt to handle routing, database writes, external API calls, and user formatting, this project splits the workflow across a coordinator agent, a sequential pipeline, a tool-calling specialist, and a response formatter.

## 2. Problem Statement

- **Tool reliability vs. formatting:** Mixing database/API calls with conversational phrasing in one agent often produces messy or inconsistent outputs.
- **Session isolation:** Multiple users or sessions need private task and event storage without reading each other's data.
- **Safe external sync:** Casual notes or draft events should stay in local storage and only hit a real Google Calendar when explicitly requested.

## 3. Key Features

**Implemented**
- Hierarchical multi-agent pipeline using `Agent` and `SequentialAgent` (`google-adk==1.14.0`).
- Session-scoped SQLite storage (`events` and `notes` tables filtered by `session_id`).
- Private task/note creation & retrieval and private calendar event creation & listing.
- Explicit Google Calendar sync tool (`sync_to_google_calendar`) with a 3-tier credential fallback (`service-account-key.json` -> OAuth token/`gcloud` -> ADC).
- Dynamic current-date injection in the coordinator prompt.

**Scaffolded / Planned**
- Google Calendar MCP SSE integration (`McpToolset` and `SseServerParams` are imported in [`agent.py`](agent.py), currently bypassed in favor of the native Calendar API fallback).
- PostgreSQL support (`psycopg2-binary` is listed in [`requirements.txt`](requirements.txt), though SQLite is currently used).

## 4. Multi-Agent Architecture

- **`primary_coordinator` (`root_agent`):** Greets the user with today's date context and delegates task requests to `assistant_workflow`.
- **`assistant_workflow` (`SequentialAgent`):** Runs `task_specialist` first, then passes its raw output to `response_formatter` (falls back to `task_specialist` directly if `SequentialAgent` init fails).
- **`task_specialist`:** Executes SQLite and Google Calendar tools and returns clean raw results.
- **`response_formatter`:** Formats the specialist's raw output into a friendly, bulleted reply.

## 5. Architecture Workflow

```mermaid
flowchart TD
    User(["User"]) --> Coord["primary_coordinator (root_agent)"]
    Coord --> Seq["assistant_workflow (SequentialAgent)"]
    Seq -->|"Step 1"| Spec["task_specialist (5 Tools)"]
    Spec -->|"Private Notes & Events"| DB[("SQLite: /tmp/assistant.db")]
    Spec -->|"Explicit Sync Only"| GCal["Google Calendar API v3"]
    Spec -->|"Raw Results"| Fmt["response_formatter"]
    Fmt --> Reply(["Formatted Response"])
```

## 6. Technology Stack

| Component | Stack |
| :--- | :--- |
| Agent Framework | `google-adk==1.14.0` (`Agent`, `SequentialAgent`, `ToolContext`) |
| LLM | Gemini (`gemini-2.5-flash` default via `MODEL`) |
| Database & ORM | SQLite + SQLAlchemy |
| Calendar Integration | `google-api-python-client`, `google-auth`, `google-auth-oauthlib`, `google-auth-httplib2` |
| HTTP & Config | `httpx`, `urllib3`, `python-dotenv` |

## 7. Project Folder Structure

```text
hackathon_multi_agent/
├── __init__.py          # Exports agent module for ADK CLI discovery
├── agent.py             # Database models, tools, credential fallback, and agents
├── requirements.txt     # Python dependencies
├── .gitignore           # Ignores service-account-key.json
├── .env                 # Environment configuration (keep secrets private)
├── assistant.db         # Local SQLite snapshot (runtime writes to /tmp/assistant.db)
└── README.md
```

## 8. Individual Agent Responsibilities

| Agent | Role | Tools / Sub-Agents |
| :--- | :--- | :--- |
| `primary_coordinator` | Entry point, greeting, delegation | `assistant_workflow` |
| `assistant_workflow` | Deterministic 2-step execution | `task_specialist`, `response_formatter` |
| `task_specialist` | Database CRUD + explicit Calendar sync | 5 Python function tools |
| `response_formatter` | User-friendly formatting | None |

## 9. Tools and Tool Integrations

- `store_task_in_database(tool_context, task_details)` — Saves a note/task to `notes` for the current `session_id`.
- `get_tasks_from_database(tool_context)` — Lists saved notes/tasks for the current `session_id`.
- `create_calendar_event(tool_context, summary, start_time, end_time, description="")` — Saves a private event to `events`.
- `list_calendar_events(tool_context)` — Lists private events for the current `session_id`.
- `sync_to_google_calendar(tool_context, summary, start_time, end_time)` — Inserts an event into the user's `primary` Google Calendar using `get_calendar_service()`.
- Helpers: `get_session_id(tool_context)` reads `_invocation_context.session.id` (with `session_id` and `"default_session"` fallbacks); `get_calendar_service()` resolves credentials in order: `service-account-key.json` -> `GOOGLE_OAUTH_ACCESS_TOKEN` / `gcloud auth print-access-token` -> ADC.

## 10. Database Architecture

- **Engine:** SQLAlchemy connected to `sqlite:////tmp/assistant.db` (`/tmp` provides write access on Cloud Run).
- **Tables:**
  - `events` (`DBEvent`): `id`, `session_id`, `summary`, `start_time`, `end_time`, `description`
  - `notes` (`DBNote`): `id`, `session_id`, `content`
- **Isolation:** Every tool scopes queries and inserts by `session_id` and closes `SessionLocal()` in a `finally` block.

## 11. Google Calendar MCP Integration

- `agent.py` imports `McpToolset` and `SseServerParams` and monkey-patches `httpx.AsyncClient` / `httpx.Client` (`verify=False`) to bypass an SSL hostname mismatch on the MCP SSE transport.
- Because the MCP endpoint returned `404` during development, `McpToolset` is not attached to `task_specialist`; real calendar sync runs through the native Google Calendar API v3 fallback (`sync_to_google_calendar`).
- Live calendar sync requires valid external Google Calendar credentials and has not been independently verified without them.

## 12. Installation and Setup

```bash
git clone https://github.com/Neshmitha/hackathon_multi_agent.git
cd hackathon_multi_agent
python -m venv .venv
# Linux/macOS: source .venv/bin/activate | Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

> **Windows note:** Because `DATABASE_URL` uses `sqlite:////tmp/assistant.db`, ensure `\tmp` exists on your current drive (e.g., `mkdir C:\tmp`) before running locally.

## 13. Environment Variables

Configure `.env` with your own values (never commit real keys or tokens):

```dotenv
MODEL=gemini-2.5-flash
PROJECT_ID=your-gcp-project-id
PROJECT_NUMBER=your-gcp-project-number
GOOGLE_CLOUD_PROJECT=your-gcp-project-id
GOOGLE_CLOUD_LOCATION=us-central1
GOOGLE_GENAI_USE_VERTEXAI=TRUE
# Optional if not using Vertex AI:
# GOOGLE_GENAI_USE_VERTEXAI=FALSE
# GOOGLE_API_KEY=your-gemini-api-key
# Optional Calendar fallback:
# GOOGLE_OAUTH_ACCESS_TOKEN=your-oauth-access-token
```

## 14. How to Run Locally

From inside `hackathon_multi_agent/`:

```bash
adk run .
```

Or launch the ADK web UI from the parent directory:

```bash
cd ..
adk web
```

## 15. Google Cloud Run Deployment

The app is structured for Cloud Run (`/tmp/assistant.db` for ephemeral writes, ADC fallback in `get_calendar_service()`, and Vertex AI env vars), though no `Dockerfile` is committed yet. With the ADK CLI, deployment typically uses:

```bash
adk deploy cloud_run --project=your-gcp-project-id --region=us-central1 --service_name=hackathon-multi-agent .
```

## 16. Sample Usage

Illustrative prompts and expected tool routing:
- `"Save a task: Prepare system design slides"` -> `store_task_in_database`
- `"Show my saved tasks"` -> `get_tasks_from_database`
- `"Add a private event 'Team Sync' from 2026-04-10T10:00:00Z to 2026-04-10T11:00:00Z"` -> `create_calendar_event`
- `"List my private calendar events"` -> `list_calendar_events`
- `"Sync to my real Google Calendar: 'Demo' from 2026-04-10T15:00:00+05:30 to 2026-04-10T15:30:00+05:30"` -> `sync_to_google_calendar`

## 17. Challenges Faced and Solutions

- **MCP 404 errors:** Added a native `googleapiclient` Calendar v3 fallback (`get_calendar_service`).
- **SSL hostname mismatch in `httpx`:** Monkey-patched `httpx` clients (`verify=False`) so MCP transport wouldn't fail TLS checks (hackathon workaround).
- **ADK `1.14.0` quirks:** Added a `try/except` fallback around `SequentialAgent` and checked `_invocation_context.session.id` in `get_session_id()`.
- **Cloud Run filesystem permissions:** Stored SQLite under `/tmp/assistant.db`.

## 18. Limitations

- `/tmp/assistant.db` is ephemeral on Cloud Run and resets on container restarts.
- Only create and list operations are implemented (no edit, delete, or conflict checks).
- Event timestamps are stored as unvalidated strings (Google Calendar requires RFC 3339 format).
- `httpx` `verify=False` disables TLS verification globally and is unsafe for production.
- No automated test suite or `Dockerfile` is included yet.

## 19. Future Enhancements

- Re-enable `McpToolset` with valid TLS certificates and remove the `verify=False` patch.
- Move from `/tmp` SQLite to Cloud SQL for PostgreSQL (using `psycopg2-binary`).
- Add update/delete tools, timezone/date validation, `pytest` tests, and a `Dockerfile`.

## 20. Learning Outcomes

- Designing multi-agent coordinator + sequential specialist/formatter pipelines in Google ADK.
- Isolating multi-session state cleanly through `ToolContext` and SQLAlchemy.
- Building practical fallbacks for authentication, agent orchestration, and external APIs while understanding prototype vs. production trade-offs.
