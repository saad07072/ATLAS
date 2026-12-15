"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { audioFx } from "@/services/audio-fx";
import { synthesizeSpeechAudio } from "@/services/api";
import {
  getVoiceSettings,
  isSpeechRecognitionSupported,
  isSpeechSynthesisSupported,
  saveVoiceSettings,
  splitTextIntoSpeechChunks,
} from "@/services/voice";
import type {
  SpeechRecognitionErrorEvent,
  SpeechRecognitionEvent,
  SpeechRecognitionInstance,
  VoiceRecognitionState,
  VoiceSettings,
} from "@/types";

export interface UseVoiceReturn {
  // Capabilities
  isRecognitionSupported: boolean;
  isSynthesisSupported: boolean;

  // Recognition state
  recognitionState: VoiceRecognitionState;
  interimTranscript: string;
  finalTranscript: string;
  recognitionError: string | null;

  // Recognition controls
  startListening: (onTranscriptReady?: (transcript: string) => void) => void;
  stopListening: () => void;
  cancelListening: () => void;
  clearRecognitionError: () => void;

  // Synthesis state
  isSpeaking: boolean;
  isPaused: boolean;
  speakingMessageId: string | null;
  settings: VoiceSettings;
  voices: SpeechSynthesisVoice[];

  // Synthesis controls
  speak: (text: string, messageId?: string) => void;
  stopSpeaking: () => void;
  pauseSpeaking: () => void;
  resumeSpeaking: () => void;
  toggleAutoSpeak: () => void;
  setVoiceRate: (rate: number) => void;
  setVoiceURI: (uri: string | null) => void;
}

export function useVoice(): UseVoiceReturn {
  const [isRecognitionSupported] = useState<boolean>(isSpeechRecognitionSupported);
  const [isSynthesisSupported] = useState<boolean>(isSpeechSynthesisSupported);
  const [recognitionState, setRecognitionState] =
    useState<VoiceRecognitionState>(() =>
      isSpeechRecognitionSupported() ? "idle" : "unsupported",
    );
  const [interimTranscript, setInterimTranscript] = useState("");
  const [finalTranscript, setFinalTranscript] = useState("");
  const [recognitionError, setRecognitionError] = useState<string | null>(null);

  const [isSpeaking, setIsSpeaking] = useState(false);
  const [isPaused, setIsPaused] = useState(false);
  const [speakingMessageId, setSpeakingMessageId] = useState<string | null>(null);
  const [settings, setSettings] = useState<VoiceSettings>(getVoiceSettings);
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([]);

  const activeRecognitionRef = useRef<SpeechRecognitionInstance | null>(null);
  const onTranscriptReadyRef = useRef<((transcript: string) => void) | undefined>(
    undefined,
  );
  const accumulatedFinalRef = useRef("");
  const activeAudioRef = useRef<HTMLAudioElement | null>(null);
  const activeAudioUrlRef = useRef<string | null>(null);
  const playbackSeqRef = useRef(0);

  const stopAudioElement = useCallback((): void => {
    if (activeAudioRef.current) {
      try {
        activeAudioRef.current.pause();
      } catch {
        // Ignore
      }
      activeAudioRef.current = null;
    }
    if (activeAudioUrlRef.current) {
      URL.revokeObjectURL(activeAudioUrlRef.current);
      activeAudioUrlRef.current = null;
    }
  }, []);

  // Load available speech synthesis voices on mount
  useEffect(() => {
    if (typeof window !== "undefined" && typeof window.speechSynthesis !== "undefined") {
      const loadVoices = (): void => {
        const available = window.speechSynthesis.getVoices();
        setVoices(available);
      };
      loadVoices();
      if (typeof window.speechSynthesis.onvoiceschanged !== "undefined") {
        window.speechSynthesis.onvoiceschanged = loadVoices;
      }
    }
  }, []);

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      if (activeRecognitionRef.current) {
        try {
          activeRecognitionRef.current.abort();
        } catch {
          // Ignore cleanup errors
        }
        activeRecognitionRef.current = null;
      }
      playbackSeqRef.current += 1;
      stopAudioElement();
      if (typeof window !== "undefined" && typeof window.speechSynthesis !== "undefined") {
        window.speechSynthesis.cancel();
      }
    };
  }, [stopAudioElement]);

  const clearRecognitionError = useCallback((): void => {
    setRecognitionError(null);
    if (recognitionState === "error" || recognitionState === "permission_denied") {
      setRecognitionState("idle");
    }
  }, [recognitionState]);

  const cancelListening = useCallback((): void => {
    if (activeRecognitionRef.current) {
      try {
        activeRecognitionRef.current.abort();
      } catch {
        // Ignore
      }
      activeRecognitionRef.current = null;
    }
    setInterimTranscript("");
    setFinalTranscript("");
    accumulatedFinalRef.current = "";
    setRecognitionState("idle");
    setRecognitionError(null);
  }, []);

  const stopListening = useCallback((): void => {
    if (activeRecognitionRef.current) {
      try {
        activeRecognitionRef.current.stop();
      } catch {
        // Ignore
      }
    }
  }, []);

  const startListening = useCallback(
    (onTranscriptReady?: (transcript: string) => void): void => {
      if (!isSpeechRecognitionSupported()) {
        setRecognitionState("unsupported");
        setRecognitionError("Speech recognition is not supported in this browser.");
        return;
      }

      // Stop any ongoing speech playback before listening
      playbackSeqRef.current += 1;
      stopAudioElement();
      if (typeof window !== "undefined" && typeof window.speechSynthesis !== "undefined") {
        window.speechSynthesis.cancel();
      }
      setIsSpeaking(false);
      setIsPaused(false);
      setSpeakingMessageId(null);

      // Abort any existing recognition instance
      if (activeRecognitionRef.current) {
        try {
          activeRecognitionRef.current.abort();
        } catch {
          // Ignore
        }
      }

      onTranscriptReadyRef.current = onTranscriptReady;
      accumulatedFinalRef.current = "";
      setInterimTranscript("");
      setFinalTranscript("");
      setRecognitionError(null);

      const SpeechRec =
        window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SpeechRec) {
        setRecognitionState("unsupported");
        return;
      }

      try {
        const recognition = new SpeechRec();
        activeRecognitionRef.current = recognition;
        recognition.continuous = true;
        recognition.interimResults = true;
        recognition.lang =
          typeof navigator !== "undefined" && navigator.language
            ? navigator.language
            : "en-US";

        recognition.onstart = (): void => {
          setRecognitionState("listening");
          void audioFx.playListenStart();
        };

        recognition.onresult = (event: SpeechRecognitionEvent): void => {
          let currentInterim = "";
          let finalDelta = "";

          for (let i = event.resultIndex; i < event.results.length; i += 1) {
            const result = event.results[i];
            if (result.isFinal) {
              finalDelta += result[0].transcript;
            } else {
              currentInterim += result[0].transcript;
            }
          }

          if (finalDelta) {
            accumulatedFinalRef.current = (
              accumulatedFinalRef.current + " " + finalDelta
            ).trim();
            setFinalTranscript(accumulatedFinalRef.current);
          }
          setInterimTranscript(currentInterim);
        };

        recognition.onerror = (event: SpeechRecognitionErrorEvent): void => {
          if (event.error === "not-allowed" || event.error === "service-not-allowed") {
            setRecognitionState("permission_denied");
            setRecognitionError(
              "Microphone permission was denied. Please allow microphone access in your browser settings to use voice input.",
            );
          } else if (event.error === "no-speech") {
            // Calm timeout; remain idle or listening
          } else if (event.error === "network") {
            setRecognitionState("error");
            setRecognitionError(
              "Speech recognition network error occurred. Please try again.",
            );
          } else if (event.error !== "aborted") {
            void audioFx.playAlert();
            setRecognitionState("error");
            setRecognitionError(`Speech recognition error: ${event.error}`);
          }
        };

        recognition.onend = (): void => {
          setRecognitionState((current) =>
            current === "listening" ? "idle" : current,
          );
          setInterimTranscript("");
          const fullResult = accumulatedFinalRef.current.trim();
          if (fullResult && onTranscriptReadyRef.current) {
            void audioFx.playCommit();
            onTranscriptReadyRef.current(fullResult);
          }
          activeRecognitionRef.current = null;
        };

        recognition.start();
      } catch (err) {
        setRecognitionState("error");
        setRecognitionError(
          err instanceof Error
            ? err.message
            : "Could not initialize microphone. Please check browser permissions.",
        );
      }
    },
    [stopAudioElement],
  );

  const stopSpeaking = useCallback((): void => {
    playbackSeqRef.current += 1;
    stopAudioElement();
    if (typeof window !== "undefined" && typeof window.speechSynthesis !== "undefined") {
      window.speechSynthesis.cancel();
    }
    setIsSpeaking(false);
    setIsPaused(false);
    setSpeakingMessageId(null);
  }, [stopAudioElement]);

  const pauseSpeaking = useCallback((): void => {
    if (activeAudioRef.current) {
      activeAudioRef.current.pause();
      setIsPaused(true);
      return;
    }
    if (typeof window !== "undefined" && typeof window.speechSynthesis !== "undefined") {
      window.speechSynthesis.pause();
      setIsPaused(true);
    }
  }, []);

  const resumeSpeaking = useCallback((): void => {
    if (activeAudioRef.current) {
      void activeAudioRef.current.play();
      setIsPaused(false);
      return;
    }
    if (typeof window !== "undefined" && typeof window.speechSynthesis !== "undefined") {
      window.speechSynthesis.resume();
      setIsPaused(false);
    }
  }, []);

  const speakWithBrowserFallback = useCallback(
    (cleanedText: string, messageId?: string): void => {
      if (!isSpeechSynthesisSupported() || typeof window === "undefined") {
        setIsSpeaking(false);
        setIsPaused(false);
        setSpeakingMessageId(null);
        return;
      }

      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(cleanedText);
      utterance.rate = settings.rate;
      utterance.pitch = settings.pitch;

      if (settings.voiceURI) {
        const matchingVoice = voices.find(
          (voice) => voice.voiceURI === settings.voiceURI,
        );
        if (matchingVoice) {
          utterance.voice = matchingVoice;
        }
      }

      utterance.onstart = (): void => {
        setIsSpeaking(true);
        setIsPaused(false);
        setSpeakingMessageId(messageId ?? null);
      };

      utterance.onend = (): void => {
        setIsSpeaking(false);
        setIsPaused(false);
        setSpeakingMessageId(null);
      };

      utterance.onerror = (): void => {
        setIsSpeaking(false);
        setIsPaused(false);
        setSpeakingMessageId(null);
      };

      window.speechSynthesis.speak(utterance);
    },
    [settings, voices],
  );

  const speak = useCallback(
    (text: string, messageId?: string): void => {
      if (typeof window === "undefined") {
        return;
      }

      const chunks = splitTextIntoSpeechChunks(text);
      if (chunks.length === 0) {
        return;
      }

      const seq = ++playbackSeqRef.current;
      stopAudioElement();
      if (typeof window.speechSynthesis !== "undefined") {
        window.speechSynthesis.cancel();
      }

      const canPlayAudio =
        typeof Audio !== "undefined" && typeof URL.createObjectURL === "function";

      if (!canPlayAudio) {
        speakWithBrowserFallback(chunks.join(" "), messageId);
        return;
      }

      setIsSpeaking(true);
      setIsPaused(false);
      setSpeakingMessageId(messageId ?? null);

      const fetchAudioBlob = async (chunk: string): Promise<Blob | null> => {
        try {
          const resp = await synthesizeSpeechAudio(chunk, "cinematic_british");
          const cType = resp.headers.get("content-type") || "";
          if (resp.ok && (cType.includes("audio/mpeg") || cType.includes("audio/wav"))) {
            return await resp.blob();
          }
        } catch {
          // Fall back to browser synthesis below
        }
        return null;
      };

      void (async () => {
        let nextBlobPromise: Promise<Blob | null> = fetchAudioBlob(chunks[0]);
        for (let i = 0; i < chunks.length; i += 1) {
          if (playbackSeqRef.current !== seq) {
            return;
          }
          const blob = await nextBlobPromise;
          if (playbackSeqRef.current !== seq) {
            return;
          }
          if (!blob) {
            const remaining = chunks.slice(i).join(" ");
            speakWithBrowserFallback(remaining, messageId);
            return;
          }
          if (i + 1 < chunks.length) {
            nextBlobPromise = fetchAudioBlob(chunks[i + 1]);
          }

          const played = await new Promise<boolean>((resolve) => {
            const audioUrl = URL.createObjectURL(blob);
            const audio = new Audio(audioUrl);
            activeAudioRef.current = audio;
            activeAudioUrlRef.current = audioUrl;

            const cleanup = (ok: boolean): void => {
              if (activeAudioRef.current === audio) {
                activeAudioRef.current = null;
              }
              if (activeAudioUrlRef.current === audioUrl) {
                URL.revokeObjectURL(audioUrl);
                activeAudioUrlRef.current = null;
              } else {
                URL.revokeObjectURL(audioUrl);
              }
              resolve(ok);
            };

            audio.onended = () => cleanup(true);
            audio.onerror = () => cleanup(false);
            audio.play().catch(() => cleanup(false));
          });

          if (!played) {
            if (playbackSeqRef.current === seq) {
              speakWithBrowserFallback(chunks.slice(i).join(" "), messageId);
            }
            return;
          }
        }

        if (playbackSeqRef.current === seq) {
          setIsSpeaking(false);
          setIsPaused(false);
          setSpeakingMessageId(null);
        }
      })();
    },
    [speakWithBrowserFallback, stopAudioElement],
  );

  const toggleAutoSpeak = useCallback((): void => {
    setSettings((current) => {
      const next = saveVoiceSettings({ autoSpeak: !current.autoSpeak });
      return next;
    });
  }, []);

  const setVoiceRate = useCallback((rate: number): void => {
    setSettings(() => saveVoiceSettings({ rate }));
  }, []);

  const setVoiceURI = useCallback((uri: string | null): void => {
    setSettings(() => saveVoiceSettings({ voiceURI: uri }));
  }, []);

  return {
    isRecognitionSupported,
    isSynthesisSupported,
    recognitionState,
    interimTranscript,
    finalTranscript,
    recognitionError,
    startListening,
    stopListening,
    cancelListening,
    clearRecognitionError,
    isSpeaking,
    isPaused,
    speakingMessageId,
    settings,
    voices,
    speak,
    stopSpeaking,
    pauseSpeaking,
    resumeSpeaking,
    toggleAutoSpeak,
    setVoiceRate,
    setVoiceURI,
  };
}
