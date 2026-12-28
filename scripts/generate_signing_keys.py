"""One-time Ed25519 signing key generator for StemStudio AI auto-updates.

Generates:
  - update_signing_private.pem  (KEEP SECRET! Paste into GitHub Secret UPDATE_SIGNING_PRIVATE_KEY)
Prints:
  - Base64-encoded raw Ed25519 public key to embed inside src-tauri/src/updater.rs.

Never commit *.pem files to git!
"""

from __future__ import annotations

import base64
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

PRIVATE_KEY_PATH = Path(__file__).resolve().parent.parent / "update_signing_private.pem"


def generate_keypair(out_path: Path = PRIVATE_KEY_PATH) -> tuple[Path, str]:
    """Generate an Ed25519 keypair and return (private_key_path, public_key_b64)."""
    if out_path.exists():
        raise FileExistsError(
            f"{out_path} already exists! Delete or back it up manually before regenerating, "
            "because replacing it will break signature verification for existing installs."
        )

    private_key = Ed25519PrivateKey.generate()
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    out_path.write_bytes(private_pem)

    public_raw = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    public_b64 = base64.b64encode(public_raw).decode("ascii")
    return out_path, public_b64


def main() -> int:
    try:
        key_path, pub_b64 = generate_keypair()
    except FileExistsError as exc:
        print(f"[SKIPPED] {exc}")
        return 1

    print("=" * 68)
    print("StemStudio AI — Ed25519 Update Signing Keypair Generated")
    print("=" * 68)
    print(f"Private key saved to : {key_path}")
    print("  -> Paste the FULL contents of that file into GitHub repository secret:")
    print("     Settings -> Secrets and variables -> Actions -> UPDATE_SIGNING_PRIVATE_KEY")
    print("  -> NEVER commit update_signing_private.pem to git! (*.pem is gitignored)")
    print()
    print("Public key (Base64 raw 32-byte Ed25519) — embed inside src-tauri/src/updater.rs:")
    print(f"  ED25519_PUBLIC_KEY_B64 = \"{pub_b64}\"")
    print("=" * 68)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
