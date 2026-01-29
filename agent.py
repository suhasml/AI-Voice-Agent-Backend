import logging
import os
import asyncio
import json
from datetime import datetime
from dotenv import load_dotenv

from livekit.agents import (
    AutoSubscribe,
    JobContext,
    JobProcess,
    WorkerOptions,
    cli,
    llm,
)
from livekit.agents.pipeline import VoicePipelineAgent
from livekit.plugins import openai, deepgram, elevenlabs, bey
from livekit import rtc

import db

load_dotenv()

logger = logging.getLogger("voice-agent")

# --- DATA PACKET TYPES ---
# We will send JSON packets with a "type" field.
# type: "tool_call" -> { tool: "name", status: "started" | "completed", data: ... }
# type: "summary" -> { summary: "...", appointments: [...] }
# type: "cost" -> { total: number, breakup: { ... }, duration: number }

# --- COST CONSTANTS (ESTIMATED) ---
COST_LLM_INPUT_PER_TOKEN = 0.00000015
COST_LLM_OUTPUT_PER_TOKEN = 0.00000060
COST_TTS_PER_CHAR = 0.000015
COST_STT_PER_SEC = 0.000072 # ~$0.26/hr
COST_TRANSPORT_PER_SEC = 0.00001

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
        self.start_time = datetime.now()
        self.cost_emitted = False

    # --- TOOLS ---
    
    @llm.ai_callable(description="Identify the user by their phone number")
    async def identify_user(self, phone_number: str):
        await emit_tool_event(self.room, "identify_user", "started", f"Looking up {phone_number}")
        user = await db.get_user_by_phone(phone_number)
        if user:
            self.user_phone = phone_number
            self.user_name = user.get("name")
            await emit_tool_event(self.room, "identify_user", "completed", f"Found user: {self.user_name}")
            return f"User identified as {self.user_name}. You can proceed."
        else:
            # Create new user for demo purposes
            await db.create_user(phone_number)
            self.user_phone = phone_number
            await emit_tool_event(self.room, "identify_user", "completed", "New user registered")
            return "User not found, but I have registered them now as a new user."

    @llm.ai_callable(description="Fetch available appointment slots")
    async def fetch_slots(self):
        await emit_tool_event(self.room, "fetch_slots", "started")
        # Hardcoded slots as per requirements
        slots = [
            "Tuesday 10:00 AM",
            "Tuesday 2:00 PM",
            "Wednesday 11:00 AM",
            "Thursday 4:00 PM"
        ]
        await emit_tool_event(self.room, "fetch_slots", "completed", f"Found {len(slots)} slots")
        return f"The available slots are: {', '.join(slots)}"

    @llm.ai_callable(description="Book an appointment for the current user")
    async def book_appointment(self, date_time: str, description: str = "General Consultation"):
        if not self.user_phone:
            return "Please ask for the user's phone number first to identify them."
        
        await emit_tool_event(self.room, "book_appointment", "started", f"Booking {date_time}")
        success, msg = await db.book_appointment(self.user_phone, date_time, description)
        
        status = "completed" if success else "failed"
        await emit_tool_event(self.room, "book_appointment", status, msg)
        
        if success:
            return f"Appointment booked successfully for {date_time}."
        else:
            return f"Failed to book: {msg}"

    @llm.ai_callable(description="Book multiple appointments in a single request. 'appointments_json' must be a JSON string of a list of objects, each containing 'time' and optional 'description'. Example: '[{\"time\": \"Tuesday 10:00 AM\", \"description\": \"Checkup\"}, {\"time\": \"Thursday 2:00 PM\"}]'")
    async def book_multiple_appointments(self, appointments_json: str):
        if not self.user_phone:
            return "Please ask for the user's phone number first to identify them."
        
        try:
            appointments = json.loads(appointments_json)
        except json.JSONDecodeError:
            return "Failed to parse appointment details. Please provide valid JSON."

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
        return final_msg

    @llm.ai_callable(description="Retrieve past appointments")
    async def retrieve_appointments(self):
        if not self.user_phone:
            return "Please identify the user first."
        
        await emit_tool_event(self.room, "retrieve_appointments", "started")
        appts = await db.get_appointments(self.user_phone)
        
        if not appts:
            await emit_tool_event(self.room, "retrieve_appointments", "completed", "No appointments")
            return "You have no upcoming appointments."
        
        appt_strings = [f"{a['dateTime']} ({a['status']})" for a in appts]
        await emit_tool_event(self.room, "retrieve_appointments", "completed", f"Found {len(appts)} appointments")
        return "Your appointments are: " + ", ".join(appt_strings)

    @llm.ai_callable(description="Cancel an appointment")
    async def cancel_appointment(self, date_time: str):
        if not self.user_phone:
            return "Please identify the user first."

        await emit_tool_event(self.room, "cancel_appointment", "started", f"Cancelling {date_time}")
        success = await db.cancel_appointment(date_time, self.user_phone)
        
        if success:
            await emit_tool_event(self.room, "cancel_appointment", "completed", "Cancelled")
            return f"Appointment on {date_time} has been cancelled."
        else:
            await emit_tool_event(self.room, "cancel_appointment", "failed", "Not found")
            return "Could not find that appointment to cancel."

    @llm.ai_callable(description="Cancel multiple appointments in a single request. 'appointment_dates_json' must be a JSON string of a list of date strings. Example: '[\"Tuesday 10:00 AM\", \"Thursday 2:00 PM\"]'")
    async def cancel_multiple_appointments(self, appointment_dates_json: str):
        if not self.user_phone:
            return "Please identify the user first."

        try:
            dates = json.loads(appointment_dates_json)
        except json.JSONDecodeError:
            return "Failed to parse appointment dates. Please provide valid JSON."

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
        return final_msg

    @llm.ai_callable(description="Modify an appointment date/time")
    async def modify_appointment(self, old_date_time: str, new_date_time: str):
        if not self.user_phone:
            return "Please identify the user first."

        await emit_tool_event(self.room, "modify_appointment", "started", f"Moving {old_date_time} to {new_date_time}")
        success, msg = await db.modify_appointment(old_date_time, new_date_time, self.user_phone)
        
        if success:
            await emit_tool_event(self.room, "modify_appointment", "completed", "Rescheduled")
            return f"Appointment rescheduled to {new_date_time}."
        else:
            await emit_tool_event(self.room, "modify_appointment", "failed", msg)
            return f"Failed to reschedule: {msg}"

    @llm.ai_callable(description="End the conversation and generate a summary")
    async def end_conversation(self):
        await emit_tool_event(self.room, "end_conversation", "started", "Structuring summary...")
        
        summary = "Conversation ended."
        appointments_text = "No appointments booked."
        
        if hasattr(self, 'agent') and self.agent:
            # Generate Summary
            messages = self.agent.chat_ctx.messages
            transcript = "\n".join([f"{m.role}: {m.content}" for m in messages if m.content])
            
            prompt = f"Summarize the following conversation in 3 bullet points. Also list any booked appointments details.\n\n{transcript}"
            
            try:
                # We create a temporary LLM instance for summary or use the plugin directly if possible.
                # Since we are inside the loop, we can just use openai package or the instantiated LLM if accessible.
                # Valid OpenAI client:
                model = openai.LLM(model="gpt-4.1-mini")
                # We need to run this.
                chat_ctx = llm.ChatContext().append(role="user", text=prompt)
                stream = model.chat(chat_ctx)
                full_text = ""
                async for chunk in stream:
                    if chunk.delta and chunk.delta.content:
                        full_text += chunk.delta.content
                
                summary = full_text
            except Exception as e:
                logger.error(f"Summary generation failed: {e}")
                summary = "Failed to generate summary."
        
        # Emit Summary Packet
        payload = json.dumps({
            "type": "summary",
            "summary": summary,
            "appointments": [], # Could parse this out if needed
            "timestamp": datetime.now().isoformat()
        })
        await self.room.local_participant.publish_data(payload, reliable=True)
        
        # Emit Cost
        await self.emit_cost_breakup()
        
        await emit_tool_event(self.room, "end_conversation", "completed", "Summary sent")
        return "I have sent the summary to your screen. Goodbye!"

    async def emit_cost_breakup(self):
        if self.cost_emitted:
            return
        self.cost_emitted = True
        
        duration = (datetime.now() - self.start_time).total_seconds()
        
        # Calculate Usage
        input_tokens = 0
        output_tokens = 0
        tts_chars = 0
        
        if hasattr(self, 'agent') and self.agent:
            for msg in self.agent.chat_ctx.messages:
                content = msg.content or ""
                # Approx tokens: char / 4
                tokens = len(content) / 4
                
                if msg.role == "assistant":
                    output_tokens += tokens
                    tts_chars += len(content) # Assuming all assistant text is spoken
                else:
                    input_tokens += tokens
        
        # STT Duration Estimate: user speaks 40% of the time? 
        # Or better: count user chars -> estimate duration (15 chars per sec roughly for speaking)
        # Normal speaking rate ~150 words/min ~ 2.5 words/sec ~ 12-15 chars/sec
        user_spoken_chars = sum([len(m.content or "") for m in self.agent.chat_ctx.messages if m.role == "user"])
        stt_seconds = user_spoken_chars / 15.0 
        
        # Costs
        cost_llm = (input_tokens * COST_LLM_INPUT_PER_TOKEN) + (output_tokens * COST_LLM_OUTPUT_PER_TOKEN)
        cost_tts = tts_chars * COST_TTS_PER_CHAR
        cost_stt = stt_seconds * COST_STT_PER_SEC
        cost_transport = duration * COST_TRANSPORT_PER_SEC
        
        total_cost = cost_llm + cost_tts + cost_stt + cost_transport
        
        payload = json.dumps({
            "type": "cost",
            "total": round(total_cost, 6),
            "breakup": {
                "llm": round(cost_llm, 6),
                "stt": round(cost_stt, 6),
                "tts": round(cost_tts, 6),
                "transport": round(cost_transport, 6)
            },
            "duration": round(duration, 2),
            "timestamp": datetime.now().isoformat()
        })
        
        await self.room.local_participant.publish_data(payload, reliable=True)
        logger.info(f"Cost packet sent: ${total_cost}")

def prewarm(proc: JobProcess):
    proc.userdata["preload_data"] = "some data"

async def entrypoint(ctx: JobContext):
    logger.info("Starting Voice Assistant Worker")

    # Initialize LiveKit Plugins
    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)

    # 1. Start Avatar
    # Using specific BeyAvatar parameters
    avatar = bey.AvatarSession(
        avatar_id="694c83e2-8895-4a98-bd16-56332ca3f449", # Default or custom
        avatar_participant_identity="agent-avatar",
        avatar_participant_name="Agent"
    )
    # The agent logic sends audio, the Avatar consumes it to animate.
    # We must ensure the Avatar joins the room.
    await avatar.start(ctx.room)

    # 2. Prepare Tools
    assistant_logic = VoiceAssistant(ctx.room)
    
    # 3. Create Agent
    # Using OpenAI for LLM, Deepgram for STT, ElevenLabs for TTS as requested
    from prompt import SYSTEM_PROMPT

    agent = VoicePipelineAgent(
        vad=ctx.proc.userdata.get("vad"), 
        stt=deepgram.STT(model="nova-2"),
        llm=openai.LLM(model="gpt-4.1-mini"),
        tts=deepgram.TTS(model="aura-asteria-en"),
        chat_ctx=llm.ChatContext().append(
            role="system",
            text=SYSTEM_PROMPT,
        ),
        fnc_ctx=assistant_logic,
    )

    assistant_logic.agent = agent

    # Start the avatar and agent in parallel
    t_avatar = asyncio.create_task(avatar.start(agent, room=ctx.room))
    t_agent = asyncio.create_task(agent.start(ctx.room, participant=ctx.room.local_participant))
    
    await asyncio.gather(t_avatar, t_agent)

    # Listen for summary generation at the end
    # We can hook into agent events or just rely on the tool call.
    # Let's add a hook for when the agent decides to speak, or loop check.
    
    await agent.say("Hello! I'm Nova, your appointment assistant. Can I help you get started with the appointment process?", allow_interruptions=True)

    # Wait for the job to finish (e.g. user disconnects)
    # We can monitor the conversation state here if needed.
    
    # Simple loop to keep alive, though agent.start puts it in a loop usually.
    # The VoicePipelineAgent runs in background tasks.
    
    # Summary Logic on Disconnect
    # If the user disconnects, we might want to generate a summary to log it, 
    # but the frontend won't see it if they are gone. 
    # The requirement is "Display to user on WebApp before ending". 
    # So the 'end_conversation' tool is the key key.
    
    # Custom loop to handle tool side effects if needed, 
    # but the tool decorators handle the execution.
    
    try:
        # Wait until room disconnect
        await ctx.room.execution_task
    except asyncio.CancelledError:
        pass
    finally:
        # Generate summary if not already done?
        # Access chat history: agent.chat_ctx.messages
        messages = agent.chat_ctx.messages
        summary_text = f"Interaction finished. {len(messages)} messages exchanged."
        logger.info(summary_text)

if __name__ == "__main__":
    cli.run_app(
        WorkerOptions(
            entrypoint_fnc=entrypoint,
            prewarm_fnc=prewarm,
        ),
    )
