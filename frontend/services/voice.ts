import type { VoiceCapabilities, VoiceSettings } from "@/types";

const VOICE_SETTINGS_STORAGE_KEY = "atlas_voice_settings";

export const DEFAULT_VOICE_SETTINGS: VoiceSettings = {
  autoSpeak: false,
  rate: 1.0,
  pitch: 1.0,
  voiceURI: null,
};

export function isSpeechRecognitionSupported(): boolean {
  if (typeof window === "undefined") {
    return false;
  }
  return Boolean(
    window.SpeechRecognition || window.webkitSpeechRecognition,
  );
}

export function isSpeechSynthesisSupported(): boolean {
  if (typeof window === "undefined") {
    return false;
  }
  return typeof window.speechSynthesis !== "undefined" && typeof SpeechSynthesisUtterance !== "undefined";
}

export function getVoiceCapabilities(): VoiceCapabilities {
  return {
    recognitionSupported: isSpeechRecognitionSupported(),
    synthesisSupported: isSpeechSynthesisSupported(),
  };
}

export function getVoiceSettings(): VoiceSettings {
  if (typeof window === "undefined") {
    return DEFAULT_VOICE_SETTINGS;
  }
  try {
    const raw = localStorage.getItem(VOICE_SETTINGS_STORAGE_KEY);
    if (!raw) {
      return DEFAULT_VOICE_SETTINGS;
    }
    const parsed = JSON.parse(raw) as Partial<VoiceSettings>;
    return {
      autoSpeak: typeof parsed.autoSpeak === "boolean" ? parsed.autoSpeak : DEFAULT_VOICE_SETTINGS.autoSpeak,
      rate: typeof parsed.rate === "number" && parsed.rate >= 0.5 && parsed.rate <= 2.0 ? parsed.rate : DEFAULT_VOICE_SETTINGS.rate,
      pitch: typeof parsed.pitch === "number" && parsed.pitch >= 0.5 && parsed.pitch <= 1.5 ? parsed.pitch : DEFAULT_VOICE_SETTINGS.pitch,
      voiceURI: typeof parsed.voiceURI === "string" ? parsed.voiceURI : null,
    };
  } catch {
    return DEFAULT_VOICE_SETTINGS;
  }
}

export function saveVoiceSettings(updates: Partial<VoiceSettings>): VoiceSettings {
  const current = getVoiceSettings();
  const next: VoiceSettings = {
    ...current,
    ...updates,
  };
  if (typeof window !== "undefined") {
    try {
      localStorage.setItem(VOICE_SETTINGS_STORAGE_KEY, JSON.stringify(next));
    } catch {
      // Storage unavailable or quota exceeded; fallback gracefully
    }
  }
  return next;
}

/**
 * Normalizes assistant message text for natural speech synthesis.
 * Strips code fences, links, markdown markers, and excess whitespace.
 */
export function cleanTextForSpeech(text: string): string {
  if (!text) {
    return "";
  }
  return (
    text
      // Remove fenced code blocks
      .replace(/```[\s\S]*?```/g, "Code block omitted.")
      // Remove inline code
      .replace(/`([^`]+)`/g, "$1")
      // Remove markdown links [text](url) -> text
      .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
      // Remove headings (# Heading -> Heading)
      .replace(/#{1,6}\s+/g, "")
      // Remove bold / italic markers
      .replace(/(\*\*|__)(.*?)\1/g, "$2")
      .replace(/(\*|_)(.*?)\1/g, "$2")
      // Remove blockquotes (> quote -> quote)
      .replace(/(?:^|\s)>\s+/gm, " ")
      // Remove list markers (- item -> item)
      .replace(/^\s*[-*+]\s+/gm, "")
      .replace(/^\s*\d+\.\s+/gm, "")
      // Strip markdown table borders/pipes
      .replace(/\|+/g, " ")
      // Remove multiple whitespace/newlines
      .replace(/\s+/g, " ")
      .trim()
  );
}

/**
 * Splits normalized speech text into sentence-aligned chunks so TTS starts
 * playing on the first sentence without waiting for the entire reply.
 */
export function splitTextIntoSpeechChunks(
  text: string,
  maxChunkLength = 240,
): string[] {
  const cleaned = cleanTextForSpeech(text);
  if (!cleaned) {
    return [];
  }
  if (cleaned.length <= maxChunkLength) {
    return [cleaned];
  }

  const sentences = cleaned.split(/(?<=[.!?])\s+/);
  const chunks: string[] = [];
  let buffer = "";

  for (const sentence of sentences) {
    if (!sentence) continue;
    if (sentence.length > maxChunkLength) {
      if (buffer) {
        chunks.push(buffer);
        buffer = "";
      }
      const clauses = sentence.split(/(?<=[,;:])\s+/);
      let clauseBuf = "";
      for (const clause of clauses) {
        if ((clauseBuf + " " + clause).trim().length <= maxChunkLength) {
          clauseBuf = (clauseBuf + " " + clause).trim();
        } else {
          if (clauseBuf) chunks.push(clauseBuf);
          clauseBuf = clause;
        }
      }
      if (clauseBuf) chunks.push(clauseBuf);
      continue;
    }

    const candidate = buffer ? `${buffer} ${sentence}` : sentence;
    if (candidate.length <= maxChunkLength) {
      buffer = candidate;
    } else {
      if (buffer) chunks.push(buffer);
      buffer = sentence;
    }
  }
  if (buffer) {
    chunks.push(buffer);
  }
  return chunks;
}

const INCOMPLETE_TRAILING_WORDS = new Set([
  "a", "an", "and", "as", "at", "because", "but", "for", "from", "if",
  "in", "into", "like", "of", "on", "or", "since", "so", "that", "the",
  "to", "until", "when", "whether", "which", "while", "with",
]);

/**
 * Returns a natural pause delay (ms) before committing a spoken utterance,
 * giving speakers extra breathing room when pausing mid-clause.
 */
export function computeTurnCommitDelay(
  transcript: string,
  isFinal: boolean,
): number {
  const trimmed = transcript.trim();
  if (!trimmed) return 1100;
  if (/[.!?]$/.test(trimmed)) {
    return isFinal ? 360 : 750;
  }
  const lastWord = trimmed
    .toLowerCase()
    .replace(/[^a-z']+$/g, "")
    .split(/\s+/)
    .pop();
  if (trimmed.endsWith(",") || (lastWord && INCOMPLETE_TRAILING_WORDS.has(lastWord))) {
    return 1850;
  }
  return isFinal ? 580 : 1150;
}

