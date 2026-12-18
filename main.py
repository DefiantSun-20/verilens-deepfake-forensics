import os
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from forensics import HAS_CV2, HAS_GENAI, run_full_forensic_scan

app = FastAPI(title="VeriLens AI — Multimodal Deepfake Forensics")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_DIR = Path(__file__).parent / "frontend"
MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB safety limit


@app.get("/")
def serve_home():
    index_path = FRONTEND_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="frontend/index.html not found")
    return FileResponse(index_path)


@app.get("/app.js")
def serve_js():
    js_path = FRONTEND_DIR / "app.js"
    if not js_path.exists():
        raise HTTPException(status_code=404, detail="frontend/app.js not found")
    return FileResponse(js_path, media_type="application/javascript")


@app.get("/health")
def health_check():
    return {
        "status": "ok",
        "gemini_key_loaded": bool(os.getenv("GEMINI_API_KEY", "").strip()),
        "google_genai_installed": HAS_GENAI,
        "opencv_installed": HAS_CV2,
    }


@app.post("/analyze")
async def analyze_evidence(
    media_file: Optional[UploadFile] = File(default=None),
    audio_file: Optional[UploadFile] = File(default=None),
    caption_text: Optional[str] = Form(default=""),
):
    media_bytes = None
    media_name = ""
    audio_bytes = None
    audio_name = ""
    caption_clean = (caption_text or "").strip()

    if media_file is not None and media_file.filename:
        media_bytes = await media_file.read()
        if len(media_bytes) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Visual file exceeds 25 MB limit.")
        media_name = media_file.filename

    if audio_file is not None and audio_file.filename:
        audio_bytes = await audio_file.read()
        if len(audio_bytes) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Audio file exceeds 25 MB limit.")
        audio_name = audio_file.filename

    if not media_bytes and not audio_bytes and not caption_clean:
        raise HTTPException(
            status_code=400,
            detail="Please provide at least one input (image/video, audio clip, or caption text).",
        )

    try:
        report = run_full_forensic_scan(
            media_bytes=media_bytes,
            media_filename=media_name,
            audio_bytes=audio_bytes,
            audio_filename=audio_name,
            caption_text=caption_clean,
        )
        return report
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Forensic analysis failed: {exc}")