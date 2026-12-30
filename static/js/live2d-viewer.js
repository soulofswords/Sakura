import * as THREE from 'three';
import {applyFaceMappings} from './live2d-face-mapping.js?v=2';
import {chatReaderLean} from './chat-reader-motion.js?v=1';
import {renderPixelRatio} from './render-budget.js?v=startup68';
import {installLive2DControls} from './live2d-controls.js?v=pick1112';
import {discoverBreathParameters,applyLive2DBreath,loadBreathSettings,BREATH_DEFAULT} from './live2d-breath.js?v=vtsbreath5';
import {loadParameterSettings} from './parameter-settings.js?v=audit1112';
import {loadEffectsSettings} from './effects-settings.js?v=smooth1112';
import {configurePhysics,limitLive2D,live2DOutline} from './live2d-advanced.js?v=smooth1112';
import {loadGroups} from './artmesh-groups.js?v=visibility2';
import {reviseCubismReferences} from './cubism-reload.js?v=1';
import {torsoLean} from './avatar-retarget.js?v=livetorso1';
let runtime;
function script(src){return new Promise((resolve,reject)=>{const s=document.createElement('script');s.src=src;s.onload=resolve;s.onerror=()=>reject(Error('Live2D runtime could not load: '+src));document.head.append(s);});}
async function ensureRuntime(){
    runtime ||= (async()=>{await script('/static/vendor/live2d/live2dcubismcore.min.js');await script('/static/vendor/live2d/pixi.min.js');await script('/static/vendor/live2d/unsafe-eval.min.js');await script('/static/vendor/live2d/cubism4.min.js');})();
    return runtime;
}
export default class Live2DViewer {
    static async createStageItem(url){
        await ensureRuntime();
        const avatar=await PIXI.live2d.Live2DModel.from(url,{autoUpdate:false,autoInteract:false});
        const model=avatar.internalModel,size=768;
        const app=new PIXI.Application({width:size,height:size,backgroundAlpha:0,antialias:true,preserveDrawingBuffer:true,autoStart:false,sharedTicker:false});
        avatar.anchor.set(.5);avatar.scale.set(Math.min(size/model.originalWidth,size/model.originalHeight)*.98);avatar.position.set(size/2,size/2);
        app.stage.addChild(avatar);Live2DViewer.configureMaskResolution(avatar,app);Live2DViewer.applyCubismTint(avatar);avatar.update(0);app.renderer.render(app.stage);
        return {app,avatar};
    }
    static async create(url,owner,options={}){
        await ensureRuntime();const v=new Live2DViewer(owner);
        try{
            const response=await fetch(url,{cache:'no-store'});if(!response.ok)throw Error('Live2D model settings could not be read.');
            const settings=await response.json();settings.url=new URL(url,location.href).href;
            let sidecar={};
            try{
                const modelPath=new URL(url,location.href).pathname.replace(/^\/models\//,'').split('/').map(decodeURIComponent).join('/');
                const discovered=await fetch('/api/models/live2d-expressions?model='+encodeURIComponent(modelPath),{cache:'no-store'});
                if(discovered.ok)sidecar=await discovered.json();
            }catch(error){console.warn('Live2D sidecar scan unavailable; using model3.json references.',error);}
            // VTube Studio keeps animations in .vtube.json and often leaves
            // FileReferences.Motions empty, so register them before Cubism loads.
            v.registerAnimations(settings,Array.isArray(sidecar.animations)?sidecar.animations:[]);
            if(options.live2dRevision)reviseCubismReferences(settings,options.live2dRevision);
            v.vtsSettings=sidecar.vts&&typeof sidecar.vts==='object'?sidecar.vts:null;
            v.tapAreas=new Map((settings.HitAreas||[]).map(a=>[a.Id,a.Name]));
            if(v.tapAreas.get('Hair1_WaveOuterL')==='Hair'){
                for(const id of ['FringeCrown','FringeWingL','FringeWingR','Hair1_WaveOuterR'])v.tapAreas.set(id,'Hair');
                for(const side of ['L','R'])v.tapAreas.set('Fit_Look15_Hand'+side,'Hand'+side);
            }
            v.avatar=await PIXI.live2d.Live2DModel.from(settings,{autoUpdate:false,autoInteract:false});
            v.lipSyncIds=[...new Set((settings.Groups||[]).filter(group=>group.Target==='Parameter'&&group.Name==='LipSync').flatMap(group=>Array.isArray(group.Ids)?group.Ids:[]).filter(id=>typeof id==='string'))];
            v.parameterLabels={};
            try{
                const displayRef=settings.FileReferences?.DisplayInfo||new URL(settings.url).pathname.split('/').pop().replace(/\.model3\.json$/i,'.cdi3.json');
                const displayUrl=new URL(displayRef,settings.url),base=new URL('.',settings.url);
                if(options.live2dRevision)displayUrl.searchParams.set('sakura_export',options.live2dRevision);
                if(displayUrl.origin===base.origin&&displayUrl.pathname.startsWith(base.pathname)){
                    const display=await fetch(displayUrl);if(display.ok){const data=await display.json();for(const p of (data.Parameters||[]).slice(0,2000))if(typeof p.Id==='string'&&typeof p.Name==='string')v.parameterLabels[p.Id]=p.Name;}
                }
            }catch(_){/* Display names are optional; parameter IDs still work. */}
            v.installMaskRefresh();
            v.tintSkipped=Live2DViewer.applyCubismTint(v.avatar);
            if(typeof loadGroups==='function')for(const group of loadGroups(v)){
                if(group.color)v.setArtMeshTint(group.members,group.color);
                if(group.hidden)v.setArtMeshVisibility(group.members,false);
            }
            v.loadIdleMotions();
            v.app.stage.addChild(v.avatar);
            let refs=settings.FileReferences?.Expressions||[];
            if(Array.isArray(sidecar.expressions)&&sidecar.expressions.length)refs=sidecar.expressions;
            if(options.live2dRevision)reviseCubismReferences({url:settings.url,FileReferences:{Expressions:refs}},options.live2dRevision);
            // Bound concurrent requests and retain authored order, including duplicate names.
            for(let start=0;start<refs.length;start+=4){
                const loaded=await Promise.all(refs.slice(start,start+4).map(async e=>{
                    const response=await fetch(new URL(e.File,settings.url));
                    return response.ok?[e.Name,await response.json()]:null;
                }));
                for(const entry of loaded)if(entry)v.expressions.set(...entry);
            }
            v.expressionFiles=Object.fromEntries(refs.map(entry=>[entry.Name,entry.File]));
            v.motionFiles=Object.fromEntries(Object.entries(settings.FileReferences?.Motions||{}).map(([name,entries])=>[name,entries?.[0]?.File]));
            v.ensureExpressionManager(settings,refs);
            v.names=[...v.expressions.keys()];v.fit();
            const physicsRef=settings.FileReferences?.Physics;
            if(physicsRef){
                const physicsResponse=await fetch(new URL(physicsRef,settings.url));
                if(physicsResponse.ok){
                    const physics=await physicsResponse.json(),list=physics.PhysicsSettings||[];
                    v.physicsInfo={source:'Live2D authored physics',engine:'Cubism Physics',chains:list.length,
                        bones:list.reduce((sum,item)=>sum+(item.Vertices?.length||0),0)};
                }
            }
            v.physicsInfo ||= {source:'none',engine:'Cubism Physics',chains:0,bones:0};
            v.eyeBlink=v.avatar.internalModel.eyeBlink;
            v.breathParams=discoverBreathParameters(v.avatar.internalModel.coreModel);
            v.breathSettings=loadBreathSettings(v);
            v.parameterSettings=typeof loadParameterSettings==='function'?loadParameterSettings(v):{};
            v.defaultEffects={authoredGlow:settings.SakuraRender?.authoredGlow !== false};
            v.effectsSettings=typeof loadEffectsSettings==='function'?loadEffectsSettings(v):{};
            if(typeof configurePhysics==='function')configurePhysics(v);
            v.setEffects?.(v.effectsSettings);
            const internal=v.avatar.internalModel,natural=internal.updateNaturalMovements,focus=internal.updateFocus;
            internal.updateNaturalMovements=function(...args){
                if(!owner.userTracking&&!owner.vtuberTrackingMode)return natural.apply(this,args);
            };
            internal.updateFocus=function(...args){
                if(!owner.userTracking)return focus.apply(this,args);
            };
            // Authored Cubism physics often routes tracking inputs into a
            // second visible parameter (e.g. ParamAngleX -> ParamAngleX_M).
            // Supply inputs before physics, not after it has already run.
            v.avatar.internalModel.on('afterMotionUpdate',()=>v.applyParameters());
            v.avatar.internalModel.on('beforeModelUpdate',()=>v.applyManualExpressions());
            v.app.view.style.visibility='visible';return v;
        }catch(error){v.destroy();throw error;}
    }
    constructor(owner){
        this.owner=owner;this.expressions=new Map();this.values={};this.filtered={};this.neutral=null;this.pan={x:0,y:0};
        this.vtsSettings=null;
        this.gazeTarget=null;this.gazePosition={x:0,y:0};
        this.motion={time:0,talkBlend:0,settle:0,wasTalking:false};
        this.idleMotions={idle:'',lost:''};this.idleMotionPlaying=false;this.idleMotionGroup='';this.animationsOff=false;this.breathSettings={...BREATH_DEFAULT};
        const initialWidth=Math.max(1,owner.container.clientWidth||innerWidth),initialHeight=Math.max(1,owner.container.clientHeight||innerHeight);
        this.app=new PIXI.Application({width:initialWidth,height:initialHeight,backgroundAlpha:0,antialias:true,preserveDrawingBuffer:true,autoStart:false,sharedTicker:false,resolution:renderPixelRatio(initialWidth,initialHeight,Math.min(devicePixelRatio,2))});
        Object.assign(this.app.view.style,{position:'absolute',inset:'0',width:'100%',height:'100%',visibility:'hidden'});
        owner.container.append(this.app.view);
        installLive2DControls(this.app.view,owner,this);
        this.installAreaTaps(this.app.view);
        this.app.view.addEventListener('dblclick',()=>{this.pan={x:0,y:0};this.fit();});
    }
    installAreaTaps(view){
        let down=null;
        const cancel=()=>{down=null;};
        view.addEventListener('pointerdown',e=>{
            down=e.button===0 && e.isPrimary && this.tapAreas?.size && this.owner.controls?.enabled!==false
                ? {x:e.clientX,y:e.clientY,id:e.pointerId,t:e.timeStamp}:null;
        });
        view.addEventListener('pointermove',e=>{
            if(down && Math.hypot(e.clientX-down.x,e.clientY-down.y)>7)cancel();
        });
        for(const event of ['pointercancel','lostpointercapture'])view.addEventListener(event,cancel);
        view.addEventListener('pointerup',e=>{
            const press=down;cancel();
            if(!press || press.id!==e.pointerId || e.timeStamp-press.t>450 ||
               Math.hypot(e.clientX-press.x,e.clientY-press.y)>7)return;
            const area=this.hitTestPoint(e.clientX,e.clientY,true);
            if(!area)return;
            view.dispatchEvent(new CustomEvent('sakura-area-tap',{detail:{area},bubbles:true}));
            if(this.owner.userTracking || this.owner.vtuberTrackingMode || this.animationsOff)return;
            const group={Head:'MoodJoy',Body:'MoodSurprise',Hair:'MoodShy',EyeL:'MoodCurious',
                         EyeR:'MoodCurious',HandL:'MoodLaugh',HandR:'MoodLaugh'}[area];
            if(group && this.tapAreas.get('Face_Skin')==='Head')this.forceMotion(group);
        });
    }
    hitTestPoint(x,y,areaOnly=false){
        if(!this.avatar || this.avatar.visible===false)return false;
        const rect=this.app.view.getBoundingClientRect();
        if(!rect.width||!rect.height)return false;
        const point=new PIXI.Point((x-rect.left)*this.app.screen.width/rect.width,(y-rect.top)*this.app.screen.height/rect.height);
        const internal=this.avatar.internalModel,core=internal.coreModel;
        const world=this.avatar.worldTransform.applyInverse(point);
        const local=internal.localTransform.clone().invert().apply(world);
        const count=core._model?.drawables?.count??core._model?.drawables?.ids?.length??0;
        let best=null,rank=-1;
        for(let i=0;i<count;i++){
            const zone=areaOnly?this.tapAreas.get(core._model.drawables.ids[i]):null;
            if(areaOnly && !zone)continue;
            if(core.getDrawableOpacity(i)<=.02)continue;
            const vertices=internal.getDrawableVertices(i),indices=core.getDrawableVertexIndices(i);
            for(let j=0;j<indices.length;j+=3){
                const a=indices[j]*2,b=indices[j+1]*2,c=indices[j+2]*2;
                const area=(vertices[b]-vertices[a])*(vertices[c+1]-vertices[a+1])-(vertices[b+1]-vertices[a+1])*(vertices[c]-vertices[a]);
                if(Math.abs(area)<1e-8)continue;
                const side=(u,v)=>(local.x-vertices[u])*(vertices[v+1]-vertices[u+1])-(local.y-vertices[u+1])*(vertices[v]-vertices[u]);
                const d1=side(a,b),d2=side(b,c),d3=side(c,a);
                if(!((d1<0||d2<0||d3<0)&&(d1>0||d2>0||d3>0))){
                    if(!areaOnly)return true;
                    const score=({EyeL:3,EyeR:3,HandL:2,HandR:2,Head:1})[zone]??0;
                    if(score>rank){rank=score;best=zone;}
                    break;
                }
            }
        }
        return areaOnly?best:false;
    }
    fit(){
        if(!this.avatar)return;
        if(typeof limitLive2D==='function')limitLive2D(this);
        if(this.framingLocked)return;
        const w=Math.max(1,this.owner.container.clientWidth||innerWidth),h=Math.max(1,this.owner.container.clientHeight||innerHeight);const resolution=renderPixelRatio(w,h,Math.min(devicePixelRatio*({low:.75,balanced:1.25,high:2}[this.owner.quality]||1),2));
        if(this.app.renderer.resolution!==resolution || this.app.screen.width!==w || this.app.screen.height!==h){this.app.renderer.resolution=resolution;this.app.renderer.resize(w,h);}
        const m=this.avatar.internalModel;
        // Live2D is a 2D stage: changing the Three.js camera cannot frame it.
        // Portrait frames the upper 60% of the authored canvas; full view fits all of it.
        const full=this.owner.fullModelView || this.owner.desktopMode;
        const visibleHeight=m.originalHeight*(full?1:.6);
        const framing=this.vtsSettings||{};
        const scale=Math.min(w/m.originalWidth,h/visibleHeight)*.92*this.owner.camera.zoom*(Number(framing.scale)||1);
        this.avatar.scale.set(scale);this.avatar.anchor.set(.5,full?.5:.3);
        // VTube Studio stores its framing as pixels of a 1080-high canvas.
        const offset=Array.isArray(framing.offset)?framing.offset:[0,0];
        this.avatar.position.set(w/2+this.pan.x+(Number(offset[0])||0)*h,h/2+this.pan.y+(Number(offset[1])||0)*h);
        this.breathBaseY=null;
    }
    zoomByWheel(event){
        if(this.owner.controls?.enabled===false)return;
        const units=event.deltaY*(event.deltaMode===1?16:event.deltaMode===2?100:1);
        if(!Number.isFinite(units)||units===0)return;
        const settings=this.advancedSettings;
        const minimum=settings?.limitMovement?settings.zoomMin/100:.4;
        const maximum=settings?.limitMovement?settings.zoomMax/100:Infinity;
        const target=(this.zoomTarget??this.owner.camera.zoom)*Math.exp(Math.max(-2,Math.min(2,-units*.0016)));
        this.zoomTarget=Math.max(minimum,Math.min(maximum,target));
        try{localStorage.setItem('sakura_model_size',String(Math.round(this.zoomTarget*100)));}catch(_){}
    }
    cancelZoom(){this.zoomTarget=null;}
    easeZoom(delta){
        if(this.zoomTarget==null)return;
        if(this.owner.controls?.enabled===false||globalThis.document?.body?.classList?.contains('studio-model-locked')){this.cancelZoom();return;}
        const settings=this.advancedSettings;
        if(settings?.limitMovement)this.zoomTarget=Math.max(settings.zoomMin/100,Math.min(settings.zoomMax/100,this.zoomTarget));
        const current=this.owner.camera.zoom;
        let next=current+(this.zoomTarget-current)*(1-Math.exp(-Math.max(0,Math.min(.1,delta))/.09));
        if(Math.abs(this.zoomTarget-next)<.0001){next=this.zoomTarget;this.cancelZoom();}
        this.owner.camera.zoom=next;
        this.owner.camera.updateProjectionMatrix();
        this.fit();
    }
    calibrate(){const face=this.owner.userTrackingSample?.face,matrix=face?.matrix;if(matrix)this.neutral=new THREE.Euler().setFromRotationMatrix(new THREE.Matrix4().fromArray(matrix),'XYZ');
        // Re-zero torso lean like the 3D retargeter: the next pose frame
        // establishes the new shoulder/body neutral.
        this.shoulderNeutral=null;this.bodyNeutral=null;
        const bodyIds=this.vtsSettings?.body||{};
        for(const id of new Set(['ParamBodyAngleX','ParamBodyAngleY','ParamBodyAngleZ',...Object.values(bodyIds)]))this.filtered[id]=0;
        const points=face?.landmarks;
        if(points?.length){
            const jaw=(face.blendshapes||[]).find(b=>b.categoryName==='jawOpen')?.score||0;
            const gap=[61,291,13,14].every(i=>points[i])?Math.hypot(points[13].x-points[14].x,points[13].y-points[14].y)/Math.max(.001,Math.hypot(points[61].x-points[291].x,points[61].y-points[291].y)):null;
            this.mouthNeutral={jaw:Math.max(0,Math.min(.95,jaw)),gap:Number.isFinite(gap)?Math.max(0,Math.min(.6,gap)):0.02};
            this.filtered.ParamMouthOpenY=0;
            const core=this.avatar?.internalModel?.coreModel;if(core?.getParameterIndex('ParamMouthOpenY')>=0)core.setParameterValueById('ParamMouthOpenY',0);
        }
        this.eyeNeutral={};for(const [side,ids]of [['L',[33,133,159,145]],['R',[362,263,386,374]]]){
            const p=face?.landmarks;if(!ids.every(i=>p?.[i]))continue;
            const ratio=Math.hypot(p[ids[2]].x-p[ids[3]].x,p[ids[2]].y-p[ids[3]].y)/Math.max(.001,Math.hypot(p[ids[0]].x-p[ids[1]].x,p[ids[0]].y-p[ids[1]].y));
            if(Number.isFinite(ratio)&&ratio>.06)this.eyeNeutral[side]=Math.max(.08,Math.min(.5,ratio));
        }
    }
    installMaskRefresh(){
        Live2DViewer.configureMaskResolution(this.avatar,this.app);
        const core=this.avatar.internalModel.coreModel;
        // The bundled Cubism renderer clears its mask atlas, then skips
        // unchanged mask vertices. Opacity-only expressions can reveal a
        // drawable with an empty/stale mask tile (a rectangular black patch).
        // Redraw mask sources, including static meshes; leave other flags intact.
        const sources=new Set();
        for(let i=0;i<core.getDrawableCount();i++)for(const index of core.getDrawableMasks()[i]||[])sources.add(index);
        const original=core.getDrawableDynamicFlagVertexPositionsDidChange.bind(core);
        core.getDrawableDynamicFlagVertexPositionsDidChange=index=>sources.has(index)||original(index);
        this.maskSources=sources.size;
    }
    static configureMaskResolution(avatar,app){
        const manager=avatar.internalModel.renderer?._clippingManager;
        if(!manager?.setClippingMaskBufferSize)return;
        const gl=app?.renderer?.gl;
        const maximum=gl?.getParameter(gl.MAX_TEXTURE_SIZE)||2048;
        // Set the existing manager before its first draw so its GL context and clipping groups remain intact.
        manager.setClippingMaskBufferSize(Math.min(2048,maximum));
    }
    static applyCubismTint(avatar){
        // A Cubism 5 moc3 tints every artmesh with a multiply and a screen
        // colour. The bundled Cubism 4 shader only multiplies, so a mesh whose
        // texture colour is meant to be discarded and replaced by a light tint
        // (a shine) is drawn from its raw dark texels: a black patch on the
        // face. Skip the meshes whose whole look is that tint. Opacity is not
        // used when a mesh is drawn as a clipping mask, so mask sources can be
        // skipped too.
        const core=avatar.internalModel.coreModel;
        const tint=core._model?.drawables;
        if(!tint?.multiplyColors||!tint?.screenColors)return 0;
        const skip=new Set();
        for(let i=0;i<tint.count;i++){
            const m=tint.multiplyColors,s=tint.screenColors,o=i*4;
            if(Math.max(m[o],m[o+1],m[o+2])<.5&&Math.min(s[o],s[o+1],s[o+2])>.5)skip.add(i);
        }
        const original=core.getDrawableOpacity.bind(core);
        core.getDrawableOpacity=index=>skip.has(index)?0:original(index);
        return skip.size;
    }
    setMorph(name,value){this.values[name]=value;}
    setBreathBob(offset){
        // VTube Studio's breath is visible as a slow rise and fall of the whole body, not only a
        // parameter. Shift the rendered model vertically and re-base whenever framing moves it,
        // so a drag, fit, or plugin move never accumulates the offset.
        const avatar=this.avatar;
        if(!avatar)return;
        if(this.breathBaseY===undefined||this.breathBaseY===null)this.breathBaseY=avatar.y-(this.breathBob||0);
        else if(Math.abs(avatar.y-(this.breathBaseY+(this.breathBob||0)))>1.5)this.breathBaseY=avatar.y-(this.breathBob||0);
        this.breathBob=offset;
        avatar.y=this.breathBaseY+offset;
    }
    applyAutoBlink(blink){
        // VTube Studio's per-parameter Auto-Blinking: drive the parameters the owner enabled.
        const settings=this.parameterSettings||(typeof loadParameterSettings==='function'?loadParameterSettings(this):{});
        const ids=Object.entries(settings).filter(([,config])=>config&&config.autoBlink).map(([id])=>id);
        if(!ids.length)return;
        const core=this.avatar?.internalModel?.coreModel;
        if(!core)return;
        for(const id of ids){
            const index=core.getParameterIndex?.(id)??-1;
            if(index<0)continue;
            const min=core.getParameterMinimumValue(index),max=core.getParameterMaximumValue(index),def=core.getParameterDefaultValue(index);
            if(![min,max,def].every(Number.isFinite)||max<=min)continue;
            const close=/squint|close/i.test(id);
            core.setParameterValueById(id,def+(max-def)*(close?blink:1-blink));
        }
    }
    idleBlinkWeight(now){
        // VTube Studio Auto-Blinking: a randomized natural blink whenever the eyes are idle
        // (no live face, no playing motion). Tracking and motions own the eyes otherwise.
        if(this.blinkEnabled===false)return 0;
        if(this.blinkNext===undefined)this.blinkNext=now+2.5+Math.random()*4;
        if(this.blinkStart==null&&now>=this.blinkNext)this.blinkStart=now;
        if(this.blinkStart==null)return 0;
        const progress=(now-this.blinkStart)*7;
        if(progress>=Math.PI){this.blinkStart=null;this.blinkNext=now+2.5+Math.random()*4;return 0;}
        return Math.sin(progress);
    }
    setArtMeshTint(names, color){
        // ArtMesh groups: write the multiply colour for the selected drawables, the same
        // channel VTube Studio's ColorTint uses.
        const core=this.avatar?.internalModel?.coreModel;
        const drawables=core?._model?.drawables;
        if(!drawables?.multiplyColors||typeof PIXI==='undefined')return 0;
        const ids=Array.from(drawables.ids||[]).map(String);
        const rgb=PIXI.utils.hex2rgb(color);
        let painted=0;
        for(const name of names||[]){
            const index=ids.indexOf(String(name));
            if(index<0)continue;
            drawables.multiplyColors.set([rgb[0],rgb[1],rgb[2],1],index*4);
            if(drawables.screenColors)drawables.screenColors.set([0,0,0,0],index*4);
            painted++;
        }
        return painted;
    }
    setArtMeshVisibility(names, visible){
        // ArtMesh visibility groups: hide/show drawables through the same getDrawableOpacity
        // override the tint skip uses. One wrapper per core, backed by a mutable set, so
        // repeated calls never stack and showing falls through to the tint-skip logic.
        const core=this.avatar?.internalModel?.coreModel;
        const drawables=core?._model?.drawables;
        if(!drawables?.ids)return 0;
        const ids=Array.from(drawables.ids).map(String);
        if(!core.__sakuraVisibility){
            const hidden=new Set();
            const original=core.getDrawableOpacity.bind(core);
            core.getDrawableOpacity=index=>hidden.has(index)?0:original(index);
            core.__sakuraVisibility=hidden;
        }
        const hidden=core.__sakuraVisibility;
        let changed=0;
        for(const name of names||[]){
            const index=ids.indexOf(String(name));
            if(index<0)continue;
            if(visible)hidden.delete(index);else hidden.add(index);
            changed++;
        }
        return changed;
    }
    setEffects(settings={}){
        // Live2D post-processing: bloom/glow, saturation, contrast and a scene colour overlay.
        // The 3D renderer has its own bloom pass; this is the Cubism equivalent.
        const clamp=(value,low,high)=>Math.max(low,Math.min(high,Number(value)||0));
        const glow=clamp(settings.glow??this.characterGlow??0,0,1);
        const saturation=clamp(settings.saturation??1,0,2);
        const contrast=clamp(settings.contrast??1,0,2);
        const overlayColor=typeof settings.overlayColor==='string'?settings.overlayColor:'#ffffff';
        const overlayStrength=clamp(settings.overlayStrength??0,0,1);
        this.characterGlow=glow;
        const outline=settings.outline===true;
        const authoredGlow = settings.authoredGlow ?? this.effectsSettings?.authoredGlow ?? true;
        this.effectsSettings={glow,saturation,contrast,overlayColor,overlayStrength,outline,authoredGlow};
        const core = this.avatar?.internalModel?.coreModel;
        if (core?.getDrawableBlendMode && !core.__sakuraGlow) {
            const original = core.getDrawableOpacity.bind(core);
            const state = {enabled:true}; core.__sakuraGlow = state;
            core.getDrawableOpacity = index => !state.enabled && core.getDrawableBlendMode(index) === 1 ? 0 : original(index);
        }
        if (core?.__sakuraGlow) core.__sakuraGlow.enabled = authoredGlow;

        if(!this.avatar||typeof PIXI==='undefined')return this.effectsSettings;
        const filters=[];
        if(outline&&typeof live2DOutline==='function')filters.push(this.outlineFilter ||= live2DOutline(PIXI));
        if(glow>0||saturation!==1||contrast!==1){
            const colour=this.effectFilter||(this.effectFilter=new PIXI.filters.ColorMatrixFilter());
            colour.reset();
            if(glow>0)colour.brightness(1+glow*.32,false);
            if(saturation!==1)colour.saturate(saturation-1,false);
            if(contrast!==1)colour.contrast(contrast-1,false);
            filters.push(colour);
        }
        if(glow>0){
            const blur=this.glowBlur||(this.glowBlur=new PIXI.filters.BlurFilter());
            blur.blur=glow*2.2;
            filters.push(blur);
        }
        this.avatar.filters=filters.length?filters:null;
        if(overlayStrength>0&&PIXI.utils?.hex2rgb){
            const rgb=PIXI.utils.hex2rgb(overlayColor);
            const blend=channel=>Math.round(255*((1-overlayStrength)+channel*overlayStrength));
            this.avatar.tint=(blend(rgb[0])<<16)|(blend(rgb[1])<<8)|blend(rgb[2]);
        }else this.avatar.tint=0xffffff;
        return this.effectsSettings;
    }
    setGlow(value){
        return this.setEffects({...this.effectsSettings,glow:value});
    }
    registerAnimations(settings,discovered){
        const motions=(settings.FileReferences ||= {}).Motions ||= {};
        const known=new Set(Object.values(motions).flat().map(entry=>entry&&entry.File));
        for(const item of discovered){
            if(typeof item.File!=='string'||known.has(item.File))continue;
            // One group per file, so the Studio animation bank lists every animation by name.
            const group=String(item.Name||'').trim()||item.File.split('/').pop().replace(/\.motion3\.json$/i,'')||'VTS';
            (motions[group] ||= []).push({File:item.File});known.add(item.File);
        }
    }
    tune(id,value){const gain=Number(this.vtsSettings?.params?.[id]?.gain);return Number.isFinite(gain)?value*gain:value;}
    motionGroups(){return Object.keys(this.avatar?.internalModel?.settings?.motions||{});}
    forceMotion(group){
        // Cubism refuses a request at or below the priority of the motion already on
        // stage, and a looping clip never finishes, so a plain play() dropped every
        // animation requested while the idle loop ran. FORCE is the only priority
        // that starts regardless, and it stops the clip it replaces.
        if(!this.avatar||this.animationsOff||!this.motionGroups().includes(group))return Promise.resolve(false);
        return Promise.resolve(this.avatar.motion(group,void 0,3)).then(started=>!!started,()=>false);
    }
    idleMotionKey(){
        const url=this.avatar?.internalModel?.settings?.url;
        return url?'sakura_live2d_idle:'+new URL(url,location.href).pathname:'';
    }
    setIdleMotions(idle,lost){
        const groups=this.motionGroups();
        this.idleMotions={idle:groups.includes(idle)?idle:'',lost:groups.includes(lost)?lost:''};
        this.stopIdleMotion();
        this.saveIdleState();
        return this.idleMotions;
    }
    saveIdleState(){
        const key=this.idleMotionKey();
        if(key)try{localStorage.setItem(key,JSON.stringify({...this.idleMotions,off:this.animationsOff}));}catch(_){}
    }
    setAnimationsOff(off){
        // The master "no animation" switch: it covers the animation list too, so
        // hotkeys, previews and the plugin API stay silent until it is lifted.
        // The saved idle choices survive, so turning it back on resumes them.
        this.animationsOff=!!off;
        if(this.animationsOff)this.stopAllAnimations();
        this.saveIdleState();
        return this.animationsOff;
    }
    stopIdleMotion(){
        // A looping idle clip only yields when it is ours; a preview or reply animation is left alone.
        const manager=this.avatar?.internalModel?.motionManager;
        if(!manager||!this.idleMotionGroup||manager.state?.currentGroup!==this.idleMotionGroup)return;
        manager.stopAllMotions();
        // Cubism keeps the last values a motion wrote; without this the avatar
        // freezes in the clip's final pose after the motion is stopped.
        const core=this.avatar.internalModel.coreModel,snapshot=this.idleMotionSnapshot;
        if(snapshot)for(let i=0;i<snapshot.length;i++)core.setParameterValueByIndex(i,snapshot[i]);
        this.idleMotionSnapshot=null;this.idleMotionGroup='';this.idleMotionPlaying=false;this.idleMotionStarted=0;
    }
    stopAllAnimations(){
        // The explicit "no animation" control: release the stage from any clip,
        // including one a hotkey or the plugin API started, and put back the
        // pose captured before the idle loop first took over.
        const manager=this.avatar?.internalModel?.motionManager;
        if(!manager)return false;
        manager.stopAllMotions();
        const core=this.avatar.internalModel.coreModel,snapshot=this.idleMotionSnapshot;
        if(snapshot)for(let i=0;i<snapshot.length;i++)core.setParameterValueByIndex(i,snapshot[i]);
        this.idleMotionSnapshot=null;this.idleMotionGroup='';this.idleMotionPlaying=false;this.idleMotionStarted=0;
        return true;
    }
    loadIdleMotions(){
        const key=this.idleMotionKey();if(!key)return this.idleMotions;
        let saved=null;
        try{saved=JSON.parse(localStorage.getItem(key)||'null');}catch(_){}
        if(!saved||typeof saved!=='object'){
            // No choice stored yet: follow the model's own VTube Studio idle reference, so an imported
            // model loops its idle clip without the owner having to pick it first.
            const groups=this.motionGroups(),vts=this.vtsSettings||{};
            const idle=groups.includes(vts.idle)?vts.idle:'',lost=groups.includes(vts.lost)?vts.lost:'';
            if(idle||lost)return this.setIdleMotions(idle,lost);
            return this.idleMotions;
        }
        this.animationsOff=saved.off===true;
        // Animations come from a sidecar scan that can fail, and this model's
        // model3.json lists no motions of its own. Keeping the saved names
        // instead of re-validating them stops that one failed scan from
        // overwriting the user's choice with Off.
        if(!this.motionGroups().length){this.idleMotions={idle:String(saved.idle||''),lost:String(saved.lost||'')};return this.idleMotions;}
        if(this.animationsOff)return this.setIdleMotions(saved.idle,saved.lost);
        // An entry saved before this model's VTube Studio idle was read has empty choices.
        // Fill only the empty slots from the sidecar, never an explicit choice.
        const groups=this.motionGroups(),vts=this.vtsSettings||{};
        const idle=String(saved.idle||'')||(groups.includes(vts.idle)?vts.idle:'');
        const lost=String(saved.lost||'')||(groups.includes(vts.lost)?vts.lost:'');
        return this.setIdleMotions(idle,lost);
    }
    updateIdleMotion(){
        // VTube Studio loops an idle .motion3.json while nothing else plays, and a
        // separate one once the camera stops reporting a face. A clip another
        // feature started keeps the stage until it finishes on its own.
        const owner=this.owner,manager=this.avatar?.internalModel?.motionManager,choice=this.idleMotions;
        if(!manager||!choice||this.animationsOff)return;
        const sample=owner.userTrackingSample;
        // Samples keep arriving with empty landmarks when no face is detected,
        // so freshness alone never reports tracking lost.
        const faceVisible=!!(sample?.face?.landmarks?.length||sample?.face?.blendshapes?.length);
        const lost=owner.userTracking&&(!sample||performance.now()-sample.receivedAt>=600||!faceVisible);
        const group=lost?choice.lost:(owner.userTracking?'':choice.idle);
        const mine=!!this.idleMotionGroup&&manager.state?.currentGroup===this.idleMotionGroup;
        this.idleMotionPlaying=mine&&!manager.isFinished();
        if(!group){
            if(mine)this.stopIdleMotion();
            return;
        }
        if(this.idleMotionPlaying&&group===this.idleMotionGroup)return;
        if(!this.motionGroups().includes(group))return;
        // Defer to a clip another feature started only while we are still asking
        // for the group already booked. A looping hotkey/preview clip never
        // finishes, so waiting for it would deadlock the lost animation.
        if(group===this.idleMotionGroup&&!this.idleMotionPlaying&&!manager.isFinished())return;
        const now=performance.now();
        if(now-(this.idleMotionStarted||0)<400)return;
        this.idleMotionStarted=now;
        // Keep the original pre-idle pose across idle<->lost switches, so stopping
        // the lost clip restores the neutral pose, not a mid-idle frame.
        if(!mine||!this.idleMotionSnapshot){
            const core=this.avatar.internalModel.coreModel,count=core.getParameterCount();
            this.idleMotionSnapshot=Array.from({length:count},(_,i)=>core.getParameterValueByIndex(i));
        }
        this.idleMotionGroup=group;
        this.forceMotion(group).then(started=>{if(started)this.applyIdleLoop(group);});
    }
    async applyIdleLoop(group){
        // The bundled Cubism loader parses Meta.Loop but never enables it, so a
        // looping clip would play once and hitch on every restart.
        const manager=this.avatar?.internalModel?.motionManager;
        if(!manager||this.idleMotionGroup!==group||manager.state?.currentGroup!==group)return;
        let loop=this.idleLoopFlags?.[group];
        if(loop===undefined){
            loop=false;
            const settings=this.avatar.internalModel.settings,entry=settings?.motions?.[group]?.[0];
            if(entry?.File)try{const spec=await fetch(new URL(entry.File,settings.url).href).then(r=>r.json());loop=spec?.Meta?.Loop===true;}catch(_){}
            (this.idleLoopFlags||={})[group]=loop;
        }
        if(!loop||this.idleMotionGroup!==group)return;
        for(const item of manager.queueManager?._motions||[])if(item?._motion?.setIsLoop&&item._motion._motionData?.loop)item._motion.setIsLoop(true);
    }
    ensureExpressionManager(settings,refs){
        const motionManager=this.avatar?.internalModel?.motionManager;
        if(motionManager?.expressionManager||!refs.length)return !!motionManager?.expressionManager;
        const ExpressionManager=PIXI.live2d.Cubism4ExpressionManager;
        if(!ExpressionManager)return false;
        motionManager.expressionManager=new ExpressionManager({...settings,expressions:refs});
        return true;
    }
    setGazeTarget(x,y){
        this.gazeTarget={x:Math.max(-1,Math.min(1,x)),y:Math.max(-1,Math.min(1,y))};
    }
    clearGaze(){
        this.gazeTarget=null;this.gazePosition={x:0,y:0};
        this.avatar?.internalModel?.focusController?.focus(0,0,true);
    }
    setExpression(name,weight=1){
        if(!this.expressions.has(name))return false;
        const amount=Number(weight);if(!Number.isFinite(amount))return false;
        this.activeExpressions ||= new Map();this.activeExpressions.delete(name);this.activeExpressions.set(name,Math.max(0,Math.min(1,amount)));
        this.avatar.internalModel.motionManager?.expressionManager?.stopAllExpressions();
        return true;
    }
    removeExpression(name){this.activeExpressions?.delete(name);}
    parameterIndex(core,id){
        if(this.parameterCore!==core){
            this.parameterCore=core;
            const ids=core._model?.parameters?.ids;
            this.parameterIndices=ids?new Map(Array.from(ids,(name,index)=>[name,index])):null;
        }
        return this.parameterIndices?(this.parameterIndices.get(id)??-1):core.getParameterIndex(id);
    }
    applyManualExpressions(){
        const sample=this.owner?.userTrackingSample,fresh=sample&&performance.now()-sample.receivedAt<600;
        const native=fresh&&sample.face?.nativeExpressions;
        const ordinary=fresh?Object.fromEntries((sample.face?.blendshapes||[]).map(b=>[b.categoryName,b.score])):{};
        if(this.faceSignalMapping||this.faceSignalPreview)applyFaceMappings(this,this.faceSignalPreview||native||ordinary,this.faceSignalMapping,!!this.faceSignalPreview||!!(fresh&&this.owner.userTracking&&this.owner.trackingMouthEnabled!==false));
        // Inactive camera mappings can reset jawOpen to zero. Audible output
        // owns the mouth after those mappings, before user expressions.
        this.applyAudioMouth();
        const core=this.avatar.internalModel.coreModel;
        if(this.chatReaderPose&&!this.owner.userTracking){
            for(const [id,value]of Object.entries(this.chatReaderPose))if(this.parameterIndex(core,id)>=0)core.setParameterValueById(id,value);
        }
        for(const [name,amount]of this.activeExpressions||[]) {
            for(const p of this.expressions.get(name)?.Parameters||[]) {
                // Cubism creates virtual indices for unknown IDs. Those have
                // no drawable effect and must not receive invalid values.
                if(!Number.isFinite(p.Value))continue;
                const index=this.parameterIndex(core,p.Id);if(index<0)continue;
                const base=core.getParameterValueByIndex(index);
                const next=p.Blend==='Multiply'?base*(1+(p.Value-1)*amount):p.Blend==='Overwrite'?base+(p.Value-base)*amount:base+p.Value*amount;
                if(Number.isFinite(next))core.setParameterValueByIndex(index,next);
            }
        }
    }
    clearExpression(){this.activeExpressions?.clear();this.avatar?.internalModel?.motionManager?.expressionManager?.stopAllExpressions();}
    applyAudioMouth(){
        if(!this.owner?.audioPlaybackActive)return;
        const core=this.avatar.internalModel.coreModel;
        const set=(id,value)=>{const index=this.parameterIndex(core,id);if(index>=0&&Number.isFinite(value)){if(core.setParameterValueByIndex)core.setParameterValueByIndex(index,value);else core.setParameterValueById(id,value);}};
        const opening=Math.max(...['A','I','U','E','O'].map(k=>Number(this.values[k])||0),0);
        for(const id of new Set(['ParamMouthOpenY',...(this.lipSyncIds||[])]))set(id,opening);
        set('ParamMouthForm',opening>0?.12+opening*.35:0);
        for(const name of Object.values(this.owner.mouthOptions?.mapping||{}))if(name&&name!=='none'&&Object.hasOwn(this.values,name))set(name,this.values[name]);
    }
    applyParameters(){
        const core=this.avatar.internalModel.coreModel,o=this.owner;
        const set=(id,value)=>{const index=this.parameterIndex(core,id);if(index>=0){if(core.setParameterValueByIndex)core.setParameterValueByIndex(index,value);else core.setParameterValueById(id,value);}};
        const dt=this.renderDelta??1/60;
        // Match the 3D retargeter's user-controlled response. A 12ms head
        // filter snapped to each camera packet and then held until the next
        // packet, exposing the 15/24Hz steps in the 60Hz Live2D render loop.
        const smoothing=THREE.MathUtils.clamp(Number(o.trackingOptions?.smoothing??.25),0,1);
        const headResponse=.02+smoothing*.2;
        // A VTube Studio model may drive AngleX/ParamAngleX_M instead of ParamAngleX; the sidecar
        // carries that target, so write where the artwork actually listens.
        const headIds=this.vtsSettings?.head||{},headX=headIds.X||'ParamAngleX',headY=headIds.Y||'ParamAngleY',headZ=headIds.Z||'ParamAngleZ';
        const headSet=new Set([headX,headY,headZ]);
        // A physics rig takes torso lean on Position* and derives ParamBodyAngle* itself; writing
        // the derived output would be overwritten every frame, exactly like ParamAngleX above.
        const bodyIds=this.vtsSettings?.body||{},bodyY=bodyIds.Y||'ParamBodyAngleY',bodyZ=bodyIds.Z||'ParamBodyAngleZ';
        const smooth=(id,value)=>{const tuned=this.tune(id,value),tau0=headSet.has(id)&&o.userTracking?headResponse:/^Param(?:Eye|Mouth)/.test(id)?.018:.035,tau=tau0*(1+Math.max(0,Math.min(100,Number(this.parameterSettings?.[id]?.smoothing??this.vtsSettings?.params?.[id]?.smoothing)||0))/40),alpha=1-Math.exp(-dt/tau);this.filtered[id]=(this.filtered[id]??tuned)+(tuned-(this.filtered[id]??tuned))*alpha;set(id,this.filtered[id]);};
        // Sakura's own idle/tracking-lost clip runs while there is no face to
        // track. Writing the neutral head, eye and mouth values here lands after
        // Cubism applied the clip (afterMotionUpdate), so it pins the exact
        // parameters the lost animation is moving.
        const motionOwnsFace=this.idleMotionPlaying&&o.userTracking;
        if(o.userTracking&&!motionOwnsFace){
            const sample=o.userTrackingSample,fresh=sample&&performance.now()-sample.receivedAt<600;
            const face=fresh&&sample.face?.landmarks?.length?sample.face:null;
            const scores=Object.fromEntries((face?.blendshapes||[]).map(b=>[b.categoryName,b.score]));
            scores.jawOpen=Math.max(0,Math.min(1,((scores.jawOpen||0)-(this.mouthNeutral?.jaw||0))/Math.max(.05,1-(this.mouthNeutral?.jaw||0))));
            const hasPose=face?.matrix?.length===16&&Array.from(face.matrix).every(Number.isFinite);
            let rotation=new THREE.Euler();if(hasPose){rotation.setFromRotationMatrix(new THREE.Matrix4().extractRotation(new THREE.Matrix4().fromArray(face.matrix)),'XYZ');this.neutral ||= rotation.clone();}
            const headReady=hasPose&&this.neutral;
            const sign=o.userTrackingMirror===false?-1:1,range=o.trackingOptions?.range??1;
            const clamp=x=>Math.max(0,Math.min(1,x));
            smooth(headX,headReady?(rotation.y-this.neutral.y)*sign*57.3*range:0);
            smooth(headY,headReady?-(rotation.x-this.neutral.x)*57.3*range:0);
            smooth(headZ,headReady?-(rotation.z-this.neutral.z)*sign*57.3*range:0);
            const aperture=(a,b,c,d)=>{const p=face?.landmarks;if(!p?.[d])return null;return Math.hypot(p[c].x-p[d].x,p[c].y-p[d].y)/Math.max(.001,Math.hypot(p[a].x-p[b].x,p[a].y-p[b].y));};
            const idleClosure=face?0:this.idleBlinkWeight(performance.now()/1000);
            for(const [side,ids] of [['L',[33,133,159,145]],['R',[362,263,386,374]]]){
                const ratio=aperture(...ids),blink=scores[side==='L'?'eyeBlinkLeft':'eyeBlinkRight']||0;
                let closure=Math.max(clamp(blink*1.6),ratio===null?0:clamp((.23-ratio)/.14));
                if(o.trackingOptions?.glasses&&ratio!==null){
                    this.eyeNeutral||={};this.eyeNeutral[side]??=Math.max(.08,Math.min(.5,ratio));
                    const relative=ratio/this.eyeNeutral[side],landmarkClosure=clamp((1-relative-.15)/.65);
                    closure=Math.max(landmarkClosure*landmarkClosure*(3-2*landmarkClosure),clamp(blink*1.6)*clamp((.85-relative)/.45));
                }
                smooth('ParamEye'+side+'Open',face?1-closure:1-idleClosure);
            }
            if(!face)this.applyAutoBlink(idleClosure);
            if(o.trackingMouthEnabled!==false&&!o.audioPlaybackActive){
                const mouth=aperture(61,291,13,14);
                smooth('ParamMouthOpenY',Math.max(clamp((scores.jawOpen||0)*1.5),mouth===null?0:clamp((mouth-(this.mouthNeutral?.gap??.02)-.015)*5)));
                smooth('ParamMouthForm',Math.max(scores.mouthSmileLeft||0,scores.mouthSmileRight||0));
            }else{
                const mouth=Math.max(...['A','I','U','E','O'].map(k=>this.values[k]||0),0);
                smooth('ParamMouthOpenY',mouth);smooth('ParamMouthForm',0);
            }
            // Torso/body lean parity with the 3D retargeter: the same
            // calibrated shoulder/hip kernel drives the Cubism body angles.
            // set() ignores parameters the model lacks, so head-only models
            // are untouched. Body yaw stays neutral; idle owns it when lost.
            const lean=fresh?torsoLean(sample.pose,this,sign):{pitch:0,roll:0};
            const quiet=(v,t)=>Math.sign(v)*Math.max(0,Math.abs(v)-t);
            const headPitch=headReady?(rotation.x-this.neutral.x)*range:0;
            this.gazeHeadActive=false;
            smooth('ParamBodyAngleX',0);
            smooth(bodyY,(quiet(lean.pitch,.03)+quiet(headPitch,.04)*.12)*57.3);
            smooth(bodyZ,quiet(lean.roll,.018)*57.3);
            // VTube Studio hand tracking: a model opts in by naming parameters for the hand
            // channels (left/right found, horizontal position, wrist angle). Drive the authored
            // range of those parameters only; a model without them is untouched.
            const handIds=this.vtsSettings?.hands;
            if(handIds){
                const hands=Array.isArray(sample.hands)?sample.hands:[];
                const seen={L:false,R:false};
                const drive=(id,norm)=>{const index=this.parameterIndex(core,id);if(index<0)return;
                    const min=core.getParameterMinimumValue?.(index)??0,max=core.getParameterMaximumValue?.(index)??1;
                    smooth(id,(min+max)/2+Math.max(-1,Math.min(1,norm))*(max-min)/2);};
                for(const hand of hands){
                    const side=String(hand?.side||'').toLowerCase().startsWith('l')?'L':'R';
                    const ids=handIds[side],lm=hand?.landmarks;
                    if(!ids||!Array.isArray(lm)||!lm[0]||!lm[9])continue;
                    seen[side]=true;
                    // VTube Studio mirrors the two sides; keep the avatar's hand on the same side
                    // as the viewer's mirror setting.
                    const dir=side==='L'?-1:1,horizontal=(lm[9].x-.5)*2*sign*dir;
                    const wristAngle=Math.atan2(lm[9].y-lm[0].y,lm[9].x-lm[0].x)/(Math.PI/2);
                    if(ids.found)drive(ids.found,1);
                    if(ids.x)drive(ids.x,horizontal);
                    if(ids.z)drive(ids.z,wristAngle*dir);
                }
                for(const side of ['L','R'])if(!seen[side]&&handIds[side]?.found)drive(handIds[side].found,-1);
            }
        }else if(!motionOwnsFace){
            const mouth=Math.max(...['A','I','U','E','O'].map(k=>this.values[k]||0),0);
            smooth('ParamMouthOpenY',mouth);smooth('ParamMouthForm',o.activity==='talking'?.12+mouth*.35:0);
            const blink=this.idleBlinkWeight(performance.now()/1000);
            set('ParamEyeLOpen',1-blink);set('ParamEyeROpen',1-blink);
            this.applyAutoBlink(blink);
            if(!o.vtuberTrackingMode&&!this.idleMotionPlaying){
                const now=performance.now()/1000,dt=Math.min(.05,Math.max(0,now-(this.motion.lastTime??now)));
                this.motion.lastTime=now;
                const speaking=o.activity==='talking';
                this.motion.talkBlend+=(Number(speaking)-this.motion.talkBlend)*(1-Math.exp(-dt/.22));
                if(this.motion.wasTalking&&!speaking)this.motion.settle=1;
                this.motion.wasTalking=speaking;
                this.motion.settle=Math.max(0,this.motion.settle-dt/2.4);
                if(speaking)this.motion.time+=dt;
                const beat=Math.sin(this.motion.time*2.4)*Math.sin(this.motion.time*.65);
                const speech=this.motion.talkBlend*(.3+(o.speechLevel||0)*.7);
                const idle=Math.sin(now*.42)*.45;
                smooth('ParamBodyAngleZ',idle+beat*1.35*speech+Math.sin(now*1.4)*.8*this.motion.settle);
                smooth('ParamBodyAngleX',Math.sin(this.motion.time*1.4)*.8*speech);
                smooth(headX,Math.sin(this.motion.time*1.7)*1.8*speech+Math.sin(now*.5)*.25);
            }
            // The Cubism focus controller drives the hard-coded ParamAngleX/Y, so a remapped rig
            // (DeepSeek: AngleX) keeps its eyes on the cursor but never turns its head. Mirror the
            // cursor into the model's own head inputs; standard rigs keep the focus controller.
            if(headX!=='ParamAngleX'||headY!=='ParamAngleY'){
                if(this.gazeTarget){smooth(headX,this.gazePosition.x*20);smooth(headY,-this.gazePosition.y*12);this.gazeHeadActive=true;}
                else if(this.gazeHeadActive){smooth(headX,0);smooth(headY,0);if(Math.abs(this.filtered[headX]||0)<.1&&Math.abs(this.filtered[headY]||0)<.1)this.gazeHeadActive=false;}
            }
        }
        // VTS InjectParameterData: values stay pinned for the plugin's window, then release.
        if(this.injected?.size){
            if(performance.now()<(this.injectedUntil||0)){for(const [id,value]of this.injected)set(id,value);}
            else this.injected.clear();
        }
        applyLive2DBreath(this,dt,smooth);
        // Direct parameter remaps allow models with custom Cubism mouth IDs.
        this.chatReaderPose=null;
        if(o.vtuberTrackingMode&&(o.chatReaderActive||o.chatReaderMotion)){
            const lean=chatReaderLean(o,this.renderDelta??1/60);
            if(lean!==null){this.chatReaderPose={ParamBodyAngleZ:lean*57.3,ParamAngleZ:-lean*57.3*.25};for(const [id,value]of Object.entries(this.chatReaderPose))set(id,value);}
        }
        for(const name of Object.values(o.mouthOptions?.mapping||{}))if(name&&name!=='none'&&Object.hasOwn(this.values,name))set(name,this.values[name]);
        if(o.mouthOptions?.source==='off'&&!o.audioPlaybackActive&&!motionOwnsFace){set('ParamMouthOpenY',0);set('ParamMouthForm',0);}
        if(o.mouthOptions?.source==='both'&&o.microphoneMouthWeights){const i=core.getParameterIndex('ParamMouthOpenY');if(i>=0)set('ParamMouthOpenY',Math.max(core.getParameterValueByIndex(i),...Object.values(o.microphoneMouthWeights)));}
    }
    render(delta){
        this.easeZoom(delta);
        this.renderDelta=Math.max(0,Math.min(delta,.1));
        this.updateIdleMotion();
        const internal=this.avatar.internalModel;
        if(this.gazeTarget){
            const alpha=1-Math.exp(-Math.min(delta,.1)/.055);
            this.gazePosition.x+=(this.gazeTarget.x-this.gazePosition.x)*alpha;
            this.gazePosition.y+=(this.gazeTarget.y-this.gazePosition.y)*alpha;
            this.avatar.focus((this.gazePosition.x+1)*innerWidth/2,(this.gazePosition.y+1)*innerHeight/2,true);
        }
        internal.eyeBlink=this.owner.vtuberTrackingMode?undefined:this.eyeBlink;
        const physics=internal.physics;
        if(this.owner.physics.mode==='off')internal.physics=undefined;
        try{this.avatar.update(Math.min(delta,.05)*1000);this.app.renderer.render(this.app.stage);}
        finally{internal.physics=physics;}
    }
    capture(maxSize=720){
        const canvas=this.app.renderer.extract.canvas(this.app.stage),scale=Math.min(1,maxSize/Math.max(canvas.width,canvas.height));
        const target=document.createElement('canvas');target.width=Math.max(1,Math.round(canvas.width*scale));target.height=Math.max(1,Math.round(canvas.height*scale));
        const ctx=target.getContext('2d');ctx.drawImage(canvas,0,0,target.width,target.height);
        return {pixels:new Uint8Array(ctx.getImageData(0,0,target.width,target.height).data),width:target.width,height:target.height,canvas:target};
    }
    destroy(){this.avatar?.destroy({children:true,texture:true,baseTexture:true});this.app.destroy(true,{children:true,texture:true,baseTexture:true});}
}
