export function installTwitchSignin() {
    const client = document.getElementById('twitch-client-id');
    const start = document.getElementById('twitch-signin');
    const stop = document.getElementById('twitch-signout');
    const link = document.getElementById('twitch-authorize');
    const status = document.getElementById('twitch-signin-status');
    if (!client || !start || !stop || !link || !status) return;
    let timer;
    let generation = 0;
    async function request(action, body) {
        const response = await fetch('/api/twitch/auth/' + action, {
            method: body === undefined ? 'GET' : 'POST',
            headers: {'Content-Type': 'application/json'},
            body: body === undefined ? undefined : JSON.stringify(body),
        });
        const result = await response.json();
        if (!response.ok) throw Error(result.error || 'Twitch sign-in failed.');
        return result;
    }
    function show(result) {
        status.textContent = result.connected ? 'Signed in as ' + result.username : 'Signed out';
        if (result.client_id) client.value = result.client_id;
        if (result.connected) {
            for (const prefix of ['reader', 'cohost']) {
                const username = document.getElementById(prefix + '-twitch-username');
                if (username) username.value = result.username;
            }
        }
    }
    async function poll(session, interval) {
        if (session !== generation) return;
        try {
            const result = await request('poll', {});
            if (session !== generation) return;
            if (result.pending) timer = setTimeout(() => poll(session, interval), interval);
            else { link.hidden = true; show(result); start.disabled = false; }
        } catch (error) { status.textContent = error.message; start.disabled = false; }
    }
    start.onclick = async () => {
        const session = ++generation;
        clearTimeout(timer);
        start.disabled = true;
        try {
            const result = await request('start', {client_id: client.value.trim()});
            const target = new URL(result.verification_uri);
            if (target.origin !== 'https://www.twitch.tv' || target.pathname !== '/activate') throw Error('Invalid Twitch sign-in address.');
            link.href = target.href;
            link.hidden = false;
            link.textContent = 'Authorize on Twitch · ' + result.user_code;
            status.textContent = 'Open Twitch authorization and approve the requested permissions.';
            timer = setTimeout(() => poll(session, result.interval * 1000), result.interval * 1000);
        } catch (error) { status.textContent = error.message; start.disabled = false; }
    };
    stop.onclick = async () => {
        ++generation;
        clearTimeout(timer);
        link.hidden = true;
        start.disabled = false;
        try { show(await request('disconnect', {})); } catch (error) { status.textContent = error.message; }
    };
    request('status').then(show).catch(error => { status.textContent = error.message; });
    window.addEventListener('pagehide', () => { ++generation; clearTimeout(timer); }, {once: true});
}
