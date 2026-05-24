"""
Kokoro TTS Server — OpenAI-compatible API
Endpoints:
  POST /v1/audio/speech        — Generate speech (OpenAI compatible)
  GET  /v1/voices              — List all available voices
  POST /v1/voices/mix          — Create / register a mixed voice
  GET  /v1/voices/mixed        — List saved mixed voices
  DELETE /v1/voices/mixed/{id} — Remove a saved mixed voice
"""

import io
import json
import logging
import re
import time
import uuid
from pathlib import Path
from typing import Annotated, Literal, Optional

import numpy as np
import soundfile as sf
import torch
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

# ── Kokoro imports ──────────────────────────────────────────────────────────
from kokoro import KPipeline          # streaming pipeline
# ────────────────────────────────────────────────────────────────────────────

# ── Local text preprocessing ────────────────────────────────────────────────
from text_processor import preprocess, preprocess_debug
# ────────────────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("kokoro-tts")

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------
app = FastAPI(
    title="Kokoro TTS Server",
    description="OpenAI-compatible TTS API backed by Kokoro",
    version="1.0.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# Static UI
# ---------------------------------------------------------------------------
# When running from source, static files live alongside this file.
# When packaged with PyInstaller, they live in sys._MEIPASS.
import sys
_BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
STATIC_DIR = _BASE_DIR / "static"
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def _root():
        return FileResponse(str(STATIC_DIR / "index.html"))

# ---------------------------------------------------------------------------
# Built-in Kokoro voices
# ---------------------------------------------------------------------------
BUILTIN_VOICES: dict[str, dict] = {
    # American Female
    "af_heart":   {"name": "Heart",   "lang": "en-us", "gender": "female"},
    "af_bella":   {"name": "Bella",   "lang": "en-us", "gender": "female"},
    "af_nicole":  {"name": "Nicole",  "lang": "en-us", "gender": "female"},
    "af_aoede":   {"name": "Aoede",   "lang": "en-us", "gender": "female"},
    "af_kore":    {"name": "Kore",    "lang": "en-us", "gender": "female"},
    "af_sarah":   {"name": "Sarah",   "lang": "en-us", "gender": "female"},
    "af_nova":    {"name": "Nova",    "lang": "en-us", "gender": "female"},
    "af_sky":     {"name": "Sky",     "lang": "en-us", "gender": "female"},
    "af_alloy":   {"name": "Alloy",   "lang": "en-us", "gender": "female"},
    "af_jessica": {"name": "Jessica", "lang": "en-us", "gender": "female"},
    "af_river":   {"name": "River",   "lang": "en-us", "gender": "female"},
    # American Male
    "am_michael": {"name": "Michael", "lang": "en-us", "gender": "male"},
    "am_fenrir":  {"name": "Fenrir",  "lang": "en-us", "gender": "male"},
    "am_puck":    {"name": "Puck",    "lang": "en-us", "gender": "male"},
    "am_echo":    {"name": "Echo",    "lang": "en-us", "gender": "male"},
    "am_eric":    {"name": "Eric",    "lang": "en-us", "gender": "male"},
    "am_liam":    {"name": "Liam",    "lang": "en-us", "gender": "male"},
    "am_onyx":    {"name": "Onyx",    "lang": "en-us", "gender": "male"},
    "am_adam":    {"name": "Adam",    "lang": "en-us", "gender": "male"},
    "am_leo":     {"name": "Leo",     "lang": "en-us", "gender": "male"},
    # British Female
    "bf_emma":    {"name": "Emma",    "lang": "en-gb", "gender": "female"},
    "bf_isabella":{"name": "Isabella","lang": "en-gb", "gender": "female"},
    "bf_alice":   {"name": "Alice",   "lang": "en-gb", "gender": "female"},
    "bf_lily":    {"name": "Lily",    "lang": "en-gb", "gender": "female"},
    # British Male
    "bm_george":  {"name": "George",  "lang": "en-gb", "gender": "male"},
    "bm_lewis":   {"name": "Lewis",   "lang": "en-gb", "gender": "male"},
    "bm_daniel":  {"name": "Daniel",  "lang": "en-gb", "gender": "male"},
    "bm_fable":   {"name": "Fable",   "lang": "en-gb", "gender": "male"},
}

# ---------------------------------------------------------------------------
# Persistent mixed-voice store  (voices/mixed.json)
# ---------------------------------------------------------------------------
# When packaged as an exe, write next to the exe; from source, in cwd.
import sys as _sys
if getattr(_sys, "frozen", False):
    _DATA_ROOT = Path(_sys.executable).parent
else:
    _DATA_ROOT = Path.cwd()
VOICES_DIR = _DATA_ROOT / "voices"
VOICES_DIR.mkdir(exist_ok=True)
MIXED_STORE_PATH = VOICES_DIR / "mixed.json"


def _load_mixed() -> dict:
    if not MIXED_STORE_PATH.exists():
        return {}
    data = json.loads(MIXED_STORE_PATH.read_text())
    # Migrate old records that only stored a blend string
    _BLEND_RE = re.compile(r"(?:(\d+(?:\.\d+)?)\s*\*)?\s*([a-z0-9_]+)", re.IGNORECASE)
    changed = False
    for vid, rec in data.items():
        if rec.get("components"):
            continue
        blend = rec.get("blend", "")
        comps = []
        for w, v in _BLEND_RE.findall(blend):
            if v in BUILTIN_VOICES:
                comps.append({"voice": v, "weight": float(w) if w else 1.0})
        if comps:
            rec["components"] = comps
            changed = True
    if changed:
        MIXED_STORE_PATH.write_text(json.dumps(data, indent=2))
    return data


def _save_mixed(store: dict) -> None:
    MIXED_STORE_PATH.write_text(json.dumps(store, indent=2))


mixed_voices: dict[str, dict] = _load_mixed()   # id -> {name, blend, created_at}

# ---------------------------------------------------------------------------
# Kokoro pipeline (lazy-loaded once)
# ---------------------------------------------------------------------------
_pipeline: Optional[KPipeline] = None


def get_pipeline() -> KPipeline:
    global _pipeline
    if _pipeline is None:
        log.info("Loading Kokoro pipeline …")
        _pipeline = KPipeline(lang_code="a")   # 'a' = English (auto)
        log.info("Kokoro pipeline ready.")
    return _pipeline

# ---------------------------------------------------------------------------
# Voice-blend helpers
# ---------------------------------------------------------------------------
# Important: Kokoro's KPipeline.load_voice only supports
#   - a single voice name             ("af_bella")
#   - comma-separated equal averaging ("af_bella,af_jessica")
#   - a pre-built torch.FloatTensor
# It does NOT parse weighted expressions like "0.6*af_sky+0.4*af_bella",
# so for weighted blends we materialise the tensor ourselves and pass it
# directly to the pipeline.

def _format_blend_display(components: list[dict]) -> str:
    """Human-readable display string for a blend (storage / UI only)."""
    total = sum(c["weight"] for c in components) or 1.0
    return " + ".join(f"{c['weight']/total:.2f}*{c['voice']}" for c in components)


def _build_blend_tensor(components: list[dict]) -> "torch.FloatTensor":
    """Produce a weighted-average voice embedding tensor."""
    pipe = get_pipeline()
    weights = torch.tensor(
        [float(c["weight"]) for c in components], dtype=torch.float32
    )
    weights = weights / weights.sum()
    packs = [pipe.load_single_voice(c["voice"]) for c in components]
    stacked = torch.stack(packs)  # (n_voices, *voice_shape)
    # Broadcast weights across remaining dims
    w = weights.view(-1, *([1] * (stacked.ndim - 1))).to(stacked.dtype)
    return (stacked * w).sum(dim=0)


def resolve_voice(voice_id: str):
    """
    Translate a voice_id (which may be a saved mixed-voice id) to something
    Kokoro can consume: a string for built-ins / native comma-mixes, or a
    torch.FloatTensor for weighted blends.
    """
    # Saved mixed voice -> build the weighted tensor from its components
    if voice_id in mixed_voices:
        rec = mixed_voices[voice_id]
        comps = rec.get("components")
        if not comps:
            raise ValueError(
                f"Mixed voice {voice_id!r} has no components stored. "
                "Re-create it from the Voice Mixer."
            )
        return _build_blend_tensor(comps)
    # Built-in voice
    if voice_id in BUILTIN_VOICES:
        return voice_id
    # Native equal-mean blend, e.g. "af_bella,af_jessica"
    if "," in voice_id:
        parts = [p.strip() for p in voice_id.split(",") if p.strip()]
        if all(p in BUILTIN_VOICES for p in parts):
            return voice_id
    raise ValueError(f"Unknown voice: {voice_id!r}")


# ---------------------------------------------------------------------------
# Audio helpers
# ---------------------------------------------------------------------------
SAMPLE_RATE = 24_000   # Kokoro default

FORMAT_MIME = {
    "mp3":  "audio/mpeg",
    "wav":  "audio/wav",
    "flac": "audio/flac",
    "opus": "audio/ogg; codecs=opus",
    "aac":  "audio/aac",
    "pcm":  "audio/pcm",
}


def audio_to_bytes(audio: np.ndarray, fmt: str) -> bytes:
    buf = io.BytesIO()
    if fmt == "pcm":
        buf.write(audio.astype(np.float32).tobytes())
    elif fmt == "wav":
        sf.write(buf, audio, SAMPLE_RATE, format="WAV")
    elif fmt == "flac":
        sf.write(buf, audio, SAMPLE_RATE, format="FLAC")
    elif fmt == "mp3":
        sf.write(buf, audio, SAMPLE_RATE, format="MP3")
    elif fmt in ("opus", "aac"):
        # soundfile doesn't handle opus/aac natively;
        # fall back to WAV so the server never crashes
        log.warning("Format %s not natively supported; returning WAV", fmt)
        sf.write(buf, audio, SAMPLE_RATE, format="WAV")
    else:
        sf.write(buf, audio, SAMPLE_RATE, format="WAV")
    buf.seek(0)
    return buf.read()


def generate_audio(text: str, voice, speed: float) -> np.ndarray:
    """
    `voice` may be a string (built-in id or comma-mean blend) or a
    pre-computed torch.FloatTensor (weighted blend).
    """
    pipe = get_pipeline()
    chunks = []
    for _, _, audio in pipe(text, voice=voice, speed=speed):
        if audio is not None:
            chunks.append(audio.numpy() if isinstance(audio, torch.Tensor) else audio)
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks)


# ===========================================================================
# Pydantic models
# ===========================================================================

class SpeechRequest(BaseModel):
    model: str = Field(default="kokoro", description="Model name (ignored, always Kokoro)")
    input: str = Field(..., description="Text to synthesize")
    voice: str = Field(default="af_heart", description="Voice ID or blend expression")
    response_format: Literal["mp3", "wav", "flac", "opus", "aac", "pcm"] = "mp3"
    speed: float = Field(default=1.0, ge=0.25, le=4.0)
    preprocess_text: bool = Field(
        default=True,
        description=(
            "Run text through the TTS preprocessor: strips emojis, invisible chars, "
            "expands numbers/currency/dates/symbols to spoken words."
        ),
    )

    @field_validator("input")
    @classmethod
    def input_not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("input text must not be empty")
        return v


class VoiceComponent(BaseModel):
    voice: str = Field(..., description="Built-in voice ID, e.g. 'af_sky'")
    weight: float = Field(default=1.0, gt=0, le=1.0)

    @field_validator("voice")
    @classmethod
    def voice_must_exist(cls, v: str) -> str:
        if v not in BUILTIN_VOICES:
            raise ValueError(f"Unknown built-in voice: {v!r}")
        return v


class CreateMixedVoiceRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=64, description="Friendly name for this mix")
    components: list[VoiceComponent] = Field(..., min_length=2, max_length=8)


class UpdateVoiceRequest(BaseModel):
    """PATCH /v1/voices/mixed/{id} — update name or weights"""
    name: Optional[str] = Field(default=None, min_length=1, max_length=64)
    components: Optional[list[VoiceComponent]] = Field(default=None, min_length=2, max_length=8)


# ===========================================================================
# Routes
# ===========================================================================

# ── Health ──────────────────────────────────────────────────────────────────
@app.get("/health", tags=["System"])
def health():
    return {"status": "ok", "time": time.time()}


# ── OpenAI-compatible TTS ────────────────────────────────────────────────────
@app.post(
    "/v1/audio/speech",
    tags=["TTS"],
    summary="Generate speech (OpenAI compatible)",
    response_class=StreamingResponse,
)
def create_speech(req: SpeechRequest):
    try:
        voice = resolve_voice(req.voice)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # ── Text preprocessing ─────────────────────────────────────────────────
    raw_text = req.input
    if req.preprocess_text:
        cleaned_text = preprocess(raw_text)
        if not cleaned_text.strip():
            raise HTTPException(
                status_code=422,
                detail="After preprocessing, the input text is empty (contained only emojis/symbols?).",
            )
        if cleaned_text != raw_text:
            log.info("Preprocessed text: %r → %r", raw_text[:80], cleaned_text[:80])
    else:
        cleaned_text = raw_text

    log.info("TTS | voice=%s | speed=%.2f | chars=%d", req.voice, req.speed, len(cleaned_text))

    try:
        audio = generate_audio(cleaned_text, voice, req.speed)
    except Exception as exc:
        log.exception("TTS generation failed")
        raise HTTPException(status_code=500, detail=f"TTS error: {exc}")

    audio_bytes = audio_to_bytes(audio, req.response_format)
    mime = FORMAT_MIME.get(req.response_format, "audio/wav")

    return StreamingResponse(
        io.BytesIO(audio_bytes),
        media_type=mime,
        headers={
            "Content-Disposition": f'attachment; filename="speech.{req.response_format}"',
            "X-Preprocessed-Text": cleaned_text[:200],   # handy for debugging
        },
    )


# ── List all voices ──────────────────────────────────────────────────────────
@app.get("/v1/voices", tags=["Voices"], summary="List all voices (built-in + mixed)")
def list_voices(
    gender: Annotated[Optional[str], Query(description="Filter by gender")] = None,
    lang: Annotated[Optional[str], Query(description="Filter by language code")] = None,
):
    builtin = []
    for vid, meta in BUILTIN_VOICES.items():
        if gender and meta["gender"] != gender:
            continue
        if lang and meta["lang"] != lang:
            continue
        builtin.append({"id": vid, "type": "builtin", **meta})

    mixed = [
        {
            "id": mid,
            "type": "mixed",
            "name": mv["name"],
            "blend": mv["blend"],
            "created_at": mv["created_at"],
        }
        for mid, mv in mixed_voices.items()
    ]

    return {"builtin": builtin, "mixed": mixed}


# ── Create mixed voice ───────────────────────────────────────────────────────
@app.post("/v1/voices/mix", tags=["Voices"], summary="Create a mixed voice", status_code=201)
def create_mixed_voice(req: CreateMixedVoiceRequest):
    components = [c.model_dump() for c in req.components]
    blend = _format_blend_display(components)
    vid = f"mix_{uuid.uuid4().hex[:8]}"
    record = {
        "name": req.name,
        "blend": blend,
        "components": components,
        "created_at": int(time.time()),
    }
    mixed_voices[vid] = record
    _save_mixed(mixed_voices)
    log.info("Created mixed voice %s  blend=%s", vid, blend)
    return {"id": vid, **record}


# ── List mixed voices ────────────────────────────────────────────────────────
@app.get("/v1/voices/mixed", tags=["Voices"], summary="List saved mixed voices")
def list_mixed_voices():
    return [{"id": k, **v} for k, v in mixed_voices.items()]


# ── Get one mixed voice ──────────────────────────────────────────────────────
@app.get("/v1/voices/mixed/{voice_id}", tags=["Voices"], summary="Get a mixed voice by ID")
def get_mixed_voice(voice_id: str):
    if voice_id not in mixed_voices:
        raise HTTPException(status_code=404, detail="Mixed voice not found")
    return {"id": voice_id, **mixed_voices[voice_id]}


# ── Update mixed voice ───────────────────────────────────────────────────────
@app.patch("/v1/voices/mixed/{voice_id}", tags=["Voices"], summary="Update name or weights")
def update_mixed_voice(voice_id: str, req: UpdateVoiceRequest):
    if voice_id not in mixed_voices:
        raise HTTPException(status_code=404, detail="Mixed voice not found")
    rec = mixed_voices[voice_id]
    if req.name is not None:
        rec["name"] = req.name
    if req.components is not None:
        comps = [c.model_dump() for c in req.components]
        rec["blend"] = _format_blend_display(comps)
        rec["components"] = comps
    rec["updated_at"] = int(time.time())
    _save_mixed(mixed_voices)
    return {"id": voice_id, **rec}


# ── Delete mixed voice ───────────────────────────────────────────────────────
@app.delete(
    "/v1/voices/mixed/{voice_id}",
    tags=["Voices"],
    summary="Delete a mixed voice",
    status_code=204,
)
def delete_mixed_voice(voice_id: str):
    if voice_id not in mixed_voices:
        raise HTTPException(status_code=404, detail="Mixed voice not found")
    del mixed_voices[voice_id]
    _save_mixed(mixed_voices)
    log.info("Deleted mixed voice %s", voice_id)


# ── Convenience: test a blend without saving ─────────────────────────────────
@app.post(
    "/v1/voices/preview",
    tags=["Voices"],
    summary="Preview a voice blend without saving",
    response_class=StreamingResponse,
)
def preview_blend(
    components: list[VoiceComponent],
    text: str = Query(default="Hello! This is a preview of the blended voice."),
    speed: float = Query(default=1.0, ge=0.25, le=4.0),
    response_format: Literal["mp3", "wav", "flac", "pcm"] = Query(default="wav"),
):
    comps = [c.model_dump() for c in components]
    try:
        voice = _build_blend_tensor(comps)
        audio = generate_audio(text, voice, speed)
    except Exception as exc:
        log.exception("Blend preview failed")
        raise HTTPException(status_code=500, detail=str(exc))
    audio_bytes = audio_to_bytes(audio, response_format)
    mime = FORMAT_MIME.get(response_format, "audio/wav")
    return StreamingResponse(io.BytesIO(audio_bytes), media_type=mime)

# ── Text preprocessing debug ─────────────────────────────────────────────────
@app.post(
    "/v1/tts/preprocess",
    tags=["TTS"],
    summary="Preview text preprocessing without generating audio",
)
def preview_preprocess(
    text: str = Query(..., description="Raw text to inspect"),
):
    """
    Shows how the preprocessor transforms your text, step by step.
    Useful for checking that numbers, emojis, and symbols expand correctly
    before committing to a full TTS call.
    """
    from text_processor import preprocess_debug
    return preprocess_debug(text)