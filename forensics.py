import base64
import io
import os
import re
import tempfile
import time
import wave
from pathlib import Path
from typing import Dict, List, Literal, Optional, Tuple

import numpy as np
from PIL import ExifTags, Image, ImageChops, ImageEnhance
from pydantic import BaseModel

try:
    import cv2
    HAS_CV2 = True
except ImportError:
    HAS_CV2 = False

try:
    from google import genai
    from google.genai import types
    HAS_GENAI = True
except ImportError:
    HAS_GENAI = False

TEMP_DIR = Path(__file__).parent / "_tmp"
TEMP_DIR.mkdir(exist_ok=True)

AI_METADATA_KEYWORDS = [
    "midjourney", "stable diffusion", "dall-e", "dalle", "comfyui",
    "automatic1111", "firefly", "photoshop", "gimp", "canva",
    "imagen", "flux", "sora", "deepfake", "faceswap", "generated",
    "ai-generated", "elevenlabs", "lavf", "ffmpeg"
]

SENSATIONAL_PATTERNS = [
    r"\bbreaking\b", r"\burgent\b", r"\bshocking\b", r"\bleaked\b",
    r"\bexposed\b", r"\bemergency\b", r"\bimmediately\b", r"\bbanned\b",
    r"\bfreeze\b", r"\bviral\b", r"share before", r"deleted soon",
    r"\bliquidation\b", r"\bcollapse\b", r"\bhoax\b", r"\bsecret\b",
    r"\bforward this\b", r"\bconfirmed tonight\b", r"\bmust watch\b"
]


# --- Gemini Structured Output Schemas (NO default values for SDK compatibility) ---

class VisualAudit(BaseModel):
    visual_fake_score: float
    visual_summary: str
    artifacts_detected: List[str]


class AudioAudit(BaseModel):
    audio_fake_score: float
    audio_summary: str
    transcript: str


class TextAudit(BaseModel):
    text_fake_score: float
    text_summary: str


class MultimodalGeminiOutput(BaseModel):
    visual: VisualAudit
    audio: AudioAudit
    text: TextAudit
    cross_modal_flags: List[str]
    verdict_hint: Literal["AUTHENTIC", "MANIPULATED", "CROSS_MODAL_MISMATCH"]
    confidence: float


# --- Helper Functions ---

def _clamp(val: float, low: float = 0.0, high: float = 100.0) -> float:
    return round(max(low, min(high, float(val))), 1)


def _guess_mime(filename: str, fallback: str) -> str:
    ext = Path(filename or "").suffix.lower()
    mapping = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
        ".mp4": "video/mp4",
        ".mov": "video/quicktime",
        ".avi": "video/x-msvideo",
        ".webm": "video/webm",
        ".wav": "audio/wav",
        ".mp3": "audio/mpeg",
        ".m4a": "audio/mp4",
        ".ogg": "audio/ogg",
    }
    return mapping.get(ext, fallback)


def _pil_to_jpeg_bytes(img: Image.Image, quality: int = 85) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def _pil_to_png_base64(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("utf-8")


# --- 1. Image Signal Forensics (ELA + FFT + Metadata) ---

def analyze_image_signals(img: Image.Image) -> Tuple[float, str, List[str], str, float]:
    """Returns (signal_fake_score, summary, flags, ela_base64, ela_mean)."""
    rgb = img.convert("RGB").copy()
    rgb.thumbnail((1024, 1024))

    # Error Level Analysis (ELA)
    resaved_buf = io.BytesIO()
    rgb.save(resaved_buf, format="JPEG", quality=90)
    resaved_buf.seek(0)
    resaved = Image.open(resaved_buf).convert("RGB")

    diff = ImageChops.difference(rgb, resaved)
    arr = np.asarray(diff, dtype=np.float32)
    ela_mean = float(arr.mean())
    ela_std = float(arr.std())
    ela_p95 = float(np.percentile(arr, 95))

    # Regional compression inconsistency across 2x2 quadrants
    h, w, _ = arr.shape
    quad_spread = 0.0
    if h >= 4 and w >= 4:
        q1 = arr[: h // 2, : w // 2].mean()
        q2 = arr[: h // 2, w // 2 :].mean()
        q3 = arr[h // 2 :, : w // 2].mean()
        q4 = arr[h // 2 :, w // 2 :].mean()
        quad_spread = float(max(q1, q2, q3, q4) - min(q1, q2, q3, q4))

    max_diff = max(float(arr.max()), 1.0)
    scale = min(255.0 / max_diff, 18.0)
    ela_enhanced = ImageEnhance.Brightness(diff).enhance(scale)
    ela_b64 = _pil_to_png_base64(ela_enhanced)

    # FFT high-frequency energy check
    gray = np.asarray(rgb.convert("L"), dtype=np.float32)
    if min(gray.shape) >= 64:
        crop = gray[: min(512, gray.shape[0]), : min(512, gray.shape[1])]
        f_shift = np.fft.fftshift(np.fft.fft2(crop))
        mag = np.log1p(np.abs(f_shift))
        ch, cw = crop.shape
        yy, xx = np.ogrid[:ch, :cw]
        dist = np.sqrt((yy - ch / 2.0) ** 2 + (xx - cw / 2.0) ** 2)
        inner = dist < (0.15 * min(ch, cw))
        outer = dist > (0.38 * min(ch, cw))
        hf_ratio = float(mag[outer].mean() / max(mag[inner].mean(), 1e-6))
    else:
        hf_ratio = 0.5

    # Metadata & EXIF inspection
    meta_parts = []
    has_camera_exif = False
    for k, v in (img.info or {}).items():
        if isinstance(v, (str, bytes)):
            meta_parts.append(f"{k}:{str(v)[:200]}")

    try:
        exif = img.getexif()
        if exif:
            for tag_id, val in exif.items():
                tag_name = ExifTags.TAGS.get(tag_id, str(tag_id))
                if tag_name in ("Make", "Model", "DateTimeOriginal"):
                    has_camera_exif = True
                if tag_name in ("Software", "Artist", "ImageDescription", "Make", "Model"):
                    meta_parts.append(f"{tag_name}:{str(val)[:150]}")
    except Exception:
        pass

    meta_blob = " ".join(meta_parts).lower()
    flags: List[str] = []
    found_keywords = [kw for kw in AI_METADATA_KEYWORDS if kw in meta_blob]

    # Calibrated heuristic risk score
    risk = 22.0
    notes = [f"ELA mean={ela_mean:.2f}, std={ela_std:.2f}, quad-spread={quad_spread:.2f}"]

    if ela_p95 > 18.0 or quad_spread > 4.5:
        risk += 24.0
        flags.append(
            f"Compression Anomaly: Uneven Error Level Analysis variance (spread {quad_spread:.1f}, p95 {ela_p95:.1f}) suggests possible regional splicing or re-editing."
        )
    elif ela_mean > 8.0:
        risk += 12.0

    if hf_ratio < 0.42:
        risk += 14.0
        notes.append(f"Low high-frequency ratio ({hf_ratio:.2f}) indicates heavy smoothing")
    elif hf_ratio > 0.78:
        risk += 10.0
        notes.append(f"Elevated high-frequency energy ({hf_ratio:.2f})")

    if found_keywords:
        risk += 32.0
        joined = ", ".join(found_keywords[:3])
        flags.append(f"Metadata Trace: Editing/AI-tool signature detected in file headers ({joined}).")
    elif has_camera_exif:
        risk -= 10.0
        notes.append("Camera EXIF tags present")
    else:
        risk += 6.0
        notes.append("Original camera EXIF missing (common after editing or messaging-app compression)")

    score = _clamp(risk, 5.0, 95.0)
    summary = "Signal audit — " + "; ".join(notes) + "."
    return score, summary, flags, ela_b64, ela_mean


# --- 2. Video Keyframe & Temporal Jitter Forensics ---

def analyze_video_bytes(raw_bytes: bytes, filename: str) -> Tuple[float, str, List[str], Optional[str], List[Dict], List[bytes]]:
    """Returns (signal_score, summary, flags, ela_b64, frame_scores, sample_jpeg_bytes)."""
    if not HAS_CV2:
        return 35.0, "OpenCV unavailable; skipped local frame extraction.", [], None, [], []

    ext = Path(filename or "video.mp4").suffix or ".mp4"
    tmp_path = None
    sample_jpegs: List[bytes] = []
    frame_scores: List[Dict] = []
    flags: List[str] = []

    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=ext, dir=str(TEMP_DIR)) as tmp:
            tmp.write(raw_bytes)
            tmp_path = tmp.name

        cap = cv2.VideoCapture(tmp_path)
        if not cap.isOpened():
            return 35.0, "Could not decode video container locally.", ["Video decoding warning: unsupported codec or corrupted header."], None, [], []

        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 0
        fps = float(cap.get(cv2.CAP_PROP_FPS)) or 25.0
        if total_frames <= 0:
            cap.release()
            return 35.0, "Video reported zero readable frames.", [], None, [], []

        num_samples = min(5, total_frames)
        indices = sorted(set(int(x) for x in np.linspace(0, max(total_frames - 1, 0), num_samples)))

        sharpness_vals = []
        ela_scores = []
        ela_b64_mid = None
        mid_pos = len(indices) // 2

        for pos, idx in enumerate(indices):
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue

            rgb_arr = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
            sharpness_vals.append(sharp)

            pil_img = Image.fromarray(rgb_arr)
            f_score, _, f_flags, f_ela_b64, _ = analyze_image_signals(pil_img)
            ela_scores.append(f_score)

            if pos == mid_pos or ela_b64_mid is None:
                ela_b64_mid = f_ela_b64
                if pos == mid_pos:
                    flags.extend(f_flags)

            # Save up to 3 evenly spaced JPEG frames for Gemini visual audit
            if pos in (0, mid_pos, len(indices) - 1) and len(sample_jpegs) < 3:
                small = pil_img.copy()
                small.thumbnail((768, 768))
                sample_jpegs.append(_pil_to_jpeg_bytes(small, quality=80))

            frame_scores.append({
                "frame_index": idx,
                "timestamp_s": round(idx / max(fps, 1.0), 2),
                "risk_score": round(f_score, 1),
            })

        cap.release()

        if not ela_scores:
            return 35.0, "No valid video frames extracted.", [], None, [], []

        avg_ela = float(np.mean(ela_scores))
        jitter = 0.0
        if len(sharpness_vals) >= 2:
            jitter = float(np.std(sharpness_vals) / max(np.mean(sharpness_vals), 1.0))

        video_risk = avg_ela
        if jitter > 0.45:
            video_risk += 16.0
            flags.append(
                f"Temporal Jitter: Frame sharpness fluctuated significantly (CV={jitter:.2f}), which can occur in spliced or face-swapped videos."
            )

        score = _clamp(video_risk, 5.0, 95.0)
        summary = f"Sampled {len(ela_scores)} keyframes ({total_frames} total @ {fps:.1f} fps); sharpness CV={jitter:.2f}, avg frame ELA risk={avg_ela:.1f}%."
        return score, summary, list(dict.fromkeys(flags)), ela_b64_mid, frame_scores, sample_jpegs

    except Exception as exc:
        return 35.0, f"Video processing error: {exc}", [], None, [], []
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


# --- 3. Audio Signal Forensics (WAV FFT & Dynamics) ---

def analyze_audio_signals(raw_bytes: bytes, filename: str) -> Tuple[float, str, List[str]]:
    ext = Path(filename or "").suffix.lower()
    if ext != ".wav":
        return (
            30.0,
            f"Compressed audio ({ext or 'unknown'}) routed directly to multimodal AI spectral inspection.",
            [],
        )

    try:
        with wave.open(io.BytesIO(raw_bytes), "rb") as wf:
            sr = wf.getframerate()
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            n_frames = wf.getnframes()
            pcm = wf.readframes(n_frames)

        if sampwidth != 2 or n_frames < 512:
            return 30.0, f"WAV loaded ({sr} Hz, {n_frames} frames); limited local spectral resolution.", []

        samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
        if channels > 1:
            samples = samples[::channels]
        samples = samples / max(float(np.abs(samples).max()), 1.0)

        # Short-time energy variance (natural speech has pauses + bursts)
        win = max(256, int(sr * 0.05))
        n_wins = len(samples) // win
        if n_wins >= 4:
            chunks = samples[: n_wins * win].reshape(n_wins, win)
            rms = np.sqrt(np.mean(chunks ** 2, axis=1))
            energy_cv = float(np.std(rms) / max(np.mean(rms), 1e-6))
            silence_ratio = float(np.mean(rms < 0.02))
        else:
            energy_cv = 0.7
            silence_ratio = 0.1

        # Spectral high-frequency cutoff ratio
        spec = np.abs(np.fft.rfft(samples[: min(len(samples), sr * 10)]))
        freqs = np.fft.rfftfreq(min(len(samples), sr * 10), d=1.0 / sr)
        speech_band = (freqs >= 300) & (freqs <= 3400)
        high_band = freqs >= min(6500, sr * 0.42)
        hf_ratio = float(spec[high_band].mean() / max(spec[speech_band].mean(), 1e-6)) if np.any(high_band) and np.any(speech_band) else 0.1

        risk = 24.0
        flags: List[str] = []
        notes = [f"{sr} Hz WAV", f"energy CV={energy_cv:.2f}", f"HF ratio={hf_ratio:.3f}"]

        if hf_ratio < 0.015 and sr >= 16000:
            risk += 26.0
            flags.append("Audio Cutoff Anomaly: Sharp high-frequency drop-off above ~6.5 kHz resembles neural TTS vocoder compression.")
        if energy_cv < 0.45 and silence_ratio < 0.05:
            risk += 18.0
            flags.append("Prosody Flatness: Unusually uniform volume envelope with minimal natural breath pauses.")

        return _clamp(risk, 5.0, 95.0), "WAV signal check — " + ", ".join(notes) + ".", flags
    except Exception as exc:
        return 30.0, f"Local WAV analysis skipped: {exc}", []


# --- 4. Text Claim Heuristic Audit ---

def analyze_text_heuristic(text: str) -> Tuple[float, str, List[str]]:
    clean = text.strip()
    lower = clean.lower()
    matches = [p.replace(r"\b", "") for p in SENSATIONAL_PATTERNS if re.search(p, lower)]
    exclamations = clean.count("!")
    words = clean.split()
    caps_words = [w for w in words if len(w) >= 4 and w.isupper() and w.isalpha()]
    caps_ratio = len(caps_words) / max(len(words), 1)

    risk = 16.0
    flags: List[str] = []
    if matches:
        risk += min(40.0, len(matches) * 14.0)
        flags.append(f"Sensationalist Language: Urgency/panic phrasing detected ({', '.join(matches[:4])}).")
    if exclamations >= 2 or caps_ratio >= 0.25:
        risk += 16.0
        flags.append("Formatting Signal: Excessive capitalization or exclamation emphasis typical of viral misinformation.")

    score = _clamp(risk, 5.0, 90.0)
    summary = (
        f"Heuristic check found {len(matches)} sensational cue(s), {exclamations} exclamation mark(s), "
        f"and {int(caps_ratio * 100)}% ALL-CAPS tokens."
    )
    return score, summary, flags


# --- 5. Gemini Multimodal Forensic & Cross-Modal Consistency Engine ---

def run_gemini_multimodal_audit(
    image_blobs: List[Tuple[bytes, str]],
    audio_blob: Optional[Tuple[bytes, str]],
    caption_text: str,
    visual_signal_note: str,
    audio_signal_note: str,
) -> Tuple[Optional[MultimodalGeminiOutput], Optional[str]]:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or not HAS_GENAI:
        return None, "GEMINI_API_KEY not configured (running local signal-forensics mode)."

    try:
        client = genai.Client(api_key=api_key)
        parts = []

        instruction = (
            "You are VeriLens AI, a senior digital forensics and misinformation analyst.\n"
            "Analyze the provided media evidence (images/video keyframes, audio track, and/or caption text) "
            "for signs of deepfake manipulation, AI generation, voice cloning, sensationalist misinformation, "
            "and CROSS-MODAL MISMATCH (e.g., authentic image/video paired with misleading caption or unrelated/cloned voiceover).\n\n"
            "Rules:\n"
            "- All scores (visual_fake_score, audio_fake_score, text_fake_score, confidence) must be 0 to 100.\n"
            "- If a modality was NOT provided, set its fake_score to 0 and summary to 'Not provided in this scan.' and transcript to ''.\n"
            "- For audio, transcribe the key spoken words inside `transcript` and judge voice naturalness/cloning cues.\n"
            "- For verdict_hint: choose 'CROSS_MODAL_MISMATCH' if modalities contradict each other; 'MANIPULATED' if strong synthetic/tampering evidence; else 'AUTHENTIC'.\n"
            "- Be calibrated and honest: normal real photos/recordings should score low (<35), not artificially high.\n\n"
            f"Local visual signal hint: {visual_signal_note}\n"
            f"Local audio signal hint: {audio_signal_note}\n"
            f"Caption / Claim Text: {caption_text if caption_text else '(None provided)'}\n"
        )
        parts.append(instruction)

        for blob, mime in image_blobs:
            parts.append(types.Part.from_bytes(data=blob, mime_type=mime))

        if audio_blob is not None:
            parts.append(types.Part.from_bytes(data=audio_blob[0], mime_type=audio_blob[1]))

        candidate_models = [
                "gemini-3.6-flash",
                "gemini-3.8-flash",
                "gemini-3.5-flash-lite",
                "gemini-3.1-flash-lite",
        ]
        last_err = None
        for model_name in candidate_models:
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=parts,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=MultimodalGeminiOutput,
                    ),
                )
                parsed = MultimodalGeminiOutput.model_validate_json(response.text)
                print(f"[VeriLens] Hybrid scan succeeded using {model_name}")
                return parsed, None
            except Exception as model_exc:
                last_err = str(model_exc).split("\n")[0][:180]
                print(f"[VeriLens] {model_name} failed ({last_err}), trying next fallback...")
                if any(code in last_err for code in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED", "404")):
                    time.sleep(1.2)
                    continue
                break
        return None, last_err
    except Exception as exc:
        short_err = str(exc).split("\n")[0][:180]
        print(f"[VeriLens] Gemini call failed, falling back to signal-only: {short_err}")
        return None, short_err


# --- 6. Master Orchestrator ---

def run_full_forensic_scan(
    media_bytes: Optional[bytes],
    media_filename: str,
    audio_bytes: Optional[bytes],
    audio_filename: str,
    caption_text: str,
) -> Dict:
    t0 = time.perf_counter()

    visual_analyzed = bool(media_bytes)
    audio_analyzed = bool(audio_bytes)
    caption_clean = (caption_text or "").strip()
    text_analyzed = bool(caption_clean)

    visual_sig_score = 0.0
    visual_sig_summary = "Visual modality not provided in this scan."
    audio_sig_score = 0.0
    audio_sig_summary = "Audio modality not provided in this scan."
    text_sig_score = 0.0
    text_sig_summary = "No caption or claim text provided."

    ela_b64: Optional[str] = None
    frame_scores: List[Dict] = []
    all_flags: List[str] = []
    image_blobs_for_gemini: List[Tuple[bytes, str]] = []
    audio_blob_for_gemini: Optional[Tuple[bytes, str]] = None

    # --- Process Visual (Image or Video) ---
    if visual_analyzed and media_bytes is not None:
        ext = Path(media_filename or "").suffix.lower()
        is_video = ext in (".mp4", ".mov", ".avi", ".webm", ".mkv")

        if is_video:
            v_score, v_sum, v_flags, ela_b64, frame_scores, sample_jpegs = analyze_video_bytes(
                media_bytes, media_filename
            )
            visual_sig_score = v_score
            visual_sig_summary = v_sum
            all_flags.extend(v_flags)
            for jb in sample_jpegs:
                image_blobs_for_gemini.append((jb, "image/jpeg"))
        else:
            img = Image.open(io.BytesIO(media_bytes))
            v_score, v_sum, v_flags, ela_b64, _ = analyze_image_signals(img)
            visual_sig_score = v_score
            visual_sig_summary = v_sum
            all_flags.extend(v_flags)
            thumb = img.convert("RGB").copy()
            thumb.thumbnail((1024, 1024))
            image_blobs_for_gemini.append((_pil_to_jpeg_bytes(thumb, quality=85), "image/jpeg"))

    # --- Process Audio ---
    if audio_analyzed and audio_bytes is not None:
        a_score, a_sum, a_flags = analyze_audio_signals(audio_bytes, audio_filename)
        audio_sig_score = a_score
        audio_sig_summary = a_sum
        all_flags.extend(a_flags)
        audio_blob_for_gemini = (audio_bytes, _guess_mime(audio_filename, "audio/wav"))

    # --- Process Text ---
    if text_analyzed:
        t_score, t_sum, t_flags = analyze_text_heuristic(caption_clean)
        text_sig_score = t_score
        text_sig_summary = t_sum
        all_flags.extend(t_flags)

    # --- Run Multimodal Gemini Verification ---
    gemini_res, gemini_err = run_gemini_multimodal_audit(
        image_blobs=image_blobs_for_gemini,
        audio_blob=audio_blob_for_gemini,
        caption_text=caption_clean,
        visual_signal_note=visual_sig_summary,
        audio_signal_note=audio_sig_summary,
    )

    transcript = ""
    if gemini_res is not None:
        analysis_mode = "HYBRID_AI_AND_SIGNAL"
        visual_final = _clamp(0.70 * gemini_res.visual.visual_fake_score + 0.30 * visual_sig_score) if visual_analyzed else 0.0
        audio_final = _clamp(0.70 * gemini_res.audio.audio_fake_score + 0.30 * audio_sig_score) if audio_analyzed else 0.0
        text_final = _clamp(0.75 * gemini_res.text.text_fake_score + 0.25 * text_sig_score) if text_analyzed else 0.0

        visual_summary = f"{gemini_res.visual.visual_summary} | {visual_sig_summary}" if visual_analyzed else visual_sig_summary
        audio_summary = f"{gemini_res.audio.audio_summary} | {audio_sig_summary}" if audio_analyzed else audio_sig_summary
        text_summary = gemini_res.text.text_summary if text_analyzed else text_sig_summary
        transcript = (gemini_res.audio.transcript or "").strip() if audio_analyzed else ""

        if visual_analyzed and gemini_res.visual.artifacts_detected:
            for art in gemini_res.visual.artifacts_detected[:3]:
                all_flags.append(f"Visual Artifact: {art}")
        all_flags.extend(gemini_res.cross_modal_flags or [])
        confidence = _clamp(gemini_res.confidence, 40.0, 99.0)
        verdict_hint = gemini_res.verdict_hint
    else:
        analysis_mode = "SIGNAL_FORENSICS_ONLY"
        visual_final = visual_sig_score if visual_analyzed else 0.0
        audio_final = audio_sig_score if audio_analyzed else 0.0
        text_final = text_sig_score if text_analyzed else 0.0
        visual_summary = visual_sig_summary
        audio_summary = audio_sig_summary
        text_summary = text_sig_summary
        confidence = 62.0
        verdict_hint = None

    # --- Weighted Multimodal Fusion ---
    weighted_sum = 0.0
    total_weight = 0.0
    if visual_analyzed:
        weighted_sum += visual_final * 0.45
        total_weight += 0.45
    if audio_analyzed:
        weighted_sum += audio_final * 0.35
        total_weight += 0.35
    if text_analyzed:
        weighted_sum += text_final * 0.20
        total_weight += 0.20

    overall_score = _clamp(weighted_sum / total_weight) if total_weight > 0 else 0.0

    # Deduplicate flags cleanly
    dedup_flags = list(dict.fromkeys([f.strip() for f in all_flags if f and f.strip()]))

    # Determine Verdict
    cross_modal_divergence = (
        visual_analyzed
        and audio_analyzed
        and abs(visual_final - audio_final) >= 40.0
        and max(visual_final, audio_final) >= 65.0
    )
    mismatch_mentioned = any(
        kw in " ".join(dedup_flags).lower() for kw in ("mismatch", "contradict", "unrelated", "desync")
    )

    if verdict_hint == "CROSS_MODAL_MISMATCH" or cross_modal_divergence or (mismatch_mentioned and overall_score >= 45.0):
        verdict = "CROSS_MODAL_MISMATCH"
    elif overall_score >= 55.0:
        verdict = "MANIPULATED"
    else:
        verdict = "AUTHENTIC"

    elapsed_ms = max(25, int((time.perf_counter() - t0) * 1000))

    return {
        "verdict": verdict,
        "overall_fake_score": overall_score,
        "confidence": confidence,
        "processing_time_ms": elapsed_ms,
        "analysis_mode": analysis_mode,
        "gemini_error": gemini_err,
        "modalities": {
            "visual": {
                "analyzed": visual_analyzed,
                "fake_score": visual_final,
                "summary": visual_summary,
            },
            "audio": {
                "analyzed": audio_analyzed,
                "fake_score": audio_final,
                "summary": audio_summary,
            },
            "text": {
                "analyzed": text_analyzed,
                "fake_score": text_final,
                "summary": text_summary,
            },
        },
        "transcript": transcript,
        "frame_scores": frame_scores,
        "cross_modal_flags": dedup_flags,
        "ela_heatmap_base64": ela_b64,
    }