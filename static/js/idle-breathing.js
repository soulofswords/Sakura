// Original additive poses; allocate once, rather than rebuilding every frame.
// Grounded feet: no hip translation, torso scale or root movement.
const POSES=[
    {name:'curious tilt',bones:{head:[0,.025,.045],neck:[0,0,-.018],chest:[0,-.012,0]}},
    {name:'relaxed shoulders',bones:{chest:[-.025,0,0],leftArm:[.025,-.03,.055],rightArm:[.025,.03,-.055]}},
    {name:'thoughtful hands',bones:{head:[.025,0,-.025],leftElbow:[0,-.14,0],rightElbow:[0,.14,0],leftWrist:[.04,0,.025],rightWrist:[.04,0,-.025]}},
    {name:'listening shift',bones:{torso:[0,0,.018],chest:[0,.018,-.010],neck:[0,0,-.008],head:[.018,-.025,-.012],leftArm:[.015,0,.035],rightArm:[.01,0,-.02]}},
    {name:'gentle stretch',bones:{chest:[-.028,0,0],neck:[.012,0,0],leftArm:[-.03,-.04,.07],rightArm:[-.03,.04,-.07],leftElbow:[0,-.06,0],rightElbow:[0,.06,0]}},
    {name:'small glance',bones:{torso:[0,-.008,-.012],chest:[0,.015,.006],neck:[0,.025,.008],head:[.008,.055,.018],rightWrist:[.025,0,-.035]}}
];
const ease=x=>{const t=Math.max(0,Math.min(1,x));return t*t*t*(t*(t*6-15)+10);};
// Add a small chest rotation, never a torso scale or root translation.
export function restoreIdleBreathing(viewer) {
    for (const entry of [...(viewer._idleBreathOffsets || [])].reverse()) {
        const axis=entry.axis||'x';
        if (Math.abs(entry.bone.rotation[axis] - entry.after) < 1e-6) entry.bone.rotation[axis] = entry.before;
    }
    viewer._idleBreathOffsets = [];
}
export function applyIdleBreathing(viewer, delta, elapsed) {
    if (!viewer.model || viewer.live2d || viewer.userTracking || viewer.vtuberTrackingMode || viewer.dance?.active || viewer.chatReaderActive || viewer.chatReaderMotion
        || (viewer.activity && viewer.activity !== 'idle') || viewer.remoteCollab || viewer.companionRoom?.pose || viewer.companionRoom?.sleeping) {viewer._idlePose=null;viewer._listeningBlend=0;return;}
    const dt=Number.isFinite(delta)?Math.min(.05,Math.max(0,delta)):0;
    viewer._listeningBlend=(viewer._listeningBlend||0)+((viewer.listening?1:0)-(viewer._listeningBlend||0))*(1-Math.exp(-dt/.35));
    viewer._idleBreathTime = (viewer._idleBreathTime || 0) + dt;
    const fade = Math.min(1, viewer._idleBreathTime / 1.2);
    const wave = Math.sin((Number.isFinite(elapsed)?elapsed:0) * Math.PI * 2 / 3.2) * fade;
    const chest = viewer.animationBones?.chest || viewer.animationBones?.torso;
    if (!chest?.bone) return;
    const before = chest.bone.rotation.x;
    chest.bone.rotation.x += wave * .009;
    viewer._idleBreathOffsets = [{bone:chest.bone, before, after:chest.bone.rotation.x}];
    // A small acknowledgement while speech is detected. Additive rotation
    // leaves the authored rig, feet and tracking pose intact.
    const nod=viewer._listeningBlend*(.008+Math.sin((Number.isFinite(elapsed)?elapsed:0)*1.7)*.006);
    for(const [key,amount] of [['head',nod],['neck',-nod*.3]]){
        const bone=viewer.animationBones?.[key]?.bone;if(!bone)continue;
        const before=bone.rotation.x;bone.rotation.x+=amount;
        viewer._idleBreathOffsets.push({bone,axis:'x',before,after:bone.rotation.x});
    }
    // Original small in-place fidgets. No root movement, scale, foot sliding,
    // imported animation downloads or edits to the authored hello clip.
    if(!viewer._idlePose||viewer._idlePose.root!==viewer.model)viewer._idlePose={root:viewer.model,phase:'rest',time:0,index:0,weights:{},pose:null};
    const state=viewer._idlePose;state.time+=dt;
    const durations={rest:10+(state.index%3)*3,in:1.2,hold:2.2,out:1.4};
    if(state.time>=durations[state.phase]){
        state.time=0;
        if(state.phase==='rest'){state.phase='in';state.pose=POSES[state.index%POSES.length];}
        else if(state.phase==='in')state.phase='hold';
        else if(state.phase==='hold')state.phase='out';
        else{state.phase='rest';state.pose=null;state.weights={};state.index++;}
    }
    const poseWeight=state.phase==='in'?ease(state.time/durations.in):state.phase==='hold'?1:state.phase==='out'?1-ease(state.time/durations.out):0;
    const weight=poseWeight*(1-viewer._listeningBlend);
    if(!weight)return;
    state.weights={pose:weight};
    for(const [key,angles] of Object.entries(state.pose.bones)){
        const bone=viewer.animationBones?.[key]?.bone;if(!bone)continue;
        angles.forEach((angle,i)=>{const axis=['x','y','z'][i];if(!angle)return;const before=bone.rotation[axis];bone.rotation[axis]+=angle*weight;viewer._idleBreathOffsets.push({bone,axis,before,after:bone.rotation[axis]});});
    }
}
