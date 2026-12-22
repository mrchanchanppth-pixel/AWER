import type { OutputFile, Quality } from "./bridge";

export const HISTORY_KEY = "stemstudio.history.v1";
export const HISTORY_LIMIT = 50;

export interface HistoryEntry {
  id: string;
  fileName: string;
  sourcePath: string;
  timestamp: string;
  mode: Quality;
  files: OutputFile[];
  elapsedSec?: number;
}

function isOutputFile(value: unknown): value is OutputFile {
  if (!value || typeof value !== "object") return false;
  const file = value as Record<string, unknown>;
  return (
    (file.kind === "vocals" || file.kind === "guitar" || file.kind === "raw") &&
    typeof file.path === "string" &&
    file.path.length > 0 &&
    typeof file.name === "string" &&
    file.name.length > 0
  );
}

function parseEntry(value: unknown): HistoryEntry | null {
  if (!value || typeof value !== "object") return null;
  const entry = value as Record<string, unknown>;
  if (
    typeof entry.id !== "string" ||
    typeof entry.fileName !== "string" ||
    typeof entry.timestamp !== "string" ||
    (entry.mode !== "low" && entry.mode !== "high") ||
    !Array.isArray(entry.files)
  ) {
    return null;
  }
  const files = entry.files.filter(isOutputFile);
  if (files.length === 0) return null;
  return {
    id: entry.id,
    fileName: entry.fileName,
    sourcePath: typeof entry.sourcePath === "string" ? entry.sourcePath : "",
    timestamp: entry.timestamp,
    mode: entry.mode,
    files,
    elapsedSec:
      typeof entry.elapsedSec === "number" && Number.isFinite(entry.elapsedSec) && entry.elapsedSec >= 0
        ? entry.elapsedSec
        : undefined,
  };
}

function historyStorage(): Storage | null {
  try {
    if (typeof window === "undefined" || !window.localStorage) return null;
    return window.localStorage;
  } catch {
    return null;
  }
}

export function loadHistory(): HistoryEntry[] {
  try {
    const raw = historyStorage()?.getItem(HISTORY_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .map(parseEntry)
      .filter((entry): entry is HistoryEntry => entry !== null)
      .sort((a, b) => Date.parse(b.timestamp) - Date.parse(a.timestamp))
      .slice(0, HISTORY_LIMIT);
  } catch {
    return [];
  }
}

export function saveHistory(entries: HistoryEntry[]): void {
  try {
    historyStorage()?.setItem(HISTORY_KEY, JSON.stringify(entries.slice(0, HISTORY_LIMIT)));
  } catch {
    // History is a convenience cache; a full or unavailable localStorage must not break processing.
  }
}

export function addHistoryEntry(entries: HistoryEntry[], entry: HistoryEntry): HistoryEntry[] {
  return [entry, ...entries].slice(0, HISTORY_LIMIT);
}

export function removeHistoryEntry(entries: HistoryEntry[], id: string): HistoryEntry[] {
  return entries.filter(entry => entry.id !== id);
}

export function newHistoryId(): string {
  try {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
      return crypto.randomUUID();
    }
  } catch {
    // Fall back to a timestamp-based id below.
  }
  return `run-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export function modeLabel(mode: Quality): string {
  return mode === "high" ? "High · RoFormer" : "Low · MDX";
}

export function formatHistoryTimestamp(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}
