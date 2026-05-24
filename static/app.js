// ===========================================================================
// Kokoro TTS Web UI
// ===========================================================================

const API = window.location.origin;
document.getElementById("api-base").textContent = API;
document.getElementById("docs-link").href = `${API}/docs`;

let voices = { builtin: [], mixed: [] };
let lastBlobUrl = null;
let lastMixBlobUrl = null;
let currentController = null;

// ─── Tabs ──────────────────────────────────────────────────────────────────
document.querySelectorAll(".tab").forEach(tab => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach(t => t.classList.remove("active"));
    document.querySelectorAll(".panel").forEach(p => p.classList.remove("active"));
    tab.classList.add("active");
    document.getElementById(`tab-${tab.dataset.tab}`).classList.add("active");
  });
});

// ─── Health ────────────────────────────────────────────────────────────────
async function checkHealth() {
  const dot = document.getElementById("status-dot");
  const txt = document.getElementById("status-text");
  try {
    const r = await fetch(`${API}/health`);
    if (r.ok) { dot.className = "dot ok"; txt.textContent = "online"; }
    else      { dot.className = "dot err"; txt.textContent = "error"; }
  } catch {
    dot.className = "dot err"; txt.textContent = "offline";
  }
}

// ─── Load voices ───────────────────────────────────────────────────────────
async function loadVoices() {
  try {
    const r = await fetch(`${API}/v1/voices`);
    voices = await r.json();
    populateVoiceSelect();
    populateVoiceLibrary();
    populateMixerVoiceOptions();
    populateMixedList();
  } catch (e) {
    console.error("Failed to load voices", e);
  }
}

function populateVoiceSelect() {
  const sel = document.getElementById("voice-select");
  sel.innerHTML = "";
  if (voices.mixed?.length) {
    const og = document.createElement("optgroup");
    og.label = "Mixed (saved)";
    voices.mixed.forEach(v => {
      const o = document.createElement("option");
      o.value = v.id;
      o.textContent = `${v.name}  (${v.id})`;
      o.dataset.type = "mixed";
      og.appendChild(o);
    });
    sel.appendChild(og);
  }
  const groups = {
    "American Female": [], "American Male": [],
    "British Female": [],  "British Male": [],
  };
  voices.builtin.forEach(v => {
    const langLabel = v.lang === "en-us" ? "American" : "British";
    const genderLabel = v.gender === "female" ? "Female" : "Male";
    groups[`${langLabel} ${genderLabel}`].push(v);
  });
  for (const [label, list] of Object.entries(groups)) {
    if (!list.length) continue;
    const og = document.createElement("optgroup");
    og.label = label;
    list.forEach(v => {
      const o = document.createElement("option");
      o.value = v.id;
      o.textContent = `${v.name}  (${v.id})`;
      og.appendChild(o);
    });
    sel.appendChild(og);
  }
  // Prefer af_heart if present
  if ([...sel.options].some(o => o.value === "af_heart")) sel.value = "af_heart";
  updateVoiceMeta();
}

function updateVoiceMeta() {
  const id = document.getElementById("voice-select").value;
  const meta = document.getElementById("voice-meta");
  const built = voices.builtin.find(v => v.id === id);
  const mix = voices.mixed.find(v => v.id === id);
  if (built) meta.textContent = `${built.lang.toUpperCase()} · ${built.gender}`;
  else if (mix) meta.textContent = `mixed · ${mix.blend}`;
  else meta.textContent = "—";
}
document.getElementById("voice-select").addEventListener("change", updateVoiceMeta);

// ─── Library ───────────────────────────────────────────────────────────────
function populateVoiceLibrary() {
  const grid = document.getElementById("voice-grid");
  const gender = document.getElementById("filter-gender").value;
  const lang   = document.getElementById("filter-lang").value;
  const search = document.getElementById("filter-search").value.toLowerCase();

  const filtered = voices.builtin.filter(v => {
    if (gender && v.gender !== gender) return false;
    if (lang && v.lang !== lang) return false;
    if (search && !v.name.toLowerCase().includes(search) && !v.id.includes(search)) return false;
    return true;
  });

  grid.innerHTML = "";
  if (!filtered.length) {
    grid.innerHTML = '<div class="hint">No voices match the filter.</div>';
    return;
  }
  filtered.forEach(v => {
    const card = document.createElement("div");
    card.className = "voice-card";
    card.innerHTML = `
      <div class="vname">${v.name}</div>
      <div class="vid">${v.id}</div>
      <div class="vmeta">
        <span class="badge">${v.lang.toUpperCase()}</span>
        <span class="badge">${v.gender}</span>
      </div>`;
    card.addEventListener("click", () => {
      document.getElementById("voice-select").value = v.id;
      updateVoiceMeta();
      document.querySelector('.tab[data-tab="generate"]').click();
    });
    grid.appendChild(card);
  });
}
["filter-gender", "filter-lang", "filter-search"].forEach(id =>
  document.getElementById(id).addEventListener("input", populateVoiceLibrary)
);

function populateMixedList() {
  const list = document.getElementById("mixed-list");
  if (!voices.mixed?.length) {
    list.innerHTML = '<div class="hint">No mixed voices yet. Create one in the Voice Mixer tab.</div>';
    return;
  }
  list.innerHTML = "";
  voices.mixed.forEach(v => {
    const row = document.createElement("div");
    row.className = "mixed-item";
    row.innerHTML = `
      <div class="info">
        <div class="mname">${v.name}</div>
        <div class="mblend">${v.id} · ${v.blend}</div>
      </div>
      <div class="actions">
        <button class="ghost" data-act="use">Use</button>
        <button class="danger" data-act="del">Delete</button>
      </div>`;
    row.querySelector('[data-act="use"]').addEventListener("click", () => {
      document.getElementById("voice-select").value = v.id;
      updateVoiceMeta();
      document.querySelector('.tab[data-tab="generate"]').click();
    });
    row.querySelector('[data-act="del"]').addEventListener("click", async () => {
      if (!confirm(`Delete "${v.name}"?`)) return;
      try {
        await fetch(`${API}/v1/voices/mixed/${v.id}`, { method: "DELETE" });
        await loadVoices();
      } catch (e) { alert("Delete failed: " + e); }
    });
    list.appendChild(row);
  });
}

// ─── Generate tab ──────────────────────────────────────────────────────────
const textInput = document.getElementById("text-input");
const charCount = document.getElementById("char-count");
const speedRange = document.getElementById("speed");
const speedVal = document.getElementById("speed-val");

function updateCharCount() { charCount.textContent = textInput.value.length; }
textInput.addEventListener("input", updateCharCount);
updateCharCount();

speedRange.addEventListener("input", () => {
  speedVal.textContent = `${(+speedRange.value).toFixed(2)}×`;
});

const btnGenerate = document.getElementById("btn-generate");
const btnDownload = document.getElementById("btn-download");
const btnStop = document.getElementById("btn-stop");
const errBox = document.getElementById("error");
const resultBox = document.getElementById("result");
const audioPlayer = document.getElementById("audio-player");
const genInfo = document.getElementById("gen-info");

function showError(msg) {
  errBox.textContent = msg;
  errBox.classList.remove("hidden");
}
function clearError() { errBox.classList.add("hidden"); }

btnGenerate.addEventListener("click", async () => {
  clearError();
  const text = textInput.value.trim();
  if (!text) return showError("Please enter some text.");

  const voice = document.getElementById("voice-select").value;
  const speed = +speedRange.value;
  const fmt = document.getElementById("format").value;
  const preprocess = document.getElementById("preprocess").checked;

  btnGenerate.disabled = true;
  btnGenerate.innerHTML = '<span class="spinner"></span> Generating…';
  btnStop.disabled = false;

  currentController = new AbortController();
  const t0 = performance.now();

  try {
    const r = await fetch(`${API}/v1/audio/speech`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: currentController.signal,
      body: JSON.stringify({
        model: "kokoro",
        input: text,
        voice,
        response_format: fmt,
        speed,
        preprocess_text: preprocess,
      }),
    });

    if (!r.ok) {
      const e = await r.json().catch(() => ({ detail: r.statusText }));
      throw new Error(e.detail || `HTTP ${r.status}`);
    }

    const blob = await r.blob();
    if (lastBlobUrl) URL.revokeObjectURL(lastBlobUrl);
    lastBlobUrl = URL.createObjectURL(blob);
    audioPlayer.src = lastBlobUrl;
    audioPlayer.play().catch(() => {});
    resultBox.classList.remove("hidden");
    btnDownload.disabled = false;
    btnDownload.dataset.ext = fmt;
    const ms = Math.round(performance.now() - t0);
    genInfo.textContent = `${(blob.size / 1024).toFixed(1)} KB · ${ms} ms · ${fmt.toUpperCase()}`;
  } catch (e) {
    if (e.name === "AbortError") showError("Generation cancelled.");
    else showError(e.message);
  } finally {
    btnGenerate.disabled = false;
    btnGenerate.innerHTML = '<span class="ico">▶</span> Generate';
    btnStop.disabled = true;
    currentController = null;
  }
});

btnStop.addEventListener("click", () => {
  if (currentController) currentController.abort();
});

btnDownload.addEventListener("click", () => {
  if (!lastBlobUrl) return;
  const a = document.createElement("a");
  a.href = lastBlobUrl;
  a.download = `kokoro-speech.${btnDownload.dataset.ext || "wav"}`;
  a.click();
});

// ─── Mixer ─────────────────────────────────────────────────────────────────
const mixRows = document.getElementById("mix-rows");
let mixerVoiceOptions = "";

function populateMixerVoiceOptions() {
  mixerVoiceOptions = voices.builtin
    .map(v => `<option value="${v.id}">${v.name} (${v.id})</option>`)
    .join("");
  // refresh existing rows
  document.querySelectorAll(".mix-row select").forEach(sel => {
    const cur = sel.value;
    sel.innerHTML = mixerVoiceOptions;
    if (cur) sel.value = cur;
  });
  if (!mixRows.children.length) {
    addMixRow("af_sky", 0.5);
    addMixRow("af_bella", 0.5);
  }
}

function addMixRow(voiceId = "", weight = 0.5) {
  const row = document.createElement("div");
  row.className = "mix-row";
  row.innerHTML = `
    <select>${mixerVoiceOptions}</select>
    <input type="number" class="weight" min="0.05" max="1" step="0.05" value="${weight}" />
    <span class="weight-label">weight</span>
    <button class="danger" title="Remove">✕</button>`;
  if (voiceId) row.querySelector("select").value = voiceId;
  row.querySelector("button").addEventListener("click", () => {
    if (mixRows.children.length <= 2) {
      alert("Need at least 2 voices for a mix.");
      return;
    }
    row.remove();
  });
  mixRows.appendChild(row);
}

function getMixComponents() {
  return [...mixRows.children].map(row => ({
    voice: row.querySelector("select").value,
    weight: parseFloat(row.querySelector(".weight").value) || 0.5,
  }));
}

document.getElementById("btn-add-voice").addEventListener("click", () => {
  if (mixRows.children.length >= 8) {
    alert("Maximum 8 voices per mix.");
    return;
  }
  addMixRow();
});

const mixError = document.getElementById("mix-error");
function showMixError(msg) { mixError.textContent = msg; mixError.classList.remove("hidden"); }
function clearMixError() { mixError.classList.add("hidden"); }

document.getElementById("btn-preview-mix").addEventListener("click", async (ev) => {
  clearMixError();
  const components = getMixComponents();
  if (components.length < 2) return showMixError("Need at least 2 voices.");
  const btn = ev.currentTarget;
  btn.disabled = true;
  btn.innerHTML = '<span class="spinner"></span> Previewing…';
  try {
    const url = `${API}/v1/voices/preview?text=${encodeURIComponent(
      "Hello! This is a preview of the blended voice."
    )}&response_format=wav`;
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(components),
    });
    if (!r.ok) {
      const e = await r.json().catch(() => ({ detail: r.statusText }));
      throw new Error(e.detail || `HTTP ${r.status}`);
    }
    const blob = await r.blob();
    if (lastMixBlobUrl) URL.revokeObjectURL(lastMixBlobUrl);
    lastMixBlobUrl = URL.createObjectURL(blob);
    const player = document.getElementById("mix-audio");
    player.src = lastMixBlobUrl;
    document.getElementById("mix-result").classList.remove("hidden");
    document.getElementById("mix-info").textContent = components
      .map(c => `${c.weight}×${c.voice}`).join(" + ");
    player.play().catch(() => {});
  } catch (e) {
    showMixError(e.message);
  } finally {
    btn.disabled = false;
    btn.innerHTML = "Preview";
  }
});

document.getElementById("btn-save-mix").addEventListener("click", async () => {
  clearMixError();
  const name = document.getElementById("mix-name").value.trim();
  if (!name) return showMixError("Give your mix a name.");
  const components = getMixComponents();
  if (components.length < 2) return showMixError("Need at least 2 voices.");
  try {
    const r = await fetch(`${API}/v1/voices/mix`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, components }),
    });
    if (!r.ok) {
      const e = await r.json().catch(() => ({ detail: r.statusText }));
      throw new Error(e.detail || `HTTP ${r.status}`);
    }
    const data = await r.json();
    document.getElementById("mix-name").value = "";
    await loadVoices();
    alert(`Saved as ${data.id}`);
  } catch (e) {
    showMixError(e.message);
  }
});

// ─── Boot ──────────────────────────────────────────────────────────────────
checkHealth();
loadVoices();
setInterval(checkHealth, 10000);
