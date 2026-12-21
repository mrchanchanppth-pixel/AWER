"""Ed25519 + SHA-256 verified auto-updater for StemStudio AI.

Security guarantees:
- Only the Ed25519 PUBLIC key is embedded here (never any private key or GitHub token).
- Every update manifest (`latest.json`) is verified against its detached Ed25519
  signature (`latest.json.sig`) BEFORE downloading the installer.
- Every downloaded installer (`StemStudioAI-Setup.exe`) is verified against the
  SHA-256 hash inside the verified `latest.json` BEFORE executing silently.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from theme import read_app_version

GITHUB_OWNER = "mrchanchanppth-pixel"
GITHUB_REPO = "AWER"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"

# Base64-encoded raw 32-byte Ed25519 PUBLIC key (safe to embed in source / .exe)
ED25519_PUBLIC_KEY_B64 = "v98dOuzkkwYUoa4fFhnejKn65yWaQTEzGU7bGwzf53I="

_USER_AGENT = "StemStudioAI-Updater/1.0"
_CHUNK_SIZE = 256 * 1024
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class UpdateSecurityError(RuntimeError):
    """Raised when signature or SHA-256 verification fails."""


@dataclass(frozen=True)
class UpdateInfo:
    """Verified release metadata ready for download & installation."""

    version: str
    url: str
    sha256: str
    notes: str
    manifest_bytes: bytes
    signature_bytes: bytes


def parse_semver(version: str) -> tuple[int, int, int]:
    """Parse version string like 'v1.2.3' or '1.2.3' into a 3-tuple of ints."""
    cleaned = (version or "").strip().lstrip("vV")
    nums = re.findall(r"\d+", cleaned)
    if not nums:
        return (0, 0, 0)
    parts = [int(n) for n in nums[:3]]
    while len(parts) < 3:
        parts.append(0)
    return (parts[0], parts[1], parts[2])


def is_newer_version(candidate: str, current: Optional[str] = None) -> bool:
    cur = current if current is not None else read_app_version()
    return parse_semver(candidate) > parse_semver(cur)


def load_public_key(pub_b64: str = ED25519_PUBLIC_KEY_B64) -> Ed25519PublicKey:
    raw = base64.b64decode(pub_b64.strip())
    if len(raw) != 32:
        raise UpdateSecurityError("Embedded Ed25519 public key has invalid length.")
    return Ed25519PublicKey.from_public_bytes(raw)


def verify_manifest_signature(
    manifest_bytes: bytes,
    signature_raw_or_b64: bytes,
    pub_b64: str = ED25519_PUBLIC_KEY_B64,
) -> None:
    """Verify Ed25519 signature over raw `latest.json` bytes.

    Accepts either raw 64-byte signature or Base64-encoded signature text.
    Raises UpdateSecurityError immediately on any mismatch.
    """
    if not signature_raw_or_b64:
        raise UpdateSecurityError("Update signature file (latest.json.sig) is empty or missing.")

    sig_bytes = signature_raw_or_b64
    if len(sig_bytes) != 64:
        try:
            sig_bytes = base64.b64decode(signature_raw_or_b64.strip())
        except Exception as exc:
            raise UpdateSecurityError("Update signature is malformed.") from exc
    if len(sig_bytes) != 64:
        raise UpdateSecurityError("Update signature length is invalid.")

    pub_key = load_public_key(pub_b64)
    try:
        pub_key.verify(sig_bytes, manifest_bytes)
    except InvalidSignature as exc:
        raise UpdateSecurityError(
            "Update rejected: Ed25519 signature verification failed."
        ) from exc


def compute_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def verify_file_sha256(file_path: Path, expected_sha256: str) -> None:
    expected = (expected_sha256 or "").strip().lower()
    if len(expected) != 64 or not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise UpdateSecurityError("Update manifest contains invalid SHA-256 checksum.")
    actual = compute_sha256(file_path)
    if actual != expected:
        raise UpdateSecurityError(
            f"Update rejected: SHA-256 mismatch (expected {expected[:12]}…, got {actual[:12]}…)."
        )


def _http_get_bytes(url: str, timeout: float = 15.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def check_for_update(
    *,
    current_version: Optional[str] = None,
    api_url: str = LATEST_RELEASE_API,
    pub_b64: str = ED25519_PUBLIC_KEY_B64,
    timeout: float = 15.0,
) -> Optional[UpdateInfo]:
    """Query GitHub latest release, verify Ed25519 manifest signature, return UpdateInfo if newer.

    Returns None when already up to date.
    Raises UpdateSecurityError if signature/manifest is missing or invalid.
    """
    cur_ver = current_version or read_app_version()
    release_data = json.loads(_http_get_bytes(api_url, timeout=timeout).decode("utf-8"))
    tag_name = str(release_data.get("tag_name") or "").strip()
    if not tag_name or not is_newer_version(tag_name, cur_ver):
        return None

    assets = {str(a.get("name") or ""): str(a.get("browser_download_url") or "") for a in (release_data.get("assets") or [])}
    manifest_url = assets.get("latest.json")
    sig_url = assets.get("latest.json.sig")
    if not manifest_url or not sig_url:
        raise UpdateSecurityError(
            "Release is missing required signed update files (latest.json / latest.json.sig)."
        )

    manifest_bytes = _http_get_bytes(manifest_url, timeout=timeout)
    sig_bytes = _http_get_bytes(sig_url, timeout=timeout)
    verify_manifest_signature(manifest_bytes, sig_bytes, pub_b64=pub_b64)

    manifest = json.loads(manifest_bytes.decode("utf-8"))
    version = str(manifest.get("version") or "").strip()
    url = str(manifest.get("url") or "").strip()
    sha256 = str(manifest.get("sha256") or "").strip().lower()
    notes = str(manifest.get("notes") or "").strip()

    if not version or not url or not sha256:
        raise UpdateSecurityError("Verified latest.json is missing required fields (version/url/sha256).")
    if not url.lower().startswith("https://"):
        raise UpdateSecurityError("Update download URL must use HTTPS.")
    if not is_newer_version(version, cur_ver):
        return None

    return UpdateInfo(
        version=version,
        url=url,
        sha256=sha256,
        notes=notes,
        manifest_bytes=manifest_bytes,
        signature_bytes=sig_bytes,
    )


def download_and_verify_installer(
    update: UpdateInfo,
    *,
    dest_dir: Optional[Path] = None,
    on_progress: Optional[Callable[[int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    timeout: float = 30.0,
) -> Path:
    """Download StemStudioAI-Setup.exe and verify its SHA-256 against the signed manifest."""
    target_dir = dest_dir or Path(tempfile.gettempdir()) / "StemStudioAI-Update"
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = target_dir / "StemStudioAI-Setup.exe"
    part = dest.with_name(dest.name + ".part")

    req = urllib.request.Request(update.url, headers={"User-Agent": _USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            cl = resp.headers.get("Content-Length")
            total = int(cl) if cl and cl.isdigit() else 0
            downloaded = 0
            with open(part, "wb") as fh:
                while True:
                    if cancel_event and cancel_event.is_set():
                        raise RuntimeError("Update download cancelled.")
                    chunk = resp.read(_CHUNK_SIZE)
                    if not chunk:
                        break
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if on_progress:
                        on_progress(downloaded, max(total, downloaded))

        verify_file_sha256(part, update.sha256)
        os.replace(part, dest)
        return dest
    except Exception:
        part.unlink(missing_ok=True)
        raise


def launch_silent_installer(installer_path: Path) -> None:
    """Launch Inno Setup installer silently, preserving user outputs & AI models."""
    abs_exe = os.path.normpath(os.path.abspath(str(installer_path)))
    if not os.path.isfile(abs_exe):
        raise FileNotFoundError(f"Installer not found: {abs_exe}")
    subprocess.Popen(
        [abs_exe, "/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"],
        creationflags=_NO_WINDOW,
    )
