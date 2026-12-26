/* Companion-only performance controls. User strings enter textContent/value, never HTML. */
import { avatarVoiceRequest } from "./avatar-voice.js?v=1";
let state = null,
  getViewer = () => null,
  lastChoice = new Map(),
  motionTimer = null;
const endpoint = "/api/companion/studio";
export function bindPerformanceViewer(getter) {
  getViewer = getter;
}
async function api(path = "", body) {
  const response = await fetch(endpoint + path, {
    ...(body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : {}),
  });
  const data = await response.json();
  if (!response.ok)
    throw Error(data.detail || data.error || "Companion settings unavailable.");
  return data;
}
const option = (label, value) => new Option(label, value);
export function weightedChoice(entries, last, random = Math.random) {
  const alternatives = entries.filter(
    (row) => row.expression + "\0" + row.motion !== last,
  );
  const choices = alternatives.length ? alternatives : entries;
  if (!choices.length) return null;
  let at = random() * choices.reduce((sum, row) => sum + row.weight, 0);
  for (const row of choices) {
    at -= row.weight;
    if (at < 0) return row;
  }
  return choices.at(-1);
}
export function applySentencePerformance(
  performance,
  { preserveMotion = false } = {},
) {
  const v = getViewer();
  if (
    !performance ||
    !v ||
    v.replyEmotion?.() === "off" ||
    v.areAiExpressionsAutomatic?.() === false
  )
    return;
  if ((v.userTracking || v.vtuberTrackingMode) && !v.companionTracking) return;
  if (v.manualExpression || v.manualExpressions?.size) return;
  v.setEmotionFromText?.("", performance.emotion);
  v.reactionExpressions?.begin("", performance.emotion);
  if (!state?.profile.banks_enabled) return;
  const rows = state.profile.banks[state.avatar_key]?.[performance.key] || [];
  const available = v.getMorphNames?.() || [];
  const motions = v.live2d?.avatar?.internalModel?.settings?.motions || {};
  const motionExists = (row) =>
    !row.motion ||
    (v.live2d
      ? Object.hasOwn(motions, row.motion)
      : [
          "groove",
          "step",
          "wave",
          "twist",
          "disco",
          "march",
          "hand_left",
          "hand_right",
          "hands_both",
        ].includes(row.motion));
  const valid = rows.filter(
    (row) =>
      (!row.expression || available.includes(row.expression)) &&
      motionExists(row),
  );
  const key = state.avatar_key + performance.key,
    chosen = weightedChoice(valid, lastChoice.get(key));
  if (!chosen) return;
  lastChoice.set(key, chosen.expression + "\0" + chosen.motion);
  if (lastChoice.size > 500) lastChoice.clear();
  if (chosen.expression && v.reactionExpressions) {
    v.reactionExpressions.clear();
    v.reactionExpressions.root = v.live2d || v.model;
    v.reactionExpressions.entries = [
      { name: chosen.expression, weight: 0, target: 1 },
    ];
  }
  if (chosen.motion && !preserveMotion && !v.dance?.active) {
    if (v.live2d) void v.live2d.forceMotion(chosen.motion);
    else {
      v.dance?.start(chosen.motion);
      const active = v.dance?.active;
      clearTimeout(motionTimer);
      motionTimer = setTimeout(() => {
        if (active && v.dance?.active === active) v.dance.stop();
      }, 3500);
    }
  }
}
export function applyListeningReaction(event) {
  if (
    !state?.profile.roles.enabled ||
    document.body.classList.contains("agent-mode") ||
    document.body.classList.contains("vtuber-mode")
  )
    return;
  const v = getViewer();
  if (
    !v ||
    v.areAiExpressionsAutomatic?.() === false ||
    v.manualExpression ||
    v.manualExpressions?.size
  )
    return;
  v.setEmotionFromText?.("", event.detail.emotion);
  v.reactionExpressions?.begin("", event.detail.emotion);
}
export function performancePause(seconds, signal) {
  return new Promise((resolve) => {
    if (signal?.aborted) return resolve();
    const done = () => {
      clearTimeout(timer);
      signal?.removeEventListener("abort", done);
      resolve();
    };
    const timer = setTimeout(
      done,
      Math.max(0, Math.min(1, seconds || 0)) * 1000,
    );
    signal?.addEventListener("abort", done, { once: true });
  });
}

export async function dialogueRequest(path, options) {
  const payload = JSON.parse(options.body || "{}");
  if (
    !state?.profile.roles.enabled ||
    payload.surface === "agent" ||
    payload.ai_vtuber ||
    payload.screen_reaction ||
    payload.camera_reaction
  )
    return fetch(path, options);
  const response = await fetch(endpoint + "/dialogue", options);
  if (!response.ok) return response;
  const reader = response.body.getReader(),
    decoder = new TextDecoder();
  let pending = "",
    final = null;
  try {
    while (true) {
      const { value, done } = await reader.read();
      pending += decoder.decode(value || new Uint8Array(), { stream: !done });
      const lines = pending.split("\n");
      pending = lines.pop();
      if (pending.length > 2000000)
        throw Error("Conversation stream was too large.");
      for (const line of lines) {
        if (!line.trim()) continue;
        const event = JSON.parse(line);
        if (options.signal?.aborted)
          throw new DOMException("Reply stopped", "AbortError");
        if (event.type === "reaction")
          window.dispatchEvent(
            new CustomEvent("sakura-companion-reaction", { detail: event }),
          );
        if (event.type === "error") throw Error(event.error);
        if (event.type === "final") final = event.data;
      }
      if (done) break;
    }
  } finally {
    reader.releaseLock();
  }
  if (!final) throw Error("The conversation ended without an answer.");
  return { ok: !final.error, json: async () => final };
}

export function installCompanionPerformance(host) {
  if (
    !host ||
    window.SAKURA_EDITION === "vtuber" ||
    host.querySelector("[data-companion-performance]")
  )
    return;
  window.addEventListener("sakura-companion-reaction", applyListeningReaction);
  window.addEventListener(
    "pagehide",
    () => {
      clearTimeout(motionTimer);
      window.removeEventListener(
        "sakura-companion-reaction",
        applyListeningReaction,
      );
    },
    { once: true },
  );
  const card = document.createElement("details");
  card.className = "studio-card";
  card.dataset.companionPerformance = "";
  card.innerHTML = `<summary><strong>Expressive companion &amp; pronunciation</strong></summary>
 <p>Optional conversation roles, voice delivery and animation. Changes apply to Companion mode.</p>
 <p data-status role="status"></p><button type="button" data-refresh>Refresh models and avatar</button>
 <h4>Pronunciation</h4><p>Keep the real spelling in chat; change only how speech says a name.</p>
 <label>Written name<input data-written maxlength="64"></label><label>Say it as<input data-spoken maxlength="128"></label>
 <label>Language<select data-language><option>All</option><option>English</option><option>Hindi</option><option>Hinglish</option></select></label>
 <button type="button" data-add-word>Add pronunciation</button><button type="button" data-preview-word>Hear preview</button><div data-words></div>
 <h4>Sentence performance</h4><label><input type="checkbox" data-performance> Match face and voice delivery to each spoken phrase</label>
 <p>Kokoro supports voice and rate changes. Trained emotional acting depends on the voice engine.</p>
 <label>Emotion &amp; register<select data-emotion></select></label><label>Voice<select data-voice></select></label>
 <label>Rate adjustment (%)<input data-rate type="number" min="-20" max="20" value="0"></label>
 <label>Pause after phrase (seconds)<input data-pause type="number" min="0" max="1" step="0.05" value="0.1"></label>
 <button type="button" data-save-voice>Save emotional voice</button>
 <h4>Animation bank for this avatar</h4><p data-avatar></p><label><input type="checkbox" data-banks-enabled> Use my per-avatar animation banks</label>
 <label>Expression<select data-expression></select></label><label>Motion<select data-motion></select></label>
 <label>Choice weight<input data-weight type="number" min="1" max="100" value="50"></label>
 <button type="button" data-add-bank>Add choice for selected emotion</button><button type="button" data-clear-bank>Clear this emotion bank</button><p data-bank-status></p>
 <h4>Conversation models</h4><label><input type="checkbox" data-roles-enabled> Enable optional reaction and dialogue model roles</label>
 <p>Extra roles apply to Friend conversations. Calls use the selected providers. Local roles share the main dialogue model to keep VRAM bounded. Reactions can time out without stopping the main answer.</p>
 <label>Reaction model<select data-role="reaction"></select></label><label>Main dialogue model<select data-role="dialogue"></select></label>
 <label><input type="checkbox" data-reflections> Enable a brief background pacing coach</label><label>Coach model<select data-role="reflection"></select></label>
 <p>The coach keeps only a pacing category, never a fabricated memory or hidden reasoning.</p>
 <details><summary>Character prompts &amp; virtual routines</summary><p>Style guidance cannot grant tools, change permissions or declare actions completed.</p>
 <label>Reaction style<textarea data-prompt="reaction" maxlength="2400" rows="3"></textarea></label>
 <label>Dialogue character<textarea data-prompt="dialogue" maxlength="2400" rows="4"></textarea></label>
 <label>Coaching style<textarea data-prompt="reflection" maxlength="2400" rows="3"></textarea></label>
 <button type="button" data-reset-prompts>Restore default prompts</button>
 <label><input type="checkbox" data-routine-enabled> Use my fictional virtual-room ambience</label>
 <p>These are explicitly fictional scene cues, not real activities or saved facts.</p>
 <label>Morning<textarea data-routine="morning" maxlength="500" rows="2"></textarea></label>
 <label>Afternoon<textarea data-routine="afternoon" maxlength="500" rows="2"></textarea></label>
 <label>Evening<textarea data-routine="evening" maxlength="500" rows="2"></textarea></label>
 <label>Night<textarea data-routine="night" maxlength="500" rows="2"></textarea></label></details>
 <label><input type="checkbox" data-helper> Show Sakura's task-helper avatar</label>
 <button type="button" data-save>Save Companion performance settings</button>`;
  host.append(card);
  const field = (name) => card.querySelector("[data-" + name + "]"),
    status = field("status");
  let busy = false;
  for (const element of card.querySelectorAll(
    "input:not([type=checkbox]),select,textarea",
  ))
    element.style.cssText =
      "width:100%;max-width:100%;box-sizing:border-box;margin:6px 0 10px";
  async function work(action) {
    if (busy) return;
    busy = true;
    try {
      if (!state) await refresh();
      await action();
      status.textContent = "Saved. Companion settings are up to date.";
    } catch (error) {
      status.textContent = error.message;
    } finally {
      busy = false;
    }
  }
  function bankLabel() {
    const rows =
      state?.profile.banks[state.avatar_key]?.[field("emotion").value] || [];
    field("bank-status").textContent =
      rows.length +
      " choices · " +
      rows.map((row) => row.expression || row.motion).join(", ");
  }
  function showVoice() {
    const row = state.profile.voice_map[field("emotion").value] || {};
    field("voice").value = row.voice || "";
    field("rate").value = row.rate || 0;
    field("pause").value = row.pause ?? 0.1;
    bankLabel();
  }
  function fill() {
    const profile = state.profile;
    for (const name of ["performance", "helper", "banks_enabled"])
      field(name.replaceAll("_", "-")).checked = profile[name];
    field("roles-enabled").checked = profile.roles.enabled;
    field("reflections").checked = profile.roles.reflections;
    field("routine-enabled").checked = profile.routine.enabled;
    for (const select of card.querySelectorAll("[data-role]")) {
      select.replaceChildren(
        ...state.models.map((row) => option(row.label, row.id)),
      );
      const chosen = profile.roles[select.dataset.role];
      if (!state.models.some((row) => row.id === chosen)) {
        select.append(option("Unavailable saved model · " + chosen, chosen));
      }
      select.value = chosen;
    }
    for (const input of card.querySelectorAll("[data-prompt]"))
      input.value = profile.prompts[input.dataset.prompt];
    for (const input of card.querySelectorAll("[data-routine]"))
      input.value = profile.routine[input.dataset.routine];
    const emotion = field("emotion").value;
    field("emotion").replaceChildren(
      ...state.emotions.map((key) => option(key.replaceAll("_", " "), key)),
    );
    field("emotion").value = state.emotions.includes(emotion)
      ? emotion
      : "casual_happy";
    field("voice").replaceChildren(
      option("Keep my current voice", ""),
      ...state.voices.map((voice) =>
        option(voice.name + " · " + voice.language, voice.id),
      ),
    );
    const v = getViewer();
    field("expression").replaceChildren(
      option("No expression", ""),
      ...(v?.getMorphNames?.() || []).map((name) => option(name, name)),
    );
    const motions = v?.live2d
      ? Object.keys(v.live2d.avatar?.internalModel?.settings?.motions || {})
      : [
          "groove",
          "step",
          "wave",
          "twist",
          "disco",
          "march",
          "hand_left",
          "hand_right",
          "hands_both",
        ];
    field("motion").replaceChildren(
      option("No motion", ""),
      ...motions.map((name) => option(name, name)),
    );
    field("avatar").textContent =
      state.avatar || "Load an avatar, then refresh.";
    field("words").replaceChildren();
    profile.pronunciations.forEach((row, index) => {
      const line = document.createElement("p"),
        remove = document.createElement("button");
      line.textContent =
        row.written + " → " + row.spoken + " (" + row.language + ") ";
      remove.type = "button";
      remove.textContent = "Remove";
      remove.onclick = () =>
        work(async () => {
          await save({
            pronunciations: profile.pronunciations.filter(
              (_, i) => i !== index,
            ),
          });
        });
      line.append(remove);
      field("words").append(line);
    });
    showVoice();
    window.dispatchEvent(
      new CustomEvent("sakura-helper-config", {
        detail: { enabled: profile.helper },
      }),
    );
  }
  async function refresh() {
    state = await api();
    fill();
    if (state.role_status) status.textContent = state.role_status;
  }
  async function save(body) {
    const data = await api("", body);
    state.profile = data.profile;
    fill();
  }
  field("emotion").onchange = showVoice;
  field("refresh").onclick = () => work(refresh);
  field("add-word").onclick = () =>
    work(() =>
      save({
        pronunciations: [
          ...state.profile.pronunciations,
          {
            written: field("written").value,
            spoken: field("spoken").value,
            language: field("language").value,
          },
        ],
      }),
    );
  field("save-voice").onclick = () =>
    work(() =>
      save({
        voice_map: {
          ...state.profile.voice_map,
          [field("emotion").value]: {
            voice: field("voice").value,
            rate: Number(field("rate").value),
            pause: Number(field("pause").value),
          },
        },
      }),
    );
  field("add-bank").onclick = () =>
    work(() => {
      const emotion = field("emotion").value,
        bank = state.profile.banks[state.avatar_key] || {};
      return save({
        banks: {
          ...state.profile.banks,
          [state.avatar_key]: {
            ...bank,
            [emotion]: [
              ...(bank[emotion] || []),
              {
                expression: field("expression").value,
                motion: field("motion").value,
                weight: Number(field("weight").value),
              },
            ],
          },
        },
      });
    });
  field("clear-bank").onclick = () =>
    work(() =>
      save({
        banks: {
          ...state.profile.banks,
          [state.avatar_key]: {
            ...(state.profile.banks[state.avatar_key] || {}),
            [field("emotion").value]: [],
          },
        },
      }),
    );
  field("reset-prompts").onclick = () =>
    work(async () => {
      const defaults = await api("/prompt-defaults");
      await save({ prompts: defaults.prompts });
    });
  field("save").onclick = () =>
    work(() =>
      save({
        performance: field("performance").checked,
        helper: field("helper").checked,
        banks_enabled: field("banks-enabled").checked,
        roles: {
          enabled: field("roles-enabled").checked,
          reflections: field("reflections").checked,
          ...Object.fromEntries(
            [...card.querySelectorAll("[data-role]")].map((n) => [
              n.dataset.role,
              n.value,
            ]),
          ),
        },
        prompts: Object.fromEntries(
          [...card.querySelectorAll("[data-prompt]")].map((n) => [
            n.dataset.prompt,
            n.value,
          ]),
        ),
        routine: {
          enabled: field("routine-enabled").checked,
          ...Object.fromEntries(
            [...card.querySelectorAll("[data-routine]")].map((n) => [
              n.dataset.routine,
              n.value,
            ]),
          ),
        },
      }),
    );
  field("preview-word").onclick = () =>
    work(async () => {
      const paused = await window.sakuraPauseForVoiceEnrolment?.(true);
      if (!paused)
        throw Error(
          "Wait for the current reply or recording to finish before previewing speech.",
        );
      let audio, timer;
      try {
        const preview = await api("/pronunciation-preview", {
          text: field("written").value,
          language: field("language").value,
        });
        status.textContent = "Saying: " + preview.spoken;
        const response = await fetch("/api/tts/speak", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(
            avatarVoiceRequest(preview.spoken, getViewer()?.avatarVoiceGender, {
              pronunciation_applied: true,
            }),
          ),
          signal: AbortSignal.timeout(45000),
        });
        const result = await response.json();
        if (!response.ok || !result.audio)
          throw Error(result.error || "Voice preview unavailable.");
        await new Promise((resolve, reject) => {
          audio = new Audio(result.audio);
          timer = setTimeout(
            () => reject(Error("Voice preview timed out.")),
            45000,
          );
          audio.onended = resolve;
          audio.onerror = () =>
            reject(Error("Could not play the voice preview."));
          audio.play().catch(reject);
        });
      } finally {
        clearTimeout(timer);
        audio?.pause();
        await window.sakuraPauseForVoiceEnrolment(false);
      }
    });
  window.sakuraDialogueRequest = dialogueRequest;
  void refresh().catch((error) => {
    status.textContent = error.message;
  });
}
