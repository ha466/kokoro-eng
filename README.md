# Kokoro TTS Server

OpenAI-compatible TTS REST API powered by [Kokoro](https://github.com/hexgrad/kokoro).  
Supports **voice mixing**, **voice ID management**, and runs as a persistent background service.

---

## Quick start

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Start server in background (default port 8880)
bash start.sh

# Stop it
bash stop.sh
```

Interactive API docs available at **http://localhost:8880/docs**

---

## Auto-start on boot (Linux systemd)

```bash
# Edit kokoro-tts.service → set User and WorkingDirectory
sudo cp kokoro-tts.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now kokoro-tts
sudo journalctl -u kokoro-tts -f        # watch logs
```

---

## Endpoints

### POST `/v1/audio/speech`  ← OpenAI compatible
Generate speech. Drop-in replacement for `https://api.openai.com/v1/audio/speech`.

```bash
curl http://localhost:8880/v1/audio/speech \
  -H "Content-Type: application/json" \
  -d '{
    "model": "kokoro",
    "input": "Hello from Kokoro!",
    "voice": "af_heart",
    "response_format": "wav",
    "speed": 1.0
  }' \
  --output speech.wav
```

| Field | Default | Notes |
|---|---|---|
| `model` | `"kokoro"` | Ignored — always Kokoro |
| `input` | required | Text to speak |
| `voice` | `"af_heart"` | Built-in ID, saved mix ID, or raw blend like `0.6*af_sky+0.4*af_bella` |
| `response_format` | `"mp3"` | `mp3 / wav / flac / opus / aac / pcm` |
| `speed` | `1.0` | `0.25 – 4.0` |

---

### GET `/v1/voices`
List all built-in and mixed voices.

```bash
curl "http://localhost:8880/v1/voices"
curl "http://localhost:8880/v1/voices?gender=female&lang=en-us"
```

Built-in voices (prefix key):
- `af_*` — American Female (heart, bella, nicole, sky, sarah, nova, alloy …)
- `am_*` — American Male  (michael, fenrir, puck, echo, adam, leo …)
- `bf_*` — British Female (emma, isabella, alice, lily)
- `bm_*` — British Male   (george, lewis, daniel, fable)

---

### POST `/v1/voices/mix`  ← **Voice mixing**
Blend two or more voices with custom weights. Weights are auto-normalised.

```bash
# 60 % Sky + 40 % Bella
curl -X POST http://localhost:8880/v1/voices/mix \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Sky-Bella blend",
    "components": [
      {"voice": "af_sky",   "weight": 0.6},
      {"voice": "af_bella", "weight": 0.4}
    ]
  }'
# → { "id": "mix_a1b2c3d4", "blend": "0.6000*af_sky+0.4000*af_bella", ... }
```

Use the returned `id` as the `voice` field in `/v1/audio/speech`.

```bash
curl http://localhost:8880/v1/audio/speech \
  -H "Content-Type: application/json" \
  -d '{"input": "Testing my custom blend.", "voice": "mix_a1b2c3d4"}' \
  --output blend.wav
```

---

### PATCH `/v1/voices/mixed/{id}`
Update name or weights of an existing mix.

```bash
curl -X PATCH http://localhost:8880/v1/voices/mixed/mix_a1b2c3d4 \
  -H "Content-Type: application/json" \
  -d '{
    "name": "New name",
    "components": [
      {"voice": "af_sky",   "weight": 0.3},
      {"voice": "af_bella", "weight": 0.7}
    ]
  }'
```

### DELETE `/v1/voices/mixed/{id}`
```bash
curl -X DELETE http://localhost:8880/v1/audio/mixed/mix_a1b2c3d4
```

---

### POST `/v1/voices/preview`
Test a blend instantly without saving it.

```bash
curl -X POST "http://localhost:8880/v1/voices/preview?text=Hello+world&response_format=wav" \
  -H "Content-Type: application/json" \
  -d '[{"voice":"af_sky","weight":0.5},{"voice":"am_echo","weight":0.5}]' \
  --output preview.wav
```

---

## Using with OpenAI Python SDK

```python
from openai import OpenAI

client = OpenAI(
    base_url="http://localhost:8880/v1",
    api_key="not-needed",        # Kokoro needs no key
)

response = client.audio.speech.create(
    model="kokoro",
    voice="af_heart",            # or a saved mix ID like "mix_a1b2c3d4"
    input="Hello from the Kokoro TTS server!",
    response_format="wav",
)
response.stream_to_file("output.wav")
```

---

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `PORT` | `8880` | Listening port |
| `HOST` | `0.0.0.0` | Bind address |
| `LOG_FILE` | `kokoro-tts.log` | Log file path (start.sh only) |

---

## Voice mixing — how it works

Kokoro supports linear interpolation of voice embeddings at inference time.
The blend string `0.6*af_sky+0.4*af_bella` is passed directly to the pipeline,
which computes a weighted average of the two speaker embeddings before synthesis.
You can mix up to 8 voices. Weights are normalised automatically.

---

## Web UI

When the server is running, open **http://localhost:8880/** in any browser.
The UI lets you generate speech, blend voices with live previews, and manage
your saved voice library — no curl required.

---

## Desktop app (native window)

Run the UI in a native window without opening a browser:

```bash
pip install -r requirements.txt -r requirements-desktop.txt
python desktop_app.py
```

Useful flags:
- `--port 9000` &nbsp;use a specific port (auto-falls back if taken)
- `--browser` &nbsp; open in default browser instead of native window
- `--no-window` &nbsp;run as headless server only

---

## Build a Windows .exe

```bat
build_exe.bat
```

This will:
1. Install build deps (`pywebview`, `pyinstaller`)
2. Run PyInstaller against `kokoro_tts.spec`
3. Produce `dist\KokoroTTS\KokoroTTS.exe`

Notes:
- The build is a folder bundle (recommended) because the ML stack is large
  (~1.5–2 GB on disk). You can zip `dist\KokoroTTS\` and ship that.
- First launch will download Kokoro model weights into the user's HuggingFace
  cache (`%USERPROFILE%\.cache\huggingface`). Subsequent launches are offline.
- Saved mixed voices are written to `voices\mixed.json` next to the exe.
- To get a debug console, change `console=False` to `console=True` in
  `kokoro_tts.spec`.
