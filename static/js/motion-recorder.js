// Model Settings → Motion (Live2D only). Records the live parameter values and saves them
// next to the model as a .motion3.json, the same format VTube Studio records.
const MAX_SECONDS = 30;
const FPS = 30;

export function installMotionRecorder(getViewer) {
    const name = document.getElementById('motion-name');
    const record = document.getElementById('motion-record');
    const stop = document.getElementById('motion-stop');
    const save = document.getElementById('motion-save');
    const status = document.getElementById('motion-status');
    const duration = document.getElementById('motion-duration');
    const tab = document.querySelector('[data-model-tab="motion"]');
    const panel = document.querySelector('[data-model-panel="motion"]');
    const live2d = () => getViewer()?.live2d || null;
    let recording = null;
    let recorded = null;

    const setStatus = text => { if (status) status.textContent = text; };
    const setDuration = seconds => { if (duration) duration.textContent = seconds.toFixed(1) + ' s'; };

    const stopRecording = () => {
        if (!recording) return;
        recorded = buildMotion();
        cancelAnimationFrame(recording.raf);
        recording = null;
        if (record) record.disabled = false;
        if (stop) stop.disabled = true;
        if (save) save.disabled = !recorded;
        setStatus(recorded ? 'Recording stopped. Name it and save the .motion3.json.' : 'Nothing was recorded.');
    };

    const startRecording = () => {
        const viewer = live2d();
        if (!viewer) { setStatus('Load a Live2D model first.'); return; }
        const core = viewer.avatar?.internalModel?.coreModel;
        const ids = core?._model?.parameters?.ids ? Array.from(core._model.parameters.ids) : [];
        if (!ids.length) { setStatus('This model has no parameters to record.'); return; }
        recorded = null;
        if (save) save.disabled = true;
        if (record) record.disabled = true;
        if (stop) stop.disabled = false;
        const started = performance.now();
        const frames = [];
        const sample = () => {
            if (!recording) return;
            const now = performance.now();
            const t = (now - started) / 1000;
            const values = new Array(ids.length);
            for (let i = 0; i < ids.length; i++) values[i] = Number(core.getParameterValueByIndex?.(i) ?? 0);
            frames.push({ t, values });
            setDuration(t);
            if (t >= MAX_SECONDS) { stopRecording(); return; }
            recording.raf = requestAnimationFrame(sample);
        };
        recording = { started, frames, ids, raf: 0 };
        setStatus('Recording… move the model or let it breathe, then press Stop.');
        recording.raf = requestAnimationFrame(sample);
    };

    const buildMotion = () => {
        if (!recording || !recording.frames.length) return null;
        const { ids, frames } = recording;
        const curves = [];
        let totalSegments = 0;
        let totalPoints = 0;
        for (let i = 0; i < ids.length; i++) {
            const points = frames.map(frame => [frame.t, frame.values[i]]);
            const values = points.map(point => point[1]);
            if (Math.max(...values) - Math.min(...values) < 1e-4) continue;
            const segments = [0];
            for (const [t, v] of points) segments.push(Number(t.toFixed(4)), Number(v.toFixed(4)));
            curves.push({ Target: 'Parameter', Id: String(ids[i]), Segments: segments });
            totalSegments += points.length - 1;
            totalPoints += points.length;
        }
        if (!curves.length) return null;
        const last = frames[frames.length - 1].t;
        return {
            Version: 3,
            Meta: {
                Duration: Number(last.toFixed(3)),
                Fps: FPS,
                Loop: false,
                AreBeziersRestricted: true,
                CurveCount: curves.length,
                TotalSegmentCount: totalSegments,
                TotalPointCount: totalPoints,
                UserDataCount: 0,
                TotalUserDataSize: 0,
            },
            Curves: curves,
        };
    };

    const saveMotion = async () => {
        const viewer = live2d();
        if (!viewer) { setStatus('Load a Live2D model first.'); return; }
        const motion = recorded;
        if (!motion) { setStatus('Record some movement first.'); return; }
        const settingsUrl = viewer.avatar?.internalModel?.settings?.url;
        const model = settingsUrl ? new URL(settingsUrl, location.href).pathname.replace(/^\/models\//, '').split('/').map(decodeURIComponent).join('/') : '';
        const label = String(name?.value || '').trim() || 'Recorded motion';
        if (save) save.disabled = true;
        setStatus('Saving…');
        try {
            const response = await fetch('/api/models/live2d-motion', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ model, name: label, motion }),
            });
            const data = await response.json();
            if (!response.ok) throw Error(data.error || 'The motion could not be saved.');
            setStatus('Saved ' + data.path + '. Reload the model to see it in the animation list.');
        } catch (error) {
            setStatus(error.message || 'The motion could not be saved.');
        } finally {
            if (save) save.disabled = false;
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
        if (record) record.disabled = false;
        if (stop) stop.disabled = true;
        if (save) save.disabled = true;
        setDuration(0);
        setStatus('Record the live parameter values, then save them as a .motion3.json next to the model.');
        if (record) record.onclick = startRecording;
        if (stop) stop.onclick = () => stopRecording();
        if (save) save.onclick = saveMotion;
    };

    return { refresh };
}
