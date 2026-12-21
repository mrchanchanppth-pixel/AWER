#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod process;
mod settings;

use serde::Serialize;
use serde_json::{json, Value};
use settings::Settings;
use std::{
    fs::{self, File, OpenOptions},
    io::{Read, Write},
    path::{Path, PathBuf},
    process::Command,
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex,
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
        if let Some(tree) = self.tree.lock().unwrap().as_ref() {
            tree.terminate();
        }
    }
}

#[derive(Default)]
struct AppState {
    events: Mutex<Option<Channel<Event>>>,
    active: Mutex<Option<Arc<Job>>>,
}
impl AppState {
    fn send(&self, event: Event) {
        if let Some(channel) = self.events.lock().unwrap().as_ref() {
            let _ = channel.send(event);
        }
    }
    fn cancel(&self) {
        if let Some(job) = self.active.lock().unwrap().as_ref() {
            job.cancel();
        }
    }
}

fn resource_dir(app: &AppHandle) -> Result<PathBuf, String> {
    #[cfg(debug_assertions)]
    {
        let _ = app;
        Ok(PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .to_path_buf())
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
    let mut active = state.active.lock().unwrap();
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
        *state.active.lock().unwrap() = None;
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
    let mut response = reqwest::blocking::get(url)
        .and_then(|r| r.error_for_status())
        .map_err(|e| e.to_string())?;
    let total = response.content_length().unwrap_or(0);
    let mut output = File::create(&archive_path).map_err(|e| e.to_string())?;
    let mut buffer = [0u8; 64 * 1024];
    let mut downloaded = 0u64;
    let mut last = Instant::now();
    loop {
        if job.cancelled() {
            return Err("Cancelled".into());
        }
        let count = response.read(&mut buffer).map_err(|e| e.to_string())?;
        if count == 0 {
            break;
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
    drop(output);
    progress(app, job, "setup", "Extracting Python 3.12...", 14.0);
    fs::create_dir_all(&python_dir).map_err(|e| e.to_string())?;
    let file = File::open(&archive_path).map_err(|e| e.to_string())?;
    zip::ZipArchive::new(file)
        .map_err(|e| e.to_string())?
        .extract(&python_dir)
        .map_err(|e| e.to_string())?;
    let _ = fs::remove_file(archive_path);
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
    *state.events.lock().unwrap() = Some(events);
}

#[tauri::command]
fn get_environment(app: AppHandle) -> Value {
    json!({ "ready": environment_ready(&app), "runtime": settings::runtime_root() })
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

#[tauri::command]
async fn probe_media(path: String) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let path = PathBuf::from(path);
        if !valid_input(&path) {
            return Err("Choose a supported audio or video file.".into());
        }
        let mut cmd = Command::new(settings::runtime_root().join("bin/ffprobe.exe"));
        process::hidden(&mut cmd);
        let output = cmd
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
            .arg(&path)
            .output()
            .map_err(|e| e.to_string())?;
        if !output.status.success() {
            return Err("This file could not be read.".into());
        }
        let info: Value = serde_json::from_slice(&output.stdout).map_err(|e| e.to_string())?;
        let stream = info["streams"]
            .as_array()
            .and_then(|s| s.first())
            .ok_or("No audio stream was found in this file.")?;
        let duration = stream["duration"]
            .as_str()
            .or_else(|| info["format"]["duration"].as_str())
            .and_then(|s| s.parse::<f64>().ok())
            .unwrap_or(0.0);
        let metadata = fs::metadata(&path).map_err(|e| e.to_string())?;
        Ok(json!({
            "path": path, "name": path.file_name().unwrap_or_default(),
            "duration": duration, "size": metadata.len(),
        }))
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
        let name = if index == 0 {
            format!("{stem}.{ext}")
        } else {
            format!("{stem} ({index}).{ext}")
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

#[tauri::command]
fn open_folder(path: Option<String>, models: bool) -> Result<(), String> {
    let target = if models {
        settings::runtime_root().join("models")
    } else {
        path.map(PathBuf::from).unwrap_or_else(settings::downloads)
    };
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
            window_action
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
}
