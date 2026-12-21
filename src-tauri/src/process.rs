use crate::{AppHandle, AppState, Event, Job};
use regex::Regex;
use serde_json::Value;
use std::{
    io::Read,
    path::Path,
    process::{Child, Command, Stdio},
    sync::{mpsc, Arc, OnceLock},
    thread,
    time::Instant,
};
use tauri::Manager;

pub fn hidden(command: &mut Command) -> &mut Command {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000);
    }
    command
}

#[cfg(windows)]
pub struct ProcessTree(usize);

#[cfg(windows)]
impl ProcessTree {
    pub fn attach(child: &Child) -> Result<Self, String> {
        use std::{
            mem::size_of,
            os::windows::io::AsRawHandle,
            ptr::{null, null_mut},
        };
        use windows_sys::Win32::{
            Foundation::CloseHandle,
            System::JobObjects::{
                AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
                SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
                JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
            },
        };
        unsafe {
            let handle = CreateJobObjectW(null(), null());
            if handle == null_mut() {
                return Err(std::io::Error::last_os_error().to_string());
            }
            let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            let configured = SetInformationJobObject(
                handle,
                JobObjectExtendedLimitInformation,
                &info as *const _ as *const _,
                size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
            );
            if configured == 0 || AssignProcessToJobObject(handle, child.as_raw_handle() as _) == 0
            {
                let error = std::io::Error::last_os_error().to_string();
                CloseHandle(handle);
                return Err(error);
            }
            Ok(Self(handle as usize))
        }
    }
    pub fn terminate(&self) {
        unsafe {
            windows_sys::Win32::System::JobObjects::TerminateJobObject(self.0 as _, 1);
        }
    }
}

#[cfg(windows)]
impl Drop for ProcessTree {
    fn drop(&mut self) {
        unsafe {
            windows_sys::Win32::Foundation::CloseHandle(self.0 as _);
        }
    }
}

#[cfg(not(windows))]
pub struct ProcessTree(u32);
#[cfg(not(windows))]
impl ProcessTree {
    pub fn attach(child: &Child) -> Result<Self, String> {
        Ok(Self(child.id()))
    }
    pub fn terminate(&self) {
        let _ = Command::new("kill")
            .args(["-TERM", &self.0.to_string()])
            .status();
    }
}

pub fn python_command(python: &Path, script: &Path) -> Command {
    let mut cmd = Command::new(python);
    // Embedded Python's ._pth can omit the script directory.
    cmd.args([
        "-u", "-c",
        "import os,runpy,sys; p=sys.argv.pop(1); sys.path.insert(0,os.path.dirname(p)); runpy.run_path(p,run_name='__main__')",
    ]).arg(script);
    cmd.env("PYTHONUTF8", "1").env("PYTHONIOENCODING", "utf-8");
    hidden(&mut cmd);
    cmd
}

fn read_stream(mut stream: impl Read, stderr: bool, tx: mpsc::Sender<(bool, String)>) {
    let mut buffer = [0u8; 4096];
    let mut line = Vec::new();
    loop {
        match stream.read(&mut buffer) {
            Ok(0) | Err(_) => break,
            Ok(n) => {
                for &byte in &buffer[..n] {
                    if byte == b'\n' || byte == b'\r' {
                        if !line.is_empty() {
                            let _ = tx.send((stderr, String::from_utf8_lossy(&line).into_owned()));
                            line.clear();
                        }
                    } else if line.len() < 65536 {
                        line.push(byte);
                    }
                }
            }
        }
    }
    if !line.is_empty() {
        let _ = tx.send((stderr, String::from_utf8_lossy(&line).into_owned()));
    }
}

fn parse_progress(line: &str) -> Option<(f64, String)> {
    static PROGRESS: OnceLock<Regex> = OnceLock::new();
    static SETUP: OnceLock<Regex> = OnceLock::new();
    let progress =
        PROGRESS.get_or_init(|| Regex::new(r"^\[PROGRESS\]\s*(\d{1,3})%\s*(.*)").unwrap());
    let setup = SETUP.get_or_init(|| {
        Regex::new(r"^\[\s*(\w+)\]\s+(running|done|error)\s+([\d.]+)%\s*(.*)").unwrap()
    });
    if let Some(c) = progress.captures(line) {
        Some((
            c[1].parse::<f64>().ok()?.clamp(0.0, 100.0),
            c[2].to_string(),
        ))
    } else if let Some(c) = setup.captures(line) {
        Some((
            c[3].parse::<f64>().ok()?.clamp(0.0, 100.0),
            c[4].to_string(),
        ))
    } else {
        None
    }
}

pub fn run(
    app: &AppHandle,
    job: &Arc<Job>,
    mut command: Command,
    phase: &str,
) -> Result<Option<Value>, String> {
    if job.cancelled() {
        return Err("Cancelled".into());
    }
    command
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .stdin(Stdio::null());
    hidden(&mut command);
    let mut child = command
        .spawn()
        .map_err(|e| format!("Could not start Python: {e}"))?;
    let tree = match ProcessTree::attach(&child) {
        Ok(tree) => tree,
        Err(error) => {
            let _ = child.kill();
            let _ = child.wait();
            return Err(format!("Could not start the process group: {error}"));
        }
    };
    {
        let mut current = crate::lock_unpoisoned(&job.tree);
        if job.cancelled() {
            tree.terminate();
        }
        *current = Some(tree);
    }
    let (tx, rx) = mpsc::channel();
    let stdout = child
        .stdout
        .take()
        .ok_or("Could not capture Python stdout.")?;
    let stderr = child
        .stderr
        .take()
        .ok_or("Could not capture Python stderr.")?;
    let tx_out = tx.clone();
    thread::spawn(move || read_stream(stdout, false, tx_out));
    thread::spawn(move || read_stream(stderr, true, tx));

    let started = Instant::now();
    let mut percent = 0.0_f64;
    let mut report: Option<String> = None;
    for (stderr, line) in rx {
        app.state::<AppState>().send(Event::Log {
            id: job.id.clone(),
            stream: if stderr { "stderr" } else { "stdout" }.into(),
            line: line.clone(),
        });
        if !stderr && line == "{" {
            report = Some(String::from("{\n"));
        } else if let Some(json) = report.as_mut() {
            if !stderr && json.len() < 1_048_576 {
                json.push_str(&line);
                json.push('\n');
            }
        }
        if let Some((value, stage)) = parse_progress(&line) {
            percent = percent.max(value.clamp(0.0, 100.0));
            let elapsed = started.elapsed().as_millis() as u64;
            let eta = if phase == "separation" && percent >= 10.0 && percent < 100.0 {
                Some((elapsed as f64 * (100.0 - percent) / percent) as u64)
            } else {
                None
            };
            app.state::<AppState>().send(Event::Job {
                id: job.id.clone(),
                phase: phase.into(),
                stage,
                percent,
                elapsed_ms: elapsed,
                eta_ms: eta,
            });
        }
    }
    let status = child.wait().map_err(|e| e.to_string())?;
    crate::lock_unpoisoned(&job.tree).take();
    if job.cancelled() {
        return Err("Cancelled".into());
    }
    if !status.success() {
        return Err(format!(
            "Python exited with code {}. See the log for details.",
            status
        ));
    }
    Ok(report.and_then(|text| serde_json::from_str(&text).ok()))
}

#[cfg(test)]
mod tests {
    use super::parse_progress;
    #[test]
    fn parses_separation_and_setup_progress() {
        assert_eq!(
            parse_progress("[PROGRESS] 22% Separating stems..."),
            Some((22.0, "Separating stems...".into()))
        );
        assert_eq!(
            parse_progress("[models] running 42.5% Downloading"),
            Some((42.5, "Downloading".into()))
        );
        assert_eq!(
            parse_progress("[PROGRESS] 999% Done"),
            Some((100.0, "Done".into()))
        );
        assert_eq!(parse_progress("unstructured log"), None);
        assert_eq!(parse_progress("[models] running ...%"), None);
    }
}
