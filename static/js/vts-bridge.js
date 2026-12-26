// VTube Studio dialect command handlers for the existing plugin bridge.
// The backend (vts_api.py) maps VTS request names onto these commands and keeps
// authentication, permissions and event subscriptions. Everything runs here,
// where the viewer lives.
import {loadEffectsSettings, saveEffectsSettings} from './effects-settings.js?v=audit1112';
import {buildNDICommand} from './vts-ndi.js?v=1';
import {createVtsRenderAPI} from './vts-render-api.js?v=1';
import {limitLive2D} from './live2d-advanced.js?v=1';
export function buildVtsCommands({live, DANCE_STYLES, MODEL_SUFFIX, emit}){
    const renderAPI = createVtsRenderAPI(live);
    const model=()=>{
        const v=live();
        if(!v)return null;
        const url=decodeURIComponent(String(v.lastModelUrl||'').split(/[?#]/)[0]);
        const file=url.split('/').filter(Boolean).pop()||'';
        return{v,url,file,name:file.replace(MODEL_SUFFIX,'')};
    };
    const core=()=>live()?.live2d?.avatar?.internalModel?.coreModel||null;
    const clamp=(value,low,high)=>Math.max(low,Math.min(high,Number(value)));
    const parameterTable=()=>{
        const c=core();if(!c)return[];
        const p=c._model?.parameters||{};
        const ids=p.ids?Array.from(p.ids):[];
        return ids.map((name,index)=>({name,
            value:Number(c.getParameterValueByIndex?.(index)??c.getParameterValueById?.(name)??0),
            minimum:Number(p.minimumValues?.[index]??0),maximum:Number(p.maximumValues?.[index]??1),
            defaultValue:Number(p.defaultValues?.[index]??0)}));
    };
    const commands={
        async vts_ndi(args) {
            return buildNDICommand(live()?.ndiOutput)(args);
        },
        vts_state(){
            const current=model();
            return{ok:true,data:current?{modelLoaded:true,modelName:current.name,modelID:current.url,
                modelType:current.v.live2d?'Live2D':'3D'}:{modelLoaded:false,modelName:'',modelID:'',modelType:''}};
        },
        async vts_models(){
            try{
                const response=await fetch('/api/models'),data=response.ok?await response.json():{};
                const current=model(),list=[];
                for(const group of ['live2d_models','models']){
                    for(const entry of data[group]||[]){
                        if(!entry.path)continue;
                        const id='/models/'+entry.path.split('/').map(encodeURIComponent).join('/');
                        const kind=group==='models'?(/\.vrm$/i.test(entry.path)?'VRM':'PMX'):'Live2D';
                        list.push({modelLoaded:current?.url===id,modelName:entry.name||entry.path,modelID:id,
                            modelType:kind});
                    }
                }
                return{ok:true,data:{availableModels:list,numberOfModels:list.length}};
            }catch(_){return{ok:false,error:'The model library could not be read.'};}
        },
        async vts_model_load(args){
            const id=String(args.modelID||'');
            if(!id.startsWith('/models/'))return{ok:false,error:'modelID must be a path from AvailableModelsRequest.'};
            const load=window.sakuraLoadModel;
            if(typeof load!=='function')return{ok:false,error:'Model switching is not available in this window.'};
            await load(id);
            const current=model();
            const requested=decodeURIComponent(id.split(/[?#]/)[0]);
            return current?.url===requested?{ok:true,data:{modelLoaded:true,modelName:current.name,modelID:current.url}}:
                {ok:false,error:'The model could not be loaded.'};
        },
        vts_model_move(args){
            const current=model();
            if(!current)return{ok:false,error:'No character is loaded in the Sakura window.'};
            const v=current.v;
            if(v.live2d?.avatar){
                const w=v.container.clientWidth||1,h=v.container.clientHeight||1,avatar=v.live2d.avatar;
                if(Number.isFinite(Number(args.positionX)))avatar.x=clamp(args.positionX,-2,2)*w/2;
                if(Number.isFinite(Number(args.positionY)))avatar.y=clamp(args.positionY,-2,2)*h/2;
                if(Number.isFinite(Number(args.size))){
                    const fit=Math.min(w/avatar.internalModel.originalWidth,h/avatar.internalModel.originalHeight);
                    avatar.scale.set(clamp(args.size,.05,3)*fit);
                }
                if(Number.isFinite(Number(args.rotation)))avatar.rotation=clamp(args.rotation,-180,180)*Math.PI/180;
                v.live2d.framingLocked=true;v.live2d.breathBaseY=null;
                if(typeof limitLive2D==='function')limitLive2D(v.live2d);
                return{ok:true,data:{modelPosition:{positionX:avatar.x/(w/2),positionY:avatar.y/(h/2),
                    rotation:avatar.rotation*180/Math.PI,size:avatar.scale.x}}};
            }
            if(v.model){
                if(Number.isFinite(Number(args.positionX)))v.model.position.x=clamp(args.positionX,-10,10);
                if(Number.isFinite(Number(args.positionY)))v.model.position.y=clamp(args.positionY,-10,10);
                if(Number.isFinite(Number(args.rotation)))v.model.rotation.y=clamp(args.rotation,-180,180)*Math.PI/180;
                return{ok:true,data:{modelPosition:{positionX:v.model.position.x,positionY:v.model.position.y,
                    rotation:v.model.rotation.y*180/Math.PI,size:v.model.scale?.x||1}}};
            }
            return{ok:false,error:'This character cannot be moved.'};
        },
        vts_expressions(){
            const v=live();if(!v)return{ok:false,error:'No character is loaded in the Sakura window.'};
            if(v.live2d){
                const active=v.live2d.activeExpressions||new Map();
                return{ok:true,data:{modelLoaded:true,expressions:[...v.live2d.expressions.keys()].map(name=>
                    ({name,active:(active.get(name)||0)>0,isCustom:true}))}};
            }
            return{ok:true,data:{modelLoaded:true,expressions:(v.getMorphNames?.()||[]).slice(0,64).map(name=>
                ({name,active:false,isCustom:true}))}};
        },
        vts_expression(args){
            const v=live(),name=String(args.name||args.expressionFile||'');
            if(!v)return{ok:false,error:'No character is loaded in the Sakura window.'};
            const active=args.active!==false;
            if(v.live2d){
                if(!v.live2d.expressions.has(name))return{ok:false,error:'Unknown expression: '+name};
                if(active)v.live2d.setExpression(name,1);else v.live2d.removeExpression(name);
                return{ok:true,data:{name,active}};
            }
            const available=v.getMorphNames?.()||[];
            if(!available.includes(name))return{ok:false,error:'Unknown expression: '+name};
            v.setMorph(name,active?.7:0);
            return{ok:true,data:{name,active}};
        },
        vts_hotkeys(){
            const v=live();if(!v)return{ok:false,error:'No character is loaded in the Sakura window.'};
            const list=[];
            if(v.live2d){
                for(const group of v.live2d.motionGroups())list.push({name:group,type:'TriggerAnimation',
                    hotkeyID:'motion:'+group,action:'TriggerAnimation',file:group});
                for(const name of v.live2d.expressions.keys())list.push({name,type:'ToggleExpression',
                    hotkeyID:'expression:'+name,action:'ToggleExpression',file:name});
            }else{
                for(const group of DANCE_STYLES)list.push({name:group,type:'TriggerAnimation',
                    hotkeyID:'motion:'+group,action:'TriggerAnimation',file:group});
                for(const name of (v.getMorphNames?.()||[]).slice(0,64))list.push({name,type:'ToggleExpression',
                    hotkeyID:'expression:'+name,action:'ToggleExpression',file:name});
            }
            return{ok:true,data:{availableHotkeys:list,numberOfHotkeys:list.length}};
        },
        async vts_hotkey(args){
            const v=live();if(!v)return{ok:false,error:'No character is loaded in the Sakura window.'};
            const id=String(args.hotkeyID||'');
            if(id.startsWith('motion:')){
                const group=id.slice(7);
                if(v.live2d){
                    if(!v.live2d.motionGroups().includes(group))return{ok:false,error:'Unknown motion group.'};
                    v.live2d.forceMotion(group);
                }else{
                    if(!DANCE_STYLES.includes(group))return{ok:false,error:'Unknown motion group.'};
                    await v.dance?.prepare(group);v.dance?.start(group,{manual:true});
                }
                return{ok:true,data:{hotkeyID:id,triggered:true}};
            }
            if(id.startsWith('expression:')){
                const name=id.slice(11);
                if(v.live2d){
                    if(!v.live2d.expressions.has(name))return{ok:false,error:'Unknown expression.'};
                    v.live2d.setExpression(name,1);
                }else v.setMorph(name,.7);
                return{ok:true,data:{hotkeyID:id,triggered:true}};
            }
            return{ok:false,error:'Unknown hotkeyID.'};
        },
        vts_parameters(args={}){
            const table=parameterTable();
            const values=live()?.live2d?.customParameterValues;
            const custom=(args._customParameters||[]).map(row=>({...row,value:values?.get(row.name)??row.defaultValue}));
            return{ok:true,data:{defaultParameters:table,customParameters:custom,parameterCount:table.length+custom.length}};
        },
        vts_parameter_value(args){
            const name=String(args.name||'');
            const params=commands.vts_parameters(args).data;
            const row=[...params.defaultParameters,...params.customParameters].find(entry=>entry.name===name);
            if(!row)return{ok:false,error:'Unknown parameter: '+name};
            return{ok:true,data:{name,value:row.value,valueDefault:row.defaultValue,valueMin:row.minimum,
                valueMax:row.maximum,faceFound:!!commands.vts_face_found().data.found}};
        },
        vts_inject(args){
            const live2d=live()?.live2d,c=core();
            if(!live2d||!c)return{ok:false,error:'Parameter injection is available for Live2D models.'};
            const rows=Array.isArray(args.parameterValues)?args.parameterValues.slice(0,1024):[];
            live2d.injected||=new Map();
            live2d.customParameterValues||=new Map();
            let injected=0;
            for(const row of rows){
                const id=String(row?.id||'');if(!id)continue;
                const target=Number(row.value),weight=Number(row.weight);
                if(!Number.isFinite(target)||Math.abs(target)>1000000)return{ok:false,error:'Parameter value must be finite and within ±1000000.'};
                const custom=(args._customParameters||[]).find(entry=>entry.name===id);
                if(custom){
                    const current=live2d.customParameterValues.get(id)??custom.defaultValue;
                    const mix=Number.isFinite(weight)?Math.max(0,Math.min(1,weight)):1;
                    const value=current+(target-current)*mix;
                    live2d.customParameterValues.set(id,value);
                    for(const [output,config] of Object.entries(live2d.parameterSettings||{})){
                        if(config?.customInput!==id)continue;
                        const index=c.getParameterIndex?.(output)??-1;if(index<0)continue;
                        const min=c.getParameterMinimumValue(index),max=c.getParameterMaximumValue(index);
                        const fraction=Math.max(0,Math.min(1,(value-custom.minimum)/(custom.maximum-custom.minimum)));
                        live2d.injected.set(output,min+(max-min)*fraction);
                    }
                    live2d.injectedUntil=performance.now()+10000;
                    injected++;continue;
                }
                const index=c.getParameterIndex?.(id)??-1;if(index<0)continue;
                const mix=Number.isFinite(weight)?Math.max(0,Math.min(1,weight)):1;
                const current=live2d.injected.get(id)||Number(c.getParameterValueByIndex(index));
                live2d.injected.set(id,current+(target-current)*mix);
                live2d.injectedUntil=performance.now()+10000;
                injected++;
            }
            return{ok:true,data:{injectedParameterValues:injected}};
        },
        vts_artmeshes(){
            const c=core();if(!c)return{ok:false,error:'ArtMesh access is available for Live2D models.'};
            const ids=Array.from(c._model?.drawables?.ids||[]).map(String);
            return{ok:true,data:{artMeshNames:ids,artMeshCount:ids.length}};
        },
        vts_artmesh_select(args){
            const c=core(),live2d=live()?.live2d;
            if(!c||!live2d)return{ok:false,error:'ArtMesh access is available for Live2D models.'};
            const ids=Array.from(c._model?.drawables?.ids||[]).map(String);
            const requested=Array.isArray(args.activeArtMeshes)?args.activeArtMeshes.map(String).filter(name=>ids.includes(name)):[];
            const limit=Number(args.requestedArtMeshCount);
            const chosen=Number.isFinite(limit)&&limit>0?requested.slice(0,limit):requested;
            live2d.selectedArtMeshes=new Set(chosen);
            return{ok:true,data:{activeArtMeshes:chosen}};
        },
        vts_tint(args){
            const c=core(),live2d=live()?.live2d;
            if(!c||!live2d)return{ok:false,error:'Color tint is available for Live2D models.'};
            const ids=Array.from(c._model?.drawables?.ids||[]).map(String);
            const chosen=live2d.selectedArtMeshes?.size?[...live2d.selectedArtMeshes]:ids;
            const channel=value=>Math.max(0,Math.min(1,Number(value)||0));
            const r=channel(args.colorR),g=channel(args.colorG),b=channel(args.colorB),a=channel(args.colorA??1);
            const drawables=c._model?.drawables||{};
            let painted=0;
            for(const name of chosen){
                const index=ids.indexOf(name);if(index<0)continue;
                if(drawables.multiplyColors)drawables.multiplyColors.set([r,g,b,a],index*4);
                if(drawables.screenColors)drawables.screenColors.set([0,0,0,0],index*4);
                painted++;
            }
            live2d.tintPainted=true;
            return{ok:true,data:{artMeshCount:painted,colorTint:{colorR:r,colorG:g,colorB:b,colorA:a}}};
        },
        vts_items(){
            const items=live()?.stageItems?.apiList?.()||[];
            return{ok:true,data:{itemsInScene:items,itemCount:items.length}};
        },
        async vts_item_load(args){
            const stage=live()?.stageItems;
            if(!stage?.apiLoad)return{ok:false,error:'Stage items are not available in this window.'};
            const loaded=await stage.apiLoad(args||{});
            emit('ItemEvent',{itemEventType:'ItemAdded',itemInstanceID:loaded.itemInstanceID});
            return{ok:true,data:loaded};
        },
        vts_item_unload(args){
            const stage=live()?.stageItems,id=String(args.itemInstanceID||'');
            if(!stage?.apiUnload)return{ok:false,error:'Stage items are not available in this window.'};
            stage.apiUnload(id);
            emit('ItemEvent',{itemEventType:'ItemRemoved',itemInstanceID:id});
            return{ok:true,data:{itemInstanceID:id}};
        },
        vts_item_move(args){
            const stage=live()?.stageItems;
            if(!stage?.apiMove)return{ok:false,error:'Stage items are not available in this window.'};
            return{ok:true,data:stage.apiMove(String(args.itemInstanceID||''),args||{})};
        },
        vts_item_sort(args){
            const stage=live()?.stageItems;
            if(!stage?.apiSort)return{ok:false,error:'Stage items are not available in this window.'};
            return{ok:true,data:stage.apiSort(Array.isArray(args.items)?args.items:[])};
        },
        vts_item_anim(args){
            const stage=live()?.stageItems;
            if(!stage?.apiAnimate)return{ok:false,error:'Stage items are not available in this window.'};
            return{ok:true,data:stage.apiAnimate(String(args.itemInstanceID||''),args||{})};
        },
        vts_face_found(){
            const sample=live()?.owner?.userTrackingSample;
            return{ok:true,data:{found:!!(sample?.face?.landmarks?.length||sample?.face?.blendshapes?.length)}};
        },
        vts_statistics(){
            const v=live();
            return{ok:true,data:{uptime:Math.round(performance.now()/1000),
                framerate:Number(v?.fps||v?.renderFps||0),modelLoaded:!!v,tracking:!!v?.owner?.userTracking}};
        },
        vts_folders(){
            return{ok:true,data:{vTubeStudioFolder:'/models',models:'/models',items:'/models',
                backgrounds:'/models',live2DModels:'/models/live2d'}};
        },
        async vts_physics_get(args = {}){
            if (args._vtsCanonical) return renderAPI.getPhysics(args);
            const v=live();if(!v)return{ok:false,error:'No character is loaded in the Sakura window.'};
            const p=v.physics||{},info=v.physicsInfo||{};
            return{ok:true,data:{physicsEnabled:p.mode!=='off',physicsMode:p.mode||'normal',
                strength:Number(p.strength??1),windStrength:Number(p.windStrength??0),
                engine:info.engine||(v.live2d?'cubism':'spring'),
                chains:Number(info.chains||0),bones:Number(info.bones||0)}};
        },
        async vts_physics_set(args){
            if (args._vtsCanonical) return renderAPI.setPhysics(args);
            const v=live();if(!v)return{ok:false,error:'No character is loaded in the Sakura window.'};
            const mode=args.physicsMode??args.mode;
            if(typeof mode==='string'&&mode&&!v.setPhysicsMode?.(mode))
                return{ok:false,error:'Unknown physics mode: '+mode+' (off, subtle, normal, lively).'};
            if(Number.isFinite(Number(args.strength)))v.setPhysicsStrength?.(Number(args.strength));
            if(Number.isFinite(Number(args.windStrength)))v.setWindStrength?.(Number(args.windStrength));
            return commands.vts_physics_get();
        },
        vts_postfx_list(args = {}){
            if (args._vtsCanonical) return renderAPI.listEffects(args);
            const v=live();if(!v)return{ok:false,error:'No character is loaded in the Sakura window.'};
            const s=v.effectsSettings||loadEffectsSettings(v);
            return{ok:true,data:{postProcessing:[
                {name:'glow',value:Number(s.glow||0)},
                {name:'saturation',value:Number(s.saturation??1)},
                {name:'contrast',value:Number(s.contrast??1)},
                {name:'outline',value:s.outline===true?1:0}]}};
        },
        vts_postfx_update(args){
            if (args._vtsCanonical) return renderAPI.updateEffects(args);
            const v=live();if(!v)return{ok:false,error:'No character is loaded in the Sakura window.'};
            const s={...(v.effectsSettings||loadEffectsSettings(v))};
            for(const entry of Array.isArray(args.postProcessing)?args.postProcessing:[]){
                const name=String(entry?.name||''),value=Number(entry?.value);
                if(!Number.isFinite(value))continue;
                if(name==='glow')s.glow=Math.max(0,Math.min(1,value));
                else if(name==='saturation')s.saturation=Math.max(0,Math.min(2,value));
                else if(name==='contrast')s.contrast=Math.max(0,Math.min(2,value));
                else if(name==='outline')s.outline=value>0;
            }
            if(v.live2d?.setEffects)v.live2d.setEffects(s);
            else if(v.setEffects3D)v.setEffects3D(s);
            v.effectsSettings=saveEffectsSettings(v,s);
            return commands.vts_postfx_list();
        },
        vts_overlay_info(args = {}){
            if (args._vtsCanonical) return renderAPI.overlayInfo(args);
            const v=live();if(!v)return{ok:false,error:'No character is loaded in the Sakura window.'};
            const s=v.effectsSettings||loadEffectsSettings(v);
            const hex=String(s.overlayColor||'#ffffff').replace('#','').padEnd(6,'f');
            const channel=offset=>parseInt(hex.slice(offset,offset+2),16)/255;
            const strength=Number(s.overlayStrength||0);
            return{ok:true,data:{overlayEnabled:strength>0,colorR:channel(0),colorG:channel(2),
                colorB:channel(4),colorA:strength}};
        }
    };
    return commands;
}
