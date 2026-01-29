import os
import motor.motor_asyncio
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

MONGO_URI = os.getenv("MONGODB_URI")
if not MONGO_URI:
    # Fallback for local testing if env is not set yet, though user said it is set.
    MONGO_URI = "mongodb://localhost:27017"

client = motor.motor_asyncio.AsyncIOMotorClient(MONGO_URI)
db = client.voice_agent_db
appointments_collection = db.appointments
users_collection = db.users

async def get_user_by_phone(phone: str):
    return await users_collection.find_one({"phone": phone})

async def create_user(phone: str, name: str = "Friend"):
    existing = await get_user_by_phone(phone)
    if existing:
        return existing
    user = {"phone": phone, "name": name, "created_at": datetime.now()}
    await users_collection.insert_one(user)
    return user

async def get_appointments(phone: str):
    cursor = appointments_collection.find({"phone": phone, "status": {"$ne": "cancelled"}})
    return await cursor.to_list(length=100)

async def book_appointment(phone: str, date_time: str, description: str):
    # Check for double booking (simple check)
    existing = await appointments_collection.find_one({
        "dateTime": date_time,
        "status": {"$ne": "cancelled"}
    })
    if existing:
        return False, "Slot already booked"
    
    appt = {
        "phone": phone,
        "dateTime": date_time,
        "description": description,
        "status": "confirmed",
        "created_at": datetime.now()
    }
    await appointments_collection.insert_one(appt)
    return True, "Booked successfully"

async def cancel_appointment(date_time: str, phone: str):
    result = await appointments_collection.update_one(
        {"phone": phone, "dateTime": date_time},
        {"$set": {"status": "cancelled"}}
    )
    return result.modified_count > 0

async def modify_appointment(old_date_time: str, new_date_time: str, phone: str):
    # Check if new slot is free
    existing = await appointments_collection.find_one({
        "dateTime": new_date_time,
        "status": {"$ne": "cancelled"}
    })
    if existing:
        return False, "New slot is unavailable"
    
    result = await appointments_collection.update_one(
        {"phone": phone, "dateTime": old_date_time},
        {"$set": {"dateTime": new_date_time}}
    )
    return result.modified_count > 0, "Rescheduled successfully"
