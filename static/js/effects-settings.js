// Model Settings → Effects (Live2D only). VTube Studio-style post-processing for the
// Cubism renderer: bloom/glow, saturation, contrast and a scene colour overlay.
// Saved per model and applied on load, so a model keeps its look.
const KEY_PREFIX = 'sakura_live2d_effects:';

export function effectsKey(viewer) {
    const url = viewer?.live2d?.avatar?.internalModel?.settings?.url || viewer?.avatar?.internalModel?.settings?.url || viewer?.lastModelUrl;
    return url ? KEY_PREFIX + new URL(url, location.href).pathname : '';
}

export function loadEffectsSettings(viewer) {
    const key = effectsKey(viewer);
    const authoredGlow = (viewer?.live2d || viewer)?.defaultEffects?.authoredGlow !== false;
    if (!key) return { glow: 0, saturation: 1, contrast: 1, overlayColor: '#ffffff', overlayStrength: 0, outline: false, authoredGlow };
    try {
        const saved = JSON.parse(localStorage.getItem(key) || 'null');
        if (saved && typeof saved === 'object') {
            return {
                glow: Math.max(0, Math.min(1, Number(saved.glow) || 0)),
                saturation: Math.max(0, Math.min(2, (Number.isFinite(saved.saturation) ? saved.saturation : 1))),
                contrast: Math.max(0, Math.min(2, (Number.isFinite(saved.contrast) ? saved.contrast : 1))),
                overlayColor: typeof saved.overlayColor === 'string' ? saved.overlayColor : '#ffffff',
                overlayStrength: Math.max(0, Math.min(1, Number(saved.overlayStrength) || 0)),
                outline: saved.outline === true,
                authoredGlow: typeof saved.authoredGlow === 'boolean' ? saved.authoredGlow : authoredGlow,
            };
        }
    } catch (_) { /* defaults */ }
    return { glow: 0, saturation: 1, contrast: 1, overlayColor: '#ffffff', overlayStrength: 0, outline: false, authoredGlow };
}

export function saveEffectsSettings(viewer, settings) {
    const key = effectsKey(viewer);
    if (!key) return settings;
    try { localStorage.setItem(key, JSON.stringify(settings)); } catch (_) { /* session only */ }
    return settings;
}

export function installEffectsSettings(getViewer) {
    const glow = document.getElementById('effect-glow');
    const saturation = document.getElementById('effect-saturation');
    const contrast = document.getElementById('effect-contrast');
    const overlayColor = document.getElementById('effect-overlay-color');
    const overlayStrength = document.getElementById('effect-overlay-strength');
    const outline = document.getElementById('effect-outline');
    const reset = document.getElementById('effect-reset');
    const authoredGlow = document.getElementById('effect-authored-glow');
    const status = document.getElementById('effect-status');
    const tab = document.querySelector('[data-model-tab="effects"]');
    const panel = document.querySelector('[data-model-panel="effects"]');
    const current = () => getViewer() || null;

    const sync = () => {
        const set = (id, value) => { const el = document.getElementById(id); if (el) el.textContent = value; };
        set('effect-glow-value', Math.round(Number(glow?.value) || 0) + '%');
        set('effect-saturation-value', Math.round(Number(saturation?.value ?? 100)) + '%');
        set('effect-contrast-value', Math.round(Number(contrast?.value ?? 100)) + '%');
        set('effect-overlay-strength-value', Math.round(Number(overlayStrength?.value) || 0) + '%');
    };

    const read = () => ({
        glow: Math.max(0, Math.min(1, (Number(glow?.value) || 0) / 100)),
        saturation: Math.max(0, Math.min(2, (Number(saturation?.value ?? 100)) / 100)),
        contrast: Math.max(0, Math.min(2, (Number(contrast?.value ?? 100)) / 100)),
        overlayColor: overlayColor?.value || '#ffffff',
        overlayStrength: Math.max(0, Math.min(1, (Number(overlayStrength?.value) || 0) / 100)),
        outline: outline?.checked === true,
        authoredGlow: authoredGlow?.checked !== false,
    });

    const apply = () => {
        const viewer = current();
        if (!viewer) return;
        const settings = read();
        if (viewer.live2d?.setEffects) viewer.live2d.setEffects(settings);
        else if (viewer.setEffects3D) viewer.setEffects3D(settings);
        if (outline) outline.disabled = false;
        saveEffectsSettings(viewer, settings);
        sync();
        if (status) status.textContent = 'Effects applied to this model and saved.';
    };

    const refresh = () => {
        const viewer = current();
        if (!viewer) {
            if (tab) tab.hidden = true;
            if (panel) panel.hidden = true;
            return;
        }
        if (tab) tab.hidden = false;
        const settings = viewer.live2d?.effectsSettings || viewer.effectsSettings || loadEffectsSettings(viewer);
        if (glow) glow.value = String(Math.round((Number(settings.glow) || 0) * 100));
        if (saturation) saturation.value = String(Math.round((Number(settings.saturation ?? 1)) * 100));
        if (contrast) contrast.value = String(Math.round((Number(settings.contrast ?? 1)) * 100));
        if (overlayColor) overlayColor.value = settings.overlayColor || '#ffffff';
        if (overlayStrength) overlayStrength.value = String(Math.round((Number(settings.overlayStrength) || 0) * 100));
        if (authoredGlow) {authoredGlow.checked = settings.authoredGlow !== false; authoredGlow.closest('label').hidden = !viewer.live2d;}
        if (outline) { outline.checked = settings.outline === true; outline.disabled = false; }
        sync();
        if (status) status.textContent = 'Bloom, saturation, contrast and a scene colour overlay for this model. Saved per model.';
        for (const control of [glow, saturation, contrast, overlayColor, overlayStrength, outline, authoredGlow]) {
            if (control) control.oninput = apply;
        }
        if (reset) reset.onclick = () => {
            if (glow) glow.value = '0';
            if (saturation) saturation.value = '100';
            if (contrast) contrast.value = '100';
            if (overlayColor) overlayColor.value = '#ffffff';
            if (overlayStrength) overlayStrength.value = '0';
            if (outline) outline.checked = false;
            if (authoredGlow) authoredGlow.checked = (current()?.live2d || current())?.defaultEffects?.authoredGlow !== false;
            apply();
        };
    };

    return { refresh };
}
