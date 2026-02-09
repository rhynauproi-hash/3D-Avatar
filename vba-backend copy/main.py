from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel
import asyncio
import json
import httpx
import base64
import random
from typing import Dict, List, Optional
from datetime import datetime

import uvicorn
import elevenlabs
from elevenlabs.client import ElevenLabs

from config import settings
from managers import ElevenLabsConvAIManager
from utils import get_logger

logger = get_logger(__name__)

app = FastAPI(
    title="VBA Backend API",
    description="Virtual Betting Ambassador - Voice AI Backend",
    version="1.0.0",
    docs_url="/docs" if not settings.is_production else None,
    redoc_url="/redoc" if not settings.is_production else None
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

active_connections: Dict[str, WebSocket] = {}

@app.on_event("startup")
async def startup_event():
    logger.info("VBA Backend Starting...")
    logger.info(f"Environment: {settings.ENVIRONMENT}")
    logger.info(f"Host: {settings.HOST}")
    logger.info(f"Port: {settings.PORT}")
    logger.info(f"Agent ID: {settings.ELEVENLABS_AGENT_ID[:12]}...")
    logger.info(f"Allowed Origins: {settings.origins_list}")

@app.on_event("shutdown")
async def shutdown_event():
    logger.info("VBA Backend shutting down...")
    
    for client_id, ws in list(active_connections.items()):
        try:
            await ws.close(code=1001, reason="Server shutdown")
            logger.info(f"Closed connection: {client_id}")
        except Exception as e:
            logger.error(f"Error closing connection {client_id}: {e}")
    
    active_connections.clear()
    logger.info("All connections closed. Goodbye!")

@app.get("/")
async def root():
    return {
        "status": "online",
        "service": "VBA Backend API",
        "version": "1.0.0",
        "environment": settings.ENVIRONMENT,
        "timestamp": datetime.utcnow().isoformat(),
        "active_connections": len(active_connections)
    }

@app.get("/api/health")
async def health_check():
    return {
        "status": "healthy",
        "timestamp": datetime.utcnow().isoformat(),
        "checks": {
            "api": "ok",
            "elevenlabs_configured": bool(settings.ELEVENLABS_AGENT_ID),
            "elevenlabs_sdk_version": elevenlabs.__version__,
            "sdk_available": True,
            "active_connections": len(active_connections)
        }
    }

@app.get("/api/config")
async def get_config():
    return {
        "status": "ready",
        "agent_available": bool(settings.ELEVENLABS_AGENT_ID),
        "environment": settings.ENVIRONMENT,
        "version": "1.0.0"
    }


@app.get("/api/signed-url")
async def get_signed_url():
    """
    Generate a signed URL for the ElevenLabs Conversational AI SDK.
    This allows the frontend to connect securely without exposing the API key.
    """
    try:
        async with httpx.AsyncClient() as client:
            response = await client.get(
                f"https://api.elevenlabs.io/v1/convai/conversation/get_signed_url?agent_id={settings.ELEVENLABS_AGENT_ID}",
                headers={"xi-api-key": settings.ELEVENLABS_API_KEY}
            )

            if response.status_code != 200:
                logger.error(f"Failed to get signed URL: {response.status_code} - {response.text}")
                raise HTTPException(status_code=500, detail="Failed to get signed URL")

            data = response.json()
            logger.info("Generated signed URL for frontend SDK connection")
            return {"signed_url": data.get("signed_url")}

    except httpx.RequestError as e:
        logger.error(f"Request error getting signed URL: {e}")
        raise HTTPException(status_code=500, detail="Failed to connect to ElevenLabs API")
    except Exception as e:
        logger.error(f"Error getting signed URL: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# --- Chat endpoint for the 3D avatar frontend ---

class ChatRequest(BaseModel):
    message: str

# Maps characters to Rhubarb-style mouth cue values
VOWEL_MAP = {"a": "D", "e": "C", "i": "C", "o": "E", "u": "F"}
CONSONANT_MAP = {
    "b": "A", "p": "A", "m": "A",
    "f": "G", "v": "G",
    "th": "H",
    "l": "H", "d": "B", "t": "B", "n": "B",
    "k": "B", "g": "B",
    "s": "C", "z": "C",
    "sh": "C", "ch": "C", "j": "C",
    "r": "E", "w": "F",
}

def generate_lipsync(text: str, audio_duration: float) -> dict:
    """Generate approximate mouth cues from text and audio duration."""
    if not text or audio_duration <= 0:
        return {"mouthCues": [{"start": 0, "end": 0.5, "value": "X"}]}

    chars = list(text.lower())
    # Filter to only letters
    letters = [c for c in chars if c.isalpha()]
    if not letters:
        return {"mouthCues": [{"start": 0, "end": audio_duration, "value": "X"}]}

    time_per_char = audio_duration / len(letters)
    cues = []
    current_time = 0.0

    for char in letters:
        value = "X"  # default silence
        if char in VOWEL_MAP:
            value = VOWEL_MAP[char]
        else:
            value = CONSONANT_MAP.get(char, "X")

        cues.append({
            "start": round(current_time, 3),
            "end": round(current_time + time_per_char, 3),
            "value": value,
        })
        current_time += time_per_char

    return {"mouthCues": cues}


@app.post("/chat")
async def chat_endpoint(request: ChatRequest):
    """
    Chat endpoint for the 3D avatar frontend.
    Sends text to the ElevenLabs ConvAI agent, collects the response,
    generates TTS audio, and returns with animation/lipsync data.
    """
    user_message = request.message
    if not user_message:
        return {"messages": []}

    logger.info(f"Chat request: {user_message[:100]}")

    # Step 1: Get agent response text via ConvAI WebSocket
    agent_text = ""
    convai = ElevenLabsConvAIManager(
        api_key=settings.ELEVENLABS_API_KEY,
        agent_id=settings.ELEVENLABS_AGENT_ID
    )

    try:
        connected = await convai.connect()
        if not connected:
            raise HTTPException(status_code=500, detail="Failed to connect to ElevenLabs agent")

        # Send user text to the agent
        await convai.send_text(user_message)

        # Collect agent response (wait for text response, up to 30s)
        response_complete = False
        timeout = 30.0
        start_time = asyncio.get_event_loop().time()

        while not response_complete:
            elapsed = asyncio.get_event_loop().time() - start_time
            if elapsed > timeout:
                break

            msg = await convai.receive_message()
            if msg is None:
                break

            msg_type = msg.get("type")

            if msg_type == "agent_response":
                text = msg.get("agent_response_event", {}).get("agent_response", "")
                if text:
                    agent_text += text
                    logger.info(f"Agent responded: {text[:100]}")
                    # Wait a bit more for any additional response parts
                    await asyncio.sleep(0.5)
                    response_complete = True

    except Exception as e:
        logger.error(f"Error getting agent response: {e}")
    finally:
        await convai.disconnect()

    if not agent_text:
        agent_text = "I'm sorry, I couldn't process that right now. Please try again."

    # Step 2: Generate TTS audio using ElevenLabs TTS API
    audio_base64 = ""
    audio_duration = 2.0  # default estimate

    try:
        sdk_client = ElevenLabs(api_key=settings.ELEVENLABS_API_KEY)
        audio_generator = sdk_client.text_to_speech.convert(
            text=agent_text,
            voice_id="21m00Tcm4TlvDq8ikWAM",  # Rachel voice (default)
            model_id="eleven_monolingual_v1",
            output_format="mp3_44100_128",
        )

        # Collect all audio chunks from the generator
        audio_bytes = b""
        for chunk in audio_generator:
            audio_bytes += chunk

        audio_base64 = base64.b64encode(audio_bytes).decode("utf-8")

        # Estimate duration: MP3 at 128kbps -> bytes / (128000/8) = seconds
        audio_duration = max(len(audio_bytes) / 16000, 1.0)

        logger.info(f"Generated TTS audio: {len(audio_bytes)} bytes, ~{audio_duration:.1f}s")

    except Exception as e:
        logger.error(f"TTS generation error: {e}")

    # Step 3: Generate lipsync data
    lipsync = generate_lipsync(agent_text, audio_duration)

    # Step 4: Pick animation and expression
    animations = ["Talking_0", "Talking_1", "Talking_2"]
    expressions = ["default", "smile"]

    message_response = {
        "text": agent_text,
        "audio": audio_base64,
        "lipsync": lipsync,
        "facialExpression": random.choice(expressions),
        "animation": random.choice(animations),
    }

    logger.info(f"Chat response ready: {agent_text[:50]}...")
    return {"messages": [message_response]}


@app.websocket("/ws/voice")
async def voice_websocket(websocket: WebSocket):
    await websocket.accept()
    client_id = id(websocket)
    active_connections[client_id] = websocket

    logger.info(f"Client connected")
    
    convai = ElevenLabsConvAIManager(
        api_key=settings.ELEVENLABS_API_KEY,
        agent_id=settings.ELEVENLABS_AGENT_ID
    )
    
    try:
        connected = await convai.connect()
        if not connected:
            await websocket.send_json({
                "type": "error",
                "message": "Failed to connect to ElevenLabs. Check server logs."
            })
            await websocket.close(code=1011, reason="ElevenLabs connection failed")
            return

        await websocket.send_json({
            "type": "connected",
            "status": "ready",
            "client_id": client_id
        })
        logger.info(f"Client {client_id} ready for voice interaction")

        async def forward_to_client():
            while True:
                message = await convai.receive_message()
                
                if not message:
                    logger.warning("Received None from ConvAI, breaking loop")
                    break

                msg_type = message.get("type")
                
                await websocket.send_json(message)
                
                if msg_type == "conversation_initiation_metadata":
                    conv_id = message.get("conversation_id", "unknown")
                    logger.info(f"Conversation started: {conv_id}")
                
                elif msg_type == "audio":
                    audio_len = len(message.get("audio_event", {}).get("audio_base_64", ""))
                    logger.debug(f"Audio chunk: {audio_len} chars")
                
                elif msg_type == "agent_response":
                    response = message.get("agent_response_event", {}).get("agent_response", "")
                    logger.info(f"Agent: {response[:100]}...")

                elif msg_type == "user_transcript":
                    transcript = message.get("user_transcription_event", {}).get("user_transcript", "")
                    logger.info(f"User said: {transcript}")
                
                elif msg_type == "interruption":
                    logger.info("User interrupted agent")
                
                await asyncio.sleep(0.001)
        
        async def receive_from_client():
            while True:
                data = await websocket.receive_text()
                message = json.loads(data)
                
                msg_type = message.get("type")
                
                if msg_type == "audio":
                    audio = message.get("audio")
                    await convai.send_audio(audio)
                
                elif msg_type == "text":
                    text = message.get("text")
                    await convai.send_text(text)
                
                elif msg_type == "ping":
                    await websocket.send_json({"type": "pong"})
        
        await asyncio.gather(
            forward_to_client(),
            receive_from_client()
        )
    
    except Exception as e:
        print(f"Error: {e}")
    
    finally:
        await convai.disconnect()
        active_connections.pop(client_id, None)
        logger.info(f"Client {client_id} cleanup complete")

@app.exception_handler(404)
async def not_found_handler(request, exc):
    return JSONResponse(
        status_code=404,
        content={
            "error": "Not Found",
            "message": "The requested resource was not found",
            "path": str(request.url)
        }
    )

@app.exception_handler(500)
async def internal_error_handler(request, exc):
    logger.error(f"Internal error: {exc}")
    return JSONResponse(
        status_code=500,
        content={
            "error": "Internal Server Error",
            "message": "An unexpected error occurred"
        }
    )

if __name__ == "__main__":
    uvicorn.run("main:app", host=settings.HOST, port=settings.PORT, reload=(not settings.is_production), log_level=settings.LOG_LEVEL.lower())