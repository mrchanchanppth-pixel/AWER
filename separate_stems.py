#!/usr/bin/env python3
"""
Studio-grade 2-stem audio separator optimized for TikTok acoustic guitar covers,
Applio/RVC voice conversion, and CapCut mixing.

Default CPU-fast, zero-vocal-bleed pipeline (`--engine mdx`):
1. Extract lossless 44.1kHz stereo WAV via ffmpeg + acoustic profiling.
2. Shared pre-gain normalization to -1.0 dBFS before neural inference.
3. Dual ONNX MDX-Net separation:
   - `UVR-MDX-NET-Voc_FT.onnx` (Vocals)
   - `UVR-MDX-NET-Inst_HQ_3.onnx` (both Vocals + direct bleed-free Instrumental)
   Vocals = 0.5 * Voc_FT + 0.5 * Inst_HQ_3_Vocals
   Guitar = direct Inst_HQ_3 Instrumental (preserves fret squeaks/slides/body knocks
            with zero vocal ghost bleed).
4. Optional Applio-ready DeReverb strictly on vocals (never touching guitar).
5. Shared-gain 24-bit WAV export + automated QA verification report.

Optional GPU pipeline (`--engine roformer`):
- Uses BS-RoFormer + Mel-Band RoFormer ensemble (slower on 2-core CPU).
"""

import argparse
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np
import soundfile as sf

# Fast ONNX MDX-Net models (CPU-friendly, ~2 min total on 45s audio)
MDX_VOC_FT_MODEL = "UVR-MDX-NET-Voc_FT.onnx"
MDX_INST_HQ3_MODEL = "UVR-MDX-NET-Inst_HQ_3.onnx"

# Optional RoFormer models (recommended only when GPU is available)
BS_ROFORMER_MODEL = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
MEL_ROFORMER_MODEL = "vocals_mel_band_roformer.ckpt"

# DeReverb models (applied strictly to vocals, never guitar)
DEREVERB_VR_MODEL = "UVR-DeEcho-DeReverb.pth"
DEREVERB_ROFORMER_MODEL = "dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt"
BLEED_SUPPRESSOR_MODEL = "mel_band_roformer_bleed_suppressor_v1.ckpt"


def emit_progress(percent: int, message: str) -> None:
    """Emit structured progress line for desktop UI streaming."""
    pct = max(0, min(100, int(percent)))
    print(f"[PROGRESS] {pct}% {message}", flush=True)


def sanitize_stem_name(path_str: str) -> str:
    stem = Path(path_str).stem
    cleaned = re.sub(r"[^A-Za-z0-9_\-]+", "_", stem).strip("_")
    return cleaned or "audio"


def extract_wav(input_path: Path, out_wav: Path, sr: int = 44100) -> None:
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-i", str(input_path),
        "-vn",
        "-ac", "2",
        "-ar", str(sr),
        "-acodec", "pcm_f32le",
        str(out_wav),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg extraction failed: {res.stderr.strip()}")


def audio_metrics(audio: np.ndarray, sr: int) -> dict:
    mono = np.mean(audio, axis=1) if audio.ndim == 2 else audio
    peak = float(np.max(np.abs(audio)))
    peak_db = float(20.0 * np.log10(peak + 1e-12))
    rms = float(np.sqrt(np.mean(mono ** 2)))
    rms_db = float(20.0 * np.log10(rms + 1e-12))
    clipped = int(np.sum(np.abs(audio) >= 0.9999))
    is_dual_mono = False
    if audio.ndim == 2:
        is_dual_mono = bool(np.max(np.abs(audio[:, 0] - audio[:, 1])) < 1e-5)
    return {
        "duration_sec": round(len(mono) / float(sr), 3),
        "peak_dbfs": round(peak_db, 2),
        "rms_dbfs": round(rms_db, 2),
        "clipped_samples": clipped,
        "dual_mono": is_dual_mono,
    }


def match_length(arr: np.ndarray, target_len: int) -> np.ndarray:
    if arr.ndim == 1:
        arr = np.stack([arr, arr], axis=1)
    cur = arr.shape[0]
    if cur == target_len:
        return arr
    if cur > target_len:
        return arr[:target_len]
    pad = np.zeros((target_len - cur, arr.shape[1]), dtype=arr.dtype)
    return np.concatenate([arr, pad], axis=0)


def run_separator_single(
    input_wav: Path,
    model_name: str,
    out_dir: Path,
    mdx_overlap: float = 0.25,
    mdxc_overlap: int = 4,
    single_stem: str | None = None,
    enable_denoise: bool = False,
    model_dir: Path | None = None,
) -> list[Path]:
    from audio_separator.separator import Separator

    out_dir.mkdir(parents=True, exist_ok=True)
    sep_kwargs = dict(
        log_level=30,
        output_dir=str(out_dir),
        output_format="WAV",
        normalization_threshold=1.0,
        amplification_threshold=0.0,
        output_single_stem=single_stem,
        sample_rate=44100,
        use_soundfile=True,
        mdx_params={
            "hop_length": 1024,
            "segment_size": 256,
            "overlap": mdx_overlap,
            "batch_size": 1,
            "enable_denoise": enable_denoise,
        },
        mdxc_params={
            "segment_size": 256,
            "override_model_segment_size": False,
            "batch_size": 1,
            "overlap": mdxc_overlap,
            "pitch_shift": 0,
        },
        vr_params={
            "batch_size": 1,
            "window_size": 512,
            "aggression": 5,
            "enable_tta": False,
            "enable_post_process": False,
            "post_process_threshold": 0.2,
            "high_end_process": False,
        },
    )
    if model_dir is not None:
        model_dir.mkdir(parents=True, exist_ok=True)
        sep_kwargs["model_file_dir"] = str(model_dir)

    sep = Separator(**sep_kwargs)
    sep.load_model(model_filename=model_name)
    out_files = sep.separate(str(input_wav))
    resolved = []
    for f in out_files:
        p = Path(f)
        if not p.is_absolute():
            p = out_dir / p
        resolved.append(p)
    return resolved


def pick_stem_file(files: list[Path], keywords: tuple[str, ...]) -> Path:
    for f in files:
        name = f.name.lower()
        if any(kw in name for kw in keywords):
            return f
    return files[0]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Studio-grade 2-stem audio separator for Applio & CapCut"
    )
    parser.add_argument("--input", required=True, help="Input video or audio file path")
    parser.add_argument("--output-dir", required=True, help="Directory for final 24-bit WAV files")
    parser.add_argument("--work-dir", required=True, help="Directory for intermediate files")
    parser.add_argument(
        "--engine",
        choices=["mdx", "roformer"],
        default="mdx",
        help="Separation engine: mdx (fast ONNX CPU default) or roformer (GPU recommended)",
    )
    parser.add_argument(
        "--mode",
        choices=["ensemble", "fast", "bleedless"],
        default="ensemble",
        help="Separation quality mode (default: ensemble)",
    )
    parser.add_argument(
        "--dereverb",
        dest="dereverb",
        action="store_true",
        default=True,
        help="Apply DeReverb to vocals only for Applio (default: True)",
    )
    parser.add_argument(
        "--no-dereverb",
        dest="dereverb",
        action="store_false",
        help="Skip DeReverb on vocals",
    )
    parser.add_argument(
        "--dereverb-engine",
        choices=["vr", "roformer"],
        default="vr",
        help="DeReverb model: vr (fast UVR-DeEcho-DeReverb) or roformer (heavier MelBand)",
    )
    parser.add_argument(
        "--keep-raw-vocals",
        action="store_true",
        default=False,
        help="Also save pre-DeReverb vocals_raw.wav alongside dry vocals.wav",
    )
    parser.add_argument(
        "--stem-label",
        default="guitar",
        help="Filename suffix for instrumental stem (default: guitar)",
    )
    parser.add_argument(
        "--mdx-overlap",
        type=float,
        default=0.25,
        help="MDX-Net overlap ratio (default: 0.25)",
    )
    parser.add_argument(
        "--overlap",
        type=int,
        default=4,
        help="MDXC overlap factor for roformer engine (default: 4)",
    )
    parser.add_argument(
        "--pre-gain-db",
        type=float,
        default=-1.0,
        help="Target peak dBFS before separation (default: -1.0)",
    )
    parser.add_argument(
        "--preserve-guitar",
        dest="preserve_guitar",
        action="store_true",
        default=True,
        help="Disable MDX denoise and keep guitar untouched (default: True)",
    )
    parser.add_argument(
        "--no-preserve-guitar",
        dest="preserve_guitar",
        action="store_false",
        help="Enable MDX denoise on separation pass",
    )
    parser.add_argument(
        "--model-dir",
        default=None,
        help="Optional directory for caching downloaded separation models",
    )
    args = parser.parse_args()

    t0 = time.time()
    input_path = Path(args.input).resolve()
    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")

    out_dir = Path(args.output_dir).resolve()
    work_dir = Path(args.work_dir).resolve()
    model_dir = Path(args.model_dir).expanduser().resolve() if args.model_dir else None
    out_dir.mkdir(parents=True, exist_ok=True)
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    base_name = sanitize_stem_name(str(input_path))
    warnings = []
    models_used = []
    enable_denoise = not args.preserve_guitar

    # Step 1: Extract lossless 44.1kHz float32 stereo WAV
    emit_progress(5, "Extracting audio...")
    raw_wav = work_dir / "01_extracted.wav"
    extract_wav(input_path, raw_wav, sr=44100)
    orig, sr = sf.read(str(raw_wav), dtype="float64", always_2d=True)
    orig_metrics = audio_metrics(orig, sr)

    # Step 2: Shared Pre-Gain Normalization (critical for quiet TikTok phone clips)
    emit_progress(10, "Applying pre-gain normalization...")
    orig_peak = float(np.max(np.abs(orig)))
    target_linear = 10.0 ** (args.pre_gain_db / 20.0)
    pre_gain = (target_linear / orig_peak) if orig_peak > 1e-6 else 1.0
    pre_gain_db_applied = float(20.0 * np.log10(pre_gain + 1e-12))
    orig_pre = orig * pre_gain
    pre_wav = work_dir / "02_pregain.wav"
    sf.write(str(pre_wav), orig_pre.astype(np.float32), sr, subtype="FLOAT")

    # Step 3: Neural Stem Separation
    if args.engine == "mdx":
        # Direct dual-stem Inst_HQ_3 gives bleed-free guitar + clean vocals
        emit_progress(15, "Loading model (Inst_HQ_3)...")
        inst_dir = work_dir / "03_mdx_inst_hq3"
        emit_progress(22, "Separating stems (Inst_HQ_3)...")
        inst_files = run_separator_single(
            pre_wav,
            MDX_INST_HQ3_MODEL,
            inst_dir,
            mdx_overlap=args.mdx_overlap,
            single_stem=None,
            enable_denoise=enable_denoise,
            model_dir=model_dir,
        )
        inst_guitar_path = pick_stem_file(inst_files, ("instrumental",))
        inst_vocal_path = pick_stem_file(inst_files, ("vocal",))
        guitar, _ = sf.read(str(inst_guitar_path), dtype="float64", always_2d=True)
        guitar = match_length(guitar, orig_pre.shape[0])
        inst_vocals, _ = sf.read(str(inst_vocal_path), dtype="float64", always_2d=True)
        inst_vocals = match_length(inst_vocals, orig_pre.shape[0])
        models_used.append(MDX_INST_HQ3_MODEL)

        if args.mode in ("ensemble", "bleedless"):
            emit_progress(50, "Loading model (Voc_FT)...")
            voc_dir = work_dir / "04_mdx_voc_ft"
            emit_progress(56, "Separating vocals (Voc_FT)...")
            voc_files = run_separator_single(
                pre_wav,
                MDX_VOC_FT_MODEL,
                voc_dir,
                mdx_overlap=args.mdx_overlap,
                single_stem="Vocals",
                enable_denoise=enable_denoise,
                model_dir=model_dir,
            )
            voc_ft_path = pick_stem_file(voc_files, ("vocal",))
            voc_ft, _ = sf.read(str(voc_ft_path), dtype="float64", always_2d=True)
            voc_ft = match_length(voc_ft, orig_pre.shape[0])
            models_used.append(MDX_VOC_FT_MODEL)
            raw_vocals = 0.5 * voc_ft + 0.5 * inst_vocals
        else:
            raw_vocals = inst_vocals
    else:
        # Optional RoFormer engine (best on GPU)
        emit_progress(15, "Loading model (BS-RoFormer)...")
        bs_dir = work_dir / "03_bs_roformer"
        emit_progress(20, "Separating stems (BS-RoFormer)...")
        bs_files = run_separator_single(
            pre_wav,
            BS_ROFORMER_MODEL,
            bs_dir,
            mdxc_overlap=args.overlap,
            single_stem="Vocals",
            enable_denoise=enable_denoise,
            model_dir=model_dir,
        )
        bs_vocal_path = pick_stem_file(bs_files, ("vocal",))
        bs_vocals, _ = sf.read(str(bs_vocal_path), dtype="float64", always_2d=True)
        bs_vocals = match_length(bs_vocals, orig_pre.shape[0])
        models_used.append(BS_ROFORMER_MODEL)

        if args.mode in ("ensemble", "bleedless"):
            emit_progress(42, "Loading model (Mel-Band RoFormer)...")
            mel_dir = work_dir / "04_mel_roformer"
            try:
                emit_progress(48, "Separating stems (Mel-Band RoFormer)...")
                mel_files = run_separator_single(
                    pre_wav,
                    MEL_ROFORMER_MODEL,
                    mel_dir,
                    mdxc_overlap=args.overlap,
                    single_stem="Vocals",
                    enable_denoise=enable_denoise,
                    model_dir=model_dir,
                )
                mel_vocal_path = pick_stem_file(mel_files, ("vocal",))
                mel_vocals, _ = sf.read(str(mel_vocal_path), dtype="float64", always_2d=True)
                mel_vocals = match_length(mel_vocals, orig_pre.shape[0])
                models_used.append(MEL_ROFORMER_MODEL)
                raw_vocals = 0.5 * bs_vocals + 0.5 * mel_vocals
            except Exception as exc:
                warnings.append(
                    f"Mel-Band RoFormer unavailable ({exc}); fell back to single BS-RoFormer."
                )
                raw_vocals = bs_vocals
        else:
            raw_vocals = bs_vocals

        guitar = orig_pre - raw_vocals

    # Optional extreme bleed suppression on guitar ONLY when --mode bleedless is requested
    if args.mode == "bleedless" and args.engine == "roformer":
        emit_progress(68, "Suppressing guitar bleed...")
        guitar_tmp = work_dir / "05_guitar_pre_bleed.wav"
        sf.write(str(guitar_tmp), guitar.astype(np.float32), sr, subtype="FLOAT")
        bleed_dir = work_dir / "06_bleed_suppressor"
        try:
            bleed_files = run_separator_single(
                guitar_tmp,
                BLEED_SUPPRESSOR_MODEL,
                bleed_dir,
                mdxc_overlap=args.overlap,
                single_stem="Instrumental",
                enable_denoise=enable_denoise,
                model_dir=model_dir,
            )
            clean_g_path = pick_stem_file(bleed_files, ("instrumental", "no_bleed"))
            guitar_clean, _ = sf.read(str(clean_g_path), dtype="float64", always_2d=True)
            guitar = match_length(guitar_clean, orig_pre.shape[0])
            models_used.append(BLEED_SUPPRESSOR_MODEL)
        except Exception as exc:
            warnings.append(f"Bleed suppressor unavailable ({exc}); kept exact inverted guitar.")

    # Step 4: Optional Applio-ready DeReverb strictly on Vocals (never on Guitar)
    final_vocals = raw_vocals
    dereverb_applied = False
    if args.dereverb:
        emit_progress(82, "Applying DeReverb...")
        raw_v_wav = work_dir / "07_vocals_raw.wav"
        sf.write(str(raw_v_wav), raw_vocals.astype(np.float32), sr, subtype="FLOAT")
        derev_dir = work_dir / "08_dereverb"
        derev_model = (
            DEREVERB_ROFORMER_MODEL if args.dereverb_engine == "roformer" else DEREVERB_VR_MODEL
        )
        try:
            derev_files = run_separator_single(
                raw_v_wav,
                derev_model,
                derev_dir,
                mdxc_overlap=args.overlap,
                enable_denoise=False,
                model_dir=model_dir,
            )
            dry_path = pick_stem_file(derev_files, ("no_reverb", "noreverb", "no_echo", "dry"))
            dry_vocals, _ = sf.read(str(dry_path), dtype="float64", always_2d=True)
            final_vocals = match_length(dry_vocals, orig_pre.shape[0])
            models_used.append(derev_model)
            dereverb_applied = True
        except Exception as exc:
            warnings.append(f"DeReverb unavailable ({exc}); exported raw vocals instead.")
            final_vocals = raw_vocals

    # Step 5: Shared-gain safety ceiling (prevents clipping while preserving true relative balance)
    emit_progress(95, "Exporting 24-bit WAV stems...")
    max_stem_peak = max(
        float(np.max(np.abs(final_vocals))),
        float(np.max(np.abs(guitar))),
        float(np.max(np.abs(raw_vocals))),
    )
    ceiling = 10.0 ** (-0.5 / 20.0)  # -0.5 dBFS headroom
    shared_scale = (ceiling / max_stem_peak) if max_stem_peak > ceiling else 1.0

    final_vocals_out = final_vocals * shared_scale
    guitar_out = guitar * shared_scale
    raw_vocals_out = raw_vocals * shared_scale

    vocals_path = out_dir / f"{base_name}_vocals.wav"
    guitar_path = out_dir / f"{base_name}_{args.stem_label}.wav"
    sf.write(str(vocals_path), final_vocals_out, sr, subtype="PCM_24")
    sf.write(str(guitar_path), guitar_out, sr, subtype="PCM_24")

    extra_outputs = []
    if args.keep_raw_vocals and dereverb_applied:
        raw_out_path = out_dir / f"{base_name}_vocals_raw.wav"
        sf.write(str(raw_out_path), raw_vocals_out, sr, subtype="PCM_24")
        extra_outputs.append(str(raw_out_path))

    elapsed = round(time.time() - t0, 1)
    report = {
        "status": "ok",
        "elapsed_sec": elapsed,
        "engine": args.engine,
        "mode": args.mode,
        "dereverb_applied": dereverb_applied,
        "models_used": models_used,
        "pre_gain_db_applied": round(pre_gain_db_applied, 2),
        "shared_output_scale_db": round(float(20.0 * np.log10(shared_scale + 1e-12)), 2),
        "original_metrics": orig_metrics,
        "vocals_metrics": audio_metrics(final_vocals_out, sr),
        "guitar_metrics": audio_metrics(guitar_out, sr),
        "outputs": {
            "vocals": str(vocals_path),
            args.stem_label: str(guitar_path),
            "extra": extra_outputs,
        },
        "warnings": warnings,
    }
    emit_progress(100, "Done!")
    print(json.dumps(report, indent=2), flush=True)


if __name__ == "__main__":
    main()
