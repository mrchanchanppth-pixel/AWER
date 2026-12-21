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
            .map(Path::to_path_buf)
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
        if config.auto_clean_work {
            let _ = fs::remove_dir_all(job_dir);
        }
        result
    })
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

#[tauri::command]
fn open_folder(path: Option<String>, models: bool) -> Result<(), String> {
    let raw_target = if models {
        settings::runtime_root().join("models")
    } else {
        path.map(PathBuf::from).unwrap_or_else(settings::downloads)
    };
    let target = normalize_windows_path(&raw_target);
    if target.is_file() {
        Command::new("explorer.exe")
            .arg(format!("/select,{}", target.to_string_lossy()))
            .spawn()
            .map_err(|e| e.to_string())?;
    } else {
        fs::create_dir_all(&target).map_err(|e| e.to_string())?;
        Command::new("explorer.exe")
            .arg(target)
            .spawn()
            .map_err(|e| e.to_string())?;
    }
    Ok(())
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
                    "4",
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
}
