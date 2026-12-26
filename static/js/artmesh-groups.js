// Model Settings → Parameters → ArtMesh groups (Live2D only). VTube Studio lets you group
// ArtMeshes and tint the group at once; this stores named groups per model and applies the
// tint through the Cubism drawable colours.
const KEY_PREFIX = 'sakura_live2d_groups:';

export function groupsKey(viewer) {
    const url = viewer?.avatar?.internalModel?.settings?.url;
    return url ? KEY_PREFIX + new URL(url, location.href).pathname : '';
}

export function loadGroups(viewer) {
    const key = groupsKey(viewer);
    if (!key) return [];
    try {
        const saved = JSON.parse(localStorage.getItem(key) || '[]');
        return Array.isArray(saved) ? saved.filter(group => group && typeof group.name === 'string' && Array.isArray(group.members)) : [];
    } catch (_) {
        return [];
    }
}

export function saveGroups(viewer, groups) {
    const key = groupsKey(viewer);
    if (!key) return groups;
    try { localStorage.setItem(key, JSON.stringify(groups)); } catch (_) { /* session only */ }
    return groups;
}

export function installArtmeshGroups(getViewer) {
    const name = document.getElementById('artmesh-group-name');
    const members = document.getElementById('artmesh-group-members');
    const save = document.getElementById('artmesh-group-save');
    const list = document.getElementById('artmesh-group-list');
    const status = document.getElementById('artmesh-group-status');
    const live2d = () => getViewer()?.live2d || null;
    let groups = [];

    const setStatus = text => { if (status) status.textContent = text; };

    const render = () => {
        const viewer = live2d();
        if (!viewer || !list) return;
        const core = viewer.avatar?.internalModel?.coreModel;
        const ids = core?._model?.drawables?.ids ? Array.from(core._model.drawables.ids).map(String) : [];
        if (members) {
            const selected = new Set([...members.selectedOptions].map(option => option.value));
            members.replaceChildren(...ids.map(id => {
                const option = document.createElement('option');
                option.value = id;
                option.textContent = id;
                option.selected = selected.has(id);
                return option;
            }));
        }
        list.replaceChildren();
        for (const group of groups) {
            const row = document.createElement('div');
            row.className = 'expression-card';
            const title = document.createElement('strong');
            title.textContent = group.name + ' · ' + group.members.length + ' ArtMesh' + (group.members.length === 1 ? '' : 'es') + (group.hidden ? ' · hidden' : '');
            const color = document.createElement('input');
            color.type = 'color';
            color.value = group.color || '#ffffff';
            color.setAttribute('aria-label', 'Tint colour for ' + group.name);
            const apply = document.createElement('button');
            apply.type = 'button';
            apply.textContent = 'Apply tint';
            apply.onclick = () => {
                const painted = viewer.setArtMeshTint?.(group.members, color.value) || 0;
                group.color = color.value;
                saveGroups(viewer, groups);
                setStatus('Tinted ' + painted + ' ArtMesh' + (painted === 1 ? '' : 'es') + ' in “' + group.name + '”.');
            };
            const clear = document.createElement('button');
            clear.type = 'button';
            clear.textContent = 'Clear tint';
            clear.onclick = () => {
                viewer.setArtMeshTint?.(group.members, '#ffffff');
                group.color = '#ffffff';
                color.value = '#ffffff';
                saveGroups(viewer, groups);
                setStatus('Cleared the tint on “' + group.name + '”.');
            };
            const hide = document.createElement('button');
            hide.type = 'button';
            hide.textContent = 'Hide';
            hide.onclick = () => {
                const n = viewer.setArtMeshVisibility?.(group.members, false) || 0;
                group.hidden = true;
                saveGroups(viewer, groups);
                render();
                setStatus('Hid ' + n + ' ArtMesh' + (n === 1 ? '' : 'es') + ' in “' + group.name + '”.');
            };
            const show = document.createElement('button');
            show.type = 'button';
            show.textContent = 'Show';
            show.onclick = () => {
                const n = viewer.setArtMeshVisibility?.(group.members, true) || 0;
                group.hidden = false;
                saveGroups(viewer, groups);
                render();
                setStatus('Showed ' + n + ' ArtMesh' + (n === 1 ? '' : 'es') + ' in “' + group.name + '”.');
            };
            const remove = document.createElement('button');
            remove.type = 'button';
            remove.textContent = 'Delete';
            remove.onclick = () => {
                groups = groups.filter(entry => entry !== group);
                saveGroups(viewer, groups);
                render();
                setStatus('Deleted “' + group.name + '”.');
            };
            const actions = document.createElement('div');
            actions.className = 'expression-card-actions';
            actions.append(color, apply, clear, hide, show, remove);
            row.append(title, actions);
            list.append(row);
        }
        if (!groups.length) {
            const empty = document.createElement('p');
            empty.className = 'modal-hint';
            empty.textContent = 'No groups yet. Select ArtMeshes above, name the group and save it.';
            list.append(empty);
        }
    };

    const refresh = () => {
        const viewer = live2d();
        if (!viewer) {
            if (list) list.replaceChildren();
            return;
        }
        groups = loadGroups(viewer);
        render();
        if (save) save.onclick = () => {
            const label = String(name?.value || '').trim();
            const chosen = [...(members?.selectedOptions || [])].map(option => option.value);
            if (!label) { setStatus('Give the group a name first.'); return; }
            if (!chosen.length) { setStatus('Select at least one ArtMesh.'); return; }
            const existing = groups.find(group => group.name === label);
            if (existing) { existing.members = chosen; }
            else groups.push({ name: label, members: chosen, color: '#ffffff' });
            saveGroups(viewer, groups);
            if (name) name.value = '';
            render();
            setStatus('Saved “' + label + '” with ' + chosen.length + ' ArtMesh' + (chosen.length === 1 ? '' : 'es') + '.');
        };
    };

    return { refresh };
}
