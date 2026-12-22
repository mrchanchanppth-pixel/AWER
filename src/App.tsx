import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle, AudioLines, Check, ChevronDown, Copy, Download, FileAudio, FolderOpen,
  HardDrive, Loader2, Pause, Play, RotateCcw, Settings as SettingsIcon, Sparkles, Square,
  Trash2, Upload, X,
} from "lucide-react";
import {
  APP_VERSION,
  api,
  formatClock,
  formatDuration,
  formatSize,
  getFileExtension,
  safeText,
  type AppEvent,
  type Hardware,
  type Media,
  type OutputFile,
  type Quality,
  type Settings,
  type UpdateSummary,
} from "./bridge";
import { appearances, Logo, Modal, Segmented, Switch } from "./components";
import {
  addHistoryEntry, formatHistoryTimestamp, loadHistory, modeLabel, newHistoryId,
  removeHistoryEntry, saveHistory, type HistoryEntry,
} from "./history";
import { StemCard } from "./player";

type Screen = "setup" | "main";
type Tab = "studio" | "history";
type JobKind = "setup" | "separation" | "update" | null;
type JobState = "empty" | "ready" | "running" | "done" | "failed";

const qualities: { value: Quality; label: string }[] = [
  { value: "low", label: "Low" },
  { value: "high", label: "High" },
];
const tabs: { value: Tab; label: string }[] = [
  { value: "studio", label: "Studio" },
  { value: "history", label: "History" },
];
const message = (error: unknown) =>
  typeof error === "string" ? error : error instanceof Error ? error.message : "Something went wrong.";
const stemTitle = (file: OutputFile) =>
  file.kind === "vocals" ? "Vocals (WAV)" : file.kind === "guitar" ? "Guitar (WAV)" : "Raw Vocals (WAV)";

function HistoryItem({ entry, expanded, onToggle, onOpen, onSave, onRemove }: {
  entry: HistoryEntry;
  expanded: boolean;
  onToggle: () => void;
  onOpen: (file: OutputFile) => void;
  onSave: (files: OutputFile[]) => void;
  onRemove: () => void;
}) {
  const playable = entry.files.filter(file => file.kind !== "raw");
  const shown = playable.length ? playable : entry.files;
  const primary = shown[0] ?? entry.files[0];
  return (
    <article className="history-item">
      <div className="history-main">
        <div className="history-icon"><FileAudio size={18} /></div>
        <div className="history-info">
          <strong title={entry.fileName}>{entry.fileName}</strong>
          <div className="history-meta">
            <span>{formatHistoryTimestamp(entry.timestamp)}</span>
            <span className={`mode-badge ${entry.mode}`}>{modeLabel(entry.mode)}</span>
            {typeof entry.elapsedSec === "number" && entry.elapsedSec > 0 && (
              <span>{formatClock(entry.elapsedSec)}</span>
            )}
          </div>
          <div className="history-paths">
            {entry.files.map(file => (
              <span key={`${file.kind}:${file.path}`} title={file.path}>{file.name}</span>
            ))}
          </div>
        </div>
        <div className="history-actions">
          <button
            type="button"
            className="icon-button outlined"
            aria-label={`${expanded ? "Hide stems for" : "Play stems for"} ${entry.fileName}`}
            title="Play"
            aria-expanded={expanded}
            onClick={onToggle}
          >
            {expanded ? <Pause size={15} /> : <Play size={15} />}
          </button>
          <button
            type="button"
            className="icon-button outlined"
            aria-label={`Open folder for ${entry.fileName}`}
            title="Open Folder"
            disabled={!primary}
            onClick={() => primary && onOpen(primary)}
          >
            <FolderOpen size={16} />
          </button>
          <button
            type="button"
            className="icon-button outlined"
            aria-label={`Save stems for ${entry.fileName}`}
            title="Save"
            onClick={() => onSave(entry.files)}
          >
            <Download size={16} />
          </button>
          <button
            type="button"
            className="icon-button outlined danger"
            aria-label={`Remove ${entry.fileName} from history`}
            title="Remove from history"
            onClick={onRemove}
          >
            <Trash2 size={15} />
          </button>
        </div>
      </div>
      {expanded && (
        <div className="history-players">
          {shown.map(file => (
            <StemCard
              key={`${file.kind}:${file.path}`}
              title={stemTitle(file)}
              file={file}
              compact
              onOpen={onOpen}
              onSave={single => onSave([single])}
            />
          ))}
        </div>
      )}
    </article>
  );
}

export function App() {
  const [screen, setScreen] = useState<Screen>("setup");
  const [tab, setTab] = useState<Tab>("studio");
  const [settings, setSettings] = useState<Settings | null>(null);
  const settingsRef = useRef<Settings | null>(null);
  const saves = useRef<Promise<void>>(Promise.resolve());
  const [hardware, setHardware] = useState<Hardware | null>(null);
  const [modal, setModal] = useState(false);
  const [media, setMedia] = useState<Media | null>(null);
  const [state, setState] = useState<JobState>("empty");
  const [active, setActive] = useState<JobKind>(null);
  const activeRef = useRef<JobKind>(null);
  const [phase, setPhase] = useState<"setup" | "models" | "separation" | "update">("setup");
  const [stage, setStage] = useState("");
  const [percent, setPercent] = useState(0);
  const [eta, setEta] = useState<number | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const started = useRef(0);
  const runModeRef = useRef<Quality>("low");
  const [cancelling, setCancelling] = useState(false);
  const [logs, setLogs] = useState<string[]>([]);
  const pendingLogs = useRef<string[]>([]);
  const frame = useRef<number | null>(null);
  const [details, setDetails] = useState(false);
  const [files, setFiles] = useState<OutputFile[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [dragging, setDragging] = useState(false);
  const [setupFailed, setSetupFailed] = useState(false);
  const [updateInfo, setUpdateInfo] = useState<UpdateSummary | null>(null);
  const [checkingUpdate, setCheckingUpdate] = useState(false);
  const [history, setHistory] = useState<HistoryEntry[]>(() => loadHistory());
  const [expandedHistory, setExpandedHistory] = useState<string | null>(null);
  const selection = useRef(0);
  const handler = useRef<(event: AppEvent) => void>(() => {});
  const selectFileRef = useRef<(path: string) => void>(() => {});

  function markActive(kind: JobKind) {
    activeRef.current = kind;
    setActive(kind);
    if (kind) started.current = Date.now();
  }
  function resetProgress() {
    if (frame.current !== null) {
      cancelAnimationFrame(frame.current);
      frame.current = null;
    }
    setPercent(0);
    setEta(null);
    setElapsed(0);
    setLogs([]);
    pendingLogs.current = [];
    setDetails(false);
    setError("");
    setNotice("");
  }
  function appendLog(line: string) {
    pendingLogs.current.push(line);
    if (frame.current !== null) return;
    frame.current = requestAnimationFrame(() => {
      const batch = pendingLogs.current.splice(0);
      frame.current = null;
      setLogs(previous => [...previous, ...batch].slice(-1500));
    });
  }
  async function refreshHardware() {
    try {
      setHardware(await api.hardware());
    } catch {
      setHardware(null);
    }
  }
  async function beginSetup(repair = false) {
    if (activeRef.current) return;
    setModal(false);
    setScreen("setup");
    setSetupFailed(false);
    resetProgress();
    setPhase("setup");
    setStage(repair ? "Repairing environment..." : "Preparing setup...");
    markActive("setup");
    try {
      await api.setup(repair);
    } catch (e) {
      markActive(null);
      setSetupFailed(true);
      setError(message(e));
    }
  }
  async function finishSetup() {
    try {
      const env = await api.environment();
      if (!env.ready) throw new Error("Setup did not finish. Please retry or repair the environment.");
      setScreen("main");
      setState("empty");
      setMedia(null);
      setFiles([]);
      setError("");
      setSetupFailed(false);
      resetProgress();
      setStage("");
      void refreshHardware();
    } catch (e) {
      setSetupFailed(true);
      setError(message(e));
    }
  }

  handler.current = event => {
    if (event.type === "drag") {
      setDragging(event.state === "enter");
      if (event.state === "drop" && event.paths[0] && !activeRef.current && screen === "main") {
        setTab("studio");
        selectFileRef.current(event.paths[0]);
      }
    } else if (event.type === "log") {
      appendLog(event.line);
    } else if (event.type === "job") {
      setPhase(event.phase);
      setStage(event.stage);
      setPercent(event.percent);
      setEta(event.eta_ms);
    } else if (event.type === "finished") {
      const kind = activeRef.current;
      markActive(null);
      setCancelling(false);
      if (kind === "setup") {
        if (event.outcome === "success") void finishSetup();
        else {
          setSetupFailed(true);
          setError(event.error ?? "Setup was cancelled.");
        }
      } else if (kind === "update") {
        if (event.outcome === "success") {
          setNotice("Launching verified installer...");
          setUpdateInfo(null);
        } else if (event.outcome === "cancelled") {
          setNotice("Update download cancelled.");
        } else {
          setError(event.error ?? "Update failed.");
        }
      } else if (kind === "separation") {
        if (event.outcome === "success") {
          setState("done");
          setFiles(event.files);
          setPercent(100);
          setEta(null);
          setStage("Processing complete");
          if (media) {
            const entry: HistoryEntry = {
              id: newHistoryId(),
              fileName: media.name,
              sourcePath: media.path,
              timestamp: new Date().toISOString(),
              mode: runModeRef.current,
              files: event.files,
              elapsedSec: Math.max(0, Math.round((Date.now() - started.current) / 1000)),
            };
            setHistory(previous => {
              const next = addHistoryEntry(previous, entry);
              saveHistory(next);
              return next;
            });
          }
        } else if (event.outcome === "cancelled") {
          setState("ready");
          setFiles([]);
          setPercent(0);
          setEta(null);
          setStage("Processing cancelled");
        } else {
          setState("failed");
          setFiles([]);
          setPercent(0);
          setEta(null);
          setStage("Processing failed");
          setError(event.error ?? "Processing failed.");
        }
      }
    }
  };

  useEffect(() => {
    let disposed = false;
    void (async () => {
      try {
        await api.subscribe(event => handler.current(event));
        const [config, environment] = await Promise.all([api.settings(), api.environment()]);
        if (disposed) return;
        settingsRef.current = config;
        setSettings(config);
        if (environment.ready) {
          setScreen("main");
          void refreshHardware();
          if (config.auto_check_updates !== false) void checkUpdates(true);
        } else void beginSetup();
      } catch (e) {
        if (!disposed) {
          setSetupFailed(true);
          setError(message(e));
        }
      }
    })();
    return () => {
      disposed = true;
      if (frame.current !== null) cancelAnimationFrame(frame.current);
    };
  }, []);

  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => setElapsed(Date.now() - started.current), 500);
    return () => window.clearInterval(timer);
  }, [active]);

  useEffect(() => {
    const preference = settings?.appearance ?? "dark";
    const mediaQuery = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      document.documentElement.dataset.theme = preference === "system"
        ? (mediaQuery.matches ? "dark" : "light")
        : preference;
    };
    apply();
    mediaQuery.addEventListener("change", apply);
    return () => mediaQuery.removeEventListener("change", apply);
  }, [settings?.appearance]);

  function persist(changes: Partial<Settings>) {
    if (!settingsRef.current) return;
    const next = { ...settingsRef.current, ...changes };
    settingsRef.current = next;
    setSettings(next);
    saves.current = saves.current.then(async () => {
      try {
        const saved = await api.saveSettings(next);
        if (settingsRef.current === next) {
          settingsRef.current = saved;
          setSettings(saved);
        }
      } catch (e) {
        setError(message(e));
        if (settingsRef.current === next) {
          try {
            const saved = await api.settings();
            settingsRef.current = saved;
            setSettings(saved);
          } catch {
            // retain current view
          }
        }
      }
    });
  }
  async function checkUpdates(silent = false) {
    if (checkingUpdate || activeRef.current) return;
    setCheckingUpdate(true);
    if (!silent) {
      setError("");
      setNotice("");
    }
    try {
      const result = await api.checkUpdates();
      if (result) {
        setUpdateInfo(result);
        setNotice(`Update v${result.version} is available (signature verified).`);
      } else if (!silent) {
        setNotice(`You are up to date (v${APP_VERSION}).`);
      }
    } catch (e) {
      if (!silent) setError(message(e));
    } finally {
      setCheckingUpdate(false);
    }
  }
  async function installUpdate() {
    if (!updateInfo || activeRef.current) return;
    setModal(false);
    setError("");
    setNotice("");
    setPhase("update");
    setStage("Downloading verified update...");
    setPercent(0);
    markActive("update");
    try {
      await api.installUpdate();
    } catch (e) {
      markActive(null);
      setError(message(e));
    }
  }
  async function selectFile(path: string) {
    if (activeRef.current || screen !== "main") return;
    const request = ++selection.current;
    setTab("studio");
    setError("");
    try {
      const raw = await api.probe(path);
      if (request !== selection.current || activeRef.current) return;
      const fallbackName = safeText(path).split(/[\\/]/).pop() ?? "file";
      const info: Media = {
        path: safeText(raw?.path, path),
        name: safeText(raw?.name, fallbackName) || fallbackName,
        duration: typeof raw?.duration === "number" && Number.isFinite(raw.duration) ? raw.duration : 0,
        size: typeof raw?.size === "number" && Number.isFinite(raw.size) ? raw.size : 0,
      };
      resetProgress();
      setCancelling(false);
      setMedia(info);
      setFiles([]);
      setState("ready");
      setStage("Ready to process");
    } catch (e) {
      if (request === selection.current) setError(message(e));
    }
  }
  selectFileRef.current = path => { void selectFile(path); };
  async function browseMedia() {
    if (activeRef.current) return;
    try {
      const path = await api.pickMedia();
      if (path) await selectFile(path);
    } catch (e) {
      setError(message(e));
    }
  }
  function clearSelection() {
    if (activeRef.current || state === "running") return;
    ++selection.current;
    setMedia(null);
    setFiles([]);
    setState("empty");
    setCancelling(false);
    resetProgress();
    setStage("");
  }
  function newFile() {
    clearSelection();
  }
  async function start() {
    if (!media || !settingsRef.current || activeRef.current) return;
    const mode = settingsRef.current.mode;
    runModeRef.current = mode;
    resetProgress();
    setCancelling(false);
    setState("running");
    setPhase(mode === "high" ? "models" : "separation");
    setStage(mode === "high" ? "Checking High models..." : "Starting separation...");
    markActive("separation");
    try {
      await saves.current;
      await api.start(media.path, mode);
    } catch (e) {
      markActive(null);
      setState("failed");
      setStage("Processing failed");
      setError(message(e));
    }
  }
  async function cancelActive() {
    if (!activeRef.current || cancelling) return;
    setCancelling(true);
    if (activeRef.current === "separation") setStage("Cancelling...");
    try {
      await api.cancel();
    } catch (e) {
      setCancelling(false);
      setError(message(e));
    }
  }
  async function action(operation: () => Promise<unknown>, success?: string) {
    try {
      await operation();
      if (success) setNotice(success);
    } catch (e) {
      setError(message(e));
    }
  }
  async function browseOutput() {
    try {
      const folder = await api.pickFolder();
      if (folder) persist({ output_dir: folder });
    } catch (e) {
      setError(message(e));
    }
  }
  function copyLog() {
    void action(() => api.copy(logs.join("\n")), "Log copied.");
  }
  const logPanel = (
    <div className="log-panel">
      <div className="log-heading">
        <button className="text-button" aria-expanded={details} onClick={() => setDetails(!details)}>
          <ChevronDown size={15} className={details ? "rotate" : ""} /> {details ? "Hide Details" : "Show Details"}
        </button>
        <button className="text-button" onClick={copyLog}><Copy size={13} /> Copy Log</button>
      </div>
      {details && <pre className="log-output" tabIndex={0}>{logs.length ? logs.join("\n") : "No log messages yet."}</pre>}
    </div>
  );

  const highRam =
    settings?.mode === "high" && hardware && typeof hardware.ram_gb === "number" && hardware.ram_gb > 0 && hardware.ram_gb < 7.5;
  const downloadFiles = (items: OutputFile[], success = "Saved to Downloads.") =>
    void action(() => api.downloads(items.map(file => file.path)), success);
  const openOutput = (file: OutputFile) => void action(() => api.open(file.path));
  const busy = state === "running" || active !== null;
  const currentMode = settings?.mode ?? "low";
  const canStart = !!media && !!settings && !busy && state !== "done";
  const hasRunInfo =
    state === "running" || state === "done" || state === "failed" || stage === "Processing cancelled" || logs.length > 0;
  const vocals = files.find(file => file.kind === "vocals");
  const guitar = files.find(file => file.kind === "guitar");
  const completedMode = runModeRef.current;

  function removeHistory(id: string) {
    setHistory(previous => {
      const next = removeHistoryEntry(previous, id);
      saveHistory(next);
      return next;
    });
    setExpandedHistory(current => (current === id ? null : current));
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div aria-hidden="true" />
        <Segmented
          label="Workspace view"
          className="top-tabs"
          value={tab}
          options={tabs}
          disabled={screen !== "main"}
          onChange={next => setTab(next)}
        />
        <div className="topbar-right">
          <button
            type="button"
            className="icon-button gear"
            aria-label="Settings"
            disabled={!settings || screen === "setup"}
            onClick={() => { setNotice(""); setModal(true); }}
          >
            <SettingsIcon size={20} />
          </button>
        </div>
      </header>

      <div className="workspace">
        {screen === "main" && (
          <div className="toast-stack">
            {error && !modal && (
              <div className="toast error" role="alert">
                <AlertTriangle size={16} />
                <span>{error}</span>
                <button type="button" aria-label="Dismiss error" onClick={() => setError("")}><X size={15} /></button>
              </div>
            )}
            {notice && (
              <div className="toast success" role="status">
                <Check size={16} />
                <span>{notice}</span>
                {updateInfo && active !== "update" && (
                  <button type="button" className="small-button" onClick={() => void installUpdate()}>
                    Update Now
                  </button>
                )}
                <button type="button" aria-label="Dismiss notification" onClick={() => setNotice("")}><X size={15} /></button>
              </div>
            )}
            {active === "update" && (
              <div className="toast warning update-toast" role="status">
                <div className="update-progress">
                  <div><strong>{cancelling ? "Cancelling..." : stage}</strong> ({Math.round(percent)}%)</div>
                  <div className="progress-track"><div style={{ width: `${percent}%` }} /></div>
                </div>
                <button type="button" className="small-button" disabled={cancelling} onClick={() => void cancelActive()}>
                  Cancel
                </button>
              </div>
            )}
          </div>
        )}

        {screen === "setup" ? (
          <section className="setup-screen">
            <Logo size={52} />
            <div>
              <h1>Set up StemStudio AI</h1>
              <p className="subtitle">Prepare your local audio separation environment.</p>
            </div>
            <ol className="guide">
              <li><span>1</span><div>Automatic one-time setup<small>About 340 MB of Low models, plus runtime packages.</small></div></li>
              <li><span>2</span><div>High quality when you need it<small>RoFormer models download only when selected, about 3.15 GB.</small></div></li>
              <li><span>3</span><div>Your WAV files stay safe<small>Finished stems are saved to Downloads by default.</small></div></li>
            </ol>
            {setupFailed && error && (
              <div className="banner error" role="alert">
                <AlertTriangle size={16} /><span>{error}</span>
              </div>
            )}
            <div className="progress-block" aria-live="polite">
              <div className="progress-label"><span>{setupFailed ? "Setup needs attention" : stage}</span><strong>{Math.round(percent)}%</strong></div>
              <div className="progress-track"><div style={{ width: `${percent}%` }} /></div>
            </div>
            {setupFailed && (
              <div className="button-row">
                <button className="primary" onClick={() => void beginSetup(false)}><RotateCcw size={15} /> Retry</button>
                <button className="secondary" onClick={() => void beginSetup(true)}>Repair</button>
              </div>
            )}
            {logPanel}
          </section>
        ) : tab === "studio" ? (
          <section className="studio-grid">
            <div className="source-pane">
              <div className="pane-heading"><h2>Source Track</h2></div>

              <div className={`drop-zone${dragging ? " dragging" : ""}${media ? " loaded" : ""}`}>
                {media ? (
                  <div className="file-card">
                    <div className="file-icon"><FileAudio size={21} /></div>
                    <div className="file-info">
                      <strong title={safeText(media.name)}>{safeText(media.name, "Selected file")}</strong>
                      <small>{getFileExtension(media.name)} · {formatDuration(media.duration)} · {formatSize(media.size)}</small>
                    </div>
                    <button
                      type="button"
                      className="icon-button file-clear"
                      aria-label="Remove selected file"
                      title="Remove file"
                      disabled={busy}
                      onClick={clearSelection}
                    >
                      <X size={16} />
                    </button>
                  </div>
                ) : (
                  <button type="button" className="drop-prompt" disabled={busy} onClick={() => void browseMedia()}>
                    <span className="drop-icon"><AudioLines size={22} /></span>
                    <span className="drop-copy">
                      <strong>Drop an audio or video file</strong>
                      <small>or click to browse · WAV, MP4, MP3, FLAC</small>
                    </span>
                    <Upload size={17} className="drop-upload" />
                  </button>
                )}
              </div>

              <div className="quality-block">
                <label>Processing Quality</label>
                <p className="quality-subtitle">Select AI separation model intensity</p>
                <Segmented
                  label="Processing quality"
                  className="mode-toggle"
                  value={currentMode}
                  options={qualities}
                  disabled={busy || !settings}
                  onChange={mode => persist({ mode })}
                />
              </div>
              {highRam && (
                <div className="ram-note"><AlertTriangle size={13} /><span>High quality works best with at least 7.5 GB of RAM.</span></div>
              )}

              {state === "running" ? (
                <button type="button" className="primary action" disabled={cancelling} onClick={() => void cancelActive()}>
                  {cancelling ? <Loader2 size={16} className="spin" /> : <Square size={13} fill="currentColor" />}
                  {cancelling ? "Cancelling..." : "Cancel"}
                </button>
              ) : state === "done" ? (
                <button type="button" className="primary action" onClick={newFile}>
                  <RotateCcw size={15} /> New File
                </button>
              ) : (
                <button type="button" className="primary action" disabled={!canStart} onClick={() => void start()}>
                  <Sparkles size={15} /> Start Processing
                </button>
              )}

              {hasRunInfo && (
                <div className="progress-block">
                  <div className="progress-label">
                    <span className="stage-text">{state === "running" && phase === "separation" && stage === "Starting separation..." ? "Separating stems..." : stage}</span>
                    <strong>{Math.round(percent)}%</strong>
                  </div>
                  <div className="progress-track" role="progressbar" aria-label="Processing progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(percent)}>
                    <div style={{ width: `${percent}%` }} />
                  </div>
                  <div className="progress-meta">
                    <span>
                      {state === "running"
                        ? `Elapsed ${formatClock(elapsed / 1000)}${eta !== null ? ` · ETA ${formatClock(eta / 1000)}` : ""}`
                        : state === "done" ? "Completed" : state === "failed" ? "Failed — ready to retry" : stage === "Processing cancelled" ? "Cancelled — ready to retry" : ""}
                    </span>
                    <div className="log-actions">
                      <button type="button" className="text-button" aria-expanded={details} onClick={() => setDetails(!details)}>
                        <ChevronDown size={14} className={details ? "rotate" : ""} /> {details ? "Hide Details" : "Details"}
                      </button>
                      <button type="button" className="text-button" onClick={copyLog}><Copy size={12} /> Copy Log</button>
                    </div>
                  </div>
                  {details && <pre className="log-output" tabIndex={0}>{logs.length ? logs.join("\n") : "No log messages yet."}</pre>}
                </div>
              )}
            </div>

            <div className="output-pane">
              <div className="pane-heading">
                <h2>Output Stems</h2>
                {state === "done" && <span className={`mode-badge ${completedMode}`}>{modeLabel(completedMode)}</span>}
              </div>

              {vocals || guitar ? (
                <>
                  <div className="stems">
                    {vocals && (
                      <StemCard title="Vocals (WAV)" file={vocals} onOpen={openOutput} onSave={file => downloadFiles([file])} />
                    )}
                    {guitar && (
                      <StemCard title="Guitar (WAV)" file={guitar} onOpen={openOutput} onSave={file => downloadFiles([file])} />
                    )}
                  </div>
                  <div className="stems-footer">
                    <button type="button" className="save-all" onClick={() => downloadFiles(files)}>
                      <Download size={15} /> Save All to Downloads
                    </button>
                  </div>
                </>
              ) : (
                <div className={`output-empty${state === "running" ? " working" : ""}`} aria-live="polite">
                  <div className="empty-art" aria-hidden="true">
                    {state === "running" ? <Loader2 size={25} className="spin" /> : (
                      <span className="empty-wave">
                        {[9, 17, 26, 15, 31, 21, 12, 24, 33, 19, 11, 22, 14].map((height, index) => (
                          <i key={index} style={{ height }} />
                        ))}
                      </span>
                    )}
                  </div>
                  <strong>{state === "running" ? "Separating your stems..." : "No stems yet"}</strong>
                  <p>
                    {state === "running"
                      ? "Vocals and guitar previews will appear here as soon as processing finishes."
                      : state === "done"
                        ? "This run finished without previewable stems. Check the output folder or Details."
                        : "Choose a source track and press Start Processing. Your Vocals and Guitar previews will appear here."}
                  </p>
                </div>
              )}
            </div>
          </section>
        ) : (
          <section className="history-pane">
            <div className="history-heading">
              <div>
                <h2>History</h2>
                <p>Completed runs stored locally on this device.</p>
              </div>
              <span className="history-count">{history.length} {history.length === 1 ? "run" : "runs"}</span>
            </div>
            {history.length === 0 ? (
              <div className="output-empty history-empty">
                <div className="empty-art" aria-hidden="true">
                  <AudioLines size={24} />
                </div>
                <strong>No completed runs yet</strong>
                <p>Finished separations will be listed here with quick play, folder, save, and remove actions.</p>
              </div>
            ) : (
              <div className="history-list">
                {history.map(entry => (
                  <HistoryItem
                    key={entry.id}
                    entry={entry}
                    expanded={expandedHistory === entry.id}
                    onToggle={() => setExpandedHistory(current => (current === entry.id ? null : entry.id))}
                    onOpen={openOutput}
                    onSave={items => downloadFiles(items)}
                    onRemove={() => removeHistory(entry.id)}
                  />
                ))}
              </div>
            )}
          </section>
        )}
      </div>

      {modal && settings && (
        <Modal title="Settings" onClose={() => setModal(false)}>
          {error && (
            <div className="banner error" role="alert">
              <AlertTriangle size={17} /><span>{error}</span>
              <button type="button" onClick={() => setError("")}>Dismiss</button>
            </div>
          )}
          <div className="setting-group">
            <label>Appearance</label>
            <Segmented
              label="Appearance"
              value={settings.appearance}
              options={appearances}
              onChange={appearance => persist({ appearance })}
            />
          </div>
          <div className="setting-group">
            <label>Output Folder</label>
            <div className="field-row">
              <input value={settings.output_dir} readOnly aria-label="Output folder" title={settings.output_dir} />
              <button type="button" className="secondary" onClick={() => void browseOutput()}>Browse...</button>
            </div>
          </div>
          <div className="setting-group">
            <label htmlFor="device">Compute Device</label>
            <select
              id="device"
              value={settings.compute_device}
              onChange={event => persist({ compute_device: event.target.value as Settings["compute_device"] })}
            >
              <option value="auto">Auto{hardware ? ` · ${hardware.detected_mode_label}` : ""}</option>
              <option value="cpu">CPU</option>
              <option value="cuda" disabled={!hardware?.has_nvidia_cuda}>NVIDIA CUDA</option>
            </select>
            {hardware && (
              <div className="hardware-detail">
                <HardDrive size={14} />
                <span>
                  {safeText(hardware.cpu_name, "CPU")} · {typeof hardware.ram_gb === "number" && Number.isFinite(hardware.ram_gb) ? hardware.ram_gb.toFixed(1) : "—"} GB RAM · {safeText(hardware.gpu_name, "GPU")}
                </span>
              </div>
            )}
          </div>
          <div className="setting-group switch-list">
            <div>
              <span>Auto-clean Temp Folder</span>
              <Switch label="Auto-clean Temp Folder" checked={settings.auto_clean_work} onChange={auto_clean_work => persist({ auto_clean_work })} />
            </div>
            <div>
              <span>Keep Raw Vocals (pre-DeReverb)</span>
              <Switch label="Keep Raw Vocals (pre-DeReverb)" checked={settings.keep_raw_vocals} onChange={keep_raw_vocals => persist({ keep_raw_vocals })} />
            </div>
            <div>
              <span>Check for Updates on Startup</span>
              <Switch label="Check for Updates on Startup" checked={settings.auto_check_updates !== false} onChange={auto_check_updates => persist({ auto_check_updates })} />
            </div>
          </div>
          <div className="setting-group settings-actions">
            <button type="button" className="secondary" disabled={!!active} onClick={() => void beginSetup(true)}>
              <RotateCcw size={14} /> Repair Environment
            </button>
            <button type="button" className="secondary" onClick={() => void action(() => api.open(undefined, true))}>
              <FolderOpen size={14} /> Open Models Folder
            </button>
            <button type="button" className="secondary" disabled={checkingUpdate || !!active} onClick={() => void checkUpdates(false)}>
              {checkingUpdate ? "Checking..." : "Check for Updates"}
            </button>
          </div>
          <div className="version">StemStudio AI · v{APP_VERSION}</div>
        </Modal>
      )}
    </div>
  );
}
