# VeriLens AI — Multimodal Deepfake & Cross-Modal Consistency Engine

VeriLens AI is a lightweight, full-stack multimodal forensics tool built for **Doomsnight 2026** that detects both **media manipulation** and **cross-modal misinformation** (such as an authentic portrait or clip paired with a sensationalist, misleading caption or synthetic voiceover).

## Key Features
- **Local Signal Forensics (CPU-only, no heavy GPU weights):**
  - **Image:** Error Level Analysis (ELA) tampering heatmaps, quadrant compression-spread checks, 2D FFT high-frequency ratio analysis, and EXIF/metadata inspection for editing or AI-tool signatures.
  - **Video:** Keyframe sampling, sharpness-jitter tracking across frames, and a per-frame risk timeline.
  - **Audio:** WAV spectral high-frequency cutoff checks and energy/prosody flatness checks.
  - **Text:** Heuristic detection of sensationalist/urgency phrasing, excessive capitalization, and exclamation cues.
- **Hybrid Multimodal AI Reasoning:** Combines local forensic signals with structured JSON analysis via the Google GenAI SDK (`google-genai`) across images, video keyframes, audio (with transcript extraction), and captions—using an automatic fallback chain: `gemini-3.6-flash` → `gemini-3.8-flash` → `gemini-3.5-flash-lite` → `gemini-3.1-flash-lite`.
- **Graceful Resilience:** Automatically falls back to **Signal Forensics Only** mode if an API key is absent or upstream models hit temporary `503`/`429` spikes.
- **Zero-Build Dashboard:** HTML, Tailwind CSS, and Vanilla JS frontend served directly by FastAPI with media previews, verdict cards, JSON report export, and 3 built-in offline simulation presets.

## Tech Stack
- **Backend:** Python, FastAPI, Uvicorn, Pydantic, Pillow, NumPy, OpenCV (`opencv-python-headless`), `google-genai`
- **Frontend:** HTML5, Tailwind CSS (CDN), Vanilla JavaScript

## Project Structure
```text
verilens-deepfake-forensics/
├── .gitignore
├── requirements.txt
├── forensics.py          # Signal forensics + Gemini multimodal fallback engine
├── main.py               # FastAPI server (serves API + frontend at :8000)
└── frontend/
    ├── index.html        # Evidence upload & forensic report dashboard
    └── app.js            # API integration, live previews, timeline & JSON export
```

## Quick Start (Windows PowerShell)
```powershell
git clone [https://github.com/DefiantSun-20/verilens-deepfake-forensics.git](https://github.com/DefiantSun-20/verilens-deepfake-forensics.git)
cd verilens-deepfake-forensics
python -m venv venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\venv\Scripts\Activate.ps1
pip install --no-cache-dir -r requirements.txt
$env:GEMINI_API_KEY="YOUR_PERSONAL_GEMINI_API_KEY"
uvicorn main:app --reload --port 8000
```
Open **`http://127.0.0.1:8000`** in your browser. To run in local **Signal Forensics Only** mode without an API key, set `$env:GEMINI_API_KEY=""`.

*(On macOS/Linux, activate with `source venv/bin/activate` and set the key with `export GEMINI_API_KEY="YOUR_KEY"`.)*

## API Overview
- `GET /health` — Backend readiness, OpenCV availability, and API key status.
- `POST /analyze` — `multipart/form-data` accepting any combination of `media_file` (image/video, up to 25 MB), `audio_file` (`.wav`/`.mp3`/`.m4a`, up to 25 MB), and `caption_text`. Returns verdict (`AUTHENTIC`, `MANIPULATED`, or `CROSS_MODAL_MISMATCH`), per-modality scores, transcript, video frame timeline, cross-modal flags, and base64 ELA heatmap.
-
