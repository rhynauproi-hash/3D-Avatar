import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import { Conversation } from "@elevenlabs/client";

const backendUrl = import.meta.env.VITE_API_URL || "";

const ChatContext = createContext();

export const ChatProvider = ({ children }) => {
  const [micOn, setMicOn] = useState(false);
  const [agentSpeaking, setAgentSpeaking] = useState(false);
  const [status, setStatus] = useState("disconnected"); // disconnected | connecting | connected
  const [cameraZoomed, setCameraZoomed] = useState(true);
  const conversationRef = useRef(null);

  // Fetch signed URL from backend
  const fetchSignedUrl = async () => {
    const res = await fetch(`${backendUrl}/api/signed-url`);
    if (!res.ok) throw new Error("Failed to get signed URL");
    const data = await res.json();
    return data.signed_url;
  };

  // Toggle mic on/off
  const toggleMic = useCallback(async () => {
    if (micOn) {
      // Turn off - end session
      if (conversationRef.current) {
        await conversationRef.current.endSession();
        conversationRef.current = null;
      }
      setMicOn(false);
      setAgentSpeaking(false);
      setStatus("disconnected");
    } else {
      // Turn on - start session
      setStatus("connecting");
      try {
        const signedUrl = await fetchSignedUrl();

        const conversation = await Conversation.startSession({
          signedUrl,
          onConnect: () => {
            console.log("[ElevenLabs] Connected");
            setStatus("connected");
          },
          onDisconnect: () => {
            console.log("[ElevenLabs] Disconnected");
            setStatus("disconnected");
            setMicOn(false);
            setAgentSpeaking(false);
            conversationRef.current = null;
          },
          onError: (error) => {
            console.error("[ElevenLabs] Error:", error);
            setStatus("disconnected");
            setMicOn(false);
          },
          onModeChange: ({ mode }) => {
            // "speaking" = agent is talking, "listening" = agent is listening
            setAgentSpeaking(mode === "speaking");
          },
        });

        conversationRef.current = conversation;
        setMicOn(true);
      } catch (err) {
        console.error("[ElevenLabs] Connection failed:", err);
        setStatus("disconnected");
        setMicOn(false);
      }
    }
  }, [micOn]);

  // Stable getter for output volume - called at 60fps from Avatar useFrame
  const getOutputVolume = useCallback(() => {
    return conversationRef.current?.getOutputVolume() ?? 0;
  }, []);

  const getInputVolume = useCallback(() => {
    return conversationRef.current?.getInputVolume() ?? 0;
  }, []);

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      conversationRef.current?.endSession().catch(console.error);
    };
  }, []);

  return (
    <ChatContext.Provider
      value={{
        micOn,
        toggleMic,
        agentSpeaking,
        status,
        getOutputVolume,
        getInputVolume,
        cameraZoomed,
        setCameraZoomed,
      }}
    >
      {children}
    </ChatContext.Provider>
  );
};

export const useChat = () => {
  const context = useContext(ChatContext);
  if (!context) {
    throw new Error("useChat must be used within a ChatProvider");
  }
  return context;
};
