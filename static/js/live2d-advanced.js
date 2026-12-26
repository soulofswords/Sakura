const PREFIX = 'sakura_live2d_advanced:';
export const ADVANCED_DEFAULTS = {physicsFps: 0, legacy: false, whiteOutlineFix: false, limitMovement: false,
    xMin: -100, xMax: 100, yMin: -100, yMax: 100, zoomMin: 10, zoomMax: 500,
    rotationMin: -180, rotationMax: 180};

export function advancedSettings(viewer, changes) {
    const url = viewer?.avatar?.internalModel?.settings?.url;
    const key = url ? PREFIX + new URL(url, location.href).pathname : '';
    let saved = viewer.advancedSettings;
    if (!saved) { try { saved = JSON.parse(localStorage.getItem(key) || '{}'); } catch (_) { saved = {}; } }
    const result = {...ADVANCED_DEFAULTS, ...saved, ...changes};
    if (![0, 30, 60, 120].includes(Number(result.physicsFps))) result.physicsFps = 0;
    for (const [min, max, low, high] of [['xMin','xMax',-200,200], ['yMin','yMax',-200,200],
        ['zoomMin','zoomMax',10,1000], ['rotationMin','rotationMax',-360,360]]) {
        const minimum = Number(result[min]), maximum = Number(result[max]);
        result[min] = Math.max(low, Math.min(high, Number.isFinite(minimum) ? minimum : ADVANCED_DEFAULTS[min]));
        result[max] = Math.max(result[min], Math.min(high, Number.isFinite(maximum) ? maximum : ADVANCED_DEFAULTS[max]));
    }
    viewer.advancedSettings = result;
    if (changes && key) localStorage.setItem(key, JSON.stringify(result));
    return result;
}

export function limitLive2D(viewer) {
    const settings = viewer.advancedSettings;
    if (!settings?.limitMovement) return;
    const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
    const width = viewer.owner.container.clientWidth || 1, height = viewer.owner.container.clientHeight || 1;
    viewer.pan.x = clamp(viewer.pan.x, settings.xMin * width / 100, settings.xMax * width / 100);
    viewer.pan.y = clamp(viewer.pan.y, settings.yMin * height / 100, settings.yMax * height / 100);
    viewer.owner.camera.zoom = clamp(viewer.owner.camera.zoom, settings.zoomMin / 100, settings.zoomMax / 100);
    viewer.avatar.rotation = clamp(viewer.avatar.rotation || 0, settings.rotationMin * Math.PI / 180, settings.rotationMax * Math.PI / 180);
    if (viewer.framingLocked) {
        viewer.avatar.x = clamp(viewer.avatar.x, width / 2 + settings.xMin * width / 100,
            width / 2 + settings.xMax * width / 100);
        viewer.avatar.y = clamp(viewer.avatar.y, height / 2 + settings.yMin * height / 100,
            height / 2 + settings.yMax * height / 100);
        const model = viewer.avatar.internalModel;
        const visibleHeight = model.originalHeight * (viewer.owner.fullModelView || viewer.owner.desktopMode ? 1 : .6);
        const fit = Math.min(width / model.originalWidth, height / visibleHeight) * .92;
        viewer.avatar.scale.set(clamp(viewer.avatar.scale.x, fit * settings.zoomMin / 100,
            fit * settings.zoomMax / 100));
    }
}

export function configurePhysics(viewer) {
    advancedSettings(viewer);
    if(viewer.advancedSettings.whiteOutlineFix&&typeof PIXI!=='undefined')fixWhiteOutlines(viewer,PIXI,true);
    const physics = viewer.avatar.internalModel.physics;
    if (!physics?.evaluate || physics.__sakuraCadence) return;
    const evaluate = physics.evaluate.bind(physics);
    let accumulated = 0, previous;
    const held = new Map();
    physics.evaluate = (model, delta) => {
        const settings = viewer.advancedSettings;
        const rate = settings.legacy ? 0 : Number(settings.physicsFps);
        if (rate !== previous) { accumulated = 0; previous = rate; held.clear(); }
        // Cubism4InternalModel converts the avatar's milliseconds to seconds before evaluate().
        const elapsed = Math.max(0, Math.min(.1, Number(delta) || 0));
        if (!rate) { evaluate(model, elapsed); return; }
        accumulated = Math.min(.1, accumulated + elapsed);
        const step = 1 / rate;
        let evaluated = false;
        while (accumulated + 1e-6 >= step) { evaluate(model, step); accumulated -= step; evaluated = true; }
        // InternalModel restores parameter values after drawing. Hold physics outputs on intervening frames.
        const values = model.getModel?.()?.parameters?.values;
        if (values && evaluated) {
            for (const output of physics._physicsRig?.outputs || []) {
                const index = output.destinationParameterIndex;
                if (Number.isInteger(index) && index >= 0 && index < values.length) held.set(index, values[index]);
            }
        } else if (values) {
            for (const [index, value] of held) values[index] = value;
        }
    };
    physics.__sakuraCadence = true;
}

export function fixWhiteOutlines(viewer, PIXI, enabled) {
    const mode=PIXI.ALPHA_MODES?.PREMULTIPLY_ON_UPLOAD;
    if(mode===undefined)throw Error('This renderer does not expose texture alpha modes.');
    viewer.originalAlphaModes ||= new Map();
    let changed=0;
    for(const texture of viewer.avatar?.textures||[]){
        const base=texture.baseTexture;
        if(!base)continue;
        if(!viewer.originalAlphaModes.has(base))viewer.originalAlphaModes.set(base,base.alphaMode);
        const value=enabled?mode:viewer.originalAlphaModes.get(base);
        if(base.alphaMode!==value){base.alphaMode=value;base.update();changed++;}
    }
    return changed;
}

export function live2DOutline(PIXI) {
    const fragment = `varying vec2 vTextureCoord;
        uniform sampler2D uSampler;
        uniform vec4 inputSize;
        void main() {
            vec4 center = texture2D(uSampler, vTextureCoord);
            vec2 pixel = inputSize.zw * 2.0;
            float edge = 0.0;
            edge = max(edge, texture2D(uSampler, vTextureCoord + vec2(pixel.x, 0.0)).a);
            edge = max(edge, texture2D(uSampler, vTextureCoord - vec2(pixel.x, 0.0)).a);
            edge = max(edge, texture2D(uSampler, vTextureCoord + vec2(0.0, pixel.y)).a);
            edge = max(edge, texture2D(uSampler, vTextureCoord - vec2(0.0, pixel.y)).a);
            gl_FragColor = center + vec4(0.0, 0.0, 0.0, edge * (1.0 - center.a));
        }`;
    const filter = new PIXI.Filter(undefined, fragment);
    filter.padding = 3;
    return filter;
}

export function installLive2DAdvanced(getViewer) {
    const panel = document.querySelector('[data-model-panel="parameters"]');
    if (!panel) return;
    const box = document.createElement('fieldset');
    box.className = 'setting-group';
    box.innerHTML = `<legend>Live2D setup & movement</legend>
        <button type="button" data-advanced="setup">Auto setup blink & breathing</button>
        <label><input type="checkbox" data-advanced="whiteOutlineFix"> Fix white outlines · texture alpha</label>
        <label>Physics frame rate<select data-advanced="physicsFps"><option value="0">Match app</option><option>30</option><option>60</option><option>120</option></select></label>
        <label><input type="checkbox" data-advanced="legacy"> Legacy render-step physics</label>
        <label><input type="checkbox" data-advanced="limitMovement"> Bound position, zoom & rotation</label>
        <p class="modal-hint">Move freely inside these bounds. Use the padlock to freeze placement. Position limits use percent of the window, scale uses percent, and rotation uses degrees.</p>
        <div data-advanced="limits"></div><p data-advanced="status" role="status"></p>`;
    const list = box.querySelector('[data-advanced="limits"]');
    for (const [min, max, title] of [['xMin','xMax','Horizontal'],['yMin','yMax','Vertical'],
        ['zoomMin','zoomMax','Scale'],['rotationMin','rotationMax','Rotation']]) {
        const label = document.createElement('label');
        label.textContent = title + ' minimum / maximum';
        for (const key of [min, max]) { const input = document.createElement('input'); input.type = 'number'; input.dataset.advanced = key; input.setAttribute('aria-label', title + (key === min ? ' minimum' : ' maximum')); label.append(input); }
        list.append(label);
    }
    panel.prepend(box);
    const status = box.querySelector('[data-advanced="status"]');
    function refresh() {
        const viewer = getViewer()?.live2d;
        box.hidden = !viewer;
        if (!viewer) return;
        const settings = advancedSettings(viewer);
        for (const [key, value] of Object.entries(settings)) { const input = box.querySelector(`[data-advanced="${key}"]`); if (input) { if (input.type === 'checkbox') input.checked = value === true; else input.value = String(value); } }
    }
    box.onchange = () => {
        const viewer = getViewer()?.live2d;
        if (!viewer) return;
        const changes = {};
        for (const input of box.querySelectorAll('input,select')) changes[input.dataset.advanced] = input.type === 'checkbox' ? input.checked : Number(input.value);
        advancedSettings(viewer, changes);
        try{fixWhiteOutlines(viewer,window.PIXI,changes.whiteOutlineFix);}catch(error){status.textContent=error.message;return;}
        viewer.fit();
        refresh();
        status.textContent = 'Saved for this model.';
    };
    box.querySelector('[data-advanced="setup"]').onclick = () => {
        const viewer = getViewer()?.live2d;
        if (!viewer) return;
        const core = viewer.avatar.internalModel.coreModel;
        const ids = Array.from(core._model?.parameters?.ids || []).map(String);
        const settings = {...viewer.parameterSettings};
        for (const id of ids) {
            if (/^ParamEye[LR]Open$/.test(id)) settings[id] = {...settings[id], autoBlink: true};
            if (/breath/i.test(id)) settings[id] = {...settings[id], autoBreath: true};
        }
        viewer.parameterSettings = settings;
        localStorage.setItem('sakura_live2d_params:' + new URL(viewer.avatar.internalModel.settings.url, location.href).pathname, JSON.stringify(settings));
        status.textContent = 'Configured authored eye and breathing parameters. Existing physics is retained.';
    };
    return {refresh};
}
