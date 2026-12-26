// VMC uses meters, Unity coordinates, original bone-local transforms and world trackers.
import * as THREE from 'three';

const KEY = 'sakura_vmc_send';
const BONE_NAMES = ['Hips', 'Spine', 'Chest', 'UpperChest', 'Neck', 'Head', 'Jaw', 'LeftEye', 'RightEye'];
const FINGERS = ['Thumb', 'Index', 'Middle', 'Ring', 'Little'];
const JOINTS = ['Proximal', 'Intermediate', 'Distal'];
const ALIASES = {
    Hips: ['下半身', '腰', '骨盤', 'pelvis'], Spine: ['上半身', 'spine1'],
    Chest: ['上半身2', '上半身２', 'spine2'], UpperChest: ['上半身3', '上半身３', 'spine3'],
    Head: ['頭'], Neck: ['首'], Jaw: ['あご', '顎'],
    LeftEye: ['左目', 'eye.L', 'J_Adj_L_FaceEye'], RightEye: ['右目', 'eye.R', 'J_Adj_R_FaceEye'],
};
for (const [side, jp, suffix] of [['Left', '左', 'L'], ['Right', '右', 'R']]) {
    const parts = {
        Shoulder: [jp + '肩', jp + '鎖骨', 'shoulder.' + suffix, side + 'Clavicle'],
        UpperArm: [jp + '腕', side + 'Arm', 'upper_arm.' + suffix],
        LowerArm: [jp + 'ひじ', jp + '肘', side + 'ForeArm', 'forearm.' + suffix],
        Hand: [jp + '手首', 'hand.' + suffix],
        UpperLeg: [jp + '足', jp + '腿', side + 'UpLeg', side + 'Leg', 'thigh.' + suffix],
        LowerLeg: [jp + 'ひざ', jp + '膝', side + 'Knee', 'shin.' + suffix],
        Foot: [jp + '足首', 'foot.' + suffix], Toes: [jp + 'つま先', side + 'ToeBase', 'toe.' + suffix],
    };
    for (const [part, aliases] of Object.entries(parts)) { BONE_NAMES.push(side + part); ALIASES[side + part] = aliases; }
    for (const [fingerIndex, finger] of FINGERS.entries()) for (const [jointIndex, joint] of JOINTS.entries()) {
        const digit = fingerIndex === 0 ? jointIndex : jointIndex + 1;
        const japanese = ['親指', '人指', '中指', '薬指', '小指'][fingerIndex];
        const name = side + finger + joint;
        BONE_NAMES.push(name);
        ALIASES[name] = [jp + japanese + digit, jp + japanese + '０１２３'[digit], side + finger + (jointIndex + 1)];
    }
}
const normalize = name => String(name).toLowerCase().replace(/^(?:mixamorig|armature|bip\d*)[._ :\-]*/, '').replace(/[\s_.:\-]+/g, '');

function mappedBones(viewer) {
    const bones = {};
    if (viewer.vrm?.humanoid) {
        for (const name of BONE_NAMES) {
            let vrmName = name[0].toLowerCase() + name.slice(1);
            if (name.includes('Thumb')) vrmName = vrmName.replace(/Proximal$/, 'Metacarpal').replace(/Intermediate$/, 'Proximal');
            const bone = viewer.vrm.humanoid.getRawBoneNode?.(vrmName);
            if (bone) bones[name] = bone;
        }
        return bones;
    }
    const byName = new Map();
    viewer.model.traverse(node => {
        if (node.isBone && !byName.has(normalize(node.name))) byName.set(normalize(node.name), node);
    });
    for (const name of BONE_NAMES) {
        const match = [name, ...(ALIASES[name] || [])].map(normalize).find(alias => byName.has(alias));
        if (match) bones[name] = byName.get(match);
    }
    return bones;
}

function swappedName(name) {
    return name.replace(/Left|Right|left|right|_L\b|_R\b/g, part => ({Left: 'Right', Right: 'Left', left: 'right', right: 'left', _L: '_R', _R: '_L'})[part]);
}

function unityTransform(position, quaternion, scale, mirror) {
    const p = [position.x * scale, position.y * scale, -position.z * scale];
    const q = [-quaternion.x, -quaternion.y, quaternion.z, quaternion.w];
    if (mirror) { p[0] *= -1; q[1] *= -1; q[2] *= -1; }
    if (![...p, ...q].every(Number.isFinite) || p.some(value => Math.abs(value) > 10000) || quaternion.lengthSq() < 1e-12) return null;
    return {position: p, quaternion: q};
}

function pmxParents(bones, model) {
    const torso = bones.UpperChest || bones.Chest || bones.Spine || bones.Hips || model;
    const parents = {Hips: model, Spine: bones.Hips, Chest: bones.Spine, UpperChest: bones.Chest || bones.Spine,
        Neck: torso, Head: bones.Neck || torso, Jaw: bones.Head, LeftEye: bones.Head, RightEye: bones.Head};
    for (const side of ['Left', 'Right']) {
        Object.assign(parents, {[side + 'Shoulder']: torso, [side + 'UpperArm']: bones[side + 'Shoulder'] || torso,
            [side + 'LowerArm']: bones[side + 'UpperArm'], [side + 'Hand']: bones[side + 'LowerArm'],
            [side + 'UpperLeg']: bones.Hips, [side + 'LowerLeg']: bones[side + 'UpperLeg'],
            [side + 'Foot']: bones[side + 'LowerLeg'], [side + 'Toes']: bones[side + 'Foot']});
        for (const finger of FINGERS) for (const [index, joint] of JOINTS.entries()) {
            parents[side + finger + joint] = index ? bones[side + finger + JOINTS[index - 1]] : bones[side + 'Hand'];
        }
    }
    return parents;
}

export function buildVmcSample(viewer, options = {}) {
    if (!viewer?.model || viewer.live2d) return null;
    const bones = mappedBones(viewer);
    if (!Object.keys(bones).length) return null;
    const stageUnit = viewer.vrm ? .1 : Math.max(.0001, Math.min(10, Number(options.unitScale) || .08));
    const mirror = options.mirror === true;
    viewer.model.updateWorldMatrix(true, true);
    const worldTransform = node => unityTransform(node.getWorldPosition(new THREE.Vector3()), node.getWorldQuaternion(new THREE.Quaternion()).normalize(), stageUnit, mirror);
    const root = worldTransform(viewer.model);
    if (!root) return null;
    const result = {root, bones: {}, trackers: {}, blendshapes: {}};
    const parents = viewer.vrm ? null : pmxParents(bones, viewer.model);
    for (const [name, bone] of Object.entries(bones)) {
        // Include inherited scale, including the VRM loader's 10x stage conversion.
        const scale = bone.parent?.getWorldScale(new THREE.Vector3()) || new THREE.Vector3(1, 1, 1);
        let position = bone.position.clone().multiply(scale);
        let quaternion = bone.quaternion.clone().normalize();
        if (!viewer.vrm) {
            // PMX adds center/IK/helper bones that VMC's humanoid vocabulary cannot carry.
            const parent = parents[name] || viewer.model;
            const inverse = parent.getWorldQuaternion(new THREE.Quaternion()).invert();
            position = bone.getWorldPosition(new THREE.Vector3()).sub(parent.getWorldPosition(new THREE.Vector3())).applyQuaternion(inverse);
            quaternion = bone.getWorldQuaternion(new THREE.Quaternion()).premultiply(inverse).normalize();
        }
        const local = unityTransform(position, quaternion, stageUnit, mirror);
        if (local) result.bones[mirror ? swappedName(name) : name] = local;
    }
    for (const name of ['Head', 'Spine', 'LeftHand', 'RightHand', 'LeftFoot', 'RightFoot']) {
        if (!bones[name]) continue;
        const transform = worldTransform(bones[name]);
        if (transform) result.trackers[mirror ? swappedName(name) : name] = transform;
    }
    if (options.origin) {
        const inverse = new THREE.Quaternion().fromArray(options.origin.quaternion).invert();
        for (const transform of [result.root, ...Object.values(result.trackers)]) {
            transform.position = new THREE.Vector3().fromArray(transform.position).sub(new THREE.Vector3().fromArray(options.origin.position)).applyQuaternion(inverse).toArray();
            transform.quaternion = new THREE.Quaternion().fromArray(transform.quaternion).premultiply(inverse).toArray();
        }
    }
    const manager = viewer.vrm?.expressionManager;
    const values = {};
    if (manager) {
        for (const name of Object.keys(manager.expressionMap || {})) values[name] = manager.getValue(name);
    } else {
        for (const [name, entries] of Object.entries(viewer.morphMap || {})) {
            values[name] = Math.max(0, ...entries.map(({mesh, index}) => mesh.morphTargetInfluences?.[index] || 0));
        }
    }
    const presets = {A: 'aa', I: 'ih', U: 'ou', E: 'ee', O: 'oh', Blink: 'blink', Blink_L: 'blinkLeft', Blink_R: 'blinkRight', Joy: 'happy', Angry: 'angry', Sorrow: 'sad', Fun: 'relaxed', Neutral: 'neutral', LookUp: 'lookUp', LookDown: 'lookDown', LookLeft: 'lookLeft', LookRight: 'lookRight'};
    const canonical = {};
    for (const [name, vrmName] of Object.entries(presets)) {
        const source = viewer.resolvedVowels?.[name] || (values[vrmName] != null ? vrmName : name.toLowerCase());
        if (values[source] != null) canonical[name] = values[source];
    }
    for (const [name, value] of Object.entries({...canonical, ...values}).slice(0, 256)) {
        if (Number.isFinite(value) && name && !name.includes('\0') && new TextEncoder().encode(name).length <= 128) {
            result.blendshapes[mirror ? swappedName(name) : name] = THREE.MathUtils.clamp(value, 0, 1);
        }
    }
    return result;
}

export function installVmcSend(getViewer) {
    const enabled = document.getElementById('vmc-send-enabled');
    const host = document.getElementById('vmc-host');
    const port = document.getElementById('vmc-port');
    const unitScale = document.getElementById('vmc-unit-scale');
    const mirror = document.getElementById('vmc-mirror');
    const status = document.getElementById('vmc-status');
    let socket = null, timer = null, generation = 0, origin = null, currentModel = null;
    let requests = Promise.resolve();
    let settings = {enabled: false, host: '127.0.0.1', port: 39539, unitScale: .08, mirror: false};
    try { settings = {...settings, ...JSON.parse(localStorage.getItem(KEY) || '{}')}; } catch (_) { /* defaults */ }
    const setStatus = text => { if (status) status.textContent = text; };
    const save = () => {
        settings = {enabled: enabled?.checked === true, host: String(host?.value || '127.0.0.1').trim(),
            port: Math.max(1, Math.min(65535, Math.round(Number(port?.value) || 39539))),
            unitScale: Math.max(.0001, Math.min(10, Number(unitScale?.value) || .08)), mirror: mirror?.checked === true};
        try { localStorage.setItem(KEY, JSON.stringify(settings)); } catch (_) { /* session only */ }
    };
    const configure = payload => {
        // Serialize configuration so a slow enable cannot overtake a later disable.
        const request = requests.catch(() => {}).then(async () => {
            const response = await fetch('/api/vmc/configure', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)});
            if (!response.ok) throw Error('The VMC sender could not be configured.');
        });
        requests = request;
        return request;
    };
    const disconnect = () => {
        generation++;
        if (timer) clearInterval(timer);
        timer = null;
        if (socket) { socket.onclose = null; socket.close(); socket = null; }
    };
    const stop = () => {
        disconnect();
        configure({enabled: false}).catch(error => setStatus(error.message));
        setStatus('VMC send is off.');
    };
    const start = async () => {
        save();
        disconnect();
        if (!settings.enabled) { stop(); return; }
        const version = generation;
        try {
            await configure({...settings, enabled: true});
            if (version !== generation) return;
            socket = new WebSocket(`${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/ws/vmc`);
            const active = socket;
            socket.onopen = () => setStatus(`Sending avatar VMC to ${settings.host}:${settings.port}.`);
            socket.onclose = () => {
                if (socket !== active) return;
                disconnect();
                configure({enabled: false}).catch(() => {});
                setStatus('VMC connection closed. Toggle sending to reconnect.');
            };
            socket.onerror = () => setStatus('VMC connection failed.');
            timer = setInterval(() => {
                if (active.readyState !== 1 || active.bufferedAmount > 65536) return;
                const viewer = getViewer();
                if (viewer?.model !== currentModel) { currentModel = viewer?.model; origin = null; }
                const sample = buildVmcSample(viewer, {...settings, origin});
                if (sample) active.send(JSON.stringify(sample));
                else setStatus('VMC is waiting for a humanoid PMX or VRM avatar.');
            }, 34);
        } catch (error) { if (version === generation) setStatus(error.message || 'VMC connection failed.'); }
    };
    if (enabled) enabled.checked = settings.enabled === true;
    if (host) host.value = settings.host;
    if (port) port.value = String(settings.port);
    if (unitScale) unitScale.value = String(settings.unitScale);
    if (mirror) mirror.checked = settings.mirror === true;
    for (const control of [enabled, host, port]) if (control) control.onchange = start;
    for (const control of [unitScale, mirror]) if (control) control.onchange = () => { save(); origin = null; };
    const calibrate = () => {
        const viewer = getViewer();
        const sample = buildVmcSample(viewer, settings);
        if (sample) { origin = sample.root; currentModel = viewer.model; setStatus('VMC root recentered. Match the receiver avatar and verify its scale.'); }
    };
    const calibration = document.getElementById('vmc-calibrate');
    const reset = document.getElementById('vmc-reset-calibration');
    if (calibration) calibration.onclick = calibrate;
    if (reset) reset.onclick = () => { origin = null; setStatus('VMC root calibration reset.'); };
    window.addEventListener('pagehide', () => {
        disconnect();
        fetch('/api/vmc/configure', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({enabled: false}), keepalive: true}).catch(() => {});
    });
    if (settings.enabled) start();
    return {start, stop, calibrate};
}
