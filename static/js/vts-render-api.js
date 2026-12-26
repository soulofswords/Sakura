const ok = data => ({ok: true, data});
const fail = error => ({ok: false, error});
const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
const normalize = value => String(value).toLowerCase().replace(/[_-]/g, '');
const DEFAULTS = {glow: 0, saturation: 1, contrast: 1, outline: false, overlayColor: '#ffffff', overlayStrength: 0};
const CONFIGS = [
    ['Bloom_Strength', 'Bloom', 'glow', 'Float', 0, 1, 0, true],
    ['ColorGrading_Strength', 'ColorGrading', 'gradeStrength', 'Float', 0, 1, 0, true],
    ['ColorGrading_Saturation', 'ColorGrading', 'saturation', 'Float', -100, 100, 0, false],
    ['ColorGrading_Contrast', 'ColorGrading', 'contrast', 'Float', -100, 100, 0, false],
    ['ColorGrading_ColorFilter', 'ColorGrading', 'overlayColor', 'Color', 0, 0, 'FFFFFFFF', false],
    // Sakura's existing outline renderer exposes an on/off control.
    ['SakuraOutline_Enabled', 'SakuraOutline', 'outline', 'Bool', 0, 0, false, true],
];

export function createVtsRenderAPI(getViewer) {
    const physicsStates = new WeakMap(), effectStates = new WeakMap();
    const loaded = () => {
        const viewer = getViewer();
        return viewer && (viewer.model || viewer.live2d?.avatar) ? viewer : null;
    };
    const keyOf = viewer => viewer.live2d?.avatar || viewer.model;
    const expire = state => {
        for (const [key, entry] of state.overrides) if (entry.until <= Date.now()) state.overrides.delete(key);
        if (!state.overrides.size) state.owner = null;
    };
    const override = (state, kind, id, fallback) => state.overrides.get(kind + ':' + id)?.value ?? fallback;

    function installCubismHook(viewer, state) {
        const physics = state.physics, evaluate = physics.evaluate;
        physics.evaluate = function(model, delta) {
            expire(state);
            const rig = physics._physicsRig;
            if (!rig || !state.groups.length || !state.overrides.size || getViewer()?.live2d?.avatar !== state.avatar) return evaluate.call(this, model, delta);
            const strength = override(state, 'strength', '', (viewer.physics?.strength ?? 1) * 50) / 50;
            const wind = override(state, 'wind', '', (viewer.physics?.windStrength ?? 0) * 100) / 100;
            const saved = [];
            for (const [index, group] of state.groups.entries()) {
                const setting = rig.settings[index];
                const factor = strength * override(state, 'strength', group.groupID, 1);
                for (let offset = 0; offset < setting.outputCount; offset++) {
                    const output = rig.outputs[setting.baseOutputIndex + offset];
                    saved.push([output, output.angleScale, output.translationScale?.x, output.translationScale?.y]);
                    if (Number.isFinite(output.angleScale)) output.angleScale *= factor;
                    if (output.translationScale) { output.translationScale.x *= factor; output.translationScale.y *= factor; }
                }
            }
            const options = physics._options;
            let groupIndex = 0;
            // Vendored Cubism reads wind once for each subrig, including cadenced substeps.
            physics._options = new Proxy(options, {get(target, property) {
                if (property !== 'wind') return target[property];
                const group = state.groups[groupIndex++ % state.groups.length];
                return {x: target.wind.x + wind * override(state, 'wind', group.groupID, 1), y: target.wind.y};
            }});
            try { return evaluate.call(this, model, delta); }
            finally {
                physics._options = options;
                for (const [output, angle, x, y] of saved) {
                    output.angleScale = angle;
                    if (output.translationScale) { output.translationScale.x = x; output.translationScale.y = y; }
                }
            }
        };
    }

    async function physicsState(viewer) {
        const key = keyOf(viewer);
        let state = physicsStates.get(key);
        if (state) { await state.ready; expire(state); return state; }
        const internal = viewer.live2d?.avatar?.internalModel;
        state = {physics: internal?.physics, avatar: viewer.live2d?.avatar, groups: [], overrides: new Map(), owner: null, baseline: null, timer: null};
        physicsStates.set(key, state);
        state.ready = (async () => {
            const rig = state.physics?._physicsRig;
            if (!rig?.subRigCount) return;
            const settings = internal.settings;
            const file = settings.physics || settings.FileReferences?.Physics;
            if (!file) throw Error('The authored physics group file is unavailable.');
            const response = await fetch(new URL(file, settings.url));
            if (!response.ok) throw Error('The authored physics group file could not be read.');
            const json = await response.json();
            const names = new Map((json.Meta?.PhysicsDictionary || []).map(group => [group.Id, group.Name]));
            if (json.PhysicsSettings?.length !== rig.subRigCount) throw Error('Physics group metadata does not match the active rig.');
            state.groups = json.PhysicsSettings.map(group => ({groupID: group.Id, groupName: names.get(group.Id) || '', strengthMultiplier: 1, windMultiplier: 1}));
            installCubismHook(viewer, state);
        })();
        await state.ready;
        return state;
    }

    function restore3D(viewer, state) {
        if (!state.baseline) return;
        const {mode, strength, wind} = state.baseline;
        viewer.setPhysicsMode?.(mode === 'custom' ? 'normal' : mode);
        if (mode === 'custom') viewer.setPhysicsStrength?.(strength);
        viewer.setWindStrength?.(wind);
        state.baseline = null;
    }

    function apply3D(viewer, state) {
        expire(state);
        clearTimeout(state.timer);
        if (!state.overrides.size) { restore3D(viewer, state); return; }
        if (keyOf(getViewer() || {}) !== keyOf(viewer)) { state.overrides.clear(); restore3D(viewer, state); return; }
        const baseline = state.baseline;
        if (baseline.mode !== 'off') viewer.setPhysicsStrength?.(override(state, 'strength', '', baseline.strength / 1.5 * 100) / 100 * 1.5);
        viewer.setWindStrength?.(override(state, 'wind', '', baseline.wind * 100) / 100);
        state.timer = setTimeout(() => apply3D(viewer, state), Math.max(1, Math.min(...[...state.overrides.values()].map(entry => entry.until - Date.now()))));
    }

    async function getPhysics() {
        const viewer = loaded();
        if (!viewer) return ok({modelLoaded: false, modelName: '', modelID: '', modelHasPhysics: false, physicsSwitchedOn: false, usingLegacyPhysics: false, physicsFPSSetting: -1, baseStrength: 50, baseWind: 0, apiPhysicsOverrideActive: false, apiPhysicsOverridePluginName: '', physicsGroups: []});
        try {
            const state = await physicsState(viewer), p = viewer.physics || {}, base = state.baseline;
            const live2d = viewer.live2d;
            const url = String(viewer.lastModelUrl || '');
            const active = state.overrides.size > 0;
            return ok({modelLoaded: true, modelName: url.split('/').pop() || '', modelID: url,
                modelHasPhysics: live2d ? !!state.physics?._physicsRig?.subRigCount : !!(viewer.physicsInfo?.chains || p.nodes?.length),
                physicsSwitchedOn: (base?.mode || p.mode) !== 'off', usingLegacyPhysics: live2d?.advancedSettings?.legacy === true,
                physicsFPSSetting: Number(live2d?.advancedSettings?.physicsFps) || -1,
                baseStrength: Math.round((base?.strength ?? p.strength ?? 1) * (live2d ? 50 : 100 / 1.5)),
                baseWind: Math.round((base?.wind ?? p.windStrength ?? 0) * 100),
                apiPhysicsOverrideActive: active, apiPhysicsOverridePluginName: active ? state.owner?.name || '' : '', physicsGroups: state.groups});
        } catch (error) { return fail(error.message); }
    }

    async function setPhysics(args = {}) {
        const viewer = loaded();
        if (!viewer) return fail('No model is loaded.');
        try {
            const state = await physicsState(viewer), pending = [];
            const identity = args._pluginIdentity || 'Sakura API local';
            if (state.owner && state.owner.identity !== identity) return fail('Physics is controlled by another plugin: ' + state.owner.name);
            if (viewer.live2d && !state.physics?._physicsRig?.subRigCount) return fail('The loaded model has no authored physics.');
            for (const [kind, entries] of [['strength', args.strengthOverrides ?? []], ['wind', args.windOverrides ?? []]]) {
                if (!Array.isArray(entries) || entries.length > 256) return fail('Physics overrides must be bounded arrays.');
                for (const entry of entries) {
                    if (!entry || typeof entry.value !== 'number' || !Number.isFinite(entry.value)) return fail('Every physics override requires a finite numeric value.');
                    if (entry.setBaseValue != null && typeof entry.setBaseValue !== 'boolean') return fail('setBaseValue must be a boolean.');
                    const base = entry.setBaseValue === true, id = base ? '' : entry.id;
                    if (!base && !state.groups.some(group => group.groupID === id)) return fail('Unknown or unsupported physics group: ' + id);
                    const duration = entry.overrideSeconds ?? 1;
                    if (typeof duration !== 'number' || !Number.isFinite(duration)) return fail('overrideSeconds must be finite.');
                    pending.push([kind + ':' + id, {value: base ? Math.round(clamp(entry.value, 0, 100)) : clamp(entry.value, 0, 2), until: Date.now() + clamp(duration, .5, 5) * 1000}]);
                }
            }
            if (!viewer.live2d && pending.length && !state.baseline) state.baseline = {mode: viewer.physics.mode, strength: viewer.physics.strength, wind: viewer.physics.windStrength};
            for (const [key, value] of pending) state.overrides.set(key, value);
            if (pending.length) state.owner = {identity, name: typeof args._pluginName === 'string' ? args._pluginName.slice(0, 255) : 'Sakura API'};
            if (!viewer.live2d && pending.length) apply3D(viewer, state);
            return ok({});
        } catch (error) { return fail(error.message); }
    }

    function effectsState(viewer) {
        const key = keyOf(viewer);
        let state = effectStates.get(key);
        if (!state) {
            const settings = {...DEFAULTS, ...viewer.effectsSettings, ...viewer.live2d?.effectsSettings};
            // The values are retained while the global post-processing toggle is off.
            state = {on: true, settings, gradeStrength: settings.saturation !== 1 || settings.contrast !== 1 || settings.overlayStrength > 0 ? 1 : 0, fade: null};
            effectStates.set(key, state);
        }
        return state;
    }
    function renderEffects(viewer, settings) {
        if (viewer.live2d?.setEffects) viewer.live2d.setEffects(settings);
        else viewer.setEffects3D?.(settings);
        viewer.effectsSettings = {...settings};
    }
    function effective(state) {
        if (!state.on) return {...DEFAULTS};
        const s = state.settings, strength = state.gradeStrength;
        return {...s, saturation: 1 + (s.saturation - 1) * strength, contrast: 1 + (s.contrast - 1) * strength,
            overlayStrength: s.overlayStrength * strength};
    }
    function configEntry(config, state) {
        const [id, , key, type, min, max, defaultValue, activation] = config;
        let value = key === 'gradeStrength' ? state.gradeStrength : state.settings[key];
        if (key === 'saturation' || key === 'contrast') value = (value - 1) * 100;
        if (type === 'Color') value = value.replace('#', '').toUpperCase() + Math.round(state.settings.overlayStrength * 255).toString(16).padStart(2, '0').toUpperCase();
        return {internalID: id, enumID: id, explanation: key, type, activationConfig: activation,
            floatValue: type === 'Float' ? value : 0, floatMin: type === 'Float' ? min : 0, floatMax: type === 'Float' ? max : 0, floatDefault: type === 'Float' ? defaultValue : 0,
            intValue: 0, intMin: 0, intMax: 0, intDefault: 0, colorValue: type === 'Color' ? value : '', colorDefault: type === 'Color' ? defaultValue : '', colorHasAlpha: type === 'Color',
            boolValue: type === 'Bool' ? value : false, boolDefault: false, stringValue: '', stringDefault: '', sceneItemValue: '', sceneItemDefault: ''};
    }
    function listEffects(args = {}) {
        const viewer = loaded();
        if (!viewer) return fail('No model is loaded.');
        const state = effectsState(viewer);
        if (args.effectIDFilter != null && !Array.isArray(args.effectIDFilter)) return fail('effectIDFilter must be an array.');
        const effects = ['Bloom', 'ColorGrading', 'SakuraOutline'].map(id => ({internalID: id, enumID: id, explanation: id,
            effectIsActive: state.on && (id === 'Bloom' ? state.settings.glow > 0 : id === 'SakuraOutline' ? state.settings.outline : state.gradeStrength > 0),
            effectIsRestricted: false, configEntries: CONFIGS.filter(config => config[1] === id).map(config => configEntry(config, state))}));
        const filter = (args.effectIDFilter || []).map(normalize);
        const selected = effects.filter(effect => !filter.length || filter.includes(normalize(effect.enumID)));
        const included = args.fillPostProcessingEffectsArray === false ? [] : selected;
        return ok({postProcessingSupported: true, postProcessingActive: state.on, canSendPostProcessingUpdateRequestRightNow: true, restrictedEffectsAllowed: false,
            presetIsActive: false, activePreset: '', presetCount: 0, activeEffectCount: effects.filter(effect => effect.effectIsActive).length,
            effectCountBeforeFilter: effects.length, configCountBeforeFilter: CONFIGS.length, effectCountAfterFilter: selected.length,
            configCountAfterFilter: selected.reduce((sum, effect) => sum + effect.configEntries.length, 0), postProcessingEffects: included, postProcessingPresets: []});
    }

    function updateEffects(args = {}) {
        const viewer = loaded();
        if (!viewer) return fail('No model is loaded.');
        for (const name of ['postProcessingOn', 'setPostProcessingPreset', 'setPostProcessingValues', 'setAllOtherValuesToDefault', 'usingRestrictedEffects', 'randomizeAll']) {
            if (args[name] != null && typeof args[name] !== 'boolean') return fail(name + ' must be a boolean.');
        }
        if (args.setPostProcessingPreset) return fail('Post-processing presets are unavailable. Use supported config IDs from PostProcessingListResponse.');
        if (args.randomizeAll) return fail('Randomized post-processing is unavailable.');
        const fade = args.postProcessingFadeTime ?? 0;
        if (typeof fade !== 'number' || !Number.isFinite(fade) || fade < 0 || fade > 2) return fail('postProcessingFadeTime must be between 0 and 2 seconds.');
        if (args.postProcessingOn != null && typeof args.postProcessingOn !== 'boolean') return fail('postProcessingOn must be a boolean.');
        const state = effectsState(viewer);
        const reset = args.setPostProcessingValues && args.setAllOtherValuesToDefault;
        const next = {...state, settings: {...(reset ? DEFAULTS : state.settings)}};
        if (reset) next.gradeStrength = 0;
        if (args.setPostProcessingValues) {
            if (!Array.isArray(args.postProcessingValues) || args.postProcessingValues.length > CONFIGS.length) return fail('Invalid postProcessingValues array.');
            const seen = new Set();
            for (const entry of args.postProcessingValues) {
                const config = CONFIGS.find(item => normalize(item[0]) === normalize(entry?.configID));
                if (!config || seen.has(config[0]) || typeof entry.configValue !== 'string') return fail('Unknown, duplicate or invalid effect config.');
                seen.add(config[0]);
                const [, , key, type, min, max] = config;
                let value = entry.configValue;
                if (type === 'Float') {
                    if (!value.trim() || !Number.isFinite(Number(value))) return fail('Effect value must be finite.');
                    value = clamp(Number(value), min, max);
                    if (key === 'saturation' || key === 'contrast') value = 1 + value / 100;
                } else if (type === 'Bool') {
                    if (!/^(true|false)$/i.test(value)) return fail('Effect value must be true or false.');
                    value = value.toLowerCase() === 'true';
                } else {
                    if (!/^[0-9a-f]{8}$/i.test(value)) return fail('Color must be RGBA hex.');
                    next.settings.overlayStrength = parseInt(value.slice(6, 8), 16) / 255;
                    value = '#' + value.slice(0, 6);
                }
                if (key === 'gradeStrength') next.gradeStrength = value;
                else next.settings[key] = value;
            }
        }
        if (args.postProcessingOn != null) next.on = args.postProcessingOn;
        const start = effective(state), end = effective(next);
        clearTimeout(state.fade);
        Object.assign(state, next);
        const begun = Date.now();
        const frame = () => {
            if (keyOf(getViewer() || {}) !== keyOf(viewer)) return;
            const progress = fade ? clamp((Date.now() - begun) / (fade * 1000), 0, 1) : 1;
            const settings = {...end};
            for (const key of ['glow', 'saturation', 'contrast', 'overlayStrength']) settings[key] = start[key] + (end[key] - start[key]) * progress;
            const color = [1, 3, 5].map(offset => {
                const from = parseInt(start.overlayColor.slice(offset, offset + 2), 16);
                const to = parseInt(end.overlayColor.slice(offset, offset + 2), 16);
                return Math.round(from + (to - from) * progress).toString(16).padStart(2, '0');
            });
            settings.overlayColor = '#' + color.join('');
            renderEffects(viewer, settings);
            if (progress < 1) state.fade = setTimeout(frame, 16);
        };
        frame();
        const result = listEffects().data;
        return ok({postProcessingActive: state.on, presetIsActive: false, activePreset: '', activeEffectCount: result.activeEffectCount});
    }

    function overlayInfo() {
        const viewer = loaded();
        if (!viewer) return fail('No model is loaded.');
        const settings = viewer.live2d?.effectsSettings || viewer.effectsSettings || DEFAULTS;
        const active = settings.overlayStrength > 0;
        const hex = /^#[0-9a-f]{6}$/i.test(settings.overlayColor) ? settings.overlayColor.slice(1) : 'ffffff';
        const rgb = [0, 2, 4].map(offset => active ? Math.round(255 + (parseInt(hex.slice(offset, offset + 2), 16) - 255) * settings.overlayStrength) : 255);
        const part = {active: false, colorR: 255, colorG: 255, colorB: 255};
        return ok({active, itemsIncluded: false, isWindowCapture: false, baseBrightness: 0, colorBoost: 50, smoothing: 0,
            colorOverlayR: rgb[0], colorOverlayG: rgb[1], colorOverlayB: rgb[2], colorAvgR: rgb[0], colorAvgG: rgb[1], colorAvgB: rgb[2],
            leftCapturePart: {...part}, middleCapturePart: {...part}, rightCapturePart: {...part}, sakuraOverlaySource: 'configured-color'});
    }
    return {getPhysics, setPhysics, listEffects, updateEffects, overlayInfo};
}
