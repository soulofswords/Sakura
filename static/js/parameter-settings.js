import {installPanelResize} from './studio-panel-resize.js?v=edges1112';
// Model Settings → Parameters (Live2D only). Mirrors VTube Studio's per-parameter panel:
// every parameter with its VTS input/output mapping, smoothing, Auto-Blinking and
// Auto-Breathing toggles. The toggles are read by live2d-breath.js and the viewer's
// blink generator, so the idle life is driven by the parameters the owner picked.
const KEY_PREFIX = 'sakura_live2d_params:';

export function parameterKey(viewer) {
    const url = viewer?.avatar?.internalModel?.settings?.url;
    return url ? KEY_PREFIX + new URL(url, location.href).pathname : '';
}

export function loadParameterSettings(viewer) {
    const key = parameterKey(viewer);
    if (!key) return {};
    try {
        const saved = JSON.parse(localStorage.getItem(key) || 'null');
        return saved && typeof saved === 'object' && !Array.isArray(saved) ? saved : {};
    } catch (_) {
        return {};
    }
}

export function saveParameterSettings(viewer, settings) {
    const key = parameterKey(viewer);
    if (!key) return settings;
    try { localStorage.setItem(key, JSON.stringify(settings)); } catch (_) { /* session only */ }
    return settings;
}

export function installParameterSettings(getViewer) {
    const list = document.getElementById('parameter-list');
    const search = document.getElementById('parameter-search');
    const status = document.getElementById('parameter-status');
    const tab = document.querySelector('[data-model-tab="parameters"]');
    const panel = document.querySelector('[data-model-panel="parameters"]');
    const live2d = () => getViewer()?.live2d || null;
    let settings = {};
    let rows = [];
    let customInputs = [];
    const expanded = new Set();
    const visibleRows = new Set();
    const visibility = typeof IntersectionObserver === 'function' ? new IntersectionObserver(entries => {
        for (const entry of entries) {
            if (entry.isIntersecting) visibleRows.add(entry.target);
            else visibleRows.delete(entry.target);
        }
    }) : null;
    installPanelResize(document.getElementById('expression-modal'), 'Model Settings');

    const save = () => {
        const viewer = live2d();
        if (viewer) {
            viewer.parameterSettings = settings;
            saveParameterSettings(viewer, settings);
        }
    };

    const render = () => {
        const viewer = live2d();
        if (!viewer || !list) return;
        const core = viewer.avatar?.internalModel?.coreModel;
        const ids = core?._model?.parameters?.ids ? Array.from(core._model.parameters.ids) : [];
        const query = String(search?.value || '').trim().toLowerCase();
        const mappings = new Map();
        for (const entry of Array.isArray(viewer.vtsSettings?.mappings) ? viewer.vtsSettings.mappings : []) {
            if (entry && !mappings.has(entry.output)) mappings.set(entry.output,entry);
        }
        visibility?.disconnect();
        visibleRows.clear();
        list.replaceChildren();
        rows = [];
        let shown = 0;
        for (let index = 0; index < ids.length; index++) {
            const id = String(ids[index] || '');
            if (!id) continue;
            const label = viewer.parameterLabels?.[id] || '';
            const mapping = mappings.get(id) || null;
            const haystack = (id + ' ' + label + ' ' + (mapping?.input || '')).toLowerCase();
            if (query && !haystack.includes(query)) continue;
            const config = settings[id] || {};
            const min = Number(core.getParameterMinimumValue(index));
            const max = Number(core.getParameterMaximumValue(index));
            const def = Number(core.getParameterDefaultValue(index));
            const value = Number(core.getParameterValueByIndex?.(index) ?? 0);
            const row = document.createElement('details');
            row.className = 'parameter-row';
            row.dataset.id = id;
            row.open = expanded.has(id);
            row.ontoggle = () => row.open ? expanded.add(id) : expanded.delete(id);
            const head = document.createElement('summary');
            head.className = 'parameter-head';
            const name = document.createElement('strong');
            name.textContent = label || id;
            const code = document.createElement('code');
            code.textContent = id;
            head.append(name, code);
            if (mapping) {
                const map = document.createElement('span');
                map.className = 'parameter-mapping';
                map.textContent = 'Input ' + mapping.input + ' → Output ' + mapping.output;
                head.append(map);
            }
            const valueLine = document.createElement('span');
            valueLine.className = 'parameter-value';
            valueLine.textContent = value.toFixed(2);
            const meter = document.createElement('meter');
            meter.min = min; meter.max = max; meter.value = value;
            meter.setAttribute('aria-label', (label || id) + ' current value');
            head.append(valueLine);
            const controls = document.createElement('div');
            controls.className = 'parameter-controls';
            const inputLabel=document.createElement('label');
            inputLabel.textContent='Input ';
            const input=document.createElement('select');
            input.add(new Option(mapping?.input || 'Normal tracking',''));
            for(const row of customInputs)input.add(new Option(row.name,row.name));
            input.value=config.customInput||'';
            inputLabel.append(input);controls.append(inputLabel);
            const smoothingLabel = document.createElement('label');
            smoothingLabel.textContent = 'Smoothing ';
            const smoothing = document.createElement('input');
            smoothing.type = 'range';
            smoothing.min = '0';
            smoothing.max = '100';
            smoothing.value = String(Math.round(Number(config.smoothing) || 0));
            smoothingLabel.append(smoothing);
            const blinkLabel = document.createElement('label');
            const blink = document.createElement('input');
            blink.type = 'checkbox';
            blink.checked = config.autoBlink === true;
            blinkLabel.append(blink, document.createTextNode(' Auto-Blinking'));
            const breathLabel = document.createElement('label');
            const breath = document.createElement('input');
            breath.type = 'checkbox';
            breath.checked = config.autoBreath === true;
            breathLabel.append(breath, document.createTextNode(' Auto-Breathing'));
            const outputLabel = document.createElement('label');
            outputLabel.textContent = 'Output';
            const output = document.createElement('span'); output.textContent = id;
            outputLabel.append(output);
            const range = document.createElement('span'); range.className = 'parameter-range';
            range.textContent = 'Range ' + min + ' to ' + max + ' · Rest ' + def;
            controls.append(outputLabel, meter, range, smoothingLabel, blinkLabel, breathLabel);
            const update = () => {
                settings[id] = {
                    ...config,
                    customInput: input.value,
                    smoothing: Number(smoothing.value) || 0,
                    autoBlink: blink.checked,
                    autoBreath: breath.checked,
                };
                save();
            };
            smoothing.oninput = update;
            input.onchange = update;
            blink.onchange = update;
            breath.onchange = update;
            row.append(head, controls);
            list.append(row);
            rows.push({ id, row, valueLine, meter, core, index });
            visibility?.observe(row);
            shown++;
        }
        if (status) {
            status.textContent = shown
                ? shown + ' parameter' + (shown === 1 ? '' : 's') + ' shown. Auto-Blinking and Auto-Breathing are saved for this model.'
                : 'No parameters match the filter.';
        }
    };

    const refresh = () => {
        const viewer = live2d();
        if (!viewer) {
            if (tab) tab.hidden = true;
            if (panel) panel.hidden = true;
            return;
        }
        if (tab) tab.hidden = false;
        settings = loadParameterSettings(viewer);
        viewer.parameterSettings = settings;
        render();
        fetch('/api/plugins/custom-parameters').then(r=>r.ok?r.json():{}).then(data=>{
            if(live2d()!==viewer)return;
            customInputs=Array.isArray(data.parameters)?data.parameters:[];
            render();
        }).catch(()=>{});
        if (search) search.oninput = render;
    };

    // Keep the visible values live while the panel is open.
    const timer = setInterval(() => {
        if (document.hidden || !panel || panel.hidden || document.getElementById('expression-modal')?.classList.contains('hidden')) return;
        for (const entry of rows) {
            if (visibility && !visibleRows.has(entry.row)) continue;
            try {
                const value = Number(entry.core.getParameterValueByIndex?.(entry.index) ?? 0);
                const text = value.toFixed(2);
                if (entry.valueLine.textContent !== text) entry.valueLine.textContent = text;
                if (entry.meter.value !== value) entry.meter.value = value;
            } catch (_) { /* model changed */ }
        }
    }, 100);
    window.addEventListener('pagehide', () => {clearInterval(timer);visibility?.disconnect();});

    return { refresh };
}
