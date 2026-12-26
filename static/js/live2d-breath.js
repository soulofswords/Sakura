// Live2D has no authored idle clip on most models, and VTube Studio's breath is
// not part of the moc3. Drive the model's own breath/chest/shoulder parameters
// so an idle character is never a frozen statue. Additive and small: it never
// touches the head, eye or mouth parameters that face tracking owns.
const RISE=[[/breath/i,'breath'],[/shoulder/i,'shoulder'],[/chest/i,'chest']];
// VTube Studio's Auto Breath is a slow rise-and-settle. Measured from the
// reference recording (breath.mp4): one full cycle takes about 4.5 s.
const PERIOD=4.5;
export const BREATH_DEFAULT=Object.freeze({enabled:true,strength:1,speed:1});

export function breathKey(viewer){
    const url=viewer?.avatar?.internalModel?.settings?.url;
    return url?'sakura_live2d_breath:'+new URL(url,location.href).pathname:'';
}
export function loadBreathSettings(viewer){
    const key=breathKey(viewer);
    if(key)try{
        const saved=JSON.parse(localStorage.getItem(key)||'null');
        if(saved&&typeof saved==='object')return {
            enabled:saved.enabled!==false,
            strength:Math.max(0,Math.min(2,Number(saved.strength)||0)),
            speed:Math.max(.25,Math.min(3,Number(saved.speed)||1)),
        };
    }catch(_){/* A blocked store keeps the defaults. */}
    return {...BREATH_DEFAULT};
}
export function saveBreathSettings(viewer,settings){
    const key=breathKey(viewer);
    if(!key)return settings;
    try{localStorage.setItem(key,JSON.stringify(settings));}catch(_){/* Session-only. */}
    return settings;
}
export function discoverBreathParameters(core){
    const ids=core._model?.parameters?.ids;
    if(!ids||!core.getParameterCount)return [];
    const entries=[];
    const add=(index,kind)=>{
        if(index<0||entries.some(entry=>entry.index===index))return;
        const min=core.getParameterMinimumValue(index),max=core.getParameterMaximumValue(index),def=core.getParameterDefaultValue(index);
        if(![min,max,def].every(Number.isFinite)||max<=min)return;
        entries.push({id:String(ids[index]),index,kind,min,max,def});
    };
    for(const [pattern,kind]of RISE){
        // ShoulderY / ChestY1 rise; a bare ShoulderX or ChestX3 is a sideways
        // shift, not a breath, so require the vertical axis in the name.
        const vertical=kind==='breath'?null:/y/i;
        let found=-1;
        for(let i=0;i<ids.length;i++){
            const id=String(ids[i]||'');
            if(!pattern.test(id)||(vertical&&!vertical.test(id)))continue;
            found=i;break;
        }
        add(found,kind);
    }
    if(!entries.length){
        // Models with no breath or chest parameter still get a barely-visible
        // torso sway; the Companion idle sway owns this parameter otherwise.
        add(ids.indexOf('ParamBodyAngleZ'),'sway');
    }
    return entries;
}
export function applyLive2DBreath(viewer,delta,smooth){
    const owner=viewer.owner,manager=viewer.avatar?.internalModel?.motionManager;
    if(!manager)return;
    // Release offsets from the previous whole-avatar breathing implementation.
    viewer.setBreathBob?.(0);
    const settings=viewer.breathSettings||loadBreathSettings(viewer);
    if(settings.enabled===false){viewer.setBreathBob?.(0);return;}
    const strength=Math.max(0,Math.min(2,Number(settings.strength)||0));
    const speed=Math.max(.25,Math.min(3,Number(settings.speed)||1));
    if(!strength){viewer.setBreathBob?.(0);return;}
    // Idle breathing continues alongside idle loops and yields to one-shot motions.
    const playing=!manager.isFinished();
    const idleOwns=playing&&viewer.idleMotionPlaying&&manager.state?.currentGroup===viewer.idleMotionGroup;
    if(playing&&!idleOwns){viewer.setBreathBob?.(0);return;}
    const dt=Number.isFinite(delta)?Math.min(.1,Math.max(0,delta)):0;
    viewer.breathTime=(viewer.breathTime||0)+dt*speed;
    // Inhale and exhale both ease out at the top and bottom of the cycle, the way
    // VTube Studio's Auto Breath settles instead of snapping between extremes.
    const phase=viewer.breathTime*Math.PI*2/PERIOD;
    const raw=.5-.5*Math.cos(phase);
    const wave=raw*raw*(3-2*raw);
    // VTube Studio's per-parameter Auto-Breathing toggles win over the auto-discovered
    // breath/shoulder/chest set. Only parameters the owner enabled are driven.
    const custom=viewer.parameterSettings||{};
    const autoBreath=Object.entries(custom).filter(([,config])=>config&&config.autoBreath).map(([id])=>id);
    if(autoBreath.length){
        const core=viewer.avatar?.internalModel?.coreModel;
        for(const id of autoBreath){
            const index=core?.getParameterIndex?.(id)??-1;
            if(index<0)continue;
            const min=core.getParameterMinimumValue(index),max=core.getParameterMaximumValue(index),def=core.getParameterDefaultValue(index);
            if(![min,max,def].every(Number.isFinite)||max<=min)continue;
            smooth(id,Math.min(max,Math.max(min,def+(max-def)*wave*strength)));
        }
        return;
    }
    for(const entry of viewer.breathParams||[]){
        if(entry.kind==='sway'){
            // Torso tracking owns ParamBodyAngleZ while a fresh pose is driving it; the sway
            // fallback must not overwrite the calibrated lean with a breath oscillation.
            const sample=owner.userTrackingSample;
            const now=typeof performance!=='undefined'?performance.now():0;
            const torsoOwns=owner.userTracking&&sample?.pose&&now-(sample.receivedAt||0)<600;
            if(torsoOwns)continue;
            if(!owner.vtuberTrackingMode&&!owner.userTracking)continue;
            smooth(entry.id,entry.def+(entry.max-entry.min)*.04*strength*Math.sin(viewer.breathTime*Math.PI*2/(PERIOD*2)));
            continue;
        }
        smooth(entry.id,Math.min(entry.max,Math.max(entry.min,entry.def+(entry.max-entry.def)*.5*wave*strength)));
    }
}
