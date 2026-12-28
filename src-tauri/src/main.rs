#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod process;
mod settings;
mod updater;

use path_clean::PathClean;
use serde::Serialize;
use serde_json::{json, Value};
use settings::Settings;
use std::{
    fs::{self, File, OpenOptions},
    io::{Read, Seek, SeekFrom, Write},
    path::{Path, PathBuf},
    process::Command,
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex, MutexGuard,
    },
    thread,
    time::{Duration, Instant},
};
use tauri::{
    ipc::Channel, AppHandle, DragDropEvent, Manager, RunEvent, State, WebviewWindow, WindowEvent,
};
use uuid::Uuid;

#[derive(Clone, Serialize)]
struct OutputFile {
    kind: String,
    path: String,
    name: String,
}

#[derive(Clone, Serialize)]
struct AudioPreview {
    duration: f64,
    peaks: Vec<f32>,
}

#[derive(Clone, Serialize)]
#[serde(tag = "type", rename_all = "snake_case")]
enum Event {
    Drag {
        state: String,
        paths: Vec<String>,
    },
    Job {
        id: String,
        phase: String,
        stage: String,
        percent: f64,
        elapsed_ms: u64,
        eta_ms: Option<u64>,
    },
    Log {
        id: String,
        stream: String,
        line: String,
    },
    Finished {
        id: String,
        outcome: String,
        files: Vec<OutputFile>,
        error: Option<String>,
    },
}

pub(crate) fn lock_unpoisoned<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(|e| e.into_inner())
}

struct Job {
    id: String,
    cancel: AtomicBool,
    tree: Mutex<Option<process::ProcessTree>>,
}
impl Job {
    fn cancelled(&self) -> bool {
        self.cancel.load(Ordering::SeqCst)
    }
    fn cancel(&self) {
        self.cancel.store(true, Ordering::SeqCst);
        if let Some(tree) = lock_unpoisoned(&self.tree).as_ref() {
            tree.terminate();
        }
    }
}

#[derive(Default)]
struct AppState {
    events: Mutex<Option<Channel<Event>>>,
    active: Mutex<Option<Arc<Job>>>,
    pending_update: Mutex<Option<updater::UpdateInfo>>,
}
impl AppState {
    fn send(&self, event: Event) {
        if let Some(channel) = lock_unpoisoned(&self.events).as_ref() {
            let _ = channel.send(event);
        }
    }
    fn cancel(&self) {
        if let Some(job) = lock_unpoisoned(&self.active).as_ref() {
            job.cancel();
        }
    }
}

fn resource_dir(app: &AppHandle) -> Result<PathBuf, String> {
    #[cfg(debug_assertions)]
    {
        let _ = app;
        PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .map(|p| p.join("backend"))
            .ok_or_else(|| "Could not resolve project resource directory.".into())
    }
    #[cfg(not(debug_assertions))]
    {
        app.path()
            .resource_dir()
            .map(|p| p.join("resources").join("python"))
            .map_err(|e| e.to_string())
    }
}

fn manifest(app: &AppHandle) -> Result<Value, String> {
    let bytes = fs::read(resource_dir(app)?.join("models.json")).map_err(|e| e.to_string())?;
    serde_json::from_slice(&bytes).map_err(|e| e.to_string())
}

fn portable_python_ready() -> bool {
    let directory = settings::runtime_root().join("python");
    [
        "python.exe",
        "python312.dll",
        "python312.zip",
        "python312._pth",
    ]
    .iter()
    .all(|name| directory.join(name).is_file())
}

fn environment_ready(app: &AppHandle) -> bool {
    let root = settings::runtime_root();
    let marker = fs::read(root.join("setup_complete.json"))
        .ok()
        .and_then(|b| serde_json::from_slice::<Value>(&b).ok());
    if marker.as_ref().and_then(|v| v["schema_version"].as_u64()) != Some(1)
        || !portable_python_ready()
        || !root.join("bin/ffmpeg.exe").is_file()
        || !root.join("bin/ffprobe.exe").is_file()
    {
        return false;
    }
    let Ok(manifest) = manifest(app) else {
        return false;
    };
    let Some(models) = manifest["tiers"]["low"]["models"].as_array() else {
        return false;
    };
    models.iter().all(|model| {
        let files = model["required_files"].as_array();
        files.is_some_and(|files| {
            files.iter().all(|name| {
                name.as_str().is_some_and(|name| {
                    fs::metadata(root.join("models").join(name)).is_ok_and(|m| m.len() > 0)
                })
            })
        })
    })
}

fn start_job<F>(app: AppHandle, work: F) -> Result<String, String>
where
    F: FnOnce(&AppHandle, &Arc<Job>) -> Result<Vec<OutputFile>, String> + Send + 'static,
{
    let state = app.state::<AppState>();
    let mut active = lock_unpoisoned(&state.active);
    if active.is_some() {
        return Err("Another task is already running.".into());
    }
    let job = Arc::new(Job {
        id: Uuid::new_v4().to_string(),
        cancel: AtomicBool::new(false),
        tree: Mutex::new(None),
    });
    *active = Some(job.clone());
    let id = job.id.clone();
    drop(active);
    thread::spawn(move || {
        let result = work(&app, &job);
        let state = app.state::<AppState>();
        *lock_unpoisoned(&state.active) = None;
        let (outcome, files, error) = if job.cancelled() {
            if let Ok(files) = result {
                for file in files {
                    let _ = fs::remove_file(file.path);
                }
            }
            ("cancelled", Vec::new(), None)
        } else {
            match result {
                Ok(files) => ("success", files, None),
                Err(error) => ("failed", Vec::new(), Some(error)),
            }
        };
        state.send(Event::Finished {
            id: job.id.clone(),
            outcome: outcome.into(),
            files,
            error,
        });
    });
    Ok(id)
}

fn progress(app: &AppHandle, job: &Job, phase: &str, stage: &str, percent: f64) {
    app.state::<AppState>().send(Event::Job {
        id: job.id.clone(),
        phase: phase.into(),
        stage: stage.into(),
        percent,
        elapsed_ms: 0,
        eta_ms: None,
    });
}

fn provision_python(app: &AppHandle, job: &Job) -> Result<(), String> {
    let root = settings::runtime_root();
    let python_dir = root.join("python");
    if portable_python_ready() {
        return Ok(());
    }
    let manifest = manifest(app)?;
    let url = manifest["runtime"]["python_embed_url"]
        .as_str()
        .ok_or("Python download URL is missing.")?;
    let version = manifest["runtime"]["python_version"]
        .as_str()
        .ok_or("Python version is missing.")?;
    let cache = root.join("cache");
    fs::create_dir_all(&cache).map_err(|e| e.to_string())?;
    let archive_path = cache.join(format!("python-{version}-embed-amd64.zip"));
    progress(app, job, "setup", "Downloading Python 3.12...", 4.0);
    let client = reqwest::blocking::Client::builder()
        .connect_timeout(Duration::from_secs(20))
        .timeout(Duration::from_secs(300))
        .build()
        .map_err(|e| e.to_string())?;
    let mut response = client
        .get(url)
        .send()
        .and_then(|r| r.error_for_status())
        .map_err(|e| e.to_string())?;
    let total = response.content_length().unwrap_or(0);
    let mut output = File::create(&archive_path).map_err(|e| e.to_string())?;
    let mut buffer = [0u8; 64 * 1024];
    let mut downloaded = 0u64;
    let mut last = Instant::now();
    let dl_result = (|| -> Result<(), String> {
        loop {
            if job.cancelled() {
                return Err("Cancelled".into());
            }
            let count = response.read(&mut buffer).map_err(|e| e.to_string())?;
            if count == 0 {
                return Ok(());
            }
            output
                .write_all(&buffer[..count])
                .map_err(|e| e.to_string())?;
            downloaded += count as u64;
            if last.elapsed() >= Duration::from_millis(150) {
                let percent = if total > 0 {
                    4.0 + 9.0 * downloaded as f64 / total as f64
                } else {
                    4.0
                };
                progress(
                    app,
                    job,
                    "setup",
                    "Downloading Python 3.12...",
                    percent.min(13.0),
                );
                last = Instant::now();
            }
        }
    })();
    drop(output);
    if let Err(err) = dl_result {
        let _ = fs::remove_file(&archive_path);
        return Err(err);
    }
    if job.cancelled() {
        let _ = fs::remove_file(&archive_path);
        return Err("Cancelled".into());
    }
    progress(app, job, "setup", "Extracting Python 3.12...", 14.0);
    fs::create_dir_all(&python_dir).map_err(|e| e.to_string())?;
    let file = File::open(&archive_path).map_err(|e| e.to_string())?;
    let extract_res = zip::ZipArchive::new(file)
        .map_err(|e| e.to_string())
        .and_then(|mut archive| archive.extract(&python_dir).map_err(|e| e.to_string()));
    let _ = fs::remove_file(archive_path);
    extract_res?;
    Ok(())
}

fn runtime_command(app: &AppHandle, script: &str) -> Result<Command, String> {
    let dir = resource_dir(app)?;
    let mut cmd = process::python_command(&settings::python(), &dir.join(script));
    cmd.current_dir(dir);
    let bin = settings::runtime_root().join("bin");
    let paths = std::env::var_os("PATH").unwrap_or_default();
    let mut parts = vec![bin];
    parts.extend(std::env::split_paths(&paths));
    if let Ok(path) = std::env::join_paths(parts) {
        cmd.env("PATH", path);
    }
    Ok(cmd)
}

#[tauri::command]
fn subscribe(state: State<'_, AppState>, events: Channel<Event>) {
    *lock_unpoisoned(&state.events) = Some(events);
}

#[tauri::command]
fn get_environment(app: AppHandle) -> Value {
    json!({
        "ready": environment_ready(&app),
        "runtime": settings::runtime_root().to_string_lossy().into_owned(),
    })
}

#[tauri::command]
async fn get_hardware(app: AppHandle) -> Result<Option<Value>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        if !settings::python().is_file() {
            return Ok(None);
        }
        let mut cmd = runtime_command(&app, "runtime_bridge.py")?;
        let output = cmd.arg("hardware").output().map_err(|e| e.to_string())?;
        if !output.status.success() {
            return Ok(None);
        }
        serde_json::from_slice(&output.stdout)
            .map(Some)
            .map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
fn setup_environment(app: AppHandle, repair: bool, dry_run: bool) -> Result<String, String> {
    start_job(app, move |app, job| {
        if dry_run && !portable_python_ready() {
            let manifest = manifest(app)?;
            for line in [
                format!(
                    "Python {} will be provisioned.",
                    manifest["runtime"]["python_version"]
                        .as_str()
                        .unwrap_or("3.12")
                ),
                "FFmpeg and Python packages will be installed.".into(),
                "Low models will be downloaded during setup. High models are deferred.".into(),
                "Dry run complete. No files were downloaded.".into(),
            ] {
                app.state::<AppState>().send(Event::Log {
                    id: job.id.clone(),
                    stream: "stdout".into(),
                    line,
                });
            }
            return Ok(Vec::new());
        }
        if !dry_run {
            provision_python(app, job)?;
        }
        if !settings::python().is_file() {
            return Err("Python is not installed yet.".into());
        }
        let mut cmd = runtime_command(app, "bootstrap.py")?;
        if repair {
            cmd.arg("--repair");
        }
        if dry_run {
            cmd.arg("--dry-run");
        }
        process::run(app, job, cmd, "setup")?;
        Ok(Vec::new())
    })
}

#[tauri::command]
fn get_settings() -> Settings {
    settings::load()
}

#[tauri::command]
fn save_settings(settings: Settings) -> Result<Settings, String> {
    settings::update(settings)
}

const EXTENSIONS: [&str; 7] = ["mp4", "mkv", "mov", "wav", "mp3", "flac", "m4a"];
fn valid_input(path: &Path) -> bool {
    path.is_file()
        && path
            .extension()
            .and_then(|s| s.to_str())
            .is_some_and(|s| EXTENSIONS.contains(&s.to_lowercase().as_str()))
}

#[tauri::command]
async fn pick_media() -> Option<String> {
    rfd::AsyncFileDialog::new()
        .set_title("Choose audio or video")
        .add_filter("Audio and video", &EXTENSIONS)
        .pick_file()
        .await
        .map(|f| f.path().to_string_lossy().into_owned())
}

#[tauri::command]
async fn pick_folder() -> Option<String> {
    rfd::AsyncFileDialog::new()
        .set_title("Choose output folder")
        .pick_folder()
        .await
        .map(|f| f.path().to_string_lossy().into_owned())
}

/// Pure-Rust RIFF WAV header duration fallback when ffprobe is unavailable.
fn wav_duration_fallback(path: &Path) -> Option<f64> {
    let mut file = File::open(path).ok()?;
    let mut header = [0u8; 12];
    file.read_exact(&mut header).ok()?;
    if &header[0..4] != b"RIFF" || &header[8..12] != b"WAVE" {
        return None;
    }
    let mut byte_rate: u32 = 0;
    let mut data_size: u32 = 0;
    let mut chunk_hdr = [0u8; 8];
    while file.read_exact(&mut chunk_hdr).is_ok() {
        let id = &chunk_hdr[0..4];
        let size = u32::from_le_bytes([chunk_hdr[4], chunk_hdr[5], chunk_hdr[6], chunk_hdr[7]]);
        if id == b"fmt " && size >= 12 {
            let mut fmt = [0u8; 12];
            file.read_exact(&mut fmt).ok()?;
            byte_rate = u32::from_le_bytes([fmt[8], fmt[9], fmt[10], fmt[11]]);
            let rem = (size - 12) as i64;
            file.seek(SeekFrom::Current(rem + (size % 2) as i64)).ok()?;
        } else if id == b"data" {
            data_size = size;
            break;
        } else {
            file.seek(SeekFrom::Current(size as i64 + (size % 2) as i64))
                .ok()?;
        }
    }
    if byte_rate > 0 && data_size > 0 {
        Some(data_size as f64 / byte_rate as f64)
    } else {
        None
    }
}

fn ffprobe_duration(path: &Path) -> Option<f64> {
    let portable = settings::runtime_root().join("bin/ffprobe.exe");
    let candidates = if portable.is_file() {
        vec![portable, PathBuf::from("ffprobe.exe")]
    } else {
        vec![PathBuf::from("ffprobe.exe"), PathBuf::from("ffprobe")]
    };
    for bin in candidates {
        let mut cmd = Command::new(&bin);
        process::hidden(&mut cmd);
        let Ok(output) = cmd
            .args([
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-show_entries",
                "stream=duration,sample_rate,channels:format=duration",
                "-of",
                "json",
            ])
            .arg(path)
            .output()
        else {
            continue;
        };
        if !output.status.success() {
            continue;
        }
        let Ok(info) = serde_json::from_slice::<Value>(&output.stdout) else {
            continue;
        };
        let duration = info["streams"]
            .as_array()
            .and_then(|s| s.first())
            .and_then(|s| s["duration"].as_str())
            .or_else(|| info["format"]["duration"].as_str())
            .and_then(|s| s.parse::<f64>().ok())
            .filter(|d| d.is_finite() && *d >= 0.0);
        if duration.is_some() {
            return duration;
        }
    }
    None
}

fn build_media_json(path: &Path, duration: f64, size: u64) -> Value {
    let safe_duration = if duration.is_finite() && duration >= 0.0 {
        duration
    } else {
        0.0
    };
    let name = path
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_default();
    json!({
        "path": path.to_string_lossy().into_owned(),
        "name": name,
        "duration": safe_duration,
        "size": size,
    })
}

#[tauri::command]
async fn probe_media(path: String) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let path = PathBuf::from(&path);
        if !valid_input(&path) {
            return Err("Choose a supported audio or video file.".into());
        }
        let metadata = fs::metadata(&path).map_err(|e| e.to_string())?;
        let duration = ffprobe_duration(&path)
            .or_else(|| {
                let is_wav = path
                    .extension()
                    .and_then(|e| e.to_str())
                    .is_some_and(|e| e.eq_ignore_ascii_case("wav"));
                if is_wav {
                    wav_duration_fallback(&path)
                } else {
                    None
                }
            })
            .unwrap_or(0.0);
        Ok(build_media_json(&path, duration, metadata.len()))
    })
    .await
    .map_err(|e| e.to_string())?
}

fn copy_unique(source: &Path, destination: &Path) -> Result<PathBuf, String> {
    copy_unique_for_job(source, destination, None)
}

fn copy_unique_for_job(
    source: &Path,
    destination: &Path,
    job: Option<&Job>,
) -> Result<PathBuf, String> {
    fs::create_dir_all(destination).map_err(|e| e.to_string())?;
    if source.parent().and_then(|p| p.canonicalize().ok()) == destination.canonicalize().ok() {
        return Ok(source.to_path_buf());
    }
    let stem = source
        .file_stem()
        .ok_or("Invalid output filename.")?
        .to_string_lossy();
    let ext = source.extension().unwrap_or_default().to_string_lossy();
    for index in 0u32.. {
        let name = match (index, ext.is_empty()) {
            (0, true) => stem.to_string(),
            (0, false) => format!("{stem}.{ext}"),
            (_, true) => format!("{stem} ({index})"),
            (_, false) => format!("{stem} ({index}).{ext}"),
        };
        let target = destination.join(name);
        match OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&target)
        {
            Ok(mut out) => {
                let result = (|| -> Result<(), String> {
                    let mut input = File::open(source).map_err(|e| e.to_string())?;
                    let mut buffer = [0u8; 64 * 1024];
                    loop {
                        if job.is_some_and(Job::cancelled) {
                            return Err("Cancelled".into());
                        }
                        let count = input.read(&mut buffer).map_err(|e| e.to_string())?;
                        if count == 0 {
                            return Ok(());
                        }
                        out.write_all(&buffer[..count]).map_err(|e| e.to_string())?;
                    }
                })();
                if let Err(error) = result {
                    drop(out);
                    let _ = fs::remove_file(&target);
                    return Err(error);
                }
                return Ok(target);
            }
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(error) => return Err(error.to_string()),
        }
    }
    unreachable!()
}

fn output_file(kind: &str, path: &Path) -> OutputFile {
    OutputFile {
        kind: kind.into(),
        path: path.to_string_lossy().into_owned(),
        name: path
            .file_name()
            .unwrap_or_default()
            .to_string_lossy()
            .into_owned(),
    }
}

fn append_quality_args(cmd: &mut Command, mode: &str, config: &Settings) {
    if mode == "high" {
        cmd.args([
            "--engine",
            "roformer",
            "--mode",
            "bleedless",
            "--dereverb-engine",
            "roformer",
            "--overlap",
        ])
        .arg(config.roformer_overlap.to_string());
    } else {
        cmd.args([
            "--engine",
            "mdx",
            "--mode",
            "ensemble",
            "--dereverb-engine",
            "vr",
            "--mdx-overlap",
        ])
        .arg(config.mdx_overlap.to_string());
    }
}

#[tauri::command]
fn start_separation(app: AppHandle, path: String, mode: String) -> Result<String, String> {
    let input = PathBuf::from(path);
    if !input.is_absolute() || !valid_input(&input) {
        return Err("Choose a supported audio or video file.".into());
    }
    if !["low", "high"].contains(&mode.as_str()) {
        return Err("Choose Low or High quality.".into());
    }
    if !environment_ready(&app) {
        return Err("Repair the environment before processing.".into());
    }
    let mut config = settings::load();
    config.mode = mode.clone();
    config = settings::update(config)?;
    start_job(app, move |app, job| {
        if mode == "high" {
            let mut cmd = runtime_command(app, "runtime_bridge.py")?;
            cmd.arg("high-models");
            process::run(app, job, cmd, "models")?;
        }
        let job_dir = settings::runtime_root().join("work").join(&job.id);
        let work = job_dir.join("scratch");
        let render = job_dir.join("render");
        fs::create_dir_all(&render).map_err(|e| e.to_string())?;
        let result = (|| {
            let mut cmd = runtime_command(app, "separate_stems.py")?;
            cmd.arg("--input")
                .arg(&input)
                .arg("--output-dir")
                .arg(&render)
                .arg("--work-dir")
                .arg(&work)
                .arg("--model-dir")
                .arg(settings::runtime_root().join("models"))
                .args(["--pre-gain-db", "-1.0", "--stem-label", "guitar"]);
            append_quality_args(&mut cmd, &mode, &config);
            cmd.arg(if config.dry_vocals {
                "--dereverb"
            } else {
                "--no-dereverb"
            });
            cmd.arg(if config.preserve_guitar {
                "--preserve-guitar"
            } else {
                "--no-preserve-guitar"
            });
            if config.keep_raw_vocals {
                cmd.arg("--keep-raw-vocals");
            }
            if config.compute_device == "cpu" {
                cmd.env("CUDA_VISIBLE_DEVICES", "-1");
            }
            let report = process::run(app, job, cmd, "separation")?
                .ok_or("Python did not return a separation report.")?;
            if report["status"] != "ok" {
                return Err("Separation did not complete.".into());
            }
            let output = settings::validate_output(&config.output_dir)?;
            let mut sources = Vec::new();
            for kind in ["vocals", "guitar"] {
                let source = PathBuf::from(
                    report["outputs"][kind]
                        .as_str()
                        .ok_or("Missing output in report.")?,
                );
                if !source.is_file() {
                    return Err(format!("The {kind} output is missing."));
                }
                sources.push((kind.to_string(), source));
            }
            if let Some(extra) = report["outputs"]["extra"].as_array() {
                for entry in extra {
                    if let Some(path) = entry.as_str() {
                        let source = PathBuf::from(path);
                        if source.is_file() {
                            sources.push(("raw".into(), source));
                        }
                    }
                }
            }
            let mut files: Vec<OutputFile> = Vec::new();
            for (kind, source) in sources {
                match copy_unique_for_job(&source, &output, Some(job)) {
                    Ok(path) => files.push(output_file(&kind, &path)),
                    Err(error) => {
                        for file in &files {
                            let _ = fs::remove_file(&file.path);
                        }
                        return Err(error);
                    }
                }
            }
            Ok(files)
        })();
        if cleanup_work_dir(job.cancelled(), config.auto_clean_work, result.is_ok()) {
            let _ = fs::remove_dir_all(&job_dir);
        }
        result
    })
}

fn cleanup_work_dir(cancelled: bool, auto_clean: bool, succeeded: bool) -> bool {
    cancelled || auto_clean || !succeeded
}

#[tauri::command]
fn cancel_job(state: State<'_, AppState>) {
    state.cancel();
}

#[tauri::command]
fn save_to_downloads(paths: Vec<String>) -> Result<Vec<String>, String> {
    paths
        .iter()
        .map(|path| {
            copy_unique(Path::new(path), &settings::downloads())
                .map(|p| p.to_string_lossy().into_owned())
        })
        .collect()
}

fn normalize_windows_path(path: &Path) -> PathBuf {
    let cleaned = if path.is_absolute() {
        path.clean()
    } else {
        std::env::current_dir()
            .map(|cwd| cwd.join(path).clean())
            .unwrap_or_else(|_| path.clean())
    };
    #[cfg(windows)]
    {
        PathBuf::from(cleaned.to_string_lossy().replace('/', "\\"))
    }
    #[cfg(not(windows))]
    {
        cleaned
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
enum OpenTarget {
    SelectFile(PathBuf),
    OpenDir(PathBuf),
}

fn explorer_select_arg(path: &Path) -> String {
    format!("/select,\"{}\"", path.to_string_lossy())
}

/// Resolve what Explorer should open. Existing files are selected in place;
/// missing paths fall back to the nearest existing parent directory and never
/// to Documents or any unrelated shell default.
fn resolve_open_target(path: Option<&str>, models: bool) -> OpenTarget {
    let (target, may_create) = if models {
        (settings::runtime_root().join("models"), true)
    } else if let Some(path) = path {
        (normalize_windows_path(Path::new(path)), false)
    } else {
        let output = PathBuf::from(settings::load().output_dir);
        (normalize_windows_path(&output), true)
    };
    if target.is_file() {
        return OpenTarget::SelectFile(target);
    }
    if target.is_dir() {
        return OpenTarget::OpenDir(target);
    }
    if may_create {
        return OpenTarget::OpenDir(target);
    }
    let mut cursor = target.parent();
    while let Some(dir) = cursor {
        if dir.is_dir() {
            return OpenTarget::OpenDir(dir.to_path_buf());
        }
        cursor = dir.parent();
    }
    OpenTarget::OpenDir(
        target
            .parent()
            .map(Path::to_path_buf)
            .unwrap_or_else(|| target.clone()),
    )
}

#[cfg(windows)]
fn launch_open_target(target: &OpenTarget) -> Result<(), String> {
    use std::os::windows::process::CommandExt;
    match target {
        OpenTarget::SelectFile(file) => {
            let mut cmd = Command::new("explorer.exe");
            cmd.raw_arg(explorer_select_arg(file));
            cmd.spawn().map(|_| ()).map_err(|e| e.to_string())
        }
        OpenTarget::OpenDir(dir) => {
            fs::create_dir_all(dir).map_err(|e| e.to_string())?;
            Command::new("explorer.exe")
                .arg(dir)
                .spawn()
                .map(|_| ())
                .map_err(|e| e.to_string())
        }
    }
}

#[cfg(not(windows))]
fn launch_open_target(target: &OpenTarget) -> Result<(), String> {
    let dir = match target {
        OpenTarget::SelectFile(file) => file.parent().unwrap_or(file),
        OpenTarget::OpenDir(dir) => dir.as_path(),
    };
    fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    Command::new("xdg-open")
        .arg(dir)
        .spawn()
        .map(|_| ())
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn open_folder(path: Option<String>, models: bool) -> Result<(), String> {
    let target = resolve_open_target(path.as_deref(), models);
    launch_open_target(&target)
}

fn read_u16(bytes: &[u8], offset: usize) -> Option<u16> {
    let slice = bytes.get(offset..offset + 2)?;
    Some(u16::from_le_bytes([slice[0], slice[1]]))
}

fn wav_sample_peak(bytes: &[u8], offset: usize, format: u16, bits: u16) -> Option<f32> {
    match (format, bits) {
        (1, 8) => Some(((bytes[offset] as f32) - 128.0) / 128.0),
        (1, 16) => Some(i16::from_le_bytes([bytes[offset], bytes[offset + 1]]) as f32 / 32768.0),
        (1, 24) => {
            let raw =
                i32::from_le_bytes([0, bytes[offset], bytes[offset + 1], bytes[offset + 2]]) >> 8;
            Some(raw as f32 / 8_388_608.0)
        }
        (1, 32) => Some(
            i32::from_le_bytes([
                bytes[offset],
                bytes[offset + 1],
                bytes[offset + 2],
                bytes[offset + 3],
            ]) as f32
                / 2_147_483_648.0,
        ),
        (3, 32) => Some(
            f32::from_le_bytes([
                bytes[offset],
                bytes[offset + 1],
                bytes[offset + 2],
                bytes[offset + 3],
            ])
            .abs(),
        ),
        (3, 64) => Some(
            f64::from_le_bytes([
                bytes[offset],
                bytes[offset + 1],
                bytes[offset + 2],
                bytes[offset + 3],
                bytes[offset + 4],
                bytes[offset + 5],
                bytes[offset + 6],
                bytes[offset + 7],
            ])
            .abs() as f32,
        ),
        _ => None,
    }
}

/// Extract compact peak data from a PCM/float RIFF WAV file for the preview waveform.
fn wav_preview_data(path: &Path, buckets: usize) -> Result<AudioPreview, String> {
    let bytes = fs::read(path).map_err(|e| e.to_string())?;
    if bytes.len() < 12 || &bytes[0..4] != b"RIFF" || &bytes[8..12] != b"WAVE" {
        return Err("Preview requires a RIFF WAV file.".into());
    }
    let mut position = 12usize;
    let mut fmt: Option<(u16, u16, u32, u16, u16)> = None;
    let mut data: Option<(usize, usize)> = None;
    while position + 8 <= bytes.len() {
        let id = &bytes[position..position + 4];
        let size = u32::from_le_bytes([
            bytes[position + 4],
            bytes[position + 5],
            bytes[position + 6],
            bytes[position + 7],
        ]) as usize;
        let body = position + 8;
        let end = body
            .checked_add(size)
            .filter(|end| *end <= bytes.len())
            .ok_or("WAV chunk extends past the end of the file.")?;
        if id == b"fmt " {
            if size < 16 {
                return Err("WAV format chunk is too short.".into());
            }
            let mut format = read_u16(&bytes, body).ok_or("Missing WAV format.")?;
            let channels = read_u16(&bytes, body + 2).ok_or("Missing WAV channels.")?;
            let rate = u32::from_le_bytes([
                bytes[body + 4],
                bytes[body + 5],
                bytes[body + 6],
                bytes[body + 7],
            ]);
            let block_align = read_u16(&bytes, body + 12).ok_or("Missing WAV block alignment.")?;
            let bits = read_u16(&bytes, body + 14).ok_or("Missing WAV bit depth.")?;
            // WAVE_FORMAT_EXTENSIBLE stores the real format tag in its SubFormat GUID.
            if format == 0xFFFE && size >= 40 {
                format = read_u16(&bytes, body + 24).unwrap_or(format);
            }
            fmt = Some((format, channels, rate, bits, block_align));
        } else if id == b"data" {
            data = Some((body, end));
            if fmt.is_some() {
                break;
            }
        }
        position = end + (size & 1);
    }
    let (format, channels, rate, bits, block_align) = fmt.ok_or("WAV format chunk is missing.")?;
    let (data_start, data_end) = data.ok_or("WAV audio data is missing.")?;
    if channels == 0 || channels > 8 || rate == 0 {
        return Err("WAV channel layout is invalid.".into());
    }
    let sample_bytes = (bits / 8) as usize;
    let minimum_align = channels as usize * sample_bytes;
    let frame_bytes = if block_align as usize >= minimum_align {
        block_align as usize
    } else {
        return Err("WAV block alignment is invalid.".into());
    };
    if !matches!((format, bits), (1, 8 | 16 | 24 | 32) | (3, 32 | 64)) {
        return Err("Preview supports PCM and IEEE float WAV files.".into());
    }
    let frames = (data_end - data_start) / frame_bytes;
    if frames == 0 {
        return Err("WAV file contains no audio frames.".into());
    }
    let bucket_count = buckets.clamp(16, 512);
    let mut peaks = vec![0.0f32; bucket_count];
    let mut overall_peak = 0.0f32;
    for frame in 0..frames {
        let bucket = frame * bucket_count / frames;
        let base = data_start + frame * frame_bytes;
        let mut peak = 0.0f32;
        for channel in 0..channels as usize {
            let offset = base + channel * sample_bytes;
            let sample = wav_sample_peak(&bytes, offset, format, bits)
                .ok_or("WAV audio data is truncated.")?
                .abs();
            if sample.is_finite() {
                peak = peak.max(sample);
            }
        }
        if peak > peaks[bucket] {
            peaks[bucket] = peak;
        }
        if peak > overall_peak {
            overall_peak = peak;
        }
    }
    let scale = if overall_peak > 1e-6 {
        1.0 / overall_peak
    } else {
        0.0
    };
    for peak in &mut peaks {
        *peak = ((*peak * scale).clamp(0.0, 1.0) * 1000.0).round() / 1000.0;
    }
    Ok(AudioPreview {
        duration: frames as f64 / rate as f64,
        peaks,
    })
}

#[tauri::command]
fn prepare_audio_preview(app: AppHandle, path: String) -> Result<AudioPreview, String> {
    let raw = PathBuf::from(&path);
    if !raw.is_absolute() {
        return Err("Preview path must be absolute.".into());
    }
    let target = normalize_windows_path(&raw);
    let is_wav = target
        .extension()
        .and_then(|ext| ext.to_str())
        .is_some_and(|ext| ext.eq_ignore_ascii_case("wav"));
    if !is_wav || !target.is_file() {
        return Err("Preview is only available for existing WAV files.".into());
    }
    let preview = wav_preview_data(&target, 56)?;
    app.asset_protocol_scope()
        .allow_file(&target)
        .map_err(|e| format!("Could not authorize preview playback: {e}"))?;
    Ok(preview)
}

#[tauri::command]
async fn check_for_updates(app: AppHandle) -> Result<Option<updater::UpdateSummary>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let current = env!("CARGO_PKG_VERSION");
        match updater::check_for_update(current)? {
            Some(info) => {
                let summary = updater::UpdateSummary::from(&info);
                *lock_unpoisoned(&app.state::<AppState>().pending_update) = Some(info);
                Ok(Some(summary))
            }
            None => {
                *lock_unpoisoned(&app.state::<AppState>().pending_update) = None;
                Ok(None)
            }
        }
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
fn install_update(app: AppHandle) -> Result<String, String> {
    let pending = lock_unpoisoned(&app.state::<AppState>().pending_update)
        .clone()
        .ok_or("No verified update is currently available. Check for updates first.")?;
    start_job(app, move |app, job| {
        let installer =
            updater::download_and_verify_installer(&pending, &|| job.cancelled(), |pct, stage| {
                progress(app, job, "update", stage, pct)
            })?;
        updater::launch_silent_installer(&installer)?;
        Ok(Vec::new())
    })
}

#[tauri::command]
fn copy_log(text: String) -> Result<(), String> {
    let mut clipboard = arboard::Clipboard::new().map_err(|e| e.to_string())?;
    clipboard.set_text(text).map_err(|e| e.to_string())
}

#[tauri::command]
fn window_action(window: WebviewWindow, action: String) -> Result<(), String> {
    let result = match action.as_str() {
        "minimize" => window.minimize(),
        "maximize" => {
            if window.is_maximized().unwrap_or(false) {
                window.unmaximize()
            } else {
                window.maximize()
            }
        }
        "close" => window.close(),
        "drag" => window.start_dragging(),
        _ => return Err("Unknown window action.".into()),
    };
    result.map_err(|e| e.to_string())
}

fn main() {
    let app = tauri::Builder::default()
        .manage(AppState::default())
        .on_window_event(|window, event| {
            let state = window.state::<AppState>();
            if let WindowEvent::CloseRequested { .. } = event {
                state.cancel();
            }
            if let WindowEvent::DragDrop(event) = event {
                let (status, paths) = match event {
                    DragDropEvent::Enter { .. } => ("enter", Vec::new()),
                    DragDropEvent::Leave => ("leave", Vec::new()),
                    DragDropEvent::Drop { paths, .. } => (
                        "drop",
                        paths
                            .iter()
                            .map(|p| p.to_string_lossy().into_owned())
                            .collect(),
                    ),
                    _ => return,
                };
                state.send(Event::Drag {
                    state: status.into(),
                    paths,
                });
            }
        })
        .invoke_handler(tauri::generate_handler![
            subscribe,
            get_environment,
            get_hardware,
            setup_environment,
            get_settings,
            save_settings,
            pick_media,
            pick_folder,
            probe_media,
            start_separation,
            cancel_job,
            save_to_downloads,
            open_folder,
            prepare_audio_preview,
            copy_log,
            window_action,
            check_for_updates,
            install_update
        ])
        .build(tauri::generate_context!())
        .expect("Could not initialize StemStudio AI");
    app.run(|app, event| {
        if let RunEvent::ExitRequested { .. } = event {
            app.state::<AppState>().cancel();
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn quality_modes_use_existing_python_arguments() {
        let config = Settings::default();
        for (mode, expected) in [
            (
                "low",
                vec![
                    "--engine",
                    "mdx",
                    "--mode",
                    "ensemble",
                    "--dereverb-engine",
                    "vr",
                    "--mdx-overlap",
                    "0.25",
                ],
            ),
            (
                "high",
                vec![
                    "--engine",
                    "roformer",
                    "--mode",
                    "bleedless",
                    "--dereverb-engine",
                    "roformer",
                    "--overlap",
                    "8",
                ],
            ),
        ] {
            let mut cmd = Command::new("python");
            append_quality_args(&mut cmd, mode, &config);
            let actual: Vec<_> = cmd
                .get_args()
                .map(|s| s.to_string_lossy().into_owned())
                .collect();
            assert_eq!(actual, expected);
        }
    }
    #[test]
    fn collision_safe_copy() {
        let root = std::env::temp_dir().join(format!("stemstudio-test-{}", Uuid::new_v4()));
        let source = root.join("source").join("song_vocals.wav");
        fs::create_dir_all(source.parent().unwrap()).unwrap();
        fs::write(&source, b"sample").unwrap();
        let output = root.join("output");
        let first = copy_unique(&source, &output).unwrap();
        let second = copy_unique(&source, &output).unwrap();
        assert_ne!(first, second);
        assert_eq!(second.file_name().unwrap(), "song_vocals (1).wav");
        assert_eq!(fs::read(first).unwrap(), b"sample");
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn probe_media_json_serializes_name_and_path_as_strings() {
        let path = PathBuf::from(r"C:\Users\test\document_6143293273399108669.wav");
        let val = build_media_json(&path, 12.5, 27_918_380);
        assert!(
            val["name"].is_string(),
            "name must be a JSON string, got: {val}"
        );
        assert!(
            val["path"].is_string(),
            "path must be a JSON string, got: {val}"
        );
        assert_eq!(
            val["name"].as_str(),
            Some("document_6143293273399108669.wav")
        );
        assert_eq!(val["duration"].as_f64(), Some(12.5));
        assert_eq!(val["size"].as_u64(), Some(27_918_380));
        // NaN duration must sanitize to 0.0
        assert_eq!(
            build_media_json(&path, f64::NAN, 10)["duration"].as_f64(),
            Some(0.0)
        );
    }
    #[test]
    fn wav_header_fallback_reads_duration() {
        let dir = std::env::temp_dir().join(format!("stemstudio-wav-{}", Uuid::new_v4()));
        fs::create_dir_all(&dir).unwrap();
        let wav = dir.join("tone.wav");
        let sr: u32 = 44100;
        let channels: u16 = 2;
        let bits: u16 = 16;
        let byte_rate: u32 = sr * channels as u32 * (bits / 8) as u32;
        let block_align: u16 = channels * (bits / 8);
        let data_len: u32 = byte_rate * 2; // 2 seconds
        let mut bytes = Vec::new();
        bytes.extend_from_slice(b"RIFF");
        bytes.extend_from_slice(&(36 + data_len).to_le_bytes());
        bytes.extend_from_slice(b"WAVEfmt ");
        bytes.extend_from_slice(&16u32.to_le_bytes());
        bytes.extend_from_slice(&1u16.to_le_bytes());
        bytes.extend_from_slice(&channels.to_le_bytes());
        bytes.extend_from_slice(&sr.to_le_bytes());
        bytes.extend_from_slice(&byte_rate.to_le_bytes());
        bytes.extend_from_slice(&block_align.to_le_bytes());
        bytes.extend_from_slice(&bits.to_le_bytes());
        bytes.extend_from_slice(b"data");
        bytes.extend_from_slice(&data_len.to_le_bytes());
        bytes.extend(vec![0u8; 64]);
        fs::write(&wav, bytes).unwrap();
        let dur = wav_duration_fallback(&wav).unwrap();
        assert!((dur - 2.0).abs() < 0.01, "expected ~2.0s, got {dur}");
        let _ = fs::remove_dir_all(dir);
    }
    #[test]
    fn normalize_windows_path_converts_slashes() {
        let p = normalize_windows_path(Path::new("C:/Users/test/sub/../song.wav"));
        let s = p.to_string_lossy();
        assert!(!s.contains(".."));
        #[cfg(windows)]
        assert!(!s.contains('/'));
    }

    fn write_test_wav(path: &Path, samples: &[i16], rate: u32) {
        let channels: u16 = 2;
        let bits: u16 = 16;
        let byte_rate = rate * channels as u32 * (bits / 8) as u32;
        let block_align = channels * (bits / 8);
        let data_len = (samples.len() * channels as usize * (bits / 8) as usize) as u32;
        let mut bytes = Vec::new();
        bytes.extend_from_slice(b"RIFF");
        bytes.extend_from_slice(&(36 + data_len).to_le_bytes());
        bytes.extend_from_slice(b"WAVEfmt ");
        bytes.extend_from_slice(&16u32.to_le_bytes());
        bytes.extend_from_slice(&1u16.to_le_bytes());
        bytes.extend_from_slice(&channels.to_le_bytes());
        bytes.extend_from_slice(&rate.to_le_bytes());
        bytes.extend_from_slice(&byte_rate.to_le_bytes());
        bytes.extend_from_slice(&block_align.to_le_bytes());
        bytes.extend_from_slice(&bits.to_le_bytes());
        bytes.extend_from_slice(b"data");
        bytes.extend_from_slice(&data_len.to_le_bytes());
        for sample in samples {
            bytes.extend_from_slice(&sample.to_le_bytes());
            bytes.extend_from_slice(&sample.to_le_bytes());
        }
        fs::write(path, bytes).unwrap();
    }

    #[test]
    fn explorer_select_argument_quotes_the_exact_wav_path() {
        let file = Path::new(r"C:\Users\Test User\Downloads\StemStudioAI\song_vocals.wav");
        assert_eq!(
            explorer_select_arg(file),
            r#"/select,"C:\Users\Test User\Downloads\StemStudioAI\song_vocals.wav""#
        );
    }

    #[test]
    fn open_target_selects_wav_and_falls_back_to_parent() {
        let root = std::env::temp_dir().join(format!("stemstudio-open-{}", Uuid::new_v4()));
        let nested = root.join("StemStudioAI");
        fs::create_dir_all(&nested).unwrap();
        let wav = nested.join("song_vocals.wav");
        fs::write(&wav, b"wav").unwrap();

        let existing = resolve_open_target(Some(&wav.to_string_lossy()), false);
        assert_eq!(
            existing,
            OpenTarget::SelectFile(normalize_windows_path(&wav))
        );

        let missing = nested.join("missing.wav");
        let fallback = resolve_open_target(Some(&missing.to_string_lossy()), false);
        assert_eq!(
            fallback,
            OpenTarget::OpenDir(normalize_windows_path(&nested))
        );
        assert!(!format!("{fallback:?}").to_lowercase().contains("documents"));

        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn wav_preview_data_extracts_duration_and_normalized_peaks() {
        let dir = std::env::temp_dir().join(format!("stemstudio-preview-{}", Uuid::new_v4()));
        fs::create_dir_all(&dir).unwrap();
        let wav = dir.join("stem.wav");
        let mut samples = Vec::new();
        for i in 0..8000 {
            let amp = ((i as f32) / 8000.0 * std::f32::consts::PI).sin();
            samples.push((amp * 16000.0) as i16);
        }
        write_test_wav(&wav, &samples, 8000);
        let preview = wav_preview_data(&wav, 56).unwrap();
        assert!((preview.duration - 1.0).abs() < 0.01);
        assert_eq!(preview.peaks.len(), 56);
        let max = preview.peaks.iter().copied().fold(0.0f32, f32::max);
        assert!(
            (max - 1.0).abs() < 0.01,
            "expected normalized peak, got {max}"
        );
        assert!(preview.peaks.iter().any(|p| *p < 0.2));
        assert!(preview.peaks.iter().all(|p| (0.0..=1.0).contains(p)));
        let _ = fs::remove_dir_all(dir);
    }

    #[test]
    fn cancelled_or_failed_jobs_always_clean_work_dirs() {
        assert!(cleanup_work_dir(true, false, true));
        assert!(cleanup_work_dir(false, false, false));
        assert!(cleanup_work_dir(false, true, true));
        assert!(!cleanup_work_dir(false, false, true));
    }
}
