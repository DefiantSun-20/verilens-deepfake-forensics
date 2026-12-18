let useLiveBackend = true;
let latestReport = null;

// Automatically uses same origin when served by FastAPI (:8000), or falls back to :8000
const BACKEND_BASE =
  window.location.protocol.startsWith("http") && window.location.port === "8000"
    ? ""
    : "http://127.0.0.1:8000";

const PRESET_DATA = {
  deepfake: {
    mediaText: "sample_keynote_faceswap.mp4 (Simulated Preset)",
    audioText: "sample_keynote_audio.wav (Simulated Preset)",
    caption: "BREAKING: CEO announces emergency liquidation of all company reserves effective tonight.",
    response: {
      verdict: "MANIPULATED",
      overall_fake_score: 91.4,
      confidence: 94.2,
      processing_time_ms: 1380,
      analysis_mode: "SIMULATED_PRESET",
      gemini_error: null,
      modalities: {
        visual: {
          analyzed: true,
          fake_score: 93.5,
          summary: "High-frequency boundary artifacts detected around jawline and blinking cadence in frames 4–9."
        },
        audio: {
          analyzed: true,
          fake_score: 88.0,
          summary: "Vocoder cutoff above 7.5 kHz and overly uniform pitch contour detected."
        },
        text: {
          analyzed: true,
          fake_score: 82.0,
          summary: "Urgency-driven financial panic framing with unverified corporate claim."
        }
      },
      transcript: "Effective tonight, all company reserves are being liquidated immediately.",
      frame_scores: [
        { frame_index: 12, timestamp_s: 0.4, risk_score: 48.0 },
        { frame_index: 48, timestamp_s: 1.6, risk_score: 89.2 },
        { frame_index: 84, timestamp_s: 2.8, risk_score: 94.5 },
        { frame_index: 120, timestamp_s: 4.0, risk_score: 91.0 }
      ],
      cross_modal_flags: [
        "Visual-Audio Desync: Phoneme lip closures lag behind synthesized speech.",
        "Compression Trace: Double-encoded H.264 stream typical of face-swap post-processing."
      ],
      ela_heatmap_base64: null
    }
  },
  mismatch: {
    mediaText: "press_conference_2024_raw.mp4 (Simulated Preset)",
    audioText: "dubbed_statement_clone.mp3 (Simulated Preset)",
    caption: "Minister confirms immediate nationwide banking freeze starting Monday morning.",
    response: {
      verdict: "CROSS_MODAL_MISMATCH",
      overall_fake_score: 79.8,
      confidence: 90.5,
      processing_time_ms: 1150,
      analysis_mode: "SIMULATED_PRESET",
      gemini_error: null,
      modalities: {
        visual: {
          analyzed: true,
          fake_score: 14.2,
          summary: "Consistent sensor noise and facial micro-expressions appear authentic (archival footage)."
        },
        audio: {
          analyzed: true,
          fake_score: 91.6,
          summary: "Cloned voice signature detected; room acoustics do not match outdoor press venue."
        },
        text: {
          analyzed: true,
          fake_score: 85.0,
          summary: "Caption echoes fabricated audio transcript rather than original archival speech."
        }
      },
      transcript: "All retail bank withdrawals will be frozen starting Monday morning.",
      frame_scores: [],
      cross_modal_flags: [
        "Cross-Modal Contradiction: Authentic archival video paired with synthetic voiceover.",
        "Acoustic Environment Mismatch: Studio-dry vocal track overlaid on outdoor venue video."
      ],
      ela_heatmap_base64: null
    }
  },
  authentic: {
    mediaText: "official_press_briefing.mp4 (Simulated Preset)",
    audioText: "official_press_briefing.wav (Simulated Preset)",
    caption: "Quarterly infrastructure progress update shared during today's scheduled press briefing.",
    response: {
      verdict: "AUTHENTIC",
      overall_fake_score: 8.2,
      confidence: 95.8,
      processing_time_ms: 980,
      analysis_mode: "SIMULATED_PRESET",
      gemini_error: null,
      modalities: {
        visual: {
          analyzed: true,
          fake_score: 7.5,
          summary: "Consistent compression profile and natural lighting across sampled keyframes."
        },
        audio: {
          analyzed: true,
          fake_score: 6.8,
          summary: "Natural breath harmonics and continuous spectral distribution."
        },
        text: {
          analyzed: true,
          fake_score: 11.0,
          summary: "Caption accurately matches spoken transcript with neutral reporting tone."
        }
      },
      transcript: "Here is our quarterly infrastructure progress report from the scheduled briefing.",
      frame_scores: [],
      cross_modal_flags: [],
      ela_heatmap_base64: null
    }
  }
};

// Check backend health on load
async function checkBackendHealth() {
  const badge = document.getElementById("healthBadge");
  try {
    const res = await fetch(`${BACKEND_BASE}/health`);
    if (!res.ok) throw new Error("Unhealthy");
    const info = await res.json();
    if (info.gemini_key_loaded && info.google_genai_installed) {
      badge.textContent = "Backend: Gemini + Signal Ready";
      badge.className = "text-xs px-2.5 py-1 rounded-full bg-emerald-500/20 text-emerald-300 border border-emerald-500/30";
    } else {
      badge.textContent = "Backend: Signal Forensics Only (No API Key)";
      badge.className = "text-xs px-2.5 py-1 rounded-full bg-amber-500/20 text-amber-300 border border-amber-500/30";
    }
  } catch (err) {
    badge.textContent = "Backend Offline — Presets Still Work";
    badge.className = "text-xs px-2.5 py-1 rounded-full bg-rose-500/20 text-rose-300 border border-rose-500/30";
  }
}
checkBackendHealth();

// Live Media Preview Handlers
document.getElementById("mediaInput").addEventListener("change", (e) => {
  const file = e.target.files[0];
  const label = document.getElementById("mediaLabel");
  const box = document.getElementById("mediaPreviewBox");
  box.innerHTML = "";
  if (!file) {
    label.textContent = "No visual file selected";
    box.classList.add("hidden");
    return;
  }
  label.textContent = `Selected: ${file.name} (${(file.size / 1024).toFixed(0)} KB)`;
  const url = URL.createObjectURL(file);
  if (file.type.startsWith("video/")) {
    const vid = document.createElement("video");
    vid.src = url;
    vid.controls = true;
    vid.className = "w-full max-h-48 rounded";
    box.appendChild(vid);
  } else {
    const img = document.createElement("img");
    img.src = url;
    img.alt = "Uploaded preview";
    img.className = "max-h-48 mx-auto rounded";
    box.appendChild(img);
  }
  box.classList.remove("hidden");
});

document.getElementById("audioInput").addEventListener("change", (e) => {
  const file = e.target.files[0];
  const label = document.getElementById("audioLabel");
  const box = document.getElementById("audioPreviewBox");
  box.innerHTML = "";
  if (!file) {
    label.textContent = "No audio file selected";
    box.classList.add("hidden");
    return;
  }
  label.textContent = `Selected: ${file.name} (${(file.size / 1024).toFixed(0)} KB)`;
  const audio = document.createElement("audio");
  audio.src = URL.createObjectURL(file);
  audio.controls = true;
  audio.className = "w-full h-9";
  box.appendChild(audio);
  box.classList.remove("hidden");
});

function toggleApiMode() {
  useLiveBackend = !useLiveBackend;
  const btn = document.getElementById("modeToggleBtn");
  if (useLiveBackend) {
    btn.textContent = "Live Backend Active";
    btn.className = "text-xs font-semibold px-3 py-1.5 rounded-lg bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 transition";
  } else {
    btn.textContent = "Offline Simulation Mode";
    btn.className = "text-xs font-semibold px-3 py-1.5 rounded-lg bg-amber-500/20 text-amber-300 border border-amber-500/40 transition";
  }
}

function clearInputs() {
  document.getElementById("mediaInput").value = "";
  document.getElementById("audioInput").value = "";
  document.getElementById("captionInput").value = "";
  document.getElementById("mediaLabel").textContent = "No visual file selected";
  document.getElementById("audioLabel").textContent = "No audio file selected";
  document.getElementById("mediaPreviewBox").classList.add("hidden");
  document.getElementById("audioPreviewBox").classList.add("hidden");
  document.getElementById("noticeBanner").classList.add("hidden");
}

function loadPreset(key) {
  const preset = PRESET_DATA[key];
  document.getElementById("mediaLabel").textContent = preset.mediaText;
  document.getElementById("audioLabel").textContent = preset.audioText;
  document.getElementById("captionInput").value = preset.caption;
  document.getElementById("emptyState").classList.add("hidden");
  document.getElementById("noticeBanner").classList.add("hidden");
  latestReport = preset.response;
  renderResults(preset.response);
}

async function runLiveScan() {
  if (!useLiveBackend) {
    loadPreset("deepfake");
    return;
  }

  const mediaFile = document.getElementById("mediaInput").files[0];
  const audioFile = document.getElementById("audioInput").files[0];
  const captionText = document.getElementById("captionInput").value.trim();

  if (!mediaFile && !audioFile && !captionText) {
    const notice = document.getElementById("noticeBanner");
    notice.textContent = "Please upload an image/video, upload an audio file, or paste a caption/claim first.";
    notice.classList.remove("hidden");
    return;
  }

  document.getElementById("emptyState").classList.add("hidden");
  document.getElementById("resultsPanel").classList.add("hidden");
  document.getElementById("noticeBanner").classList.add("hidden");
  document.getElementById("loadingState").classList.remove("hidden");

  try {
    const formData = new FormData();
    if (mediaFile) formData.append("media_file", mediaFile);
    if (audioFile) formData.append("audio_file", audioFile);
    if (captionText) formData.append("caption_text", captionText);

    const res = await fetch(`${BACKEND_BASE}/analyze`, { method: "POST", body: formData });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `Server returned ${res.status}`);

    latestReport = data;
    renderResults(data);
  } catch (err) {
    const notice = document.getElementById("noticeBanner");
    notice.textContent = `Scan error: ${err.message}. Check that uvicorn is running on port 8000.`;
    notice.classList.remove("hidden");
    document.getElementById("emptyState").classList.remove("hidden");
  } finally {
    document.getElementById("loadingState").classList.add("hidden");
  }
}

function renderResults(data) {
  const resultsPanel = document.getElementById("resultsPanel");
  const verdictCard = document.getElementById("verdictCard");
  const verdictTitle = document.getElementById("verdictTitle");
  const fakeScoreDisplay = document.getElementById("fakeScoreDisplay");
  const modeBadge = document.getElementById("modeBadge");

  verdictTitle.textContent = data.verdict.replaceAll("_", " ");
  fakeScoreDisplay.textContent = `${data.overall_fake_score.toFixed(1)}%`;
  document.getElementById("confidenceDisplay").textContent = `${data.confidence.toFixed(1)}%`;
  document.getElementById("latencyText").textContent = `Analyzed in ${data.processing_time_ms} ms`;

  const modeLabels = {
    HYBRID_AI_AND_SIGNAL: "LIVE HYBRID (GEMINI + SIGNAL)",
    SIGNAL_FORENSICS_ONLY: "SIGNAL FORENSICS ONLY",
    SIMULATED_PRESET: "SIMULATED PRESET"
  };
  modeBadge.textContent = modeLabels[data.analysis_mode] || data.analysis_mode;

  const notice = document.getElementById("noticeBanner");
  if (data.gemini_error) {
    notice.textContent = `AI note: ${data.gemini_error} — showing real local signal-forensics results instead.`;
    notice.classList.remove("hidden");
  }

  if (data.verdict === "AUTHENTIC") {
    verdictCard.className = "rounded-xl p-6 border bg-emerald-950/30 border-emerald-700/50 flex flex-wrap items-center justify-between gap-4";
    verdictTitle.className = "text-2xl font-extrabold mt-1 text-emerald-400";
    fakeScoreDisplay.className = "text-2xl font-bold text-emerald-400";
  } else if (data.verdict === "CROSS_MODAL_MISMATCH") {
    verdictCard.className = "rounded-xl p-6 border bg-amber-950/30 border-amber-700/50 flex flex-wrap items-center justify-between gap-4";
    verdictTitle.className = "text-2xl font-extrabold mt-1 text-amber-400";
    fakeScoreDisplay.className = "text-2xl font-bold text-amber-400";
  } else {
    verdictCard.className = "rounded-xl p-6 border bg-rose-950/30 border-rose-700/50 flex flex-wrap items-center justify-between gap-4";
    verdictTitle.className = "text-2xl font-extrabold mt-1 text-rose-400";
    fakeScoreDisplay.className = "text-2xl font-bold text-rose-400";
  }

  updateModality("visual", data.modalities.visual);
  updateModality("audio", data.modalities.audio);
  updateModality("text", data.modalities.text);

  // Transcript
  const transcriptBox = document.getElementById("transcriptBox");
  if (data.transcript && data.transcript.trim().length > 0) {
    document.getElementById("transcriptText").textContent = `"${data.transcript}"`;
    transcriptBox.classList.remove("hidden");
  } else {
    transcriptBox.classList.add("hidden");
  }

  // Video Frame Timeline
  const timelineBox = document.getElementById("timelineBox");
  const timelineBars = document.getElementById("timelineBars");
  timelineBars.innerHTML = "";
  if (data.frame_scores && data.frame_scores.length > 0) {
    data.frame_scores.forEach((fs) => {
      const row = document.createElement("div");
      row.className = "flex items-center gap-3 text-xs";
      const lbl = document.createElement("span");
      lbl.className = "w-24 text-slate-400 shrink-0";
      lbl.textContent = `t=${fs.timestamp_s}s (#${fs.frame_index})`;
      const track = document.createElement("div");
      track.className = "flex-1 bg-slate-800 h-2.5 rounded-full overflow-hidden";
      const fill = document.createElement("div");
      fill.className = fs.risk_score >= 60 ? "bg-rose-500 h-full" : fs.risk_score >= 35 ? "bg-amber-500 h-full" : "bg-emerald-500 h-full";
      fill.style.width = `${Math.min(100, Math.max(0, fs.risk_score))}%`;
      track.appendChild(fill);
      const val = document.createElement("span");
      val.className = "w-12 text-right font-semibold text-slate-200";
      val.textContent = `${fs.risk_score.toFixed(0)}%`;
      row.append(lbl, track, val);
      timelineBars.appendChild(row);
    });
    timelineBox.classList.remove("hidden");
  } else {
    timelineBox.classList.add("hidden");
  }

  // Flags (textContent prevents HTML injection)
  const flagsList = document.getElementById("flagsList");
  flagsList.innerHTML = "";
  if (!data.cross_modal_flags || data.cross_modal_flags.length === 0) {
    const li = document.createElement("li");
    li.className = "text-emerald-400";
    li.textContent = "No cross-modal contradictions or tampering anomalies detected.";
    flagsList.appendChild(li);
  } else {
    data.cross_modal_flags.forEach((flag) => {
      const li = document.createElement("li");
      li.className = "p-2.5 rounded-lg bg-slate-950 border border-slate-800 text-amber-200";
      li.textContent = `• ${flag}`;
      flagsList.appendChild(li);
    });
  }

  // Real ELA Heatmap
  const heatmapBox = document.getElementById("heatmapBox");
  if (data.ela_heatmap_base64) {
    document.getElementById("heatmapImg").src = `data:image/png;base64,${data.ela_heatmap_base64}`;
    heatmapBox.classList.remove("hidden");
  } else {
    heatmapBox.classList.add("hidden");
  }

  resultsPanel.classList.remove("hidden");
}

function updateModality(prefix, modData) {
  const analyzed = Boolean(modData && modData.analyzed);
  const score = analyzed ? Math.round(modData.fake_score) : 0;
  document.getElementById(`${prefix}Score`).textContent = analyzed ? `${score}%` : "N/A";
  document.getElementById(`${prefix}Bar`).style.width = `${score}%`;
  document.getElementById(`${prefix}Summary`).textContent = analyzed
    ? modData.summary
    : "Modality not provided in this scan.";
}

function downloadJsonReport() {
  if (!latestReport) return;
  const blob = new Blob([JSON.stringify(latestReport, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `verilens_forensic_report_${Date.now()}.json`;
  a.click();
  URL.revokeObjectURL(url);
}