"""
ElevenLabs Conversational AI Manager (Hybrid Implementation)

This manager uses:
- Direct WebSocket API for real-time conversational AI (audio/text streaming)
- ElevenLabs Python SDK for type safety, utilities, and future features

Architecture: WebSocket Relay Pattern
- Frontend WebSocket → FastAPI Backend → ElevenLabs ConvAI API
- SDK used for non-conversational features and type definitions

Why hybrid?
- SDK's Conversation class expects local audio devices (mic/speaker)
- Our architecture requires WebSocket relay for browser clients
- This hybrid approach gets SDK benefits without architectural changes
"""

import websockets
import json
import asyncio
from typing import Optional, Dict, Any
from elevenlabs.client import ElevenLabs
import elevenlabs
from utils import get_logger

logger = get_logger(__name__)

class ElevenLabsConvAIManager:

    def __init__(self, api_key: str, agent_id: str):
        self.api_key = api_key
        self.agent_id = agent_id

        # Keep existing WebSocket implementation for conversational AI
        self.ws: Optional[websockets.WebSocketClientProtocol] = None
        self.conversation_id = None
        self.is_connected = False

        # Add SDK client for utilities and future features
        self.sdk_client = ElevenLabs(api_key=api_key)

        logger.info(f"Initialized ElevenLabs ConvAI Manager (Hybrid) with agent: {agent_id[:8]}...")
        logger.info(f"ElevenLabs SDK version: {elevenlabs.__version__}")
    
    async def connect(self) -> bool:
        try:
            url = f"wss://api.elevenlabs.io/v1/convai/conversation?agent_id={self.agent_id}"
            
            self.ws = await websockets.connect(
                url,
                additional_headers={"xi-api-key": self.api_key},
                ping_interval=20,
                ping_timeout=10
            )
            self.is_connected = True
            logger.info("Connected to ElevenLabs Conversational AI")
            return True

        except websockets.exceptions.InvalidStatusCode as e:
            logger.error(f"Invalid status code: {e.status_code}")
            logger.error("Check your API key and agent ID")
            self.is_connected = False
            return False

        except Exception as e:
            logger.error(f"Connection error: {e}")
            self.is_connected = False
            return False
    
    async def send_audio(self, audio_base64: str):
        if not self.is_connected or not self.ws:
            logger.error("Cannot send audio: Not connected")
            return False
        
        try:
            message = {
                "user_audio_chunk": audio_base64
            }
            
            await self.ws.send(json.dumps(message))
            logger.debug("Sent audio chunk to agent")
            return True
            
        except Exception as e:
            logger.error(f"Error sending audio: {e}")
            return False
    
    async def send_text(self, text: str):
        if not self.is_connected or not self.ws:
            logger.error("Cannot send text: Not connected")
            return False
        
        try:
            message = {
                "user_text": text
            }
            
            await self.ws.send(json.dumps(message))
            logger.info(f"Sent text to agent: {text[:50]}...")
            return True
            
        except Exception as e:
            logger.error(f"Error sending text: {e}")
            return False
    
    async def receive_message(self):
        if not self.is_connected or not self.ws:
            return None
        
        try:
            response = await asyncio.wait_for(
                self.ws.recv(),
                timeout=30.0  
            )
            
            data = json.loads(response)
            
            if data.get("type") == "conversation_initiation_metadata":
                self.conversation_id = data.get("conversation_id")
                logger.info(f"Conversation ID: {self.conversation_id}")
            
            return data
            
        except asyncio.TimeoutError:
            logger.warning("Receive timeout (30s)")
            return None
            
        except websockets.exceptions.ConnectionClosed as e:
            logger.warning(f"Connection closed: {e.code} - {e.reason}")
            self.is_connected = False
            return None
            
        except json.JSONDecodeError as e:
            logger.error(f"Invalid JSON received: {e}")
            return None
            
        except Exception as e:
            logger.error(f"Error receiving message: {type(e).__name__}: {e}")
            return None
    async def send_ping(self) -> bool:
        if not self.is_connected or not self.ws:
            return False
        
        try:
            await self.ws.ping()
            logger.debug("Sent ping")
            return True
        except Exception as e:
            logger.error(f"Error sending ping: {e}")
            return False

    async def disconnect(self):
        if self.ws:
            try:
                await self.ws.close()
                logger.info("Disconnected from ElevenLabs ConvAI")
            except Exception as e:
                logger.error(f"Error during disconnect: {e}")
            finally:
                self.is_connected = False
                self.ws = None
                self.conversation_id = None

    def __del__(self):
        if self.ws and self.is_connected:
            logger.warning("Manager destroyed while still connected")

    async def get_agent_info(self) -> Optional[Dict[str, Any]]:
        """
        Get agent metadata using SDK (not available via WebSocket).
        This method can be called outside of active conversations.
        """
        try:
            return {
                "agent_id": self.agent_id,
                "sdk_available": True,
                "sdk_version": elevenlabs.__version__
            }
        except Exception as e:
            logger.error(f"SDK query failed: {e}")
            return None

    def get_voices(self):
        """
        List available voices using SDK.
        This demonstrates SDK utility functions beyond conversational AI.
        """
        try:
            voices = self.sdk_client.voices.get_all()
            logger.info(f"Retrieved {len(voices.voices) if hasattr(voices, 'voices') else 0} voices from SDK")
            return voices
        except Exception as e:
            logger.error(f"Failed to get voices: {e}")
            return None