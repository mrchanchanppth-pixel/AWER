import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { ErrorBoundary } from "./components";
import { formatDuration, formatSize, getFileExtension, type AppEvent } from "./bridge";

const mock = vi.hoisted(() => ({
  handler: null as ((event: AppEvent) => void) | null,
  api: {
    subscribe: vi.fn(), environment: vi.fn(), hardware: vi.fn(), settings: vi.fn(),
    saveSettings: vi.fn(), setup: vi.fn(), pickMedia: vi.fn(), pickFolder: vi.fn(),
    probe: vi.fn(), start: vi.fn(), cancel: vi.fn(), downloads: vi.fn(),
    open: vi.fn(), copy: vi.fn(), window: vi.fn(), checkUpdates: vi.fn(), installUpdate: vi.fn(),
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
beforeEach(() => {
  vi.clearAllMocks();
  mock.handler = null;
  Object.defineProperty(window, "matchMedia", {
    configurable: true, value: vi.fn(() => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  });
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
});
afterEach(cleanup);

describe("desktop workflow", () => {
  it("processes a file and requires a new selection after completion", async () => {
    render(<App />);
    await screen.findByText("Vocal & Guitar Stem Separator");
    fireEvent.click(screen.getByText("Drop an audio or video file"));
    await screen.findByText("audio.wav");
    fireEvent.click(screen.getByRole("button", { name: "High" }));
    await screen.findByText(/at least 7.5 GB/);
    fireEvent.click(screen.getByRole("button", { name: "Start Processing" }));
    await waitFor(() => expect(mock.api.start).toHaveBeenCalledWith("C:\\audio.wav", "high"));
    act(() => mock.handler?.({
      type: "finished", id: "job", outcome: "success", error: null,
      files: [{ kind: "vocals", path: "C:\\v.wav", name: "v.wav" }, { kind: "guitar", path: "C:\\g.wav", name: "g.wav" }],
    }));
    expect(screen.getByText("v.wav")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "New File" }));
    expect(screen.getByRole("button", { name: "Start Processing" }).hasAttribute("disabled")).toBe(true);
  });

  it("handles malformed OsStr name object without blank-screen crash", async () => {
    // Regression test for the Windows OsStr serialization bug.
    mock.api.pickMedia.mockResolvedValue("C:\\folder\\track.wav");
    mock.api.probe.mockResolvedValue({
      path: "C:\\folder\\track.wav",
      name: { Windows: [116, 114, 97, 99, 107] },
      duration: NaN,
      size: 27_918_380,
    });
    render(<App />);
    await screen.findByText("Vocal & Guitar Stem Separator");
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
    await screen.findByText("Vocal & Guitar Stem Separator");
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
  expect(formatSize(1024 ** 2)).toBe("1.0 MB");
  expect(formatSize(NaN)).toBe("—");
  expect(getFileExtension("demo.wav")).toBe("WAV");
  expect(getFileExtension("noext")).toBe("FILE");
});
