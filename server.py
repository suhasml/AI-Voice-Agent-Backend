import logging
import os
import asyncio
from contextlib import asynccontextmanager
from dotenv import load_dotenv

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from livekit import api, rtc
from livekit.agents import (
    AutoSubscribe,
    JobContext,
    JobProcess,
    WorkerOptions,
    AgentSession,
    cli,

    llm,
)
from livekit.agents.voice import Agent
from livekit.plugins import openai, deepgram, elevenlabs, bey
import json
from datetime import datetime

# Import DB logic
import db

load_dotenv()

logger = logging.getLogger("voice-agent")
logger.setLevel(logging.INFO)
logging.getLogger("livekit.agents").setLevel(logging.ERROR)

# --- CONFIGURATION & ENV ---
LIVEKIT_URL = os.getenv("LIVEKIT_URL")
LIVEKIT_API_KEY = os.getenv("LIVEKIT_API_KEY")
LIVEKIT_API_SECRET = os.getenv("LIVEKIT_API_SECRET")
PORT = int(os.getenv("PORT", 8000))

# --- AGENT LOGIC (Merged from agent.py) ---

async def emit_tool_event(room: rtc.Room, tool_name: str, status: str, details: str = ""):
    if not room or not room.local_participant:
        return
    payload = json.dumps({
        "type": "tool_call",
        "tool": tool_name,
        "status": status,
        "details": details,
        "timestamp": datetime.now().isoformat()
    })
    await room.local_participant.publish_data(payload, reliable=True)

class VoiceAssistant:
    def __init__(self, room: rtc.Room):
        self.room = room
        self.user_phone = None
        self.user_name = None
        self.agent = None

    @llm.function_tool(description="Identify the user by their phone number")
    async def identify_user(self, phone_number: str):
        print(f"TOOL CALL: identify_user | Input: phone_number={phone_number}")
        # Normalize phone number (digits only) to prevent duplicates
        clean_phone = "".join(filter(str.isdigit, phone_number))
        
        await emit_tool_event(self.room, "identify_user", "started", f"Looking up {clean_phone}")
        user = await db.get_user_by_phone(clean_phone)
        if user:
            self.user_phone = clean_phone
            self.user_name = user.get("name")
            await emit_tool_event(self.room, "identify_user", "completed", f"Found user: {self.user_name}")
            res = f"User identified as {self.user_name}. You can proceed."
        else:
            await db.create_user(clean_phone)
            self.user_phone = clean_phone
            await emit_tool_event(self.room, "identify_user", "completed", "New user registered")
            res = "User not found, but I have registered them now as a new user."
        
        print(f"TOOL OUT: identify_user | Output: {res}")
        return res

    @llm.function_tool(description="Fetch available appointment slots")
    async def fetch_slots(self):
        print("TOOL CALL: fetch_slots | Input: None")
        await emit_tool_event(self.room, "fetch_slots", "started")
        slots = ["Tuesday 10:00 AM", "Tuesday 2:00 PM", "Wednesday 11:00 AM", "Thursday 4:00 PM"]
        await emit_tool_event(self.room, "fetch_slots", "completed", f"Found {len(slots)} slots")
        res = f"The available slots are: {', '.join(slots)}"
        print(f"TOOL OUT: fetch_slots | Output: {res}")
        return res

    @llm.function_tool(description="Book an appointment for the current user")
    async def book_appointment(self, date_time: str, description: str = "General Consultation"):
        print(f"TOOL CALL: book_appointment | Input: date_time={date_time}, description={description}")
        if not self.user_phone:
            res = "Please ask for the user's phone number first."
            print(f"TOOL OUT: book_appointment | Output: {res}")
            return res
        await emit_tool_event(self.room, "book_appointment", "started", f"Booking {date_time}")
        success, msg = await db.book_appointment(self.user_phone, date_time, description)
        status = "completed" if success else "failed"
        await emit_tool_event(self.room, "book_appointment", status, msg)
        res = f"Appointment booked successfully for {date_time}." if success else f"Failed to book: {msg}"
        print(f"TOOL OUT: book_appointment | Output: {res}")
        return res

    @llm.function_tool(description="Book multiple appointments in a single request. 'appointments_json' must be a JSON string of a list of objects, each containing 'time' and optional 'description'. Example: '[{\"time\": \"Tuesday 10:00 AM\", \"description\": \"Checkup\"}, {\"time\": \"Thursday 2:00 PM\"}]'")
    async def book_multiple_appointments(self, appointments_json: str):
        print(f"TOOL CALL: book_multiple_appointments | Input: appointments_json={appointments_json}")
        if not self.user_phone:
            res = "Please ask for the user's phone number first."
            print(f"TOOL OUT: book_multiple_appointments | Output: {res}")
            return res
        
        try:
            appointments = json.loads(appointments_json)
        except json.JSONDecodeError:
            res = "Failed to parse appointment details. Please provide valid JSON."
            print(f"TOOL OUT: book_multiple_appointments | Output: {res}")
            return res

        results = []
        await emit_tool_event(self.room, "book_multiple_appointments", "started", f"Booking {len(appointments)} slots")
        
        for appt in appointments:
            date_time = appt.get("time") or appt.get("date_time")
            description = appt.get("description", "General Consultation")
            
            if not date_time:
                results.append(f"Skipped one appointment due to missing time.")
                continue

            success, msg = await db.book_appointment(self.user_phone, date_time, description)
            if success:
                results.append(f"Successfully booked {date_time}.")
            else:
                results.append(f"Failed to book {date_time}: {msg}")

        final_msg = "\n".join(results)
        await emit_tool_event(self.room, "book_multiple_appointments", "completed", final_msg)
        print(f"TOOL OUT: book_multiple_appointments | Output: {final_msg}")
        return final_msg

    @llm.function_tool(description="Retrieve past appointments")
    async def retrieve_appointments(self):
        print("TOOL CALL: retrieve_appointments | Input: None")
        if not self.user_phone:
            res = "Please identify the user first."
            print(f"TOOL OUT: retrieve_appointments | Output: {res}")
            return res
        await emit_tool_event(self.room, "retrieve_appointments", "started")
        appts = await db.get_appointments(self.user_phone)
        if not appts:
            await emit_tool_event(self.room, "retrieve_appointments", "completed", "No appointments")
            res = "You have no upcoming appointments."
            print(f"TOOL OUT: retrieve_appointments | Output: {res}")
            return res
        appt_strings = [f"{a['dateTime']} ({a['status']})" for a in appts]
        await emit_tool_event(self.room, "retrieve_appointments", "completed", f"Found {len(appts)} appointments")
        res = "Your appointments are: " + ", ".join(appt_strings)
        print(f"TOOL OUT: retrieve_appointments | Output: {res}")
        return res

    @llm.function_tool(description="Cancel an appointment")
    async def cancel_appointment(self, date_time: str):
        print(f"TOOL CALL: cancel_appointment | Input: date_time={date_time}")
        if not self.user_phone:
            res = "Please identify the user first."
            print(f"TOOL OUT: cancel_appointment | Output: {res}")
            return res
        await emit_tool_event(self.room, "cancel_appointment", "started", f"Cancelling {date_time}")
        success = await db.cancel_appointment(date_time, self.user_phone)
        await emit_tool_event(self.room, "cancel_appointment", "completed" if success else "failed", "Cancelled" if success else "Not found")
        res = f"Appointment on {date_time} has been cancelled." if success else "Could not find that appointment to cancel."
        print(f"TOOL OUT: cancel_appointment | Output: {res}")
        return res

    @llm.function_tool(description="Cancel multiple appointments in a single request. 'appointment_dates_json' must be a JSON string of a list of date strings. Example: '[\"Tuesday 10:00 AM\", \"Thursday 2:00 PM\"]'")
    async def cancel_multiple_appointments(self, appointment_dates_json: str):
        print(f"TOOL CALL: cancel_multiple_appointments | Input: appointment_dates_json={appointment_dates_json}")
        if not self.user_phone:
            res = "Please identify the user first."
            print(f"TOOL OUT: cancel_multiple_appointments | Output: {res}")
            return res
        
        try:
            dates = json.loads(appointment_dates_json)
        except json.JSONDecodeError:
            res = "Failed to parse appointment dates. Please provide valid JSON."
            print(f"TOOL OUT: cancel_multiple_appointments | Output: {res}")
            return res

        results = []
        await emit_tool_event(self.room, "cancel_multiple_appointments", "started", f"Cancelling {len(dates)} slots")
        
        for date_time in dates:
            success = await db.cancel_appointment(date_time, self.user_phone)
            if success:
                results.append(f"Successfully cancelled {date_time}.")
            else:
                results.append(f"Failed to cancel {date_time} (not found).")

        final_msg = "\n".join(results)
        await emit_tool_event(self.room, "cancel_multiple_appointments", "completed", final_msg)
        print(f"TOOL OUT: cancel_multiple_appointments | Output: {final_msg}")
        return final_msg

    @llm.function_tool(description="Modify an appointment date/time")
    async def modify_appointment(self, old_date_time: str, new_date_time: str):
        print(f"TOOL CALL: modify_appointment | Input: old_date_time={old_date_time}, new_date_time={new_date_time}")
        if not self.user_phone:
            res = "Please identify the user first."
            print(f"TOOL OUT: modify_appointment | Output: {res}")
            return res
        await emit_tool_event(self.room, "modify_appointment", "started", f"Moving {old_date_time} to {new_date_time}")
        success, msg = await db.modify_appointment(old_date_time, new_date_time, self.user_phone)
        await emit_tool_event(self.room, "modify_appointment", "completed" if success else "failed", "Rescheduled" if success else msg)
        res = f"Appointment rescheduled to {new_date_time}." if success else f"Failed to reschedule: {msg}"
        print(f"TOOL OUT: modify_appointment | Output: {res}")
        return res

    @llm.function_tool(description="End the conversation and generate a summary")
    async def end_conversation(self):
        print("TOOL CALL: end_conversation | Input: None")
        await emit_tool_event(self.room, "end_conversation", "started", "Structuring summary...")
        
        summary = "Conversation ended."
        if self.agent:
            try:
                # Generate Summary using the session history

                chat_ctx = self.agent.history
                messages = [m for m in chat_ctx.items if m.type == "message"]
                
                transcript = ""
                for m in messages:
                    if not m.content:
                        continue
                    # Content is a list of ChatContent
                    content_str = ""
                    if isinstance(m.content, list):
                            for c in m.content:
                                if isinstance(c, str):
                                    content_str += c
                    elif isinstance(m.content, str):
                        content_str = m.content
                        
                    transcript += f"{m.role}: {content_str}\n"

                prompt = f"Summarize the following conversation in 3 bullet points. Also list details of any booked/modified appointments. Be professional.\n\n{transcript}"
                
                # Make a quick call to OpenAI
                client = openai.LLM(model="gpt-4.1-mini")
                # Create a temporary context for summary generation
                summary_ctx = llm.ChatContext()
                summary_ctx.add_message(role="user", content=prompt)
                
                stream = client.chat(chat_ctx=summary_ctx)
                full_text = ""
                async for chunk in stream:
                    if chunk.delta and chunk.delta.content:
                        full_text += chunk.delta.content
                summary = full_text
            except Exception as e:
                logger.error(f"Summary failed: {e}", exc_info=True)
                summary = "Failed to generate summary."
        
        payload = json.dumps({
            "type": "summary",
            "summary": summary,
            "appointments": [],
            "timestamp": datetime.now().isoformat()
        })
        await self.room.local_participant.publish_data(payload, reliable=True)
        await emit_tool_event(self.room, "end_conversation", "completed", "Summary sent")
        res = "I have sent the summary to your screen. Goodbye!"
        print(f"TOOL OUT: end_conversation | Output: {res}")
        return res


def prewarm(proc: JobProcess):
    proc.userdata["preload_data"] = "some data"

async def entrypoint(ctx: JobContext):
    # logger.info("Starting Voice Assistant Worker Job")
    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
    # logger.info("Agent connected to room")

    # Start Beyond Presence Avatar
    bey_api_key = os.getenv("BEY_API_KEY")
    if not bey_api_key:
        logger.error("BEY_API_KEY not found in environment variables.")
    
    # Check other keys
    if not os.getenv("DEEPGRAM_API_KEY"):
        logger.error("DEEPGRAM_API_KEY missing!")
    if not os.getenv("ELEVENLABS_API_KEY"):
        logger.error("ELEVENLABS_API_KEY missing!")
    if not os.getenv("OPENAI_API_KEY"):
        logger.error("OPENAI_API_KEY missing!")

    avatar = bey.AvatarSession(
        api_key=bey_api_key,
        avatar_id="694c83e2-8895-4a98-bd16-56332ca3f449",
        avatar_participant_identity="agent-avatar",
        avatar_participant_name="Agent"
    )
    
    assistant_logic = VoiceAssistant(ctx.room)

    from prompt import SYSTEM_PROMPT

    # Define the Agent (persona)
    voice_agent = Agent(
        instructions=SYSTEM_PROMPT,
    )

    # Initialize the runtime session
    agent_session = AgentSession(
        vad=ctx.proc.userdata.get("vad"),
        stt=deepgram.STT(model="nova-2"),
        llm=openai.LLM(model="gpt-4.1-mini"),
        tts=deepgram.TTS(model="aura-asteria-en"),
        tools=llm.find_function_tools(assistant_logic),
    )
    
    # Allow tools to access the session
    assistant_logic.agent = agent_session

    # Run avatar and agent startup in parallel to reduce initial latency
    # This ensures the agent is ready to speak/listen even if the avatar takes a moment to join.
    t_avatar = asyncio.create_task(avatar.start(agent_session, room=ctx.room))
    t_agent = asyncio.create_task(agent_session.start(voice_agent, room=ctx.room))
    
    await asyncio.gather(t_avatar, t_agent)

    await agent_session.say("Hello! I'm Nova, your appointment assistant. Can I help you get started with the appointment process?", allow_interruptions=True)

# --- SERVER LIFESPAN ---
# Pattern: Start the LiveKit Worker in the background when FastAPI starts.

# --- SERVER LIFESPAN ---
import multiprocessing
import sys

def run_livekit_worker():
    """
    Function to run the LiveKit Worker in a separate process.
    Must be at top-level for Windows multiprocessing pickling.
    """
    # Create options inside the process to avoid pickling issues
    opts = WorkerOptions(entrypoint_fnc=entrypoint, prewarm_fnc=prewarm)
    
    # Patch sys.argv to hide uvicorn arguments from livekit cli
    sys_argv_backup = sys.argv
    sys.argv = ["agent", "start"]
    try:
        logger.info("Starting LiveKit Worker Process...")
        cli.run_app(opts)
    except Exception as e:
        logger.error(f"Worker process failed: {e}")
    finally:
        sys.argv = sys_argv_backup

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: Run Worker in a separate PROCESS.
    # This avoids 'signal only works in main thread' error and blocking.
    worker_process = multiprocessing.Process(target=run_livekit_worker)
    worker_process.start()
    
    yield
    
    # Shutdown
    if worker_process.is_alive():
        logger.info("Terminating LiveKit Worker...")
        worker_process.terminate()
        worker_process.join()

# --- API APP ---

app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/token")
async def get_token(name: str = "User"):
    """
    Generate a LiveKit token for the frontend user.
    """
    try:
        # Create a unique identity for the user
        participant_identity = f"user-{datetime.now().timestamp()}"
        
        # Room to join - Use random room to ensure fresh agent dispatch
        room_name = f"room-{datetime.now().strftime('%H%M%S')}-{int(datetime.now().timestamp())}"
        logger.info(f"Generated token for room: {room_name}")
        
        # Define the grant (permission)
        grant = api.VideoGrants(room_join=True, agent=False, room=room_name)
        
        # Create the token
        token = api.AccessToken(LIVEKIT_API_KEY, LIVEKIT_API_SECRET) \
            .with_identity(participant_identity) \
            .with_name(name) \
            .with_grants(grant)
        
        return {"token": token.to_jwt(), "url": LIVEKIT_URL}
    except Exception as e:
        logger.error(f"Error generating token: {e}")
        return {"error": str(e)}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server:app", host="0.0.0.0", port=8000, reload=True)
