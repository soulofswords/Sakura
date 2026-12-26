/* External MCP connections, matching the NVIDIA Broadcast setup flow. */
window.installAgentServices = function ({api,perform,renderRun,selectRun}={}) {
    const byId = id => document.getElementById(id);
    const connections = byId('connections').closest('section');
    connections.id = 'service-connections';
    connections.querySelector('p').textContent = 'Add your provider’s MCP server URL and any required bearer token, just like NVIDIA Broadcast. Google signs in through its own account card in this sidebar; LinkedIn and other services need an MCP provider with the permissions you need. Saving a connection does not run tools; discovery and actions still need approval.';
    connections.parentElement.prepend(connections);
    const integrations=document.createElement('section');integrations.className='card';integrations.id='agent-integrations';
    integrations.innerHTML='<h2>Web & security tools</h2><p>Playwright uses Sakura’s isolated browser. Nuclei checks only origins you authorize below. You can also ask Teacher to add these tools.</p><div id="integration-status" role="status">Checking tools…</div><div class="row"><button type="button" data-integration="playwright">Set up Playwright</button><button type="button" data-integration="nuclei">Install Nuclei</button></div><details><summary>Credentials & authorized scan targets</summary><label>Authorized Nuclei origins, one per line<textarea id="nuclei-origins" placeholder="https://your-owned-site.example"></textarea></label><p>Authorize only sites you own or have permission to test. Scans make active HTTP requests.</p><button id="integration-save" type="button">Save tool settings</button></details>';
    connections.after(integrations);
    async function integrationState(){try{const data=await api('integrations');byId('integration-status').textContent=Object.entries(data).map(([key,value])=>key+': '+(value.ready?'Ready':value.installed?'Installed · authorize targets':value.configured?'Configured':'Setup needed')).join(' · ');if(document.activeElement!==byId('nuclei-origins'))byId('nuclei-origins').value=(data.nuclei?.origins||[]).join('\n');}catch(error){byId('integration-status').textContent=error.message;}}
    for(const button of integrations.querySelectorAll('[data-integration]'))button.onclick=()=>perform(async()=>{const run=await api('integrations/'+button.dataset.integration+'/setup',{});selectRun?.(run.id);renderRun(run);window.dispatchEvent(new CustomEvent('sakura-agent-task-view'));});
    byId('integration-save').onclick=()=>perform(async()=>{await api('integrations/configure',{scan_origins:byId('nuclei-origins').value.split('\n').map(value=>value.trim()).filter(Boolean)});await integrationState();});
    if(api)void integrationState();
    const google = byId('google-calendar');
    const schedule = document.createElement('section'); schedule.className = 'card';
    schedule.id = 'connected-calendar-schedule';
    const heading = document.createElement('h2'); heading.textContent = 'Schedule';
    schedule.append(heading, byId('schedule-manager')); google.before(schedule);
    // The built-in Google grant is the account's permanent connection: Calendar offline access
    // plus optional Drive/Docs/Sheets, refreshed by the app rather than re-authorized per use.
    // The studio layout hides <aside>, so the card joins the Connections panels in <main> once
    // that installer has moved them (it runs after this one, hence the microtask).
    google.hidden = false;
    byId('linkedin-state').closest('section').hidden = true;
    const showAccountCard = () => {
        const view = document.body.dataset.agentView || '';
        google.hidden = !!view && view !== 'connections';
    };
    // The studio owns the view switch (and builds its nav after this installer runs), so the
    // card follows delegated nav clicks rather than a poll.
    document.addEventListener('click', event => {
        if (event.target.closest?.('#agent-studio-nav')) queueMicrotask(showAccountCard);
    });
    queueMicrotask(() => {
        if (connections.closest('main')) connections.parentElement.insertBefore(google, connections);
    });
    return {render(state) {
        const connected = !!state.calendar?.connected;
        schedule.dataset.calendarConnected = String(connected);
        const view = document.body.dataset.agentView;
        schedule.hidden = !connected || (!!view && view !== 'connections');
        // Only the Connections view owns the account card, so the other views stay uncluttered.
        showAccountCard();
    }};
};
