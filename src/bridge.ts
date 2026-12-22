import { Channel, convertFileSrc, invoke, isTauri } from "@tauri-apps/api/core";

export const APP_VERSION = "2.1.0";
export type Appearance = "dark" | "system" | "light";
export type Quality = "low" | "high";
export interface Settings {
  appearance: Appearance;
  output_dir: string;
  compute_device: "auto" | "cpu" | "cuda";
  auto_clean_work: boolean;
  keep_raw_vocals: boolean;
  mode: Quality;
  preserve_guitar: boolean;
  dry_vocals: boolean;
  mdx_overlap: number;
  roformer_overlap: number;
  auto_check_updates?: boolean;
}
export interface Hardware {
  has_nvidia_cuda: boolean;
  gpu_name: string;
  cpu_name: string;
  detected_mode_label: string;
  ram_gb: number;
}
export interface Media {
  path: string;
  name: string;
  duration: number;
  size: number;
}
export interface OutputFile {
  kind: "vocals" | "guitar" | "raw";
  path: string;
  name: string;
}
export interface AudioPreview {
  duration: number;
  peaks: number[];
}
export interface UpdateSummary {
  version: string;
  notes: string;
}
export type AppEvent =
  | { type: "drag"; state: "enter" | "leave" | "drop"; paths: string[] }
  | { type: "job"; id: string; phase: "setup" | "models" | "separation" | "update"; stage: string; percent: number; elapsed_ms: number; eta_ms: number | null }
  | { type: "log"; id: string; stream: "stdout" | "stderr"; line: string }
  | { type: "finished"; id: string; outcome: "success" | "failed" | "cancelled"; files: OutputFile[]; error: string | null };

export const api = {
  async subscribe(handler: (event: AppEvent) => void) {
    const events = new Channel<AppEvent>();
    events.onmessage = handler;
    await invoke("subscribe", { events });
    return events;
  },
  environment: () => invoke<{ ready: boolean; runtime: string }>("get_environment"),
  hardware: () => invoke<Hardware | null>("get_hardware"),
  settings: () => invoke<Settings>("get_settings"),
  saveSettings: (settings: Settings) => invoke<Settings>("save_settings", { settings }),
  setup: (repair = false, dryRun = false) => invoke<string>("setup_environment", { repair, dryRun }),
  pickMedia: () => invoke<string | null>("pick_media"),
  pickFolder: () => invoke<string | null>("pick_folder"),
  probe: (path: string) => invoke<Media>("probe_media", { path }),
  start: (path: string, mode: Quality) => invoke<string>("start_separation", { path, mode }),
  cancel: () => invoke<void>("cancel_job"),
  downloads: (paths: string[]) => invoke<string[]>("save_to_downloads", { paths }),
  open: (path?: string, models = false) => invoke<void>("open_folder", { path, models }),
  prepareAudioPreview: (path: string) => invoke<AudioPreview>("prepare_audio_preview", { path }),
  copy: (text: string) => invoke<void>("copy_log", { text }),
  window: (action: "minimize" | "maximize" | "close" | "drag") => invoke<void>("window_action", { action }),
  checkUpdates: () => invoke<UpdateSummary | null>("check_for_updates"),
  installUpdate: () => invoke<string>("install_update"),
};

export function safeText(value: unknown, fallback = ""): string {
  if (typeof value === "string") return value;
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return fallback;
}

export function getFileExtension(name: unknown): string {
  const safe = safeText(name);
  const dot = safe.lastIndexOf(".");
  if (dot <= 0 || dot === safe.length - 1) return "FILE";
  return safe.slice(dot + 1).toUpperCase();
}

export function formatDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return "—";
  const value = Math.floor(seconds);
  const hours = Math.floor(value / 3600);
  const minutes = Math.floor((value % 3600) / 60);
  const secs = String(value % 60).padStart(2, "0");
  return hours ? `${hours}:${String(minutes).padStart(2, "0")}:${secs}` : `${minutes}:${secs}`;
}

export function formatClock(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return "0:00";
  const value = Math.floor(seconds);
  const hours = Math.floor(value / 3600);
  const minutes = Math.floor((value % 3600) / 60);
  const secs = String(value % 60).padStart(2, "0");
  return hours ? `${hours}:${String(minutes).padStart(2, "0")}:${secs}` : `${minutes}:${secs}`;
}

export function previewUrl(path: string): string {
  return isTauri() ? convertFileSrc(path) : path;
}

export function formatSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "—";
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
}
