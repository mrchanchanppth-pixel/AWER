import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { ErrorBoundary } from "./components";
import { formatClock, formatDuration, formatSize, getFileExtension, type AppEvent } from "./bridge";
import { HISTORY_KEY } from "./history";

const mock = vi.hoisted(() => ({
  handler: null as ((event: AppEvent) => void) | null,
  api: {
    subscribe: vi.fn(), environment: vi.fn(), hardware: vi.fn(), settings: vi.fn(),
    saveSettings: vi.fn(), setup: vi.fn(), pickMedia: vi.fn(), pickFolder: vi.fn(),
    probe: vi.fn(), start: vi.fn(), cancel: vi.fn(), downloads: vi.fn(),
    open: vi.fn(), prepareAudioPreview: vi.fn(), copy: vi.fn(), window: vi.fn(),
    checkUpdates: vi.fn(), installUpdate: vi.fn(),
  },
}));
vi.mock("./bridge", async importOriginal => ({
  ...await importOriginal<typeof import("./bridge")>(),
  api: mock.api,
}));

const settings = {
  appearance: "dark", output_dir: "C:\\Users\\test\\Downloads\\StemStudioAI", compute_device: "auto",
  auto_clean_work: true, keep_raw_vocals: false, mode: "low", preserve_guitar: true,
  dry_vocals: true, mdx_overlap: .25, roformer_overlap: 4, auto_check_updates: true,
};
const outputFiles = [
  { kind: "vocals" as const, path: "C:\\v.wav", name: "v.wav" },
  { kind: "guitar" as const, path: "C:\\g.wav", name: "g.wav" },
];

function finish(outcome: "success" | "failed" | "cancelled", files = outcome === "success" ? outputFiles : [], error: string | null = null) {
  act(() => mock.handler?.({ type: "finished", id: "job", outcome, error, files }));
}

async function selectAudio() {
  render(<App />);
  await screen.findByRole("button", { name: "Start Processing" });
  fireEvent.click(screen.getByText("Drop an audio or video file"));
  await screen.findByText("audio.wav");
}

function memoryStorage(): Storage {
  const data = new Map<string, string>();
  return {
    get length() { return data.size; },
    clear: () => data.clear(),
    getItem: key => (data.has(String(key)) ? data.get(String(key))! : null),
    key: index => Array.from(data.keys())[index] ?? null,
    removeItem: key => { data.delete(String(key)); },
    setItem: (key, value) => { data.set(String(key), String(value)); },
  };
}

function ensureStorage() {
  if (!window.localStorage) {
    Object.defineProperty(window, "localStorage", { configurable: true, value: memoryStorage() });
  }
  window.localStorage.clear();
}

beforeEach(() => {
  vi.clearAllMocks();
  ensureStorage();
  mock.handler = null;
  Object.defineProperty(window, "matchMedia", {
    configurable: true, value: vi.fn(() => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  });
  Object.defineProperty(HTMLMediaElement.prototype, "play", { configurable: true, value: vi.fn().mockResolvedValue(undefined) });
  Object.defineProperty(HTMLMediaElement.prototype, "pause", { configurable: true, value: vi.fn() });
  Object.defineProperty(HTMLMediaElement.prototype, "load", { configurable: true, value: vi.fn() });
  mock.api.subscribe.mockImplementation(async handler => { mock.handler = handler; });
  mock.api.environment.mockResolvedValue({ ready: true });
  mock.api.settings.mockResolvedValue(settings);
  mock.api.hardware.mockResolvedValue({ ram_gb: 6, cpu_name: "CPU", gpu_name: "GPU", detected_mode_label: "CPU Mode" });
  mock.api.saveSettings.mockImplementation(async value => value);
  mock.api.pickMedia.mockResolvedValue("C:\\audio.wav");
  mock.api.probe.mockResolvedValue({ path: "C:\\audio.wav", name: "audio.wav", duration: 75, size: 1024 * 1024 });
  mock.api.start.mockResolvedValue("job");
  mock.api.setup.mockResolvedValue("setup");
  mock.api.window.mockResolvedValue(undefined);
  mock.api.checkUpdates.mockResolvedValue(null);
  mock.api.installUpdate.mockResolvedValue("update");
  mock.api.prepareAudioPreview.mockResolvedValue({ duration: 105, peaks: [0.2, 0.8, 0.5, 0.35] });
  mock.api.open.mockResolvedValue(undefined);
  mock.api.downloads.mockResolvedValue([]);
});
afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

describe("desktop workflow", () => {
  it("processes a file in High mode, disables the quality toggle while active, and shows preview players", async () => {
    await selectAudio();
    fireEvent.click(screen.getByRole("button", { name: "High" }));
    await screen.findByText(/at least 7.5 GB/);
    expect(screen.getByRole("button", { name: "High" }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "Start Processing" }));
    await waitFor(() => expect(mock.api.start).toHaveBeenCalledWith("C:\\audio.wav", "high"));
    expect(screen.getByRole("button", { name: "Low" }).hasAttribute("disabled")).toBe(true);
    expect(screen.getByRole("button", { name: "High" }).hasAttribute("disabled")).toBe(true);
    expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();

    finish("success");
    await screen.findByText("Vocals (WAV)");
    await screen.findByText("Guitar (WAV)");
    await waitFor(() => expect(mock.api.prepareAudioPreview).toHaveBeenCalledWith("C:\\v.wav"));
    await waitFor(() => expect(mock.api.prepareAudioPreview).toHaveBeenCalledWith("C:\\g.wav"));
    expect(screen.getAllByText("0:00 / 1:45").length).toBe(2);
    expect(screen.getByRole("button", { name: "Low" }).hasAttribute("disabled")).toBe(false);
    expect(screen.getByRole("button", { name: "New File" })).toBeTruthy();
    const stored = JSON.parse(window.localStorage.getItem(HISTORY_KEY) ?? "[]");
    expect(stored[0].fileName).toBe("audio.wav");
    expect(stored[0].mode).toBe("high");
  });

  it("cancels without clearing the loaded file card and allows Start Processing retry", async () => {
    await selectAudio();
    fireEvent.click(screen.getByRole("button", { name: "Start Processing" }));
    await waitFor(() => expect(mock.api.start).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(mock.api.cancel).toHaveBeenCalledTimes(1));
    finish("cancelled");

    expect(screen.getByText("audio.wav")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "New File" })).toBeNull();
    const retry = screen.getByRole("button", { name: "Start Processing" });
    expect(retry.hasAttribute("disabled")).toBe(false);
    fireEvent.click(retry);
    await waitFor(() => expect(mock.api.start).toHaveBeenCalledTimes(2));
  });

  it("clears and replaces the file only while idle", async () => {
    await selectAudio();
    fireEvent.click(screen.getByRole("button", { name: "Remove selected file" }));
    expect(screen.queryByText("audio.wav")).toBeNull();
    expect(screen.getByRole("button", { name: "Start Processing" }).hasAttribute("disabled")).toBe(true);
    fireEvent.click(screen.getByText("Drop an audio or video file"));
    await screen.findByText("audio.wav");
    fireEvent.click(screen.getByRole("button", { name: "Start Processing" }));
    expect(screen.getByRole("button", { name: "Remove selected file" }).hasAttribute("disabled")).toBe(true);
  });

  it("plays, pauses, and scrubs WAV previews and exposes open/save actions", async () => {
    await selectAudio();
    fireEvent.click(screen.getByRole("button", { name: "Start Processing" }));
    await waitFor(() => expect(mock.api.start).toHaveBeenCalled());
    finish("success");
    const playButton = await screen.findByRole("button", { name: "Play Vocals (WAV)" });
    await waitFor(() => expect(playButton.hasAttribute("disabled")).toBe(false));

    fireEvent.click(playButton);
    await waitFor(() => expect(HTMLMediaElement.prototype.play).toHaveBeenCalled());
    fireEvent.play(document.querySelectorAll("audio")[0]);
    expect(screen.getByRole("button", { name: "Pause Vocals (WAV)" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Pause Vocals (WAV)" }));
    expect(HTMLMediaElement.prototype.pause).toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Seek Vocals (WAV)"), { target: { value: "42" } });
    expect(screen.getByText("0:42 / 1:45")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Open Folder Vocals (WAV)" }));
    await waitFor(() => expect(mock.api.open).toHaveBeenCalledWith("C:\\v.wav"));
    fireEvent.click(screen.getByRole("button", { name: "Save Guitar (WAV)" }));
    await waitFor(() => expect(mock.api.downloads).toHaveBeenCalledWith(["C:\\g.wav"]));
    fireEvent.click(screen.getByRole("button", { name: "Save All to Downloads" }));
    await waitFor(() => expect(mock.api.downloads).toHaveBeenCalledWith(["C:\\v.wav", "C:\\g.wav"]));
  });

  it("lists completed runs in History with play, open, save, and remove actions", async () => {
    await selectAudio();
    fireEvent.click(screen.getByRole("button", { name: "Start Processing" }));
    await waitFor(() => expect(mock.api.start).toHaveBeenCalled());
    finish("success");
    await screen.findByRole("button", { name: "New File" });

    fireEvent.click(screen.getByRole("button", { name: "History" }));
    await screen.findByText("Completed runs stored locally on this device.");
    expect(screen.getByText("audio.wav")).toBeTruthy();
    expect(screen.getByText("v.wav")).toBeTruthy();
    expect(screen.getByText("g.wav")).toBeTruthy();
    expect(screen.getByText("Low · MDX")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Play stems for audio.wav" }));
    await screen.findByText("Vocals (WAV)");
    fireEvent.click(screen.getByRole("button", { name: "Open folder for audio.wav" }));
    await waitFor(() => expect(mock.api.open).toHaveBeenCalledWith("C:\\v.wav"));
    fireEvent.click(screen.getByRole("button", { name: "Save stems for audio.wav" }));
    await waitFor(() => expect(mock.api.downloads).toHaveBeenCalledWith(["C:\\v.wav", "C:\\g.wav"]));
    fireEvent.click(screen.getByRole("button", { name: "Remove audio.wav from history" }));
    expect(screen.queryByText("audio.wav")).toBeNull();
    expect(window.localStorage.getItem(HISTORY_KEY)).toBe("[]");
  });

  it("handles malformed OsStr name object without blank-screen crash", async () => {
    mock.api.pickMedia.mockResolvedValue("C:\\folder\\track.wav");
    mock.api.probe.mockResolvedValue({
      path: "C:\\folder\\track.wav",
      name: { Windows: [116, 114, 97, 99, 107] },
      duration: NaN,
      size: 27_918_380,
    });
    render(<App />);
    await screen.findByRole("button", { name: "Start Processing" });
    fireEvent.click(screen.getByText("Drop an audio or video file"));
    await screen.findByText("track.wav");
    expect(screen.getByText(/WAV · — · 26.6 MB/)).toBeTruthy();
  });

  it("shows setup and reports a failed bootstrap", async () => {
    mock.api.environment.mockResolvedValue({ ready: false });
    render(<App />);
    await waitFor(() => expect(mock.api.setup).toHaveBeenCalledWith(false));
    act(() => mock.handler?.({ type: "finished", id: "setup", outcome: "failed", files: [], error: "Download failed" }));
    expect(screen.getByRole("alert").textContent).toContain("Download failed");
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  it("persists appearance, checks for updates, and closes Settings with Escape", async () => {
    mock.api.checkUpdates.mockResolvedValueOnce(null); // startup check
    mock.api.checkUpdates.mockResolvedValueOnce({ version: "2.1.0", notes: "Fixes" }); // manual check
    render(<App />);
    await screen.findByRole("button", { name: "Start Processing" });
    await waitFor(() => expect(mock.api.checkUpdates).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    fireEvent.click(screen.getByRole("button", { name: "Light" }));
    await waitFor(() => expect(mock.api.saveSettings).toHaveBeenCalledWith(expect.objectContaining({ appearance: "light" })));
    expect(document.documentElement.dataset.theme).toBe("light");
    fireEvent.click(screen.getByRole("button", { name: "Check for Updates" }));
    await screen.findByText(/2\.1\.0 is available/);
    expect(screen.getByRole("button", { name: "Update Now" })).toBeTruthy();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("catches render errors inside ErrorBoundary with Copy Error and Reload", () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    const Boom = () => { throw new Error("kaboom"); };
    render(<ErrorBoundary><Boom /></ErrorBoundary>);
    expect(screen.getByText("Unexpected UI Error")).toBeTruthy();
    expect(screen.getByText(/kaboom/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Reload" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Copy Error" })).toBeTruthy();
    spy.mockRestore();
  });
});

it("formats media metadata safely", () => {
  expect(formatDuration(3661)).toBe("1:01:01");
  expect(formatDuration(75)).toBe("1:15");
  expect(formatDuration(NaN)).toBe("—");
  expect(formatClock(42)).toBe("0:42");
  expect(formatClock(105)).toBe("1:45");
  expect(formatClock(-3)).toBe("0:00");
  expect(formatSize(1024 ** 2)).toBe("1.0 MB");
  expect(formatSize(NaN)).toBe("—");
  expect(getFileExtension("demo.wav")).toBe("WAV");
  expect(getFileExtension("noext")).toBe("FILE");
});
