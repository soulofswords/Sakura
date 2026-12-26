import * as THREE from 'three';
const clamp = (v, lo = 0, hi = 1) => Math.max(lo, Math.min(hi, Number.isFinite(v) ? v : 0));
// One Euro filter (Casiez et al.): cutoff rises with measured speed, so slow
// motion is heavily smoothed while fast motion stays responsive.
class OneEuroFilter {
    constructor({minCutoff = 1, beta = 0, dCutoff = 1} = {}) {
        this.minCutoff = minCutoff; this.beta = beta; this.dCutoff = dCutoff;
        this.value = null; this.velocity = 0;
    }
    static alpha(cutoff, dt) {
        const tau = 1 / (2 * Math.PI * Math.max(cutoff, 1e-4));
        return 1 / (1 + tau / dt);
    }
    reset(value = null) { this.value = value; this.velocity = 0; }
    filter(next, dt) {
        if (!Number.isFinite(next)) return this.value;
        if (!Number.isFinite(this.value)) { this.value = next; this.velocity = 0; return next; }
        const step = Math.max(1e-3, Math.min(Number.isFinite(dt) ? dt : 0, .1));
        const raw = (next - this.value) / step;
        this.velocity += (raw - this.velocity) * OneEuroFilter.alpha(this.dCutoff, step);
        const cutoff = this.minCutoff + this.beta * Math.abs(this.velocity);
        this.value += (next - this.value) * OneEuroFilter.alpha(cutoff, step);
        return this.value;
    }
}
class MedianFilter {
    constructor(size = 5) { this.size = size; this.values = []; this.value = NaN; }
    reset() { this.values = []; this.value = NaN; }
    filter(next) {
        if (!Number.isFinite(next)) return this.value;
        this.values.push(next);
        if (this.values.length > this.size) this.values.shift();
        const sorted = [...this.values].sort((a, b) => a - b), middle = sorted.length >> 1;
        this.value = sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
        return this.value;
    }
}
function faceAperture(points, corners, pairs) {
    const distance = (a,b) => {
        const p=points?.[a], q=points?.[b];
        return p && q && [p.x,p.y,q.x,q.y].every(Number.isFinite)
            ? Math.hypot((p.x-q.x)*4/3,p.y-q.y) : null;
    };
    const width=distance(...corners), gaps=pairs.map(pair=>distance(...pair));
    if (!(width>1e-5) || gaps.some(value=>value===null)) return null;
    return gaps.reduce((sum,value)=>sum+value,0)/gaps.length/width;
}
function eyeAperture(points, left) {
    return left ? faceAperture(points,[362,263],[[385,380],[386,374],[387,373]])
        : faceAperture(points,[33,133],[[158,153],[159,145],[160,144]]);
}
function apertureBlink(ratio, neutral) {
    if (ratio===null) return 0;
    const closure=clamp((1-ratio/neutral-.15)/.65);
    return closure*closure*(3-2*closure);
}
function glassesBlink(score,ratio,neutral,gain){
    if(ratio===null)return faceBlinkWeight(score*gain);
    // Glasses reflections can raise blink scores while the eyelid landmarks
    // remain open. Prefer the calibrated opening and admit score evidence
    // only after those landmarks also show real closure.
    const closure=apertureBlink(ratio,neutral);
    const evidence=clamp((.85-ratio/neutral)/.45);
    return clamp(Math.max(closure,faceBlinkWeight(score*gain)*evidence));
}
export function faceBlinkWeight(score) {
    // MediaPipe scores are often conservative for quick/partial blinks. Map
    // the useful range to a decisive closure while rejecting low-level noise.
    const t = clamp((clamp(score) - 0.12) / 0.48);
    return t * t * (3 - 2 * t);
}
export function jointCurl(points, a, b, c) {
    if (!points?.[a] || !points?.[b] || !points?.[c]) return 0;
    const left = new THREE.Vector3(points[a].x-points[b].x, points[a].y-points[b].y, points[a].z-points[b].z);
    const right = new THREE.Vector3(points[c].x-points[b].x, points[c].y-points[b].y, points[c].z-points[b].z);
    return clamp(Math.PI - left.angleTo(right), 0, 1.7);
}
export function fingerJointCurl(points, finger, segment) {
    const base = finger * 4 + 1;
    const joint = base + segment;
    // Wrist → MCP → PIP → DIP → fingertip. Each avatar joint follows its
    // corresponding webcam joint instead of reusing the PIP angle for DIP.
    const previous = segment === 0 ? 0 : joint - 1;
    if (finger>0 && segment===0 && points?.[5] && points?.[17] && points?.[0] && points?.[joint+1]) {
        const vector=(a,b)=>new THREE.Vector3(points[a].x-points[b].x,points[a].y-points[b].y,points[a].z-points[b].z);
        const normal=vector(5,0).cross(vector(17,0));
        const forward=vector(joint,0).normalize(), distal=vector(joint+1,joint);
        const hinge=forward.clone().cross(normal).normalize();
        if (normal.lengthSq()>1e-10 && hinge.lengthSq()>1e-10) {
            // Remove sideways spread from the flexion plane at the knuckle.
            distal.addScaledVector(hinge,-distal.dot(hinge));
            return distal.lengthSq()>1e-10 ? clamp(forward.angleTo(distal),0,1.7) : 0;
        }
    }
    return jointCurl(points, previous, joint, joint + 1);
}
// Measure abduction in the palm plane. A curled middle finger is not a
// stable reference axis: use wrist -> middle MCP instead of middle PIP.
export function fingerSpread(points, finger, left) {
    if (finger < 1 || finger > 4 || points?.length !== 21) return null;
    const ids = [0, 5, 9, 17, finger * 4 + 1, finger * 4 + 2];
    if (ids.some(i => !points[i] || ![points[i].x, points[i].y, points[i].z].every(Number.isFinite))) return null;
    const vector = (a, b) => new THREE.Vector3(points[a].x-points[b].x, points[a].y-points[b].y, points[a].z-points[b].z);
    const normal = vector(5,0).cross(vector(17,0));
    if (normal.lengthSq() < 1e-10) return null;
    normal.normalize().multiplyScalar(left ? -1 : 1);
    const reference = vector(9,0), direction = vector(finger*4+2,finger*4+1);
    reference.addScaledVector(normal, -reference.dot(normal));
    direction.addScaledVector(normal, -direction.dot(normal));
    // Fully curled fingers have no reliable in-plane direction. Retain the
    // last spread instead of interpreting tiny landmark noise as sideways motion.
    if (reference.lengthSq() < 1e-10 || direction.lengthSq() < 1e-8) return null;
    reference.normalize(); direction.normalize();
    return Math.atan2(normal.dot(reference.clone().cross(direction)), reference.dot(direction));
}
export function filterFingerValue(previous, target, delta) {
    if (!Number.isFinite(target)) return Number.isFinite(previous) ? previous : 0;
    if (!Number.isFinite(previous)) return target;
    const change = target - previous;
    if (Math.abs(change) < .008) return previous;
    // Quiet when held still, responsive when deliberately bending a finger.
    const cutoff = 3 + Math.min(18, Math.abs(change) * 28);
    const alpha = 1 - Math.exp(-2 * Math.PI * cutoff * clamp(delta, 0, .1));
    return previous + change * alpha;
}
// Shared torso-lean kernel. PMX/VRM bones and Live2D body angles both read
// this calibrated shoulder/hip lean so tracking feels the same across rigs.
// `state` keeps the lazy shoulder/body neutrals; calibrate() clears them.
export function torsoLean(pose, state, sign) {
    const posePoints = pose?.landmarks || [];
    const poseWorld = pose?.world || [];
    const leanPoints = poseWorld.length >= 25 ? poseWorld : posePoints;
    const finitePoint = p => p && ['x','y','z'].every(k => Number.isFinite(p[k]));
    const shouldersValid = [11,12].every(i => posePoints[i] && (posePoints[i].visibility ?? 1) > .65);
    const visibleTorso = poseWorld.length >= 25 && shouldersValid &&
        [23,24].every(i => finitePoint(leanPoints[i]) && posePoints[i] && (posePoints[i].visibility ?? 1) > .8);
    let pitch = 0, roll = 0;
    // Shoulder slope stays observable in seated/upper-body views; hidden hips
    // must not disable sideways lean or supply invented depth.
    if (shouldersValid && [11,12].every(i => finitePoint(leanPoints[i]))) {
        const left = posePoints[11], right = posePoints[12];
        const width = Math.abs(right.x - left.x);
        if (width > .04) {
            const slope = -Math.atan2(right.y - left.y, width);
            state.shoulderNeutral ??= slope;
            roll = clamp((slope - state.shoulderNeutral) * sign, -.3, .3);
        }
    }
    if (visibleTorso) {
        const mid = (a,b,k) => (leanPoints[a][k] + leanPoints[b][k]) * .5;
        const dy = mid(23,24,'y') - mid(11,12,'y');
        const dx = mid(11,12,'x') - mid(23,24,'x');
        const dz = mid(11,12,'z') - mid(23,24,'z');
        if (Math.abs(dy) > .04) {
            const raw = {pitch: Math.atan2(-dz, Math.abs(dy)), roll: Math.atan2(dx, Math.abs(dy))};
            state.bodyNeutral ||= raw;
            pitch = clamp(raw.pitch - state.bodyNeutral.pitch, -.25, .25);
        }
    }
    return {pitch, roll, shouldersValid, visibleTorso};
}
export default class AvatarRetarget {
    constructor(viewer) {
        this.viewer = viewer;
        this.neutral = new THREE.Euler();
        this.mouthTrackingEnabled = viewer.trackingMouthEnabled !== false;
        this.mouthMorphs = new Set(['A','I','U','E','O']);
        this.bind();
    }
    setMouthTracking(enabled) {
        this.mouthTrackingEnabled = Boolean(enabled);
        if (!this.mouthTrackingEnabled) {
            for (const name of this.mouthMorphs) {
                this.weights[name] = 0;
                this.viewer.setMorph(name, 0);
            }
        }
    }
    bind() {
        this.root = this.viewer.model;
        this.iridaRig = !!this.root?.getObjectByName('Breast_L_C1') && !!this.root?.getObjectByName('Bip001 L Finger0');
        this.fingers = [];
        if (!this.root) return;
        const names = ['Thumb', 'Index', 'Middle', 'Ring', 'Little'];
        const japanese = ['親指', '人指', '中指', '薬指', '小指'];
        const segments = ['Proximal', 'Intermediate', 'Distal'];
        const fullwidth = ['０','１','２','３'];
        for (const side of ['left','right']) for (let finger=0; finger<5; finger++) for(let segment=0;segment<3;segment++) {
            const vrmName = side+names[finger]+(finger===0 ? ['Metacarpal','Proximal','Distal'][segment] : segments[segment]);
            let bone = this.viewer.vrm?.humanoid?.getNormalizedBoneNode(vrmName);
            if (!bone) this.root.traverse(child => {
                const index = finger===0 ? segment : segment+1;
                const aliases = [(side==='left'?'左':'右')+japanese[finger]+index,
                    (side==='left'?'左':'右')+japanese[finger]+fullwidth[index],
                    (side==='left'?'Left':'Right')+names[finger]+(segment+1),
                    'Bip001 '+(side==='left'?'L':'R')+' Finger'+finger+(segment===0?'':segment)];
                if (child.isBone && aliases.includes(child.name)) bone = child;
            });
            if (bone) this.fingers.push({side,finger,segment,bone,rest:bone.quaternion.clone()});
        }
        this.height = Math.max(1, new THREE.Box3().setFromObject(this.root).getSize(new THREE.Vector3()).y);
        this.root.updateMatrixWorld(true);
        const armBones=this.viewer.animationBones;
        for(const side of ['left','right']) {
            const wrist=armBones[side+'Wrist']?.bone;
            const index=this.fingers.find(f=>f.side===side && f.finger===1 && f.segment===0)?.bone;
            const little=this.fingers.find(f=>f.side===side && f.finger===4 && f.segment===0)?.bone;
            const normal=wrist && index && little
                ? index.getWorldPosition(new THREE.Vector3()).sub(wrist.getWorldPosition(new THREE.Vector3()))
                    .cross(little.getWorldPosition(new THREE.Vector3()).sub(wrist.getWorldPosition(new THREE.Vector3()))).normalize().multiplyScalar(side==='left'?-1:1)
                : null;
            const middle=this.fingers.find(f=>f.side===side && f.finger===2 && f.segment===0)?.bone;
            const middleChild=middle?.children.find(b=>b.isBone && b.position.lengthSq()>1e-8);
            const reference=middleChild ? middleChild.getWorldPosition(new THREE.Vector3()).sub(middle.getWorldPosition(new THREE.Vector3())).normalize() : null;
            for(const entry of this.fingers.filter(f=>f.side===side)) {
                entry.bendAxis=new THREE.Vector3(0,0,side==='left'?-1:1);
                const child=entry.bone.children.find(b=>b.isBone && b.position.lengthSq()>1e-8);
                if(normal?.lengthSq()>1e-8 && (child || entry.bone.parent?.isBone)) {
                    const direction=child
                        ? child.getWorldPosition(new THREE.Vector3()).sub(entry.bone.getWorldPosition(new THREE.Vector3()))
                        : entry.bone.getWorldPosition(new THREE.Vector3()).sub(entry.bone.parent.getWorldPosition(new THREE.Vector3()));
                    if(entry.segment===0 && entry.finger>0 && reference) {
                        entry.spreadAxis=normal.clone().applyQuaternion(entry.bone.getWorldQuaternion(new THREE.Quaternion()).invert());
                        entry.restSpread=Math.atan2(normal.dot(reference.clone().cross(direction)),reference.dot(direction));
                    }
                    const axis=direction.cross(normal).normalize();
                    if(axis.lengthSq()>1e-8)entry.bendAxis.copy(axis).applyQuaternion(entry.bone.getWorldQuaternion(new THREE.Quaternion()).invert());
                }
            }
        }
        this.shoulderWidth=armBones.leftArm && armBones.rightArm
            ? armBones.leftArm.bone.getWorldPosition(new THREE.Vector3()).distanceTo(armBones.rightArm.bone.getWorldPosition(new THREE.Vector3())) : this.height*.2;
        this.morphs = new Set();
        this.weights = {};
        this.calibrated = false;
        this.trackedRotations = {};
        this.faceNeutral = {leftEye:.28,rightEye:.28,mouth:.025,jaw:0,pucker:0,funnel:0};
        this._clearHandState();
    }
    _clearHandState() {
        this.palms = {};
        this.handTargets = {};
        this.handPresence = {};
        this.handHeld = {};
        this.palmFilters = {};
        this.handScales = {};
        this.handStability = {};
    }
    rotation(matrix) {
        if (!matrix?.length) return new THREE.Euler();
        // MediaPipe's Matrix data is column-major, like Three.js Matrix4.
        return new THREE.Euler().setFromRotationMatrix(new THREE.Matrix4().fromArray(matrix), 'XYZ');
    }
    calibrate(sample, captureMouth = true) {
        this.bodyNeutral=null;this.shoulderNeutral=null;this.heightNeutral=null;this.bodyTargets={};
        if (sample?.face?.matrix && sample.face.landmarks?.length) {
            this.neutral.copy(this.rotation(sample.face.matrix)); this.calibrated = true;
        }
        const points=sample?.face?.landmarks;
        const scores=Object.fromEntries((sample?.face?.blendshapes || []).map(b=>[b.categoryName,b.score]));
        for (const [key,left] of [['leftEye',true],['rightEye',false]]) {
            const ratio=eyeAperture(points,left);
            const glasses=!!this.viewer.trackingOptions?.glasses;
            if (ratio!==null && ratio>(glasses?.08:.14) && (glasses||(scores[left?'eyeBlinkLeft':'eyeBlinkRight']||0)<.3)) this.faceNeutral[key]=clamp(ratio,glasses?.08:.18,.4);
        }
        const mouth=faceAperture(points,[61,291],[[13,14]]);
        if (mouth!==null && (captureMouth || (scores.jawOpen||0)<.2)) this.faceNeutral.mouth=clamp(mouth,0,.6);
        if(captureMouth && points?.length){
            this.faceNeutral.jaw=clamp(scores.jawOpen||0,0,.95);
            this.faceNeutral.pucker=clamp(scores.mouthPucker||0,0,1);
            this.faceNeutral.funnel=clamp(scores.mouthFunnel||0,0,1);
            for(const name of new Set(['A','jawOpen',...this.mouthMorphs])){
                this.weights[name]=0;this.viewer.setMorph(name,0);
            }
        }
        this._clearHandState();
    }
    _stableBodyTarget(channel,value,stamp,valid) {
        this.bodyTargets ||= {};
        const state=this.bodyTargets[channel] ||= {value:0,seen:0,stamp:null,pending:null};
        if(!valid || !Number.isFinite(value)) {
            if(performance.now()-state.seen>250){state.value=0;state.pending=null;}
            return state.value;
        }
        const now=performance.now();
        state.seen=now;
        if(state.stamp===stamp)return state.value;
        state.stamp=stamp;
        const difference=Math.abs(value-state.value);
        // Once deliberate motion is confirmed, follow small incremental
        // changes directly instead of repeatedly sticking at the rest threshold.
        if(now<(state.movingUntil||0) && difference<=.08){
            state.pending=null;
            if(difference>.004){state.value=value;if(difference>.008)state.movingUntil=now+160;}
            return state.value;
        }
        if(difference<.025){state.pending=null;return state.value;}
        {
            // Confirm motion outside the stationary hold in a second camera sample.
            // Rendering the same packet again cannot confirm a detector jump.
            if(state.pending===null || Math.abs(value-state.pending)>.035){state.pending=value;return state.value;}
        }
        state.pending=null;state.value=value;state.movingUntil=now+160;
        return value;
    }
    reset() {
        if(this.verticalBone && Number.isFinite(this.verticalRest))this.verticalBone.position.y=this.verticalRest;
        this.verticalOffset=0;this.bodyMotion=null;this.trackedRotations={};this.bodyTargets={};
        for (const entry of this.fingers) entry.bone.quaternion.copy(entry.rest);
        for (const name of this.morphs || []) this.viewer.setMorph(name, 0);
        for (const entry of Object.values(this.viewer.animationBones)) entry.bone.rotation.copy(this.viewer.vtuberTrackingMode?(entry.trackingRest||entry.rest):entry.rest);
        this._clearHandState();
    }
    _visibleHand(hand) {
        const points=hand?.landmarks;
        const confidence=hand?.confidence ?? 1;
        if (!Array.isArray(points) || points.length!==21 || !Number.isFinite(confidence) || confidence<.75) return false;
        if (!points.every(p=>p && [p.x,p.y,p.z].every(Number.isFinite) && p.x>=0 && p.x<=1 && p.y>=0 && p.y<=1)) return false;
        const palmWidth=Math.hypot(points[5].x-points[17].x,points[5].y-points[17].y);
        return palmWidth>.008 && palmWidth<.5;
    }
    _confirmedHand(side, candidate, sample, enabled) {
        const stamp=sample?.timestamp ?? sample?.receivedAt;
        const recent=sample && performance.now()-sample.receivedAt<200;
        this.handHeld ||= {};
        if (!enabled || !recent || !Number.isFinite(stamp)) {
            this.handPresence[side]=null;
            this.handHeld[side]=false;
            return null;
        }
        let state=this.handPresence[side];
        if (!this._visibleHand(candidate)) {
            // A single dropped detection used to snap the whole arm to rest.
            // Hold the last confirmed hand briefly, but only while fresh camera
            // frames keep arriving and never before it was ever confirmed.
            if (state?.last && state.count>=2 && stamp>=state.lastStamp && stamp-state.lastStamp<=120) {
                this.handHeld[side]=true;
                return state.last;
            }
            this.handPresence[side]=null;
            this.handHeld[side]=false;
            return null;
        }
        if (!state || stamp<state.stamp || stamp-state.stamp>200) state={stamp,count:1,last:candidate,lastStamp:stamp};
        else if (stamp!==state.stamp) {state.stamp=stamp;state.count++;state.last=candidate;state.lastStamp=stamp;}
        this.handPresence[side]=state;
        this.handHeld[side]=false;
        return state.count>=2 ? candidate : null;
    }
    _palmBasis(side, hand, delta) {
        const world=hand?.world;
        if (world?.length!==21 || !world.every(p=>p && [p.x,p.y,p.z].every(Number.isFinite))) return null;
        const point=i=>new THREE.Vector3(-world[i].x,-world[i].y,world[i].z);
        const rawX=point(5).sub(point(17)), rawY=point(9).sub(point(0));
        if (rawX.lengthSq()<1e-12 || rawY.lengthSq()<1e-12) return null;
        rawX.normalize(); rawY.normalize();
        const make=()=>[0,1,2].map(()=>new OneEuroFilter({minCutoff:1.5,beta:.6,dCutoff:1}));
        const filters=this.palmFilters[side] ||= {x:make(),y:make()};
        this.handStability[side] ||= {};
        const last=this.handStability[side].basis;
        // A reversed axis is a detector reacquisition, not motion: filtering
        // across the sign flip would sweep the wrist through the palm.
        if (last && (rawX.dot(last.x)<0 || rawY.dot(last.y)<0)) {
            for (const f of [...filters.x,...filters.y]) f.reset();
            this.palms[side]=null;
        }
        const smooth=(vector,axis)=>{
            const filtered=axis.map((f,i)=>f.filter(vector.getComponent(i),delta));
            const result=new THREE.Vector3(...filtered);
            return result.lengthSq()>1e-8 ? result.normalize() : null;
        };
        const x=smooth(rawX,filters.x), y=smooth(rawY,filters.y);
        if (!x || !y) return null;
        const z=new THREE.Vector3().crossVectors(x,y).normalize();
        if (z.lengthSq()<1e-8) return null;
        y.crossVectors(z,x).normalize();
        this.handStability[side].basis={x:x.clone(),y:y.clone()};
        return new THREE.Quaternion().setFromRotationMatrix(new THREE.Matrix4().makeBasis(x,y,z));
    }
    _palmNormal(hand) {
        const p=hand?.landmarks;
        if (p?.length!==21) return null;
        const v=(a,b)=>new THREE.Vector3(p[a].x-p[b].x,p[a].y-p[b].y,p[a].z-p[b].z);
        const normal=new THREE.Vector3().crossVectors(v(5,0),v(17,0));
        return normal.lengthSq()>1e-12 ? normal.normalize() : null;
    }
    _palmStable(side, normal) {
        const state=this.handStability[side] ||= {};
        if (!normal) {state.since=0;return true;}
        const now=performance.now();
        if (!state.normal) {state.normal=normal.clone();state.since=0;return true;}
        const angle=state.normal.angleTo(normal);
        // Compare against the last accepted palm plane with hysteresis: a
        // flipped or re-estimated hand must not reinterpret finger geometry.
        if (angle<=Math.PI/3) {
            if (angle<Math.PI*2/9) state.normal.copy(normal);
            state.since=0;
            return true;
        }
        state.since ||= now;
        if (now-state.since<300) return false;
        state.normal.copy(normal);state.since=0;
        return true;
    }
    apply(sample, delta) {
        if (this.root !== this.viewer.model) this.bind();
        if (!this.root) return;
        const options = this.viewer.trackingOptions || {};
        const response = .02 + clamp(options.smoothing ?? .25,0,1) * .2;
        const alpha = 1-Math.exp(-Math.min(delta,.1)/response);
        const bones = this.viewer.animationBones;
        const fresh = sample && performance.now()-sample.receivedAt < 600;
        const face = fresh ? sample.face : null;
        // The first detected face is the neutral pose, rather than assuming
        // the camera's transformation matrix has zero Euler rotation.
        if (!this.calibrated && face?.landmarks?.length) this.calibrate(sample,false);
        const scores = Object.fromEntries((face?.blendshapes || []).map(b=>[b.categoryName,clamp(b.score)]));
        scores.jawOpen=clamp(((scores.jawOpen||0)-(this.faceNeutral.jaw||0))/Math.max(.05,1-(this.faceNeutral.jaw||0)));
        scores.mouthPucker=clamp(((scores.mouthPucker||0)-(this.faceNeutral.pucker||0))/Math.max(.05,1-(this.faceNeutral.pucker||0)));
        scores.mouthFunnel=clamp(((scores.mouthFunnel||0)-(this.faceNeutral.funnel||0))/Math.max(.05,1-(this.faceNeutral.funnel||0)));
        const morph = (name,value, responseSeconds=.07) => {
            if(this.viewer.mouthOptions?.source==='both'&&['A','I','U','E','O'].includes(name))value=Math.max(value,this.viewer.microphoneMouthWeights?.[name]||0);
            if (!name) return;
            this.morphs.add(name);
            if (/mouth|jaw|lip|viseme|^(A|I|U|E|O)$/i.test(name)) this.mouthMorphs.add(name);
            const previous=this.weights[name]||0;
            const responseAlpha = responseSeconds === .07 ? alpha
                : 1-Math.exp(-Math.min(delta,.1)/responseSeconds);
            this.weights[name]=previous+(value-previous)*responseAlpha;
            this.viewer.setMorph(name,this.weights[name]);
        };
        const alias = (...names) => names.find(n=>this.viewer.morphMap[n] || this.viewer.vrm?.expressionManager?.getExpression(n));
        for (const [name,value] of Object.entries(scores)) {
            if (name === 'eyeBlinkLeft' || name === 'eyeBlinkRight') continue;
            if (!this.mouthTrackingEnabled && /mouth|jaw|lip|viseme/i.test(name)) continue;
            const actual = alias(name);
            if (actual) morph(actual,value);
        }
        const blinkLeft=alias('blinkLeft','ウィンク','ウィンク２','winkLeft');
        const blinkRight=alias('blinkRight','ウィンク右','winkRight');
        const blinkGain = clamp(options.blinkGain ?? 1, .5, 2);
        let leftBlink=Math.max(faceBlinkWeight((scores.eyeBlinkLeft || 0)*blinkGain),
            apertureBlink(eyeAperture(face?.landmarks,true),this.faceNeutral.leftEye)*blinkGain);
        let rightBlink=Math.max(faceBlinkWeight((scores.eyeBlinkRight || 0)*blinkGain),
            apertureBlink(eyeAperture(face?.landmarks,false),this.faceNeutral.rightEye)*blinkGain);
        if(options.glasses){
            leftBlink=glassesBlink(scores.eyeBlinkLeft||0,eyeAperture(face?.landmarks,true),this.faceNeutral.leftEye,blinkGain);
            rightBlink=glassesBlink(scores.eyeBlinkRight||0,eyeAperture(face?.landmarks,false),this.faceNeutral.rightEye,blinkGain);
        }
        leftBlink=clamp(leftBlink); rightBlink=clamp(rightBlink);
        if (options.linkBlinks) leftBlink = rightBlink = Math.max(leftBlink, rightBlink);
        if (blinkLeft && blinkRight) {
            morph(blinkLeft,leftBlink,leftBlink>(this.weights[blinkLeft]||0)?.018:.035);
            morph(blinkRight,rightBlink,rightBlink>(this.weights[blinkRight]||0)?.018:.035);
        } else {
            const blink=Math.max(leftBlink,rightBlink);
            morph('Blink',blink,blink>(this.weights.Blink||0)?.018:.035);
        }
        const mouthGap=faceAperture(face?.landmarks,[61,291],[[13,14]]);
        const mouthOpen=mouthGap===null ? 0 : clamp((mouthGap-this.faceNeutral.mouth-.015)/.35);
        if (this.mouthTrackingEnabled) {
            morph('A',Math.max(clamp((scores.jawOpen||0)*1.6),mouthOpen),.035);
            morph(alias('mouthSmile','にこり','笑い','happy'),Math.max(scores.mouthSmileLeft||0,scores.mouthSmileRight||0));
            morph('U',Math.max(scores.mouthPucker||0,scores.mouthFunnel||0));
        }
        if(this.viewer.vrm){
            // Sorrow is not an upward-brow control: many VRM presets lower
            // the brows. Prefer authored directional controls, then surprise.
            const up=alias('browInnerUp','browUp','BrowsUp','BrowUp','眉上','上','surprised','Surprised','surprise');
            const down=alias('browDown','BrowsDown','BrowDown','眉下','下');
            const raise=Math.max(scores.browInnerUp||0,((scores.browOuterUpLeft||0)+(scores.browOuterUpRight||0))*.5);
            morph(up,raise);
            morph(down,Math.max(scores.browDownLeft||0,scores.browDownRight||0));
        }else{
            morph(alias('browInnerUp','困る','sad'),scores.browInnerUp||0);
            morph(alias('browDownLeft','真面目'),Math.max(scores.browDownLeft||0,scores.browDownRight||0));
        }
        if (!face?.landmarks?.length) for (const name of this.morphs) morph(name,0);
        const rotation=face?.matrix ? this.rotation(face.matrix) : this.neutral;
        const sign=this.viewer.userTrackingMirror===false ? -1 : 1;
        const rotate = (key,x,y,z) => {
            const entry=bones[key]; if(!entry) return;
            // Like Live2D filtered parameters, store the tracking state outside
            // the rendered rig. Physics may alter the bone later in this frame.
            this.trackedRotations ||= {};
            const state=this.trackedRotations[key] ||= {x:0,y:0,z:0};
            const target={x,y,z};
            const rotationAlpha=(key==='leftEye'||key==='rightEye')
                ? 1-Math.exp(-Math.min(delta,.1)/.018) : alpha;
            for(const axis of ['x','y','z']){
                const difference=Math.atan2(Math.sin(target[axis]-state[axis]),Math.cos(target[axis]-state[axis]));
                state[axis]+=difference*rotationAlpha;
            }
            if((key==='leftEye'||key==='rightEye')&&this.viewer.limitEyeRotation){
                const bounded=this.viewer.limitEyeRotation(state.x,state.y);
                state.x=bounded.pitch;state.y=bounded.yaw;
            }
            entry.bone.quaternion.setFromEuler(new THREE.Euler(entry.rest.x+state.x,entry.rest.y+state.y,entry.rest.z+state.z,entry.rest.order));
        };
        const range = clamp(options.range ?? 1, 0, 2);
        // VRM normalized humanoid bones use the opposite local pitch axis
        // from the PMX rigs. Mirroring affects yaw/roll, not looking up/down.
        const pitchSign=this.viewer.vrm ? -1 : 1;
        const trackedPitch=face?.matrix ? clamp((rotation.x-this.neutral.x)*range*pitchSign,-.7,.7) : 0;
        rotate('head',trackedPitch*.88,clamp((rotation.y-this.neutral.y)*sign*range,-.9,.9),clamp((rotation.z-this.neutral.z)*sign*range,-.6,.6));
        const gazeX=((scores.eyeLookInLeft||0)+(scores.eyeLookOutRight||0)-(scores.eyeLookOutLeft||0)-(scores.eyeLookInRight||0))*.2;
        const gazeY=((scores.eyeLookDownLeft||0)+(scores.eyeLookDownRight||0)-(scores.eyeLookUpLeft||0)-(scores.eyeLookUpRight||0))*.15;
        const gaze = clamp(options.gaze ?? 1, 0, 2);
        if (!this.viewer.eyeTrackingEnabled) {
            rotate('leftEye',-gazeY*gaze,-gazeX*gaze,0); rotate('rightEye',-gazeY*gaze,-gazeX*gaze,0);
        }
        // Fresh packets alone do not establish a person: empty-camera pose
        // estimates must not move the body. Keep hands-only operation available.
        const facePresent=!!(face?.matrix?.length===16 && face?.landmarks?.length>=468);
        const handPresent=(sample?.hands||[]).some(hand=>this._visibleHand(hand));
        const poseTracking=fresh && (facePresent||handPresent);
        const handsTracking=fresh && sample.handTrackingEnabled !== false;
        const hands=handsTracking ? sample.hands || [] : [];
        const pose=poseTracking ? sample.pose : null;
        const posePoints=pose?.landmarks || [];
        const poseWorld=pose?.world || [];
        const lean=torsoLean(pose,this,sign);
        const poseShouldersValid=lean.shouldersValid,visibleTorso=lean.visibleTorso;
        let poseScale=this.height;
        let poseDepthScale=this.height;
        if(poseShouldersValid && bones.leftArm && bones.rightArm) {
            this.root.updateMatrixWorld(true);
            const avatarWidth=this.shoulderWidth;
            const cameraWidth=Math.abs(posePoints[11].x-posePoints[12].x);
            if(avatarWidth>1e-4 && cameraWidth>1e-4) poseScale=avatarWidth/cameraWidth;
            const worldWidth=poseWorld[11] && poseWorld[12] ? new THREE.Vector3(poseWorld[11].x-poseWorld[12].x,poseWorld[11].y-poseWorld[12].y,poseWorld[11].z-poseWorld[12].z).length() : 0;
            if(avatarWidth>1e-4 && worldWidth>1e-4) poseDepthScale=avatarWidth/worldWidth;
        }
        let pitch=lean.pitch,roll=lean.roll,vertical=0;
        // Include the head-to-torso contribution in the same stationary
        // hold. Previously head pitch bypassed it and reintroduced jitter.
        const quiet=(value,threshold)=>Math.sign(value)*Math.max(0,Math.abs(value)-threshold);
        pitch=quiet(pitch,.03)+quiet(trackedPitch,.04)*.12;
        roll=quiet(roll,.018);
        if(!poseTracking)this.bodyTargets={};
        const bodyStamp=sample?.timestamp??sample?.receivedAt;
        pitch=this._stableBodyTarget('pitch',pitch,bodyStamp,visibleTorso||facePresent);
        roll=this._stableBodyTarget('roll',roll,bodyStamp,poseShouldersValid);
        vertical=quiet(vertical,this.height*.004);
        // Smooth each pose channel exactly once using the same response as
        // Live2D head parameters. Avoid cascaded body and bone smoothing.
        rotate('torso',pitch*.7,0,roll*.7);
        rotate('chest',pitch*.3,0,roll*.3);
        // Remove any offset left by older vertical-translation tracking.
        if(this.verticalBone && Number.isFinite(this.verticalRest))this.verticalBone.position.y=this.verticalRest;
        this.verticalOffset=0;
        const assignedHands=new Map();
        for (const candidate of hands) {
            let side=candidate.side?.toLowerCase();
            if (this._visibleHand(candidate) && poseShouldersValid) {
                const wrist=candidate.landmarks[0];
                const distances=[15,16].map(i=>posePoints[i] && (posePoints[i].visibility ?? 1)>.6
                    ? Math.hypot(wrist.x-posePoints[i].x,wrist.y-posePoints[i].y) : Infinity);
                if (Math.min(...distances)<.2 && Math.abs(distances[0]-distances[1])>.04) side=distances[0]<distances[1]?'left':'right';
            }
            if (!assignedHands.has(side) || (candidate.confidence ?? 1)>(assignedHands.get(side).confidence ?? 1)) assignedHands.set(side,candidate);
        }
        for(const side of ['left','right']) {
            const hand=this._confirmedHand(side,assignedHands.get(side),sample,handsTracking);
            const left=side==='left';
            const indices=left ? [11,13,15] : [12,14,16];
            const held=this.handHeld?.[side]===true;
            // Palm width is the noisiest derived hand quantity. A median plus a
            // jump gate keeps a single bad detection from throwing the wrist.
            const width=hand?.landmarks?.[17] ? Math.hypot(hand.landmarks[5].x-hand.landmarks[17].x,hand.landmarks[5].y-hand.landmarks[17].y) : NaN;
            const scale=this.handScales[side] ||= new MedianFilter(5);
            let outlier=false;
            if (hand && !held && Number.isFinite(width)) {
                const median=scale.filter(width);
                outlier=Number.isFinite(median) && Math.abs(width-median)>median*.45;
            }
            const stable=hand && !outlier ? this._palmStable(side,this._palmNormal(hand)) : true;
            const poseArmValid=!!hand && poseShouldersValid && indices.every(i=>posePoints[i]
                && (posePoints[i].visibility ?? 1) > .6 && [posePoints[i].x,posePoints[i].y,posePoints[i].z].every(Number.isFinite))
                && Math.hypot(hand.landmarks[0].x-posePoints[indices[2]].x,hand.landmarks[0].y-posePoints[indices[2]].y)<.2;
            if (hand) {
                if (!outlier) rotate(side+'Wrist',0,0,0);
            } else {
                // Let the tracked upper body return smoothly to its authored pose.
                for (const key of [side+'Shoulder',side+'Arm',side+'Elbow',side+'Wrist']) {
                    const entry=bones[key];
                    if (entry?.rest) entry.bone.quaternion.slerp(new THREE.Quaternion().setFromEuler(entry.trackingRest||entry.rest),alpha);
                }
                this.palms[side]=null;
                this.handTargets[side]=null;
                if(this.armPoles)this.armPoles[side]=null;
                scale.reset();
                this.handStability[side]={};
                for (const f of [...(this.palmFilters[side]?.x||[]),...(this.palmFilters[side]?.y||[])]) f.reset();
            }
            if (outlier) {
                // Hold the whole hand pose for this frame; the next consistent
                // detection resumes from the same targets.
            } else if(poseArmValid && indices.every(i=>poseWorld[i] && [poseWorld[i].x,poseWorld[i].y,poseWorld[i].z].every(Number.isFinite)) && bones[side+'Wrist']) {
                this.root.updateMatrixWorld(true);
                const shoulder=bones[side+'Shoulder']?.bone || bones[side+'Arm']?.bone;
                if(shoulder) {
                    const origin=shoulder.getWorldPosition(new THREE.Vector3());
                    const point=i=>{
                        const image=i===indices[2] ? hand.landmarks[0] : posePoints[i], world=poseWorld[i];
                        const cameraX=(image.x-posePoints[indices[0]].x)*sign;
                        const cameraY=posePoints[indices[0]].y-image.y;
                        // MediaPipe Z decreases toward the webcam. The
                        // front-facing avatar reaches toward positive Z.
                        const depth=poseWorld[indices[0]].z-world.z;
                        return origin.clone().add(new THREE.Vector3(cameraX*poseScale,cameraY*poseScale,depth*poseDepthScale));
                    };
                    this.solveArm(side,point(indices[2]),alpha,point(indices[1]));
                }
            } else if(hand?.landmarks?.length && face?.landmarks?.[1] && bones.head) {
                const wrist=hand.landmarks[0],nose=face.landmarks[1];
                const target=bones.head.bone.getWorldPosition(new THREE.Vector3()).add(new THREE.Vector3(
                    (wrist.x-nose.x)*this.height*sign,(nose.y-wrist.y)*this.height,this.height*.12));
                this.solveArm(side,target,alpha);
            }
            if(!outlier && bones[side+'Wrist']) {
                const palm=this._palmBasis(side,hand,delta);
                if(palm) {
                    if(!this.palms[side]) this.palms[side]=palm.clone();
                    const motion=palm.clone().multiply(this.palms[side].clone().invert());
                    const entry=bones[side+'Wrist'];
                    const parent=entry.bone.parent.getWorldQuaternion(new THREE.Quaternion());
                    const localMotion=parent.clone().invert().multiply(motion).multiply(parent);
                    const target=localMotion.multiply(new THREE.Quaternion().setFromEuler(entry.rest));
                    const rest=new THREE.Quaternion().setFromEuler(entry.rest);
                    const angle=rest.angleTo(target);
                    if(angle>1.2)target.slerpQuaternions(rest,target.clone(),1.2/angle);
                    entry.bone.quaternion.slerp(target,alpha);
                }
            }
            for (const entry of this.fingers.filter(f=>f.side===side)) {
                if (!hand) {
                    entry.bone.quaternion.slerp(entry.rest,alpha);
                    entry.filteredCurl = undefined;
                    entry.filteredSpread = undefined;
                    continue;
                }
                // A flipped palm plane or a scale outlier makes the joint angles
                // meaningless; keep the last finger pose instead of bending them.
                if (outlier || !stable) continue;
                const points=hand?.world || hand?.landmarks;
                const rawAngle=fingerJointCurl(points,entry.finger,entry.segment);
                const desired=clamp(rawAngle-.02,0,entry.finger===0?1.1:1.6);
                entry.filteredCurl=filterFingerValue(entry.filteredCurl,desired,delta);
                const angle=entry.filteredCurl;
                const target=entry.rest.clone();
                if(entry.spreadAxis && points?.length===21) {
                    const spread=fingerSpread(points,entry.finger,left);
                    if (spread !== null) {
                        entry.filteredSpread=filterFingerValue(entry.filteredSpread,clamp(spread-entry.restSpread,-.45,.45),delta);
                    }
                    if(Number.isFinite(entry.filteredSpread)) target.multiply(new THREE.Quaternion().setFromAxisAngle(entry.spreadAxis,entry.filteredSpread));
                }
                target.multiply(new THREE.Quaternion().setFromAxisAngle(entry.bendAxis,angle));
                const fingerAlpha=1-Math.exp(-Math.min(delta,.1)/.035);
                entry.bone.quaternion.slerp(target,fingerAlpha);
            }
        }
    }
    _solveIridaArm(side,target,alpha,elbowTarget,rangeOverride=null) {
        const bones=this.viewer.animationBones;
        const upper=bones[side+'Arm'],lower=bones[side+'Elbow'],hand=bones[side+'Wrist'];
        if(!upper||!lower||!hand||!target?.toArray().every(Number.isFinite))return;
        // This rig's clavicles also carry the upper chest. Unrestricted CCD
        // rotates that skin to reach the wrist, producing the armpit stretch.
        const shoulder=bones[side+'Shoulder'];
        if(shoulder?.rest)shoulder.bone.quaternion.setFromEuler(shoulder.rest);
        const previous=[upper.bone.quaternion.clone(),lower.bone.quaternion.clone()];
        for(const entry of [upper,lower])entry.bone.quaternion.setFromEuler(entry.trackingRest||entry.rest);
        this.root.updateMatrixWorld(true);
        const start=upper.bone.getWorldPosition(new THREE.Vector3());
        const elbow=lower.bone.getWorldPosition(new THREE.Vector3());
        const wrist=hand.bone.getWorldPosition(new THREE.Vector3());
        const a=start.distanceTo(elbow),b=elbow.distanceTo(wrist);
        if(!(a>1e-6&&b>1e-6))return;
        const range=clamp(rangeOverride??this.viewer.trackingOptions?.handRange??1.3,.5,2);
        const requested=start.clone().add(target.clone().sub(start).multiplyScalar(range));
        this.handTargets ||= {};
        if(!this.handTargets[side])this.handTargets[side]=requested.clone();
        else this.handTargets[side].lerp(requested,alpha);
        const direction=this.handTargets[side].clone().sub(start);
        const distance=clamp(direction.length(),Math.max(Math.abs(a-b)+Math.min(a,b)*.05,Math.sqrt(a*a+b*b+2*a*b*Math.cos(2.4))),(a+b)*.985);
        if(direction.lengthSq()<1e-10)direction.copy(wrist).sub(start);
        direction.normalize();
        const destination=start.clone().addScaledVector(direction,distance);
        const rootRotation=this.root.getWorldQuaternion(new THREE.Quaternion());
        const pole=elbowTarget?.toArray().every(Number.isFinite)
            ?elbowTarget.clone().sub(start)
            :new THREE.Vector3(side==='left'?.85:-.85,-.25,-.35).applyQuaternion(rootRotation);
        pole.addScaledVector(direction,-pole.dot(direction));
        if(pole.lengthSq()<1e-8){pole.set(0,0,-1).applyQuaternion(rootRotation);pole.addScaledVector(direction,-pole.dot(direction));}
        pole.normalize();
        this.armPoles ||= {};
        if(!this.armPoles[side])this.armPoles[side]=pole.clone();
        else this.armPoles[side].lerp(pole,Math.max(.15,alpha)).normalize();
        pole.copy(this.armPoles[side]).addScaledVector(direction,-this.armPoles[side].dot(direction)).normalize();
        const along=(a*a-b*b+distance*distance)/(2*distance);
        const height=Math.sqrt(Math.max(0,a*a-along*along));
        const bend=start.clone().addScaledVector(direction,along).addScaledVector(pole,height);
        const aim=(entry,effector,point)=>{
            this.root.updateMatrixWorld(true);
            const origin=entry.bone.getWorldPosition(new THREE.Vector3());
            const from=effector.getWorldPosition(new THREE.Vector3()).sub(origin).normalize();
            const to=point.clone().sub(origin).normalize();
            const correction=new THREE.Quaternion().setFromUnitVectors(from,to);
            const world=entry.bone.getWorldQuaternion(new THREE.Quaternion());
            const parent=entry.bone.parent.getWorldQuaternion(new THREE.Quaternion()).invert();
            entry.bone.quaternion.copy(parent.multiply(correction.multiply(world)));
        };
        aim(upper,lower.bone,bend);aim(lower,hand.bone,destination);
        for(const [i,entry]of [upper,lower].entries()){
            const solved=entry.bone.quaternion.clone();entry.bone.quaternion.copy(previous[i]).slerp(solved,alpha);
        }
        this.root.updateMatrixWorld(true);
    }

    solveArm(side,target,alpha,elbowTarget=null) {
        if(this.iridaRig)return this._solveIridaArm(side,target,alpha,elbowTarget);
        const bones=this.viewer.animationBones;
        const end=bones[side+'Wrist']?.bone;
        if(!end) return;
        // Bounded CCD follows the full arm chain, including the clavicle when
        // the rig has one. This spreads motion across the shoulder, upper arm,
        // and elbow instead of twisting the arm around a fixed shoulder.
        const chain = [side+'Elbow', side+'Arm', side+'Shoulder'].filter(key => bones[key]?.bone);
        if (!target?.toArray().every(Number.isFinite)) return;
        const handRange=clamp(this.viewer.trackingOptions?.handRange ?? 1.3,.5,2);
        const anchor=bones.head?.bone || bones[side+'Shoulder']?.bone || bones[side+'Arm']?.bone;
        if(anchor && handRange!==1) {
            const origin=anchor.getWorldPosition(new THREE.Vector3());
            target=origin.clone().add(target.clone().sub(origin).multiplyScalar(handRange));
            if(elbowTarget)elbowTarget=origin.clone().add(elbowTarget.clone().sub(origin).multiplyScalar(handRange));
        }
        this.handTargets ||= {};
        if (!this.handTargets[side]) this.handTargets[side]=target.clone();
        else this.handTargets[side].lerp(target,alpha);
        target=this.handTargets[side];
        const previous=new Map();
        for(const key of chain) {
            const entry=bones[key];
            previous.set(key,entry.bone.quaternion.clone());
            if(entry.rest)entry.bone.quaternion.setFromEuler(entry.rest);
        }
        this.root.updateMatrixWorld(true);
        const solve=(effector,joints,destination,passes)=>{
            if(!effector || !destination) return;
            for(let pass=0;pass<passes;pass++) for(const key of joints) {
                const joint=bones[key]?.bone; if(!joint?.parent) continue;
                this.root.updateMatrixWorld(true);
                const origin=joint.getWorldPosition(new THREE.Vector3());
                const from=effector.getWorldPosition(new THREE.Vector3()).sub(origin).normalize();
                const to=destination.clone().sub(origin).normalize();
                if(from.lengthSq()<1e-8 || to.lengthSq()<1e-8) continue;
                const correction=new THREE.Quaternion().setFromUnitVectors(from,to);
                const world=joint.getWorldQuaternion(new THREE.Quaternion());
                const parent=joint.parent.getWorldQuaternion(new THREE.Quaternion()).invert();
                const local=parent.multiply(correction.multiply(world));
                joint.quaternion.slerp(local,.55);
                const entry=bones[key];
                if(entry.rest) {
                    const rest=new THREE.Quaternion().setFromEuler(entry.rest);
                    const limit=key.endsWith('Shoulder')?.5:key.endsWith('Elbow')?2.4:2.2;
                    const angle=rest.angleTo(joint.quaternion);
                    if(angle>limit)joint.quaternion.slerpQuaternions(rest,joint.quaternion.clone(),limit/angle);
                }
            }
        };
        if(elbowTarget && bones[side+'Elbow']?.bone) solve(bones[side+'Elbow'].bone,[side+'Arm',side+'Shoulder'],elbowTarget,3);
        solve(end,chain,target,4);
        for(const key of chain) {
            const bone=bones[key].bone, solved=bone.quaternion.clone();
            bone.quaternion.copy(previous.get(key)).slerp(solved,alpha);
        }
    }
}
