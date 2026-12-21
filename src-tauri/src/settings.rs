use path_clean::PathClean;
use serde::{Deserialize, Serialize};
use std::{
    env, fs,
    path::{Path, PathBuf},
};
use uuid::Uuid;

pub fn runtime_root() -> PathBuf {
    PathBuf::from(env::var_os("LOCALAPPDATA").unwrap_or_default()).join("StemStudioAI")
}
pub fn downloads() -> PathBuf {
    PathBuf::from(env::var_os("USERPROFILE").unwrap_or_default())
        .join("Downloads")
        .join("StemStudioAI")
}
pub fn python() -> PathBuf {
    runtime_root().join("python").join("python.exe")
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default)]
pub struct Settings {
    pub appearance: String,
    pub output_dir: String,
    pub compute_device: String,
    pub auto_clean_work: bool,
    pub keep_raw_vocals: bool,
    pub mode: String,
    pub preserve_guitar: bool,
    pub dry_vocals: bool,
    pub mdx_overlap: f64,
    pub roformer_overlap: u32,
    pub auto_check_updates: bool,
}
impl Default for Settings {
    fn default() -> Self {
        Self {
            appearance: "dark".into(),
            output_dir: downloads().to_string_lossy().into_owned(),
            compute_device: "auto".into(),
            auto_clean_work: true,
            keep_raw_vocals: false,
            mode: "low".into(),
            preserve_guitar: true,
            dry_vocals: true,
            mdx_overlap: 0.25,
            roformer_overlap: 4,
            auto_check_updates: true,
        }
    }
}

fn within(path: &Path, parent: &Path) -> bool {
    let path = PathBuf::from(path.to_string_lossy().to_lowercase());
    let parent = PathBuf::from(parent.to_string_lossy().to_lowercase());
    path.starts_with(parent)
}

pub fn validate_output(value: &str) -> Result<PathBuf, String> {
    let expanded = value
        .trim()
        .replace(
            "%LOCALAPPDATA%",
            &env::var("LOCALAPPDATA").unwrap_or_default(),
        )
        .replace(
            "%USERPROFILE%",
            &env::var("USERPROFILE").unwrap_or_default(),
        );
    let path = PathBuf::from(expanded);
    if !path.is_absolute() {
        return Err("Choose an absolute output folder.".into());
    }
    let path = path.clean();
    let install = env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(Path::to_path_buf));
    if within(&path, &runtime_root().clean()) || install.as_ref().is_some_and(|p| within(&path, p))
    {
        return Err("Choose a folder outside the application and managed runtime folders.".into());
    }
    Ok(path)
}

fn sanitize(mut settings: Settings) -> Settings {
    if !["dark", "system", "light"].contains(&settings.appearance.as_str()) {
        settings.appearance = "dark".into();
    }
    if !["low", "high"].contains(&settings.mode.as_str()) {
        settings.mode = "low".into();
    }
    if !["auto", "cpu", "cuda"].contains(&settings.compute_device.as_str()) {
        settings.compute_device = "auto".into();
    }
    settings.output_dir = validate_output(&settings.output_dir)
        .unwrap_or_else(|_| downloads())
        .to_string_lossy()
        .into_owned();
    if !(0.01..1.0).contains(&settings.mdx_overlap) || !settings.mdx_overlap.is_finite() {
        settings.mdx_overlap = 0.25;
    }
    settings.roformer_overlap = settings.roformer_overlap.clamp(1, 16);
    settings
}

pub fn load() -> Settings {
    let file = runtime_root().join("settings.json");
    let exe = env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(Path::to_path_buf));
    let mut candidates = vec![file.clone()];
    if let Some(dir) = exe {
        candidates.push(dir.join("_internal").join("settings.json"));
        candidates.push(dir.join("settings.json"));
    }
    for candidate in candidates {
        if let Ok(bytes) = fs::read(&candidate) {
            if let Ok(settings) = serde_json::from_slice::<Settings>(&bytes) {
                let settings = sanitize(settings);
                if candidate != file {
                    let _ = save(&settings);
                }
                return settings;
            }
        }
    }
    Settings::default()
}

pub fn save(settings: &Settings) -> Result<(), String> {
    let root = runtime_root();
    fs::create_dir_all(&root).map_err(|e| e.to_string())?;
    let temp = root.join(format!("settings-{}.tmp", Uuid::new_v4()));
    let bytes = serde_json::to_vec_pretty(settings).map_err(|e| e.to_string())?;
    fs::write(&temp, bytes).map_err(|e| e.to_string())?;
    fs::rename(&temp, root.join("settings.json")).map_err(|e| e.to_string())
}

pub fn update(settings: Settings) -> Result<Settings, String> {
    validate_output(&settings.output_dir)?;
    let settings = sanitize(settings);
    save(&settings)?;
    Ok(settings)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn legacy_modes_and_relative_output_are_migrated() {
        let settings = sanitize(Settings {
            mode: "fast".into(),
            output_dir: "./output".into(),
            ..Default::default()
        });
        assert_eq!(settings.mode, "low");
        assert_eq!(PathBuf::from(settings.output_dir), downloads());
    }
}
