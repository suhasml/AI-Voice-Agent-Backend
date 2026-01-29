# Nova Appointment Voice Agent - Backend

This repository contains the backend for **Nova**, an AI-powered Voice Agent designed to handle appointment bookings, modifications, and cancellations autonomously.

It leverages [LiveKit](https://livekit.io/) for real-time audio streaming and integrates with OpenAI, Deepgram, and ElevenLabs/Beyond Presence to support natural, low-latency conversations.

## 🚀 Features

- **Real-time Voice Conversation**: Low-latency, interruptible voice interaction.
- **Appointment Management**:
  - Book new appointments.
  - Check available slots.
  - Cancel or modify existing appointments.
  - Batch operations support.
- **User Identification**: Automatically looks up users by phone number.
- **Interactive Tools**: The agent uses function calling to interact with the database.
- **Session Summaries**: Generates a conversation summary and cost breakdown at the end of the session.

## 🛠 Tech Stack

- **Framework**: [FastAPI](https://fastapi.tiangolo.com/) (Token generation, Webhooks)
- **Voice Server**: [LiveKit](https://docs.livekit.io/agents/) (Python Agents)
- **STT**: Deepgram Nova-2
- **LLM**: OpenAI GPT-4o-mini
- **TTS**: Deepgram Aura / ElevenLabs
- **Avatar**: Beyond Presence

## 📂 Project Structure

```
├── agent.py          # Main entry point for the Voice Agent and Tool logic
├── server.py         # FastAPI server (Token gen, Worker process manager)
├── db.py             # Mock Database implementation
├── prompt.py         # System prompts and instructions
├── api.py            # Additional API endpoints
├── requirements.txt  # Python dependencies
└── Dockerfile        # Containerization
```

## ⚡ Getting Started

### Prerequisites

- Python 3.9+
- A LiveKit Cloud project or local instance
- API Keys for OpenAI, Deepgram, and ElevenLabs/Beyond Presence

### Installation

1. **Clone the repository**:
   ```bash
   git clone <repository_url>
   cd AI-Voice-Agent-Backend
   ```

2. **Create a virtual environment**:
   ```bash
   python -m venv env
   source env/bin/activate  # On Windows: .\env\Scripts\activate
   ```

3. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

4. **Configuration**:
   Create a `.env` file in the root directory:
   ```env
   LIVEKIT_URL=wss://your-project.livekit.cloud
   LIVEKIT_API_KEY=your_api_key
   LIVEKIT_API_SECRET=your_api_secret
   OPENAI_API_KEY=sk-...
   DEEPGRAM_API_KEY=...
   ELEVENLABS_API_KEY=...
   BEY_API_KEY=...
   ```

### Running the Server

Start the application (FastAPI + LiveKit Worker):

```bash
python server.py
```

- **API**: `http://localhost:8000`
- **Token Endpoint**: `http://localhost:8000/token?name=User`

## 🐳 Docker Support

Build and run using Docker:

```bash
docker build -t voice-agent-backend .
docker run --env-file .env -p 8000:8000 voice-agent-backend
```

## 📝 License

[MIT](LICENSE)
