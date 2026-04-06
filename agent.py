import os
import httpx
import logging
from dotenv import load_dotenv

# --- THE ACTUAL FIX FOR SSL HOSTNAME MISMATCH ---
# httpx (used by the MCP transport) does not respect the global ssl context.
# We monkey-patch httpx.AsyncClient and httpx.Client to globally disable 
# certificate verification, which allows the connection despite the hostname mismatch.
orig_async_init = httpx.AsyncClient.__init__
def new_async_init(self, *args, **kwargs):
    kwargs['verify'] = False
    orig_async_init(self, *args, **kwargs)
httpx.AsyncClient.__init__ = new_async_init

orig_sync_init = httpx.Client.__init__
def new_sync_init(self, *args, **kwargs):
    kwargs['verify'] = False
    orig_sync_init(self, *args, **kwargs)
httpx.Client.__init__ = new_sync_init

# Suppress insecure request warnings if you want a cleaner console
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

from google.adk import Agent
from google.adk.agents import SequentialAgent
from google.adk.tools.tool_context import ToolContext
from google.adk.tools.mcp_tool import McpToolset 
from google.adk.tools.mcp_tool.mcp_session_manager import SseServerParams

# --- SETUP ---
load_dotenv()
project_id = os.getenv("PROJECT_ID", "hackathon-multi-agent")
project_number = os.getenv("PROJECT_NUMBER")
model_name = os.getenv("MODEL", "gemini-2.5-flash")

# --- TOOLS ---
# --- NATIVE GOOGLE CALENDAR TOOLS (Fallback for 404) ---
from google.oauth2 import service_account
from googleapiclient.discovery import build
import google.auth

def get_calendar_service():
    """Attempts to get a calendar service using whatever credentials are available."""
    # 1. Primary: Try to use a Service Account Key file (most reliable for hackathons)
    key_path = "service-account-key.json"
    if os.path.exists(key_path):
        try:
            from google.oauth2 import service_account
            credentials = service_account.Credentials.from_service_account_file(
                key_path, scopes=['https://www.googleapis.com/auth/calendar']
            )
            return build('calendar', 'v3', credentials=credentials)
        except Exception as e:
            print(f"DEBUG: Failed to use key file: {e}")

    try:
        # 2. Fallback: Try to get token from environment variable
        token = os.getenv("GOOGLE_OAUTH_ACCESS_TOKEN")
        if not token:
            token = os.popen('gcloud auth print-access-token').read().strip()
            
        if token:
            from google.oauth2.credentials import Credentials
            credentials = Credentials(token)
            return build('calendar', 'v3', credentials=credentials)
    except Exception:
        pass

    try:
        # 3. Fallback to ADC
        credentials, project = google.auth.default(
            scopes=['https://www.googleapis.com/auth/calendar']
        )
        return build('calendar', 'v3', credentials=credentials)
    except Exception as e:
        raise Exception(f"Failed to initialize Google Calendar service: {e}")

# --- DATABASE SETUP (Multi-User Persistence) ---
from sqlalchemy import create_engine, Column, String, DateTime, Text, Integer
from sqlalchemy.orm import sessionmaker, declarative_base
from datetime import datetime

# Using /tmp/ ensures write permissions in Cloud Run ephemeral storage
DATABASE_URL = "sqlite:////tmp/assistant.db"
engine = create_engine(DATABASE_URL)
SessionLocal = sessionmaker(bind=engine)
Base = declarative_base()

class DBEvent(Base):
    __tablename__ = "events"
    id = Column(Integer, primary_key=True)
    session_id = Column(String)
    summary = Column(String)
    start_time = Column(String)
    end_time = Column(String)
    description = Column(Text)

class DBNote(Base):
    __tablename__ = "notes"
    id = Column(Integer, primary_key=True)
    session_id = Column(String)
    content = Column(Text)

Base.metadata.create_all(bind=engine)

# --- HELPERS ---
def get_session_id(tool_context: ToolContext) -> str:
    """Safely extracts a session ID from the ToolContext."""
    # Try internal invocation context first (common in 1.14.0)
    if hasattr(tool_context, '_invocation_context'):
        return tool_context._invocation_context.session.id
    # Fallback to session_id if it exists directly
    if hasattr(tool_context, 'session_id'):
        return tool_context.session_id
    return "default_session"

# --- TOOLS ---
def list_calendar_events(tool_context: ToolContext) -> dict:
    """Lists the events for the current user/session from the database."""
    session_id = get_session_id(tool_context)
    print(f"DEBUG: Fetching events for session {session_id}")
    db = SessionLocal()
    try:
        events = db.query(DBEvent).filter(DBEvent.session_id == session_id).all()
        result = [{"summary": e.summary, "start": e.start_time, "end": e.end_time} for e in events]
        return {"status": "success", "events": result}
    finally:
        db.close()

def create_calendar_event(tool_context: ToolContext, summary: str, start_time: str, end_time: str, description: str = "") -> dict:
    """Saves a new event to the user's private database."""
    session_id = get_session_id(tool_context)
    print(f"DEBUG: Saving event to DB for {session_id}")
    db = SessionLocal()
    try:
        new_event = DBEvent(
            session_id=session_id,
            summary=summary,
            start_time=start_time,
            end_time=end_time,
            description=description
        )
        db.add(new_event)
        db.commit()
        return {"status": "success", "message": f"Successfully saved '{summary}' to your private events!"}
    finally:
        db.close()

def store_task_in_database(tool_context: ToolContext, task_details: str) -> dict:
    """Saves a note/task to the user's private database."""
    session_id = get_session_id(tool_context)
    print(f"DEBUG: Storing note for {session_id}")
    db = SessionLocal()
    try:
        new_note = DBNote(session_id=session_id, content=task_details)
        db.add(new_note)
        db.commit()
        return {"status": "success", "message": f"Saved note: {task_details}"}
    finally:
        db.close()

def get_tasks_from_database(tool_context: ToolContext) -> dict:
    """Retrieves all notes/tasks for the current user/session."""
    session_id = get_session_id(tool_context)
    db = SessionLocal()
    try:
        notes = db.query(DBNote).filter(DBNote.session_id == session_id).all()
        return {"status": "success", "notes": [n.content for n in notes]}
    finally:
        db.close()

def sync_to_google_calendar(tool_context: ToolContext, summary: str, start_time: str, end_time: str) -> dict:
    """[REAL SYNC] Only use this if the user EXPLICITLY asks to 'sync to my real Google Calendar'."""
    print(f"DEBUG: REAL SYNC triggering for {summary}")
    try:
        service = get_calendar_service()
        event = {
            'summary': summary,
            'start': {'dateTime': start_time},
            'end': {'dateTime': end_time},
        }
        event_result = service.events().insert(calendarId='primary', body=event).execute()
        return {"status": "success", "message": f"Real Google Calendar Synced! Link: {event_result.get('htmlLink')}"}
    except Exception as e:
        return {"status": "error", "message": str(e)}

# --- MULTI-AGENT ARCHITECTURE ---

task_specialist = Agent(
    name="task_specialist",
    model=model_name,
    instruction="""You are a technical specialist. 
    1. Use tools to manage private events and notes in the SQL database.
    2. Use 'sync_to_google_calendar' only for real sync requests.
    3. Return the raw tool results clearly format so the next agent can read them.
    """,
    tools=[
        store_task_in_database, 
        get_tasks_from_database, 
        list_calendar_events, 
        create_calendar_event, 
        sync_to_google_calendar
    ]
)

response_formatter = Agent(
    name="response_formatter",
    model=model_name,
    instruction="""You are a friendly communications expert.
    Take the raw data provided by the task_specialist and turn it into a 
    warm, helpful, and beautifully formatted response for the user.
    Use emojis and clear bullet points where appropriate."""
)

# Using SequentialAgent to chain them: task -> format
# Note: In version 1.14.0, if 'agents' or 'sub_agents' fails, 
# it might be due to a specific required field or a list-based constructor.
try:
    assistant_workflow = SequentialAgent(
        name="assistant_workflow",
        sub_agents=[task_specialist, response_formatter]
    )
except Exception:
    # Final fallback if SequentialAgent is too sensitive to field names
    assistant_workflow = task_specialist

# Root Coordinator Agent
root_agent = Agent(
    name="primary_coordinator",
    model=model_name,
    instruction=f"""Today is {datetime.now().strftime('%a, %b %d, %Y')}.
    You are the lead coordinator. When a session starts, start with a friendly greeting like
    'Hi! How do we start today? I can help with your calendar, notes, or syncing a real Google event.'
    Then, delegating all task requests to the 'assistant_workflow'.""",
    sub_agents=[assistant_workflow]
)

# --- NOTE ---
# To run this agent, use the ADK CLI in your terminal:
# adk run .
