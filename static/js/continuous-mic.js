export default class ContinuousMic {
    constructor(onUtterance, onStatus, options = {}) {
        this.onUtterance = onUtterance;
        this.onStatus = onStatus;
        this.generation = 0;
        this.enabled = false;
        this.options = options;
    }

    async start(deviceId = '') {
        this.stop();
        const generation = this.generation;
        const stream = await navigator.mediaDevices.getUserMedia({ audio: {
            ...(deviceId ? { deviceId: { exact: deviceId } } : {}),
            echoCancellation: true, noiseSuppression: true, autoGainControl: false,
        } });
        if (generation !== this.generation) { stream.getTracks().forEach(t => t.stop()); return; }
        this.stream = stream;
        this.context = new (window.AudioContext || window.webkitAudioContext)();
        await this.context.resume();
        if (generation !== this.generation) return;
        this.input = this.context.createMediaStreamSource(stream);
        this.analyser = this.context.createAnalyser();
        this.analyser.fftSize = 1024;
        this.input.connect(this.analyser);
        this.enabled = true;
        this._record(generation);
    }

    _record(generation) {
        if (!this.enabled || this.suspended || generation !== this.generation || this.recorder?.state==='recording') return;
        const recorder = new MediaRecorder(this.stream);
        this.recorder = recorder;
        const chunks = [];
        let recordTimer;
        let speechMs = 0, lastVoice = 0, consecutiveVoice = 0;
        let noiseFloor = .003;
        const started = performance.now();
        const minimumSpeech = this.options.minimumSpeechMs ?? 350;
        const pauseMs = this.options.pauseMs ?? 700;
        const maximumMs = this.options.maximumMs ?? 20000;
        const samples = new Float32Array(this.analyser.fftSize);
        this.onStatus('Listening…');
        recorder.ondataavailable = e => { if (e.data.size) chunks.push(e.data); };
        recorder.onstop = async () => {
            clearInterval(recordTimer);
            if(this.timer===recordTimer)this.timer=null;
            if (!this.enabled || this.suspended || generation !== this.generation) return;
            if (speechMs >= minimumSpeech && chunks.length) {
                this.onStatus('Preparing reply…');
                // No recorder runs while recognizing/generating/playing a reply.
                try { await this.onUtterance(new Blob(chunks, { type: recorder.mimeType })); }
                catch (err) { this.onStatus(err.message); }
            }
            this._record(generation);
        };
        recorder.start(200);
        recordTimer = setInterval(() => {
            if (generation !== this.generation || recorder.state !== 'recording') return;
            this.analyser.getFloatTimeDomainData(samples);
            const rms = Math.sqrt(samples.reduce((sum, value) => sum + value * value, 0) / samples.length);
            const now = performance.now();
            // Quiet laptop/headset microphones can carry speech below .012.
            // Keep a measured noise margin without an excessive fixed floor.
            const threshold = Math.max(.004, noiseFloor * 2.5);
            if (rms > threshold) {
                consecutiveVoice += 50;
                speechMs += 50;
                lastVoice = now;
                this.onStatus('Hearing you…');
            } else {
                if(consecutiveVoice < 150)speechMs=Math.max(0,speechMs-consecutiveVoice);
                consecutiveVoice=0;
                noiseFloor += (Math.min(rms,.02)-noiseFloor)*.04;
            }
            // Wait for a full pause, not the gaps between individual words.
            if ((speechMs >= minimumSpeech && now - lastVoice > pauseMs) ||
                (now - started > 5000 && speechMs < minimumSpeech) || now-started>maximumMs) recorder.stop();
        }, 50);
        this.timer=recordTimer;
    }

    pauseCapture() {
        this.suspended=true;clearTimeout(this.resumeTimer);clearInterval(this.timer);
        if(this.recorder?.state==='recording')this.recorder.stop();
    }

    resumeCapture() {
        clearTimeout(this.resumeTimer);
        const generation=this.generation;
        this.resumeTimer=setTimeout(()=>{if(!this.enabled||generation!==this.generation)return;this.suspended=false;this._record(generation);},600);
    }

    stop() {
        clearTimeout(this.resumeTimer);this.suspended=false;
        ++this.generation;
        this.enabled = false;
        clearInterval(this.timer);
        if (this.recorder?.state === 'recording') this.recorder.stop();
        this.input?.disconnect();
        this.stream?.getTracks().forEach(t => t.stop());
        this.context?.close();
        this.stream = null;
        this.onStatus('Microphone off');
    }
}
