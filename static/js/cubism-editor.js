/** Stream the active Live2D runtime parameters to the official Cubism Editor API. */
export function readCubismParameters(viewer) {
    const core = viewer?.live2d?.avatar?.internalModel?.coreModel;
    if (!core) return [];
    const count = Math.min(core.getParameterCount(), 2000);
    const parameters = [];
    for (let index = 0; index < count; index++) {
        const Id = core._model?.parameters?.ids?.[index];
        const Value = core.getParameterValueByIndex(index);
        if (typeof Id === 'string' && Number.isFinite(Value)) parameters.push({Id, Value});
    }
    return parameters;
}

export function cubismExportMatches(currentUrl, exportUrl) {
    try {
        const urls = [currentUrl, exportUrl].map(value => {
            if (typeof value !== 'string' || /(?:^|\/)\.\.?(?:\/|$)/.test(decodeURIComponent(value.split(/[?#]/)[0]))) return null;
            const url = new URL(value, location.href);
            return url.origin === location.origin && url.pathname.startsWith('/models/')
                && url.pathname.toLowerCase().endsWith('.model3.json') ? decodeURIComponent(url.pathname) : null;
        });
        return Boolean(urls[0] && urls[0] === urls[1]);
    } catch { return false; }
}

export function installCubismEditor(getViewer) {
    const element = id => document.getElementById(id);
    let sync = false;
    let syncRevision = 0;
    let syncUpdate = Promise.resolve();
    let autoReload = false;
    let exportCursor = 0;
    let registeredModel = '';
    let exportRevision = 0;
    let exportUpdate = Promise.resolve();
    let busy = false;
    let lastPoll = 0;
    let current = {state: 'disconnected', connected: false};
    async function request(operation, payload, updateStatus = true) {
        const options = payload === undefined ? {} : {
            method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload),
        };
        const response = await fetch('/api/vtuber/cubism/' + operation, options);
        const data = await response.json();
        if (!response.ok) throw Error(data.error || 'Cubism Editor request failed.');
        if (updateStatus) {
            current = data;
            render();
        }
        return data;
    }
    function render() {
        const status = element('cubismStatus');
        if (!status) return;
        const messages = {
            disconnected: 'Disconnected', connecting: 'Connecting to Cubism Editor…',
            awaiting_approval: 'Enable Allow for Sakura in Cubism Editor external application integration settings.',
            paused: 'Connected. Parameter streaming paused.',
            ready: 'Connected. Open the matching model in Cubism Editor and enable parameter streaming.',
            streaming: 'Sending Live2D parameters to Cubism Editor',
            awaiting_model: 'Select a model in Cubism Editor.',
            no_matching_parameters: 'The selected Editor model has no matching Live2D parameter IDs.',
        };
        status.textContent = current.error || messages[current.state] || current.state;
        if (current.state === 'streaming') status.textContent += ` · ${current.matched_parameters} parameters`;
        element('cubismConnectBtn')?.toggleAttribute('disabled', current.connected || current.state === 'connecting');
        element('cubismDisconnectBtn')?.toggleAttribute('disabled', !current.connected && current.state !== 'connecting');
    }
    function currentModelUrl() {
        const value = getViewer()?.live2d?.avatar?.internalModel?.settings?.url;
        if (!cubismExportMatches(value, value)) return '';
        return new URL(value, location.href).pathname;
    }
    function exportStatus(message) {
        const status = element('cubismExportStatus');
        if (status) status.textContent = message;
    }
    function showError(error) {
        const status = element('cubismStatus');
        if (status) status.textContent = error.message;
    }
    const controller = {
        async connect(port = 22033) {
            const reloadRequested = autoReload;
            const result = await request('connect', {port});
            if (reloadRequested) await controller.setAutoReload(true);
            return result;
        },
        async disconnect() {
            sync = false;
            ++syncRevision;
            await controller.setAutoReload(false);
            if (element('cubismAutoReload')) element('cubismAutoReload').checked = false;
            await syncUpdate.catch(() => {});
            if (element('cubismSyncEnabled')) element('cubismSyncEnabled').checked = false;
            return request('disconnect', {});
        },
        status: () => request('status'),
        setSync(enabled) {
            sync = false;
            const revision = ++syncRevision;
            syncUpdate = syncUpdate.catch(() => {}).then(() => request('sync', {enabled: Boolean(enabled)}));
            return syncUpdate.then(() => {
                if (revision === syncRevision) sync = Boolean(enabled);
            });
        },
        setAutoReload(enabled) {
            autoReload = false;
            const revision = ++exportRevision;
            const modelUrl = enabled ? currentModelUrl() : '';
            if (enabled && !modelUrl) {
                if (element('cubismAutoReload')) element('cubismAutoReload').checked = false;
                return Promise.reject(Error('Load a Live2D model from the Sakura library before enabling export reload.'));
            }
            exportUpdate = exportUpdate.catch(() => {}).then(() => request('exports', {enabled: Boolean(enabled), model_url: modelUrl}));
            return exportUpdate.then(() => {
                if (revision !== exportRevision) return;
                autoReload = Boolean(enabled);
                registeredModel = modelUrl;
                exportCursor = 0;
                exportStatus(autoReload ? 'Waiting for a Cubism Editor export into this model’s Sakura library folder.' : 'Export reload disabled.');
            });
        },
        async pollExports() {
            if (!autoReload) return;
            const modelUrl = currentModelUrl();
            if (!modelUrl) {
                exportStatus('Waiting for a loaded Live2D model from the Sakura library.');
                return;
            }
            if (modelUrl !== registeredModel) await controller.setAutoReload(true);
            const revision = exportRevision;
            const result = await request('exports?after=' + exportCursor, undefined, false);
            if (!autoReload || revision !== exportRevision) return;
            let latest = null;
            for (const event of result.events || []) {
                if (event.id <= exportCursor) continue;
                if (event.status === 'outside_library') exportStatus('Export into the loaded model’s Sakura library folder to reload it.');
                else if (event.status === 'different_model') exportStatus('Export belongs to a different model. Waiting for the loaded model’s export.');
                else if (event.status === 'unavailable') exportStatus('Exported model files could not be read. Export again after the files finish saving.');
                else if (event.status === 'ready' && cubismExportMatches(currentModelUrl(), event.model_url)) latest = event;
            }
            exportCursor = Math.max(exportCursor, result.cursor || 0);
            if (result.error) exportStatus(result.error);
            if (latest) {
                exportStatus('Reloading the loaded model from its Cubism Editor export…');
                window.dispatchEvent(new CustomEvent('sakura-cubism-export', {detail: {
                    modelUrl: latest.model_url, exportId: latest.id, kind: latest.kind,
                }}));
            }
        },
        destroy() { clearInterval(timer); },
    };
    element('cubismConnectBtn')?.addEventListener('click', () => {
        controller.connect(Number(element('cubismPort')?.value || 22033)).catch(showError);
    });
    element('cubismDisconnectBtn')?.addEventListener('click', () => controller.disconnect().catch(showError));
    element('cubismSyncEnabled')?.addEventListener('change', event => controller.setSync(event.target.checked).catch(showError));
    element('cubismAutoReload')?.addEventListener('change', event => controller.setAutoReload(event.target.checked).catch(error => {
        event.target.checked = false;
        exportStatus(error.message);
    }));
    const timer = setInterval(async () => {
        if (busy) return;
        busy = true;
        try {
            const now = performance.now();
            if (now - lastPoll >= 1000) {
                lastPoll = now;
                await controller.status();
                if (autoReload && current.connected) await controller.pollExports();
            }
            if (sync && current.connected && current.approved) {
                const parameters = readCubismParameters(getViewer());
                if (parameters.length) await request('parameters', {parameters});
            }
        } catch (error) { showError(error); }
        finally { busy = false; }
    }, 100);
    controller.status().catch(showError);
    return controller;
}
