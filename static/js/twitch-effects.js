// Twitch chat visuals: emotes rain onto the stage and chat messages fly across.
// Read-only — it never posts to chat. Both the VTuber poll and the Chat Reader
// feed drop(); a seen-set keyed by message id keeps one message from spawning twice.
const EMOTE_URL = id => `https://static-cdn.jtvnw.net/emoticons/v2/${id}/default/dark/3.0`;

export function installTwitchEffects(viewer) {
    const container = viewer?.container;
    if (!container) return { drop() {}, reward() {} };
    if (getComputedStyle(container).position === 'static') container.style.position = 'relative';
    const overlay = document.createElement('div');
    overlay.id = 'twitch-effects-overlay';
    overlay.style.cssText = 'position:absolute;inset:0;overflow:hidden;pointer-events:none;z-index:4';
    container.append(overlay);

    const bind = (id, key, fallback) => {
        const el = document.getElementById(id);
        const saved = localStorage.getItem(key);
        const on = saved === null ? fallback : saved === 'true';
        if (el) { el.checked = on; el.onchange = () => localStorage.setItem(key, String(el.checked)); }
        return () => el ? el.checked : on;
    };
    const emotesOn = bind('twitch-emotes-enabled', 'sakura_twitch_emotes', true);
    const flyOn = bind('twitch-chatfly-enabled', 'sakura_twitch_chatfly', false);
    const rewardKey = 'sakura_twitch_reward_actions';
    let rewardActions = {};
    try { rewardActions = JSON.parse(localStorage.getItem(rewardKey) || '{}'); } catch (_) {}
    if (!rewardActions || typeof rewardActions !== 'object' || Array.isArray(rewardActions)) rewardActions = {};
    const card = document.getElementById('twitch-effects-card');
    if (card) {
        const controls = document.createElement('div');
        controls.innerHTML = `<label>Reward ID<input data-reward="id" maxlength="64" placeholder="ID shown after a redemption"></label>
            <label>Avatar action<select data-reward="action"><option value="celebrate">Happy reaction & dance</option><option value="happy">Happy reaction</option><option value="emotes">Emote shower</option><option value="none">Banner only</option></select></label>
            <button type="button" data-reward="save">Save reward action</button><p data-reward="status" role="status"></p>`;
        const id = controls.querySelector('[data-reward="id"]'), action = controls.querySelector('[data-reward="action"]');
        const status = controls.querySelector('[data-reward="status"]');
        const fill = () => {
            for (const option of [...action.options]) if (option.dataset.model) option.remove();
            for (const name of viewer.live2d?.motionGroups?.() || []) {
                const option = new Option('Motion · ' + name, 'motion:' + name); option.dataset.model = 'true'; action.add(option);
            }
            for (const name of viewer.live2d?.expressions?.keys?.() || []) {
                const option = new Option('Expression · ' + name, 'expression:' + name); option.dataset.model = 'true'; action.add(option);
            }
            if (rewardActions[id.value]) action.value = rewardActions[id.value];
        };
        action.onfocus = fill;
        id.onchange = fill;
        controls.querySelector('[data-reward="save"]').onclick = () => {
            const key = id.value.trim();
            if (!/^[A-Za-z0-9_-]{1,64}$/.test(key)) { status.textContent = 'Enter the reward ID from a redemption.'; return; }
            if (Object.keys(rewardActions).length >= 50 && !Object.hasOwn(rewardActions, key)) { status.textContent = 'Up to 50 reward actions can be saved.'; return; }
            rewardActions[key] = action.value;
            try { localStorage.setItem(rewardKey, JSON.stringify(rewardActions)); status.textContent = 'Saved reward action.'; }
            catch (_) { status.textContent = 'Storage is full. This choice lasts for this session.'; }
        };
        card.append(controls);
    }

    const seen = new Set();
    let live = 0;
    const spawn = (node, keyframes, options) => {
        if (live >= 60) return;
        live++;
        overlay.append(node);
        let done = false;
        const finish = () => { if (done) return; done = true; node.remove(); live--; };
        const animation = node.animate(keyframes(), options);
        animation.onfinish = finish;
        animation.oncancel = finish;
    };
    const rain = id => {
        if (!/^\d+$/.test(String(id))) return;
        const img = document.createElement('img');
        img.src = EMOTE_URL(id);
        img.alt = '';
        const size = 28 + Math.random() * 28;
        img.style.cssText = `position:absolute;top:-${size}px;left:${Math.random() * 90}%;width:${size}px;height:${size}px;object-fit:contain`;
        const drift = (Math.random() * 2 - 1) * 60, spin = (Math.random() * 2 - 1) * 220;
        spawn(img, () => [
            { transform: 'translate(0,0) rotate(0deg)' },
            { transform: `translate(${drift}px,${container.clientHeight + size * 2}px) rotate(${spin}deg)` }],
            { duration: 2600 + Math.random() * 1800, easing: 'cubic-bezier(.3,.1,.7,1)' });
    };
    const fly = message => {
        const node = document.createElement('div');
        node.textContent = `${message.author || 'Viewer'}: ${message.text}`.slice(0, 120);
        node.style.cssText = `position:absolute;top:${8 + Math.random() * 70}%;left:100%;white-space:nowrap;font:600 16px system-ui,sans-serif;color:#fff;text-shadow:0 1px 3px rgba(0,0,0,.8)`;
        spawn(node, () => [{ transform: 'translateX(0)' },
            { transform: `translateX(-${container.clientWidth + node.offsetWidth + 40}px)` }],
            { duration: 7000 + Math.random() * 3000, easing: 'linear' });
    };
    const drop = messages => {
        for (const message of messages || []) {
            if (!message?.id || seen.has(message.id)) continue;
            seen.add(message.id);
            if (message.source && message.source !== 'twitch') continue;
            if (emotesOn()) for (const id of message.emotes || []) rain(id);
            if (flyOn() && message.text?.trim()) fly(message);
        }
        while (seen.size > 1000) seen.delete(seen.values().next().value);
    };
    const redeemed = new Set();
    let danceTimer;
    const reward = event => {
        if (!event) return;
        if (event.id && redeemed.has(event.id)) return;
        if (event.id) { redeemed.add(event.id); if (redeemed.size > 1000) redeemed.delete(redeemed.values().next().value); }
        const status = card?.querySelector('[data-reward="status"]');
        if (status) status.textContent = `Latest reward · ${event.reward || 'Reward'} · ID ${event.reward_id || 'unavailable'}`;
        const action = rewardActions[event.reward_id] || 'celebrate';
        if (action === 'none') return;
        if (action === 'happy' || action === 'celebrate') viewer.reactionExpressions?.begin?.('', 'happy');
        if (action === 'celebrate' && viewer.dance?.supported?.()) {
            viewer.dance.start('groove');
            clearTimeout(danceTimer);
            danceTimer = setTimeout(() => viewer.dance?.stop?.(), 8000);
        }
        if (action === 'emotes') for (let i = 0; i < 8; i++) rain('25');
        if (action.startsWith('motion:')) {
            const name = action.slice(7);
            if (viewer.live2d?.motionGroups?.().includes(name)) viewer.live2d.forceMotion(name);
        }
        if (action.startsWith('expression:')) {
            const name = action.slice(11);
            if (viewer.live2d?.expressions?.has(name)) viewer.live2d.setExpression(name, 1);
        }
    };
    window.addEventListener('pagehide', () => { clearTimeout(danceTimer); overlay.remove(); }, { once: true });
    return { drop, reward, overlay };
}
