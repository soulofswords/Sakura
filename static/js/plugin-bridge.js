// Internal half of the plugin API: the window keeps a loopback WebSocket open
// so external VTS-style plugins can drive the avatar. Commands run here, where
// the viewer lives; the backend only relays and never inspects model state.
import {takeScreenshot} from './recording-output.js?v=media-capture2';
import {buildVtsCommands} from './vts-bridge.js?v=vtsapi22';

const DANCE_STYLES=['groove','step','wave','twist','disco','march','greeting_wave','chest_tap','laugh','laugh_bend'];
const MODEL_SUFFIX=/\.(?:model3\.json|pmx|pmd|vrm|glb|gltf)$/i;

let sendEvent=()=>{};
export function emitPluginEvent(event,data={}){try{sendEvent(event,data||{});}catch(_){}}

export function installPluginBridge(getViewer){
    const live=()=>{const v=getViewer();return v&&(v.model||v.live2d)?v:null;};
    const commands={
        get_status(){
            const v=live();
            if(!v)return{ok:false,error:'No character is loaded in the Sakura window.'};
            const file=decodeURIComponent(String(v.lastModelUrl||'').split(/[?#]/)[0].split('/').filter(Boolean).pop()||'');
            return{ok:true,data:{model_name:file.replace(MODEL_SUFFIX,''),
                motion_groups:v.live2d?v.live2d.motionGroups():DANCE_STYLES,
                expressions:v.live2d?[...v.live2d.expressions.keys()]:v.getMorphNames(),
                idle:v.live2d?.idleMotions||{idle:'',lost:''}}};
        },
        async play_motion(args){
            const v=live(),group=String(args.group||'');
            if(!v)return{ok:false,error:'No character is loaded in the Sakura window.'};
            if(v.live2d){
                if(!v.live2d.motionGroups().includes(group))return{ok:false,error:`Unknown motion group. This model has: ${v.live2d.motionGroups().join(', ')||'none'}.`};
                v.live2d.forceMotion(group);
                return{ok:true,data:{group}};
            }
            if(!DANCE_STYLES.includes(group))return{ok:false,error:`Unknown motion group. This character has: ${DANCE_STYLES.join(', ')}.`};
            // An explicit plugin request plays over live face/hand tracking, like the phone remote.
            await v.dance?.prepare(group);
            if(!v.dance?.start(group,{manual:true}))return{ok:false,error:`${group} needs compatible bones in the selected character.`};
            return{ok:true,data:{group}};
        },
        set_expression(args){
            const v=live(),name=String(args.name||'');
            if(!v)return{ok:false,error:'No character is loaded in the Sakura window.'};
            if(v.live2d){
                if(!v.live2d.setExpression(name,1))return{ok:false,error:`Unknown expression. This model has: ${[...v.live2d.expressions.keys()].join(', ')||'none'}.`};
            }
            else{
                const available=v.getMorphNames()||[];
                if(!available.includes(name))return{ok:false,error:`Unknown expression. This model has: ${available.slice(0,30).join(', ')||'none'}.`};
                v.setMorph(name,0.7);
            }
            return{ok:true,data:{name}};
        },
        set_idle(args){
            const v=live();
            if(!v?.live2d)return{ok:false,error:'Idle animation switching is available for Live2D models.'};
            const saved=v.live2d.setIdleMotions(String(args.idle||''),String(args.lost||''));
            return{ok:true,data:saved};
        },
        async screenshot(){
            try{return{ok:true,data:await takeScreenshot(getViewer)};}
            catch(error){return{ok:false,error:error.message};}
        }
    };
    Object.assign(commands,buildVtsCommands({live,DANCE_STYLES,MODEL_SUFFIX,emit:emitPluginEvent}));

    async function run(message){
        const handler=commands[message.command];
        if(!handler)return{id:message.id,ok:false,error:'Unknown command.'};
        try{return{id:message.id,...(await handler(message.args||{}))};}
        catch(error){return{id:message.id,ok:false,error:String(error?.message||error).slice(0,200)};}
    }
    function connect(){
        let socket;
        try{socket=new WebSocket(`${location.protocol==='https:'?'wss:':'ws:'}//${location.host}/api/plugins/bridge`);}
        catch(_){socket=null;}
        if(!socket)return setTimeout(connect,3000);
        socket.onmessage=async event=>{
            let message;
            try{message=JSON.parse(event.data);}catch(_){return;}
            if(!message||typeof message.id!=='string')return;
            if(socket.readyState===1)socket.send(JSON.stringify(await run(message)));
        };
        sendEvent=(name,data)=>{if(socket.readyState===1)socket.send(JSON.stringify({type:'event',event:name,data:data||{}}));};
        socket.onclose=()=>setTimeout(connect,3000);
        socket.onerror=()=>{try{socket.close();}catch(_){}};
    }
    connect();
}
