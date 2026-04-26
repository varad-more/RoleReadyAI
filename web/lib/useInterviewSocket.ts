"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { WS_URL } from "./api";
import {
  AICoreReport,
  CodeReview,
  ConversationTurn,
  InterviewerTurnKind,
} from "./types";

export type ConnectionStatus = "connecting" | "connected" | "disconnected" | "error";
export type ReviewStatus = "idle" | "reviewing" | "ready" | "error";

export interface InterviewSocketState {
  ws: WebSocket | null;
  status: ConnectionStatus;
  isConnected: boolean;

  conversation: ConversationTurn[];
  streamingText: string;
  /** Kind of the in-flight interviewer stream — drives bubble styling. */
  streamingKind: InterviewerTurnKind;
  /** Server-supplied metadata for the in-flight stream (angle, reason, ...). */
  streamingPayload: Record<string, unknown> | null;
  currentPhase: string | null;
  currentPhaseIndex: number;
  totalPhases: number;
  timeRemaining: number;
  isComplete: boolean;
  guardrailActivated: boolean;
  codeReview: CodeReview | null;
  reviewStatus: ReviewStatus;

  report: AICoreReport | null;
  isThinking: boolean;
  isSpeaking: boolean;

  /** True when the latest code review surfaced something worth nudging on. */
  nudgeSuggested: boolean;
  nudgeReason: NudgeReason | null;

  sendTranscriptChunk: (text: string) => void;
  sendSpeechStarted: () => void;
  sendSpeechEnded: (finalTranscript: string) => void;
  sendCodeUpdate: (code: string, language: string) => void;
  sendRequestNudge: (reason?: NudgeReason) => boolean;
  sendEndSession: () => void;
  disconnect: () => void;
}

export type NudgeReason = "user_request" | "idle" | "review_flag" | "drift";

const VALID_KINDS = new Set<string>(["speech", "nudge", "test_case", "breakdown"]);

function normalizeKind(raw: unknown): InterviewerTurnKind {
  return typeof raw === "string" && VALID_KINDS.has(raw)
    ? (raw as InterviewerTurnKind)
    : "speech";
}

export function useInterviewSocket(sessionId: string): InterviewSocketState {
  const wsRef = useRef<WebSocket | null>(null);
  const [ws, setWs] = useState<WebSocket | null>(null);
  const [status, setStatus] = useState<ConnectionStatus>("connecting");
  const [conversation, setConversation] = useState<ConversationTurn[]>([]);
  const [streamingText, setStreamingText] = useState("");
  const [currentPhase, setCurrentPhase] = useState<string | null>(null);
  const [currentPhaseIndex, setCurrentPhaseIndex] = useState(0);
  const [totalPhases, setTotalPhases] = useState(0);
  const [timeRemaining, setTimeRemaining] = useState(0);
  const [isComplete, setIsComplete] = useState(false);
  const [guardrailActivated] = useState(false);
  const [codeReview, setCodeReview] = useState<CodeReview | null>(null);
  const [reviewStatus, setReviewStatus] = useState<ReviewStatus>("idle");
  const [report, setReport] = useState<AICoreReport | null>(null);
  const [isThinking, setIsThinking] = useState(false);
  const [isSpeaking, setIsSpeaking] = useState(false);
  const [nudgeSuggested, setNudgeSuggested] = useState(false);
  const [nudgeReason, setNudgeReason] = useState<NudgeReason | null>(null);
  const [streamingKind, setStreamingKind] = useState<InterviewerTurnKind>("speech");
  const [streamingPayload, setStreamingPayload] =
    useState<Record<string, unknown> | null>(null);

  // Active kind/payload tracked in refs because they're set from
  // interviewer_intent (or the first delta) and read back on the final delta
  // when we save the turn — state batching would race the conversation push.
  const streamingKindRef = useRef<InterviewerTurnKind>("speech");
  const streamingPayloadRef = useRef<Record<string, unknown> | null>(null);

  const streamBufferRef = useRef("");
  const audioChunksRef = useRef<string[]>([]);
  const responseTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const clearResponseTimeout = useCallback(() => {
    if (!responseTimeoutRef.current) return;
    clearTimeout(responseTimeoutRef.current);
    responseTimeoutRef.current = null;
  }, []);

  const clearPendingResponse = useCallback(() => {
    clearResponseTimeout();
    setIsThinking(false);
    setStreamingText("");
    streamBufferRef.current = "";
    streamingKindRef.current = "speech";
    streamingPayloadRef.current = null;
    setStreamingKind("speech");
    setStreamingPayload(null);
  }, [clearResponseTimeout]);

  const startResponseTimeout = useCallback(() => {
    clearResponseTimeout();
    responseTimeoutRef.current = setTimeout(() => {
      responseTimeoutRef.current = null;
      setIsThinking(false);
      setStreamingText("");
      streamBufferRef.current = "";
    }, 45000);
  }, [clearResponseTimeout]);

  const playAudio = useCallback(async (b64Chunks: string[]) => {
    if (b64Chunks.length === 0) return;
    setIsSpeaking(true);

    try {
      const allBytes: number[] = [];
      for (const b64 of b64Chunks) {
        if (!b64) continue;
        const binary = atob(b64);
        for (let i = 0; i < binary.length; i++) {
          allBytes.push(binary.charCodeAt(i));
        }
      }

      if (allBytes.length === 0) {
        setIsSpeaking(false);
        return;
      }

      const blob = new Blob([new Uint8Array(allBytes)], { type: "audio/mpeg" });
      const url = URL.createObjectURL(blob);

      await new Promise<void>((resolve) => {
        const audio = new Audio(url);
        audio.onended = () => {
          URL.revokeObjectURL(url);
          resolve();
        };
        audio.onerror = () => {
          URL.revokeObjectURL(url);
          resolve();
        };
        audio.play().catch(() => resolve());
      });
    } catch {
      // Audio playback is best-effort.
    }

    setIsSpeaking(false);
  }, []);

  const send = useCallback((data: object) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify(data));
      return true;
    }
    return false;
  }, []);

  const connect = useCallback(() => {
    if (!sessionId) return;
    const socket = new WebSocket(`${WS_URL}/sessions/${sessionId}/stream`);
    wsRef.current = socket;
    setWs(socket);
    setStatus("connecting");

    socket.onopen = () => setStatus("connected");

    socket.onmessage = (e) => {
      let data: Record<string, unknown>;
      try {
        data = JSON.parse(e.data as string);
      } catch {
        return;
      }

      switch (data.type) {
        case "interviewer_intent": {
          // Pre-stream announcement: tells the UI which renderer to use
          // before the first text token arrives. Audio mode will read the
          // same event to decide whether to play TTS or stay silent.
          const kind = normalizeKind(data.kind);
          const payload = (data.payload as Record<string, unknown>) ?? null;
          streamingKindRef.current = kind;
          streamingPayloadRef.current = payload;
          setStreamingKind(kind);
          setStreamingPayload(payload);
          break;
        }

        case "interviewer_text_delta": {
          const delta = data.delta as string;
          const isFinal = data.is_final as boolean;
          // The server tags every delta with kind too; trust it over the
          // intent ref so a missed intent (or out-of-order delivery) still
          // styles correctly.
          if (data.kind) {
            const kind = normalizeKind(data.kind);
            if (kind !== streamingKindRef.current) {
              streamingKindRef.current = kind;
              setStreamingKind(kind);
            }
          }

          if (!isFinal && delta) {
            streamBufferRef.current += delta;
            setStreamingText(streamBufferRef.current);
            // First real token has arrived — kill the thinking indicator now,
            // not on selected_question (which leaves a dead gap in the UI).
            setIsThinking(false);
          } else if (isFinal) {
            const full = streamBufferRef.current;
            if (full.trim()) {
              const turn: ConversationTurn = {
                speaker: "interviewer",
                text: full,
                kind: streamingKindRef.current,
                payload: streamingPayloadRef.current ?? undefined,
              };
              setConversation((prev) => [...prev, turn]);
            }
            clearPendingResponse();
          }
          break;
        }

        case "interviewer_audio_chunk": {
          // Buffer everything; playback happens on interviewer_audio_complete.
          const chunk = data.data as string;
          if (chunk) audioChunksRef.current.push(chunk);
          break;
        }

        case "interviewer_audio_complete": {
          if (audioChunksRef.current.length > 0) {
            const chunks = audioChunksRef.current;
            audioChunksRef.current = [];
            playAudio(chunks);
          }
          break;
        }

        case "phase_update": {
          setCurrentPhase(data.phase as string);
          setCurrentPhaseIndex(data.phase_index as number);
          setTotalPhases(data.total_phases as number);
          break;
        }

        case "timer_update": {
          setTimeRemaining(data.time_remaining_seconds as number);
          break;
        }

        case "report_ready": {
          setReport(data.report as AICoreReport);
          setIsComplete(true);
          clearPendingResponse();
          break;
        }

        case "selected_question": {
          // Keep isThinking=true here. The candidate should see "thinking…"
          // until the very first text token actually arrives.
          break;
        }

        case "code_review": {
          setCodeReview(data.review as CodeReview);
          setReviewStatus("ready");
          const suggested = Boolean(data.suggest_nudge);
          setNudgeSuggested(suggested);
          setNudgeReason(suggested ? ((data.nudge_reason as NudgeReason) ?? "review_flag") : null);
          break;
        }

        case "error": {
          console.error("WS error from server:", data.code, data.message);
          setReviewStatus("error");
          clearPendingResponse();
          break;
        }
      }
    };

    socket.onclose = () => {
      setStatus("disconnected");
      wsRef.current = null;
      setWs(null);
      clearPendingResponse();
      setIsSpeaking(false);
    };
    socket.onerror = () => {
      setStatus("error");
      clearPendingResponse();
      setIsSpeaking(false);
    };
  }, [sessionId, playAudio, clearPendingResponse]);

  useEffect(() => {
    connect();
    return () => {
      clearResponseTimeout();
      wsRef.current?.close();
    };
  }, [connect, clearResponseTimeout]);

  const sendTranscriptChunk = useCallback(
    (text: string) => {
      send({ type: "transcript_chunk", text, is_final: false });
    },
    [send]
  );

  const sendSpeechStarted = useCallback(() => {
    setIsThinking(false);
    send({ type: "speech_started" });
  }, [send]);

  const sendSpeechEnded = useCallback(
    (finalTranscript: string) => {
      const text = finalTranscript.trim();
      if (!text) return;

      const sent = send({ type: "speech_ended", final_transcript: text });
      if (!sent) {
        setStatus("disconnected");
        clearPendingResponse();
        return;
      }

      if (finalTranscript.trim()) {
        setConversation((prev) => [
          ...prev,
          { speaker: "candidate", text },
        ]);
      }
      setIsThinking(true);
      startResponseTimeout();
    },
    [send, clearPendingResponse, startResponseTimeout]
  );

  const sendCodeUpdate = useCallback(
    (code: string, language: string) => {
      setReviewStatus(code.trim() ? "reviewing" : "idle");
      if (!send({ type: "code_update", code, language })) {
        setReviewStatus("error");
      }
    },
    [send]
  );

  const sendRequestNudge = useCallback(
    (reason: NudgeReason = "user_request") => {
      // Clear the suggestion immediately so the UI reflects "asked already"
      // even before the response stream comes back.
      setNudgeSuggested(false);
      setNudgeReason(null);
      const ok = send({ type: "request_nudge", reason });
      if (ok) {
        setIsThinking(true);
        startResponseTimeout();
      }
      return ok;
    },
    [send, startResponseTimeout]
  );

  const sendEndSession = useCallback(() => {
    send({ type: "end_session" });
  }, [send]);

  const disconnect = useCallback(() => {
    wsRef.current?.close();
    wsRef.current = null;
    setWs(null);
    setStatus("disconnected");
  }, []);

  return {
    ws,
    status,
    isConnected: status === "connected",
    conversation,
    streamingText,
    streamingKind,
    streamingPayload,
    currentPhase,
    currentPhaseIndex,
    totalPhases,
    timeRemaining,
    isComplete,
    guardrailActivated,
    codeReview,
    reviewStatus,
    report,
    isThinking,
    isSpeaking,
    nudgeSuggested,
    nudgeReason,
    sendTranscriptChunk,
    sendSpeechStarted,
    sendSpeechEnded,
    sendCodeUpdate,
    sendRequestNudge,
    sendEndSession,
    disconnect,
  };
}
