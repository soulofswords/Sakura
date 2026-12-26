export function reviseCubismReferences(settings, revision) {
    if (!revision) return settings;
    const base = new URL(settings.url, location.href);
    const revise = value => {
        if (typeof value !== 'string' || !value) return value;
        const url = new URL(value, base);
        if (url.origin !== base.origin || !url.pathname.startsWith('/models/')) return value;
        url.searchParams.set('sakura_export', String(revision));
        return url.href;
    };
    const refs = settings.FileReferences || {};
    for (const key of ['Moc', 'Physics', 'Pose', 'UserData', 'DisplayInfo']) {
        if (refs[key]) refs[key] = revise(refs[key]);
    }
    if (Array.isArray(refs.Textures)) refs.Textures = refs.Textures.map(revise);
    for (const entry of refs.Expressions || []) entry.File = revise(entry.File);
    for (const entries of Object.values(refs.Motions || {})) {
        for (const entry of entries) {
            entry.File = revise(entry.File);
            if (entry.Sound) entry.Sound = revise(entry.Sound);
        }
    }
    return settings;
}

export function installCubismReload(getViewer, reload) {
    let pending = null, busy = false, revision = 0;
    const modelPath = value => {
        try { return decodeURIComponent(new URL(value || '', location.href).pathname); }
        catch (_) { return ''; }
    };
    const status = message => {
        const element = document.getElementById('cubismExportStatus');
        if (element) element.textContent = message;
    };
    async function drain() {
        if (busy) return;
        busy = true;
        try {
            while (pending) {
                const event = pending;
                pending = null;
                const viewer = getViewer(), layer = viewer?.live2d;
                const url = layer?.avatar?.internalModel?.settings?.url;
                if (!url || modelPath(url) !== modelPath(event.modelUrl)) continue;
                const view = {pan: {...layer.pan}, locked: layer.framingLocked,
                    x: layer.avatar.x, y: layer.avatar.y, scaleX: layer.avatar.scale.x,
                    scaleY: layer.avatar.scale.y, rotation: layer.avatar.rotation,
                    anchorX: layer.avatar.anchor.x, anchorY: layer.avatar.anchor.y,
                    zoom: viewer.camera.zoom};
                // Keep the model's identity stable while bypassing every exported asset cache.
                await reload(event.modelUrl, String(Date.now()) + '-' + (++revision));
                const current = getViewer()?.live2d;
                if (!current) {
                    const selected = modelPath(getViewer()?.lastModelUrl);
                    if (selected && selected !== modelPath(event.modelUrl)) continue;
                    throw Error('The exported model could not reload. Check the saved model files.');
                }
                if (modelPath(current.avatar?.internalModel?.settings?.url) !== modelPath(event.modelUrl)) continue;
                if (current === layer) throw Error('The exported model could not reload. Check the saved model files.');
                current.pan = view.pan;
                current.framingLocked = view.locked;
                current.owner.camera.zoom = view.zoom;
                current.owner.camera.updateProjectionMatrix?.();
                current.fit();
                if (view.locked) {
                    current.avatar.position.set(view.x, view.y);
                    current.avatar.scale.set(view.scaleX, view.scaleY);
                    current.avatar.anchor.set(view.anchorX, view.anchorY);
                }
                current.avatar.rotation = view.rotation;
                current.breathBaseY = null;
                status('Cubism export reloaded. Your model framing is preserved.');
            }
        } catch (error) {
            status('Export reload failed: ' + error.message);
        } finally { busy = false; }
    }
    window.addEventListener('sakura-cubism-export', event => {
        if (!event.detail?.modelUrl) return;
        let requested;
        try { requested = new URL(event.detail.modelUrl, location.href); }
        catch (_) { return; }
        if (requested.origin !== location.origin || !requested.pathname.startsWith('/models/')) return;
        pending = event.detail;
        void drain();
    });
}
