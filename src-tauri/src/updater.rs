use base64::{engine::general_purpose::STANDARD as BASE64, Engine as _};
use ed25519_dalek::{Signature, Verifier, VerifyingKey};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::{
    fs::{self, File},
    io::{Read, Write},
    path::{Path, PathBuf},
    process::Command,
    time::{Duration, Instant},
};

pub const GITHUB_OWNER: &str = "mrchanchanppth-pixel";
pub const GITHUB_REPO: &str = "AWER";
pub const ED25519_PUBLIC_KEY_B64: &str = "v98dOuzkkwYUoa4fFhnejKn65yWaQTEzGU7bGwzf53I=";
const USER_AGENT: &str = "StemStudioAI-Updater/2.0";

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct UpdateInfo {
    pub version: String,
    pub url: String,
    pub sha256: String,
    pub notes: String,
}

#[derive(Clone, Debug, Serialize)]
pub struct UpdateSummary {
    pub version: String,
    pub notes: String,
}

impl From<&UpdateInfo> for UpdateSummary {
    fn from(info: &UpdateInfo) -> Self {
        Self {
            version: info.version.clone(),
            notes: info.notes.clone(),
        }
    }
}

pub fn latest_release_api_url() -> String {
    format!("https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest")
}

pub fn parse_semver(version: &str) -> (u64, u64, u64) {
    let cleaned = version.trim().trim_start_matches(['v', 'V']);
    let mut parts = cleaned
        .split(|c: char| !c.is_ascii_digit())
        .filter(|s| !s.is_empty())
        .filter_map(|s| s.parse::<u64>().ok());
    (
        parts.next().unwrap_or(0),
        parts.next().unwrap_or(0),
        parts.next().unwrap_or(0),
    )
}

pub fn is_newer_version(candidate: &str, current: &str) -> bool {
    parse_semver(candidate) > parse_semver(current)
}

pub fn load_verifying_key(pub_b64: &str) -> Result<VerifyingKey, String> {
    let raw = BASE64
        .decode(pub_b64.trim())
        .map_err(|_| "Embedded Ed25519 public key could not be decoded.".to_string())?;
    let bytes: [u8; 32] = raw
        .try_into()
        .map_err(|_| "Embedded Ed25519 public key has invalid length.".to_string())?;
    VerifyingKey::from_bytes(&bytes)
        .map_err(|_| "Embedded Ed25519 public key is invalid.".to_string())
}

pub fn verify_manifest_signature(
    manifest_bytes: &[u8],
    signature_raw_or_b64: &[u8],
    pub_b64: &str,
) -> Result<(), String> {
    if signature_raw_or_b64.is_empty() {
        return Err("Update signature file (latest.json.sig) is empty or missing.".into());
    }
    let decoded;
    let sig_slice = if signature_raw_or_b64.len() == 64 {
        signature_raw_or_b64
    } else {
        let text = std::str::from_utf8(signature_raw_or_b64)
            .map_err(|_| "Update signature is malformed.".to_string())?
            .trim();
        decoded = BASE64
            .decode(text)
            .map_err(|_| "Update signature is malformed.".to_string())?;
        &decoded
    };
    let sig_bytes: [u8; 64] = sig_slice
        .try_into()
        .map_err(|_| "Update signature length is invalid.".to_string())?;
    let signature = Signature::from_bytes(&sig_bytes);
    let key = load_verifying_key(pub_b64)?;
    key.verify(manifest_bytes, &signature)
        .map_err(|_| "Update rejected: Ed25519 signature verification failed.".to_string())
}

pub fn compute_sha256_hex(path: &Path) -> Result<String, String> {
    let mut file = File::open(path).map_err(|e| e.to_string())?;
    let mut hasher = Sha256::new();
    let mut buffer = [0u8; 64 * 1024];
    loop {
        let count = file.read(&mut buffer).map_err(|e| e.to_string())?;
        if count == 0 {
            break;
        }
        hasher.update(&buffer[..count]);
    }
    let digest = hasher.finalize();
    let mut out = String::with_capacity(64);
    for byte in digest {
        out.push_str(&format!("{byte:02x}"));
    }
    Ok(out)
}

pub fn verify_file_sha256(path: &Path, expected_hex: &str) -> Result<(), String> {
    let expected = expected_hex.trim().to_ascii_lowercase();
    if expected.len() != 64 || !expected.chars().all(|c| c.is_ascii_hexdigit()) {
        return Err("Update manifest contains an invalid SHA-256 checksum.".into());
    }
    let actual = compute_sha256_hex(path)?;
    if actual != expected {
        return Err(format!(
            "Update rejected: SHA-256 mismatch (expected {}..., got {}...).",
            &expected[..12],
            &actual[..12]
        ));
    }
    Ok(())
}

fn http_client(read_timeout_secs: u64) -> Result<reqwest::blocking::Client, String> {
    reqwest::blocking::Client::builder()
        .user_agent(USER_AGENT)
        .connect_timeout(Duration::from_secs(15))
        .timeout(Duration::from_secs(read_timeout_secs))
        .build()
        .map_err(|e| e.to_string())
}

pub fn check_for_update(current_version: &str) -> Result<Option<UpdateInfo>, String> {
    let client = http_client(20)?;
    let release_bytes = client
        .get(latest_release_api_url())
        .header("Accept", "application/vnd.github+json")
        .send()
        .and_then(|r| r.error_for_status())
        .map_err(|e| format!("Could not reach GitHub Releases: {e}"))?
        .bytes()
        .map_err(|e| format!("Could not read GitHub Releases response: {e}"))?;
    let release: Value = serde_json::from_slice(&release_bytes)
        .map_err(|e| format!("Invalid GitHub Releases response: {e}"))?;

    let tag_name = release["tag_name"].as_str().unwrap_or("").trim();
    if tag_name.is_empty() || !is_newer_version(tag_name, current_version) {
        return Ok(None);
    }

    let assets = release["assets"]
        .as_array()
        .ok_or("Release is missing update assets.")?;
    let find_asset = |name: &str| {
        assets.iter().find_map(|asset| {
            (asset["name"].as_str() == Some(name))
                .then(|| asset["browser_download_url"].as_str().map(str::to_string))
                .flatten()
        })
    };
    let manifest_url = find_asset("latest.json")
        .ok_or("Release is missing required signed manifest (latest.json).")?;
    let sig_url = find_asset("latest.json.sig")
        .ok_or("Release is missing required detached signature (latest.json.sig).")?;

    let manifest_bytes = client
        .get(&manifest_url)
        .send()
        .and_then(|r| r.error_for_status())
        .map_err(|e| format!("Could not download latest.json: {e}"))?
        .bytes()
        .map_err(|e| e.to_string())?;
    let sig_bytes = client
        .get(&sig_url)
        .send()
        .and_then(|r| r.error_for_status())
        .map_err(|e| format!("Could not download latest.json.sig: {e}"))?
        .bytes()
        .map_err(|e| e.to_string())?;

    verify_manifest_signature(&manifest_bytes, &sig_bytes, ED25519_PUBLIC_KEY_B64)?;

    let parsed: Value = serde_json::from_slice(&manifest_bytes)
        .map_err(|e| format!("Verified latest.json is invalid JSON: {e}"))?;
    let version = parsed["version"].as_str().unwrap_or("").trim().to_string();
    let url = parsed["url"].as_str().unwrap_or("").trim().to_string();
    let sha256 = parsed["sha256"]
        .as_str()
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();
    let notes = parsed["notes"].as_str().unwrap_or("").trim().to_string();

    if version.is_empty() || url.is_empty() || sha256.is_empty() {
        return Err("Verified latest.json is missing required fields (version/url/sha256).".into());
    }
    if !url.to_ascii_lowercase().starts_with("https://") {
        return Err("Update download URL must use HTTPS.".into());
    }
    if !is_newer_version(&version, current_version) {
        return Ok(None);
    }
    Ok(Some(UpdateInfo {
        version,
        url,
        sha256,
        notes,
    }))
}

pub fn download_and_verify_installer<F>(
    update: &UpdateInfo,
    cancelled: &dyn Fn() -> bool,
    mut on_progress: F,
) -> Result<PathBuf, String>
where
    F: FnMut(f64, &str),
{
    let target_dir = std::env::temp_dir().join("StemStudioAI-Update");
    fs::create_dir_all(&target_dir).map_err(|e| e.to_string())?;
    let dest = target_dir.join("StemStudioAI-Setup.exe");
    let part = target_dir.join("StemStudioAI-Setup.exe.part");
    let _ = fs::remove_file(&part);

    let client = http_client(300)?;
    let mut response = client
        .get(&update.url)
        .send()
        .and_then(|r| r.error_for_status())
        .map_err(|e| format!("Could not download update installer: {e}"))?;
    let total = response.content_length().unwrap_or(0);
    let mut out = File::create(&part).map_err(|e| e.to_string())?;
    let mut buffer = [0u8; 64 * 1024];
    let mut downloaded = 0u64;
    let mut last = Instant::now();

    let copy_result = (|| -> Result<(), String> {
        loop {
            if cancelled() {
                return Err("Cancelled".into());
            }
            let count = response.read(&mut buffer).map_err(|e| e.to_string())?;
            if count == 0 {
                return Ok(());
            }
            out.write_all(&buffer[..count]).map_err(|e| e.to_string())?;
            downloaded += count as u64;
            if last.elapsed() >= Duration::from_millis(120) {
                let pct = if total > 0 {
                    (downloaded as f64 / total as f64) * 95.0
                } else {
                    10.0
                };
                on_progress(pct.min(95.0), "Downloading verified update...");
                last = Instant::now();
            }
        }
    })();

    drop(out);
    if let Err(err) = copy_result {
        let _ = fs::remove_file(&part);
        return Err(err);
    }

    on_progress(97.0, "Verifying SHA-256 checksum...");
    if let Err(err) = verify_file_sha256(&part, &update.sha256) {
        let _ = fs::remove_file(&part);
        return Err(err);
    }
    fs::rename(&part, &dest).map_err(|e| {
        let _ = fs::remove_file(&part);
        e.to_string()
    })?;
    on_progress(100.0, "Launching installer...");
    Ok(dest)
}

pub fn launch_silent_installer(installer_path: &Path) -> Result<(), String> {
    if !installer_path.is_file() {
        return Err("Downloaded installer is missing.".into());
    }
    let mut cmd = Command::new(installer_path);
    cmd.args(["/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"]);
    crate::process::hidden(&mut cmd);
    cmd.spawn()
        .map(|_| ())
        .map_err(|e| format!("Could not launch installer: {e}"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use ed25519_dalek::{Signer, SigningKey};

    #[test]
    fn semver_comparison_works() {
        assert!(is_newer_version("v2.0.1", "2.0.0"));
        assert!(is_newer_version("2.1.0", "2.0.9"));
        assert!(is_newer_version("v10.0.0", "9.9.9"));
        assert!(!is_newer_version("2.0.0", "2.0.0"));
        assert!(!is_newer_version("1.9.9", "2.0.0"));
    }

    #[test]
    fn ed25519_verify_and_tamper_rejection() {
        let signing_key = SigningKey::from_bytes(&[7u8; 32]);
        let pub_b64 = BASE64.encode(signing_key.verifying_key().to_bytes());
        let manifest = br#"{"version":"2.1.0","url":"https://example.com/app.exe","sha256":"abc"}"#;
        let sig = signing_key.sign(manifest);
        let sig_b64 = BASE64.encode(sig.to_bytes());

        assert!(verify_manifest_signature(manifest, &sig.to_bytes(), &pub_b64).is_ok());
        assert!(verify_manifest_signature(manifest, sig_b64.as_bytes(), &pub_b64).is_ok());

        // Tampered payload must fail
        let tampered =
            br#"{"version":"2.1.0","url":"https://evil.example/app.exe","sha256":"abc"}"#;
        assert!(verify_manifest_signature(tampered, sig_b64.as_bytes(), &pub_b64).is_err());

        // Empty or wrong signature must fail
        assert!(verify_manifest_signature(manifest, b"", &pub_b64).is_err());
        assert!(
            verify_manifest_signature(manifest, BASE64.encode([9u8; 64]).as_bytes(), &pub_b64)
                .is_err()
        );
    }

    #[test]
    fn sha256_verification_works() {
        let dir = std::env::temp_dir().join(format!("stemstudio-sha-{}", uuid::Uuid::new_v4()));
        fs::create_dir_all(&dir).unwrap();
        let file = dir.join("test.bin");
        fs::write(&file, b"StemStudio AI").unwrap();
        let good = compute_sha256_hex(&file).unwrap();
        assert_eq!(good.len(), 64);
        assert!(verify_file_sha256(&file, &good).is_ok());
        assert!(verify_file_sha256(&file, &"0".repeat(64)).is_err());
        assert!(verify_file_sha256(&file, "not-a-hash").is_err());
        let _ = fs::remove_dir_all(dir);
    }

    #[test]
    fn embedded_public_key_is_valid() {
        assert!(load_verifying_key(ED25519_PUBLIC_KEY_B64).is_ok());
    }
}
