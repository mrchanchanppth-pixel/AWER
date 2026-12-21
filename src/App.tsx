import { useEffect, useRef, useState } from "react";
import {
  AudioLines, Check, ChevronDown, Copy, FileAudio, FolderOpen, HardDrive,
  Maximize2, Minus, RotateCcw, Settings as SettingsIcon, Upload, X, AlertTriangle,
} from "lucide-react";
import { api, formatDuration, formatSize, type AppEvent, type Hardware, type Media, type OutputFile, type Quality, type Settings } from "./bridge";
import { appearances, Logo, Modal, Segmented, Switch } from "./components";

type Screen = "setup" | "main";
type JobKind = "setup" | "separation" | null;
type JobState = "empty" | "ready" | "running" | "done" | "cancelled" | "failed";
const qualities: { value: Quality; label: string }[] = [{ value: "low", label: "Low" }, { value: "high", label: "High" }];
const message = (error: unknown) => typeof error === "string" ? error : error instanceof Error ? error.message : "Something went wrong.";

export function App() {
  const [screen, setScreen] = useState<Screen>("setup");
  const [settings, setSettings] = useState<Settings | null>(null);
  const settingsRef = useRef<Settings | null>(null);
  const saves = useRef<Promise<void>>(Promise.resolve());
  const [hardware, setHardware] = useState<Hardware | null>(null);
  const [modal, setModal] = useState(false);
  const [media, setMedia] = useState<Media | null>(null);
  const [state, setState] = useState<JobState>("empty");
  const [active, setActive] = useState<JobKind>(null);
  const activeRef = useRef<JobKind>(null);
  const [phase, setPhase] = useState<"setup" | "models" | "separation">("setup");
  const [stage, setStage] = useState("Preparing setup...");
  const [percent, setPercent] = useState(0);
  const [eta, setEta] = useState<number | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const started = useRef(0);
  const [logs, setLogs] = useState<string[]>([]);
  const pendingLogs = useRef<string[]>([]);
  const frame = useRef<number | null>(null);
  const [details, setDetails] = useState(false);
  const [files, setFiles] = useState<OutputFile[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [dragging, setDragging] = useState(false);
  const [setupFailed, setSetupFailed] = useState(false);
  const selection = useRef(0);
  const handler = useRef<(event: AppEvent) => void>(() => {});
  const selectFileRef = useRef<(path: string) => void>(() => {});

  function markActive(kind: JobKind) {
    activeRef.current = kind;
    setActive(kind);
    if (kind) started.current = Date.now();
  }
  function resetProgress() {
    setPercent(0); setEta(null); setElapsed(0); setLogs([]); pendingLogs.current = [];
    setDetails(false); setError(""); setNotice("");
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
    try { setHardware(await api.hardware()); } catch { setHardware(null); }
  }
  async function beginSetup(repair = false) {
    if (activeRef.current) return;
    setModal(false); setScreen("setup"); setSetupFailed(false);
    resetProgress(); setPhase("setup"); setStage(repair ? "Repairing environment..." : "Preparing setup...");
    markActive("setup");
    try { await api.setup(repair); }
    catch (e) { markActive(null); setSetupFailed(true); setError(message(e)); }
  }
  async function finishSetup() {
    try {
      const env = await api.environment();
      if (!env.ready) throw new Error("Setup did not finish. Please retry or repair the environment.");
      setScreen("main"); setState("empty"); setMedia(null); setFiles([]);
      setError(""); setSetupFailed(false); resetProgress();
      void refreshHardware();
    } catch (e) { setSetupFailed(true); setError(message(e)); }
  }
  handler.current = event => {
    if (event.type === "drag") {
      setDragging(event.state === "enter");
      if (event.state === "drop" && event.paths[0] && !activeRef.current) selectFileRef.current(event.paths[0]);
    } else if (event.type === "log") {
      appendLog(event.line);
    } else if (event.type === "job") {
      setPhase(event.phase); setStage(event.stage); setPercent(event.percent);
      setEta(event.eta_ms);
    } else if (event.type === "finished") {
      const kind = activeRef.current;
      markActive(null);
      if (kind === "setup") {
        if (event.outcome === "success") void finishSetup();
        else { setSetupFailed(true); setError(event.error ?? "Setup was cancelled."); }
      } else if (kind === "separation") {
        if (event.outcome === "success") {
          setState("done"); setFiles(event.files); setPercent(100); setStage("Processing complete");
        } else if (event.outcome === "cancelled") {
          setState("cancelled"); setStage("Processing cancelled"); setPercent(0);
        } else {
          setState("failed"); setStage("Processing failed"); setError(event.error ?? "Processing failed.");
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
        settingsRef.current = config; setSettings(config);
        if (environment.ready) { setScreen("main"); void refreshHardware(); }
        else void beginSetup();
      } catch (e) { if (!disposed) { setSetupFailed(true); setError(message(e)); } }
    })();
    return () => { disposed = true; if (frame.current !== null) cancelAnimationFrame(frame.current); };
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
        ? (mediaQuery.matches ? "dark" : "light") : preference;
    };
    apply(); mediaQuery.addEventListener("change", apply);
    return () => mediaQuery.removeEventListener("change", apply);
  }, [settings?.appearance]);

  function persist(changes: Partial<Settings>) {
    if (!settingsRef.current) return;
    const next = { ...settingsRef.current, ...changes };
    settingsRef.current = next; setSettings(next);
    saves.current = saves.current.then(async () => {
      try {
        const saved = await api.saveSettings(next);
        if (settingsRef.current === next) { settingsRef.current = saved; setSettings(saved); }
      } catch (e) {
        setError(message(e));
        if (settingsRef.current === next) {
          try { const saved = await api.settings(); settingsRef.current = saved; setSettings(saved); } catch { /* retain current view */ }
        }
      }
    });
  }
  async function selectFile(path: string) {
    if (activeRef.current || screen !== "main") return;
    const request = ++selection.current;
    setError("");
    try {
      const info = await api.probe(path);
      if (request !== selection.current || activeRef.current) return;
      resetProgress(); setMedia(info); setFiles([]); setState("ready");
    } catch (e) { if (request === selection.current) setError(message(e)); }
  }
  selectFileRef.current = path => { void selectFile(path); };
  async function browseMedia() {
    try { const path = await api.pickMedia(); if (path) await selectFile(path); }
    catch (e) { setError(message(e)); }
  }
  function newFile() {
    ++selection.current; setMedia(null); setFiles([]); setState("empty"); resetProgress();
  }
  async function start() {
    if (!media || !settingsRef.current || activeRef.current) return;
    const mode = settingsRef.current.mode;
    resetProgress(); setState("running"); setPhase(mode === "high" ? "models" : "separation");
    setStage(mode === "high" ? "Checking High models..." : "Starting separation...");
    markActive("separation");
    try { await saves.current; await api.start(media.path, mode); }
    catch (e) { markActive(null); setState("failed"); setError(message(e)); }
  }
  async function cancel() {
    setStage("Cancelling...");
    try { await api.cancel(); } catch (e) { setError(message(e)); }
  }
  async function action(operation: () => Promise<unknown>, success?: string) {
    try { await operation(); if (success) setNotice(success); }
    catch (e) { setError(message(e)); }
  }
  async function browseOutput() {
    try { const folder = await api.pickFolder(); if (folder) persist({ output_dir: folder }); }
    catch (e) { setError(message(e)); }
  }
  function copyLog() { void action(() => api.copy(logs.join("\n")), "Log copied."); }
  const logPanel = <div className="log-panel">
    <div className="log-heading">
      <button className="text-button" aria-expanded={details} onClick={() => setDetails(!details)}>
        <ChevronDown size={16} className={details ? "rotate" : ""} /> {details ? "Hide Details" : "Show Details"}
      </button>
      {details && <button className="small-button" onClick={copyLog}><Copy size={14} /> Copy Log</button>}
    </div>
    {details && <pre className="log-output" tabIndex={0}>{logs.length ? logs.join("\n") : "No log messages yet."}</pre>}
  </div>;
  const windowAction = (actionName: "minimize" | "maximize" | "close" | "drag") => {
    void api.window(actionName).catch(() => {});
  };
  const highRam = settings?.mode === "high" && hardware && hardware.ram_gb > 0 && hardware.ram_gb < 7.5;
  const downloadFiles = (items: OutputFile[]) => void action(
    () => api.downloads(items.map(file => file.path)), "Saved to Downloads.",
  );

  return <div className="app-shell">
    <div className="titlebar" onMouseDown={event => {
      if (event.button === 0 && !(event.target as HTMLElement).closest("button")) windowAction("drag");
    }} onDoubleClick={event => {
      if (!(event.target as HTMLElement).closest("button")) windowAction("maximize");
    }}>
      <div className="title-brand"><Logo size={20} /><span>StemStudio AI</span></div>
      <div className="window-actions">
        <button aria-label="Minimize window" onClick={() => windowAction("minimize")}><Minus size={17} /></button>
        <button aria-label="Maximize or restore window" onClick={() => windowAction("maximize")}><Maximize2 size={15} /></button>
        {!modal && <button className="window-close" aria-label="Close window" onClick={() => windowAction("close")}><X size={18} /></button>}
      </div>
    </div>
    <header className="app-header">
      <div className="header-brand"><Logo size={34} /><span>StemStudio AI</span></div>
      <button className="icon-button gear" aria-label="Settings" disabled={!settings} onClick={() => { setNotice(""); setModal(true); }}>
        <SettingsIcon size={21} />
      </button>
    </header>

    <main className="content">
      {error && !modal && <div className="banner error" role="alert"><AlertTriangle size={18} /><span>{error}</span>
        <button aria-label="Dismiss error" onClick={() => setError("")}><X size={16} /></button></div>}
      {notice && <div className="banner success" role="status"><Check size={17} /><span>{notice}</span>
        <button aria-label="Dismiss notification" onClick={() => setNotice("")}><X size={16} /></button></div>}

      {screen === "setup" ? <section className="setup-screen">
        <Logo size={64} />
        <h1>Set up StemStudio AI</h1>
        <p className="subtitle">Prepare your local audio separation environment.</p>
        <ol className="guide">
          <li><span>1</span><div>Automatic one-time setup<small>About 340 MB of Low models, plus runtime packages.</small></div></li>
          <li><span>2</span><div>High quality when you need it<small>RoFormer models download only when selected, about 3.15 GB.</small></div></li>
          <li><span>3</span><div>Your WAV files stay safe<small>Finished stems are saved to Downloads by default.</small></div></li>
        </ol>
        <div className="progress-block" aria-live="polite">
          <div className="progress-label"><span>{setupFailed ? "Setup needs attention" : stage}</span><strong>{Math.round(percent)}%</strong></div>
          <div className="progress-track"><div style={{ width: `${percent}%` }} /></div>
        </div>
        {setupFailed && <div className="button-row">
          <button className="primary" onClick={() => void beginSetup(false)}><RotateCcw size={16} /> Retry</button>
          <button className="secondary" onClick={() => void beginSetup(true)}>Repair</button>
        </div>}
        {logPanel}
      </section> : <section className="main-screen">
        <div className="intro"><h1>Vocal &amp; Guitar Stem Separator</h1>
          <p className="subtitle">Isolate vocals and guitar tracks using AI.</p></div>

        <div className={`drop-zone ${dragging ? "dragging" : ""} ${media ? "loaded" : ""}`}>
          {media ? <>
            <div className="file-icon"><FileAudio size={24} /></div>
            <div className="file-info"><strong title={media.name}>{media.name}</strong>
              <small>{media.name.split(".").at(-1)?.toUpperCase()} · {formatDuration(media.duration)} · {formatSize(media.size)}</small></div>
            {state === "ready" && <button className="small-button" onClick={newFile}>Remove</button>}
          </> : <button className="drop-prompt" onClick={() => void browseMedia()}>
            <span className="file-icon"><AudioLines size={26} /></span>
            <span><strong>Drop an audio or video file</strong><small>or click to browse</small></span>
            <Upload size={18} className="drop-upload" />
          </button>}
        </div>

        <div className="quality-block">
          <label>Processing Quality</label>
          <Segmented label="Processing quality" value={settings?.mode ?? "low"} options={qualities}
            disabled={state === "running" || state === "done" || state === "cancelled" || state === "failed"}
            onChange={mode => persist({ mode })} />
          <p className="hint">{settings?.mode === "high" ? "RoFormer separation with higher resource use." : "MDX separation optimized for everyday use."}</p>
        </div>
        {highRam && <div className="banner warning"><AlertTriangle size={18} /><span>High quality works best with at least 7.5 GB of RAM.</span></div>}

        {state === "running" ? <button className="primary action" onClick={() => void cancel()}>Cancel</button>
          : state === "done" || state === "cancelled" || state === "failed"
            ? <button className="primary action" onClick={newFile}>New File</button>
            : <button className="primary action" disabled={state !== "ready"} onClick={() => void start()}>Start Processing</button>}

        {(state === "running" || state === "done" || state === "cancelled" || state === "failed") && <div className="progress-block">
          <div className="progress-label"><span>{state === "running" && phase === "separation" ? "Separating stems..." : stage}</span>
            <strong>{Math.round(percent)}%</strong></div>
          <div className="progress-track"><div style={{ width: `${percent}%` }} /></div>
          {state === "running" && <div className="time-row"><span>Elapsed {formatDuration(elapsed / 1000)}</span>
            <span>{eta !== null ? `ETA ${formatDuration(eta / 1000)}` : ""}</span></div>}
          {state === "running" && <p className="hint">{stage}</p>}
        </div>}

        {files.length > 0 && <div className="results">
          {files.map(file => <div className="result-row" key={file.path}>
            <FileAudio size={19} className="muted shrink-0" />
            <span className="result-name" title={file.name}>{file.name}</span>
            <div className="result-actions">
              <button className="small-button" onClick={() => void action(() => api.open(file.path))}><FolderOpen size={14} /> Open Folder</button>
              <button className="small-button" onClick={() => downloadFiles([file])}>Save to Downloads</button>
            </div>
          </div>)}
          {files.length > 1 && <div className="result-footer"><button className="text-button" onClick={() => downloadFiles(files)}>Save All to Downloads</button></div>}
        </div>}
        {state !== "empty" && logPanel}
      </section>}
    </main>

    {modal && settings && <Modal title="Settings" onClose={() => setModal(false)}>
      {error && <div className="banner error" role="alert"><AlertTriangle size={18} /><span>{error}</span>
        <button onClick={() => setError("")}>Dismiss</button></div>}
      <div className="setting-group"><label>Appearance</label>
        <Segmented label="Appearance" value={settings.appearance} options={appearances} onChange={appearance => persist({ appearance })} />
      </div>
      <div className="setting-group"><label>Output Folder</label>
        <div className="field-row"><input value={settings.output_dir} readOnly aria-label="Output folder" title={settings.output_dir} />
          <button className="secondary" onClick={() => void browseOutput()}>Browse...</button></div>
      </div>
      <div className="setting-group"><label htmlFor="device">Compute Device</label>
        <select id="device" value={settings.compute_device} onChange={event => persist({ compute_device: event.target.value as Settings["compute_device"] })}>
          <option value="auto">Auto{hardware ? ` · ${hardware.detected_mode_label}` : ""}</option>
          <option value="cpu">CPU</option>
          <option value="cuda" disabled={!hardware?.has_nvidia_cuda}>NVIDIA CUDA</option>
        </select>
        {hardware && <div className="hardware-detail"><HardDrive size={15} />
          <span>{hardware.cpu_name} · {hardware.ram_gb.toFixed(1)} GB RAM · {hardware.gpu_name}</span></div>}
      </div>
      <div className="setting-group switch-list">
        <div><span>Auto-clean Temp Folder</span><Switch label="Auto-clean Temp Folder" checked={settings.auto_clean_work}
          onChange={auto_clean_work => persist({ auto_clean_work })} /></div>
        <div><span>Keep Raw Vocals (pre-DeReverb)</span><Switch label="Keep Raw Vocals (pre-DeReverb)" checked={settings.keep_raw_vocals}
          onChange={keep_raw_vocals => persist({ keep_raw_vocals })} /></div>
      </div>
      <div className="setting-group settings-actions">
        <button className="secondary" disabled={!!active} onClick={() => void beginSetup(true)}><RotateCcw size={15} /> Repair Environment</button>
        <button className="secondary" onClick={() => void action(() => api.open(undefined, true))}><FolderOpen size={15} /> Open Models Folder</button>
      </div>
      <div className="version">StemStudio AI · v2.0.0</div>
    </Modal>}
  </div>;
}
