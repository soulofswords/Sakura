let resizeSource, resizeTarget;
export function resizeNDIFrame(frame, width, height) {
    const source = resizeSource ||= document.createElement('canvas');
    if (source.width !== frame.width) source.width = frame.width;
    if (source.height !== frame.height) source.height = frame.height;
    source.getContext('2d').putImageData(new ImageData(
        new Uint8ClampedArray(frame.pixels.buffer, frame.pixels.byteOffset, frame.pixels.byteLength),
        frame.width, frame.height), 0, 0);
    const target = resizeTarget ||= document.createElement('canvas');
    if (target.width !== width) target.width = width;
    if (target.height !== height) target.height = height;
    const scale = Math.max(width / frame.width, height / frame.height);
    const context = target.getContext('2d');
    context.clearRect(0, 0, width, height);
    context.drawImage(source, (width - frame.width * scale) / 2,
        (height - frame.height * scale) / 2, frame.width * scale, frame.height * scale);
    return {width, height, pixels: context.getImageData(0, 0, width, height).data};
}

export function installNDIControls(getViewer) {
    const toggle = document.getElementById('ndi-enabled');
    const name = document.getElementById('ndi-name');
    const fps = document.getElementById('ndi-fps');
    const size = document.getElementById('ndi-resolution');
    const status = document.getElementById('ndi-status');
    if (!toggle || !name || !fps || !size || !status) return;
    let token = '', generation = 0, timer = null, closing = false, lastStatusCheck = 0;
    let custom = {useCustomResolution: false, customWidthNDI: 1920, customHeightNDI: 1080};

    function lockSettings() {
        name.disabled = toggle.checked;
        fps.disabled = toggle.checked;
    }

    async function disable() {
        generation++;
        token = '';
        clearTimeout(timer);
        toggle.checked = false;
        lockSettings();
        const response = await fetch('/api/ndi/configure', {
            method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({enabled: false}),
        });
        if (!response.ok) throw Error((await response.json()).error || 'Could not stop NDI output.');
    }

    async function send(currentGeneration) {
        if (!token || currentGeneration !== generation || closing) return;
        const started = performance.now();
        try {
            let frame = getViewer()?.captureSpoutFrame(custom.useCustomResolution
                ? Math.max(custom.customWidthNDI, custom.customHeightNDI) : Number(size.value));
            if (frame && custom.useCustomResolution) {
                frame = resizeNDIFrame(frame, custom.customWidthNDI, custom.customHeightNDI);
            }
            if (frame) {
                // NDI requires even widths. Keep rows aligned when trimming one column.
                const width = Math.max(2, frame.width - frame.width % 2);
                let pixels = frame.pixels;
                if (width !== frame.width) {
                    pixels = new Uint8Array(width * frame.height * 4);
                    for (let y = 0; y < frame.height; y++) {
                        pixels.set(frame.pixels.subarray(y * frame.width * 4,
                            y * frame.width * 4 + Math.min(width, frame.width) * 4), y * width * 4);
                    }
                }
                const response = await fetch(`/api/ndi/frame?width=${width}&height=${frame.height}`, {
                    method: 'POST', headers: {'Content-Type': 'application/octet-stream', 'x-ndi-session': token},
                    body: pixels,
                });
                if (!response.ok) throw Error((await response.json()).error || 'NDI frame failed.');
                if (currentGeneration !== generation) return;
                status.textContent = `Sending ${width} × ${frame.height} through NDI. Select ${name.value} in your NDI receiver.`;
            } else {
                if (started - lastStatusCheck > 2000) {
                    lastStatusCheck = started;
                    const response = await fetch('/api/ndi/status');
                    const data = await response.json();
                    if (!response.ok || !data.enabled) throw Error(data.error || 'NDI output stopped.');
                }
                status.textContent = 'NDI enabled. Load a character to begin output.';
            }
            if (currentGeneration === generation) {
                timer = setTimeout(() => send(currentGeneration),
                    Math.max(0, 1000 / Number(fps.value) - (performance.now() - started)));
            }
        } catch (error) {
            if (currentGeneration !== generation) return;
            try {
                await disable();
            } catch (stopError) {
                status.textContent = `${error.message} ${stopError.message}`;
                return;
            }
            status.textContent = error.message;
        }
    }

    toggle.onchange = async () => {
        toggle.disabled = true;
        try {
            if (!toggle.checked) {
                await disable();
                status.textContent = 'NDI output is off.';
                return;
            }
            const response = await fetch('/api/ndi/configure', {
                method: 'POST', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({enabled: true, name: name.value || 'Sakura', fps: Number(fps.value)}),
            });
            const data = await response.json();
            if (!response.ok || !data.enabled || !data.token) throw Error(data.error || 'NDI did not start.');
            if (closing) {
                await disable();
                return;
            }
            token = data.token;
            localStorage.setItem('sakura_ndi_name', name.value || 'Sakura');
            localStorage.setItem('sakura_ndi_fps', fps.value);
            void send(++generation);
        } catch (error) {
            toggle.checked = false;
            status.textContent = error.message;
        } finally {
            toggle.disabled = false;
            lockSettings();
        }
    };

    const instance = Number(new URLSearchParams(location.search).get('instance') || 1);
    name.value = localStorage.getItem('sakura_ndi_name') || (instance > 1 ? `Sakura VTuber ${instance}` : 'Sakura');
    fps.value = localStorage.getItem('sakura_ndi_fps') || '30';
    size.value = localStorage.getItem('sakura_ndi_resolution') || '720';
    size.addEventListener('change', () => {
        custom.useCustomResolution = false;
        localStorage.setItem('sakura_ndi_resolution', size.value);
    });
    toggle.checked = false;
    fetch('/api/ndi/status').then(response => {
        if (!response.ok) throw Error('NDI service unavailable.');
        return response.json();
    }).then(data => {
        if (!data.supported) {
            toggle.disabled = true;
            status.textContent = 'NDI output requires 64-bit Windows.';
        } else if (!data.runtime_available) {
            status.textContent = `Install the NDI runtime from ${data.install_url} to enable output.`;
        } else if (!token) {
            status.textContent = 'NDI output is off. Enabling shares the character with NDI receivers on your network.';
        }
    }).catch(error => {
        status.textContent = error.message;
        toggle.disabled = true;
    });
    window.addEventListener('pagehide', () => {
        closing = true;
        if (token) navigator.sendBeacon('/api/ndi/configure',
            new Blob([JSON.stringify({enabled: false})], {type: 'application/json'}));
        token = '';
        generation++;
        clearTimeout(timer);
    });
    return {
        async status() {
            const response = await fetch('/api/ndi/status');
            const data = await response.json();
            if (!response.ok || !data.runtime_major) throw Error(data.error || 'Install the official NDI runtime first.');
            return {ndiActive: Boolean(data.enabled && token), useNDI5: data.runtime_major >= 5, ...custom};
        },
        async configure(config) {
            const previous = custom;
            custom = {useCustomResolution: config.useCustomResolution,
                customWidthNDI: config.customWidthNDI, customHeightNDI: config.customHeightNDI};
            try {
                if (toggle.checked !== config.ndiActive) {
                    toggle.checked = config.ndiActive;
                    await toggle.onchange();
                    if (config.ndiActive && !token) throw Error(status.textContent || 'NDI output could not start.');
                }
                return await this.status();
            } catch (error) {
                custom = previous;
                throw error;
            }
        },
    };
}
