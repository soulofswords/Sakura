import {installCustomExpressions} from './custom-expressions.js?v=ai-expression52';
import {installAutoExpressions} from './auto-expressions.js?v=1';
import {setPartVisible} from './model-visibility.js?v=irida101';
import {takeScreenshot} from './recording-output.js?v=media-capture2';
import {limitLive2D} from './live2d-advanced.js?v=1';
export function hotkeyFor(event) {
    if (!event.code || ['ControlLeft','ControlRight','ShiftLeft','ShiftRight','AltLeft','AltRight','MetaLeft','MetaRight'].includes(event.code)) return '';
    return [event.ctrlKey?'Ctrl':'',event.altKey?'Alt':'',event.shiftKey?'Shift':'',event.metaKey?'Meta':'',event.code].filter(Boolean).join('+');
}

export function matchExpressionName(label, names, labels={}) {
    const normalized=value=>String(value||'').normalize('NFKD').toLocaleLowerCase().replace(/[^\p{L}\p{N}]+/gu,'');
    const wanted=normalized(label);if(!wanted)return null;
    const choices=(names||[]).map(name=>({name,values:[name,labels[name]].map(normalized).filter(Boolean)}));
    const exact=choices.find(choice=>choice.values.includes(wanted));
    if(exact)return exact.name;
    const partial=choices.filter(choice=>choice.values.some(value=>value.includes(wanted)||wanted.includes(value)));
    return partial.length===1?partial[0].name:null;
}

export function installExpressionEditor(getViewer, getModelKey) {
    const automatic=installAutoExpressions(getViewer,getModelKey);
    const expandedCards = new Set();
    const compact = (card, header, kind, name) => {
        const key = getModelKey() + '|' + kind + '|' + name;
        const toggle = document.createElement('button');
        toggle.type = 'button'; toggle.className = 'expression-collapse';
        toggle.setAttribute('aria-label', 'Expand or collapse ' + name);
        const show = open => {
            card.classList.toggle('is-collapsed', !open);
            toggle.textContent = open ? '−' : '+';
            toggle.setAttribute('aria-expanded', String(open));
        };
        show(expandedCards.has(key));
        toggle.onclick = () => {
            const open = card.classList.contains('is-collapsed');
            if (open) expandedCards.add(key); else expandedCards.delete(key);
            show(open);
        };
        header.append(toggle);
    };
    const panel=document.getElementById('expression-modal'),list=document.getElementById('expression-list');
    const status=document.getElementById('expression-status');
    const idleSection=document.getElementById('live2d-idle-motion'),idleSelect=document.getElementById('live2d-idle-motion-select');
    const lostSelect=document.getElementById('live2d-lost-motion-select'),idleHint=document.getElementById('live2d-idle-motion-hint');
    const motionSection=document.getElementById('live2d-animation-hotkeys'),motionList=document.getElementById('animation-hotkey-list');
    const noAnimationButton=document.getElementById('live2d-no-animation');
    const syncIdleMotions=()=>{
        const live2d=getViewer()?.live2d;
        if(idleSection)idleSection.hidden=!live2d;
        if(!live2d)return;
        const groups=live2d.motionGroups(),choice=live2d.idleMotions||{},off=!!live2d.animationsOff;
        if(idleHint)idleHint.textContent=off
            ?'Animations are off for this model: idle clips and animation shortcuts are paused, while breathing continues. Your choices are kept.'
            :groups.length
                ?`${groups.length} .motion3.json animations in this model. The choice is saved for this model.`
                :'This model has no .motion3.json animations, so it breathes on its own while idle.';
        for(const [select,field]of [[idleSelect,'idle'],[lostSelect,'lost']]){
            if(!select)continue;
            select.replaceChildren(new Option('Off',''),...groups.map(name=>new Option(name,name)));
            select.value=groups.includes(choice[field])?choice[field]:'';
            select.disabled=off;
            select.onchange=()=>{
                const saved=live2d.setIdleMotions(idleSelect.value,lostSelect.value);
                if(idleHint)idleHint.textContent=saved[field]
                    ?`Looping “${saved[field]}” ${field==='lost'?'while the camera has lost your face':'while the character is idle'}.`
                    :'Idle animation off.';
            };
        }
        if(noAnimationButton){
            noAnimationButton.textContent=off?'Turn animations on':'No animation';
            noAnimationButton.onclick=()=>{
                const nowOff=live2d.setAnimationsOff(!live2d.animationsOff);
                syncIdleMotions();
                renderMotionHotkeys();
                if(idleHint)idleHint.textContent=nowOff
                    ?'No animation. Idle clips and animation shortcuts are paused until you turn them on; breathing continues.'
                    :'Animations on. Your saved idle choices resume.';
            };
        }
    };
    let recordingName=null;
    let recordingKind='';
    let customEditor=null;
    const key=()=> 'sakura_expression_bindings:'+getModelKey();
    const motionKey=()=> 'sakura_animation_bindings:'+getModelKey();
    const sessionBindings=new Map();
    const sessionMotionBindings=new Map();
    const showStatus=text=>{status.textContent=text+(sessionBindings.has(key())||sessionMotionBindings.has(motionKey())?' Shortcuts and expression names are active for this session. Browser storage could not save them.':'');};
    const bindings=()=> {
        if(sessionBindings.has(key()))return sessionBindings.get(key());
        try {
            const data=JSON.parse(localStorage.getItem(key())||'{}');
            return Object.fromEntries(Object.entries(data||{}).filter(([,binding])=>binding &&
                (typeof binding.hotkey==='string'||binding.hotkey===null) && Number.isFinite(binding.weight) && binding.weight>=0 && binding.weight<=1));
        } catch(_) { return {}; }
    };
    const save=data=>{
        try{localStorage.setItem(key(),JSON.stringify(data));sessionBindings.delete(key());}
        catch{sessionBindings.set(key(),data);}
    };
    const motionBindings=()=>{
        if(sessionMotionBindings.has(motionKey()))return sessionMotionBindings.get(motionKey());
        try {
            const data=JSON.parse(localStorage.getItem(motionKey())||'{}');
            return Object.fromEntries(Object.entries(data||{}).filter(([,binding])=>binding &&
                (typeof binding.hotkey==='string'||binding.hotkey===null)));
        } catch(_) { return {}; }
    };
    const saveMotions=data=>{
        try{localStorage.setItem(motionKey(),JSON.stringify(data));sessionMotionBindings.delete(motionKey());}
        catch{sessionMotionBindings.set(motionKey(),data);}
    };
    const playMotion=name=>{
        const live2d=getViewer()?.live2d;
        if(!live2d||!live2d.motionGroups().includes(name))return false;
        if(live2d.animationsOff){showStatus('Animations are off. Press Turn animations on in Model Settings.');return false;}
        // An explicit key press plays over live tracking and the idle loop, like the
        // phone remote and the plugin API; the loop returns when the clip finishes.
        live2d.forceMotion(name);
        showStatus('Playing animation: '+name+'.');
        return true;
    };
    const renderMotionHotkeys=()=>{
        const live2d=getViewer()?.live2d;
        if(motionSection)motionSection.hidden=!live2d;
        if(!live2d||!motionList)return;
        const off=!!live2d.animationsOff;
        const motionHint=document.getElementById('animation-hotkey-hint');
        if(motionHint)motionHint.textContent=off
            ?'Animations are off for this model. Shortcuts and Preview stay silent until you press Turn animations on.'
            :hasVtubeHotkeys()?'Shortcuts imported from .vtube.json. Unassigned animations stay unassigned. You can edit shortcuts here.':'Shortcuts are assigned automatically when no .vtube.json is available. They work while Sakura has focus.';
        const data=ensureMotionDefaults(live2d.motionGroups());
        motionList.replaceChildren();
        for(const name of live2d.motionGroups()){
            const binding=data[name]||{hotkey:null};
            const card=document.createElement('section');card.className='expression-card';card.dataset.animation=name;
            const header=document.createElement('div');header.className='expression-card-header';
            const title=document.createElement('strong');title.className='expression-card-name';title.textContent=name;
            const shortcut=document.createElement('span');shortcut.className='expression-shortcut';shortcut.textContent=binding.hotkey||'No shortcut';
            header.append(title,shortcut);
            const actions=document.createElement('div');actions.className='expression-card-actions';
            const preview=document.createElement('button');preview.type='button';preview.textContent='Preview';preview.disabled=off;preview.onclick=()=>playMotion(name);
            const assign=document.createElement('button');assign.type='button';assign.textContent='Set hotkey';assign.onclick=()=>{recordingName=name;recordingKind='motion';status.textContent=`Press a shortcut for ${name}…`;};
            const remove=document.createElement('button');remove.type='button';remove.textContent='Clear hotkey';remove.onclick=()=>{const current=motionBindings();current[name]={...current[name],hotkey:null,source:'manual'};saveMotions(current);shortcut.textContent='No shortcut';showStatus('Shortcut cleared.');};
            actions.append(preview,assign,remove);compact(card,header,'motion',name);card.append(header,actions);motionList.append(card);
        }
    };
    const isVisibility=(v,name)=>!!v?.partVisibility?.has(name);
    const visibilityActive=(v,name)=>isVisibility(v,name)&&v.partVisibility.get(name)===1;
    const defaultHotkey=index=>{
        const keys=['1','2','3','4','5','6','7','8','9','0'];
        const tiers=['Ctrl+','Ctrl+Alt+','Ctrl+Shift+','Ctrl+Alt+Shift+'];
        return (tiers[Math.floor(index/keys.length)]||tiers[3])+'Digit'+keys[index%keys.length];
    };
    const HOTKEY_SLOTS=40;
    const hasVtubeHotkeys = () => getViewer()?.live2d?.vtsSettings?.hotkeysFromFile === true;
    const importVtubeHotkeys = (kind, names, data, write) => {
        const live = getViewer()?.live2d;
        const files = kind === 'expression' ? live?.expressionFiles : live?.motionFiles;
        const normalize = file => String(file || '').replaceAll('\\', '/').toLocaleLowerCase();
        const imported = live?.vtsSettings?.hotkeys || [];
        let changed = false;
        for (const name of names) {
            const current = data[name];
            if (current?.source === 'manual') continue;
            // Older automatic bindings had no source marker. Keep explicit user shortcuts.
            if (current?.hotkey && !/^Ctrl\+(?:(?:Alt|Shift)\+)*Digit[0-9]$/.test(current.hotkey) && !['automatic','vtube'].includes(current.source)) continue;
            const entry = imported.find(row => row.kind === kind && normalize(row.file) === normalize(files?.[name]));
            data[name] = {...current, hotkey: entry?.hotkey || null, source: 'vtube', ...(kind === 'expression' ? {weight: current?.weight ?? 1} : {})};
            changed = true;
        }
        if (changed) write(data);
        return data;
    };

    // Expressions (.exp3.json) and animations share one keyboard, so a default
    // must skip keys the other list already owns, in both directions.
    const usedHotkeys=()=>new Set([...Object.values(bindings()),...Object.values(motionBindings())].map(binding=>binding.hotkey).filter(Boolean));
    // Stores written by the old 20-slot scheme can hold one key twice once the
    // slots ran out; dispatch fires the first name, so re-key the later holder.
    const repairDuplicateHotkeys=()=>{
        const seen=new Set();
        for(const [read,write]of [[bindings,save],[motionBindings,saveMotions]]){
            const store=read();let dirty=false;
            for(const [name,binding]of Object.entries(store)){
                if(!binding.hotkey)continue;
                if(!seen.has(binding.hotkey)){seen.add(binding.hotkey);continue;}
                let index=0,hotkey=defaultHotkey(index);
                while(seen.has(hotkey)&&index<HOTKEY_SLOTS)hotkey=defaultHotkey(++index);
                if(seen.has(hotkey))continue;
                store[name]={...binding,hotkey};seen.add(hotkey);dirty=true;
            }
            if(dirty)write(store);
        }
    };
    const ensureDefaults=names=>{
        if(hasVtubeHotkeys())return importVtubeHotkeys('expression',names,bindings(),save);
        repairDuplicateHotkeys();
        const data=bindings(),used=usedHotkeys();
        let changed=false;
        names.forEach((name,index)=>{
            if(Object.hasOwn(data,name))return;
            let hotkey=defaultHotkey(index),offset=0;
            while(used.has(hotkey)&&offset<HOTKEY_SLOTS){hotkey=defaultHotkey(index+(++offset));}
            if(used.has(hotkey))return;
            data[name]={hotkey,weight:1,source:'automatic'};used.add(hotkey);changed=true;
        });
        if(changed)save(data);
        return data;
    };
    const ensureMotionDefaults=names=>{
        if(hasVtubeHotkeys())return importVtubeHotkeys('motion',names,motionBindings(),saveMotions);
        repairDuplicateHotkeys();
        const data=motionBindings(),used=usedHotkeys();
        let changed=false;
        names.forEach((name,index)=>{
            if(Object.hasOwn(data,name))return;
            let hotkey=defaultHotkey(index),offset=0;
            while(used.has(hotkey)&&offset<HOTKEY_SLOTS){hotkey=defaultHotkey(index+(++offset));}
            if(used.has(hotkey))return;
            data[name]={hotkey,source:'automatic'};used.add(hotkey);changed=true;
        });
        if(changed)saveMotions(data);
        return data;
    };
    const apply=(name,weight,force=false)=>{
        const v=getViewer();if(!v||!v.allMorphNames?.includes(name))return false;
        if(isVisibility(v,name)){
            setPartVisible(v,name,weight<.5);
            status.textContent=name+(weight>=.5?' hidden.':' shown.')+' Saved for this model.';
            return true;
        }
        if(!force&&v.areAiExpressionsAutomatic?.()){status.textContent='Reply emotions are automatic. Set Reply emotions to Off in Voice & speech to select expressions manually.';return false;}
        v.manualExpressions ||= new Map();v.manualExpressions.set(name,weight);v.manualExpression={name,weight};
        if(v.live2d&&!v.live2d.setExpression(name,weight)){
            v.manualExpressions.delete(name);v.manualExpression=null;status.textContent='This Live2D expression could not be applied.';return false;
        }
        if(!v.live2d)v.setMorph?.(name,weight);
        status.textContent='Active expressions: '+[...v.manualExpressions.keys()].join(', ');
        return true;
    };
    const deactivate=name=>{
        const v=getViewer();
        if(isVisibility(v,name)){setPartVisible(v,name,true);status.textContent=name+' shown.';return;}
        v?.manualExpressions?.delete(name);
        for(const p of v?.customExpressions?.[name]?.parameters||[])if(!v?.live2d)v?.setMorph?.(p.id,0);
        if(v?.live2d)v.live2d.removeExpression(name);else v?.setMorph?.(name,0);
        if(v?.manualExpression?.name===name)v.manualExpression=null;
        status.textContent='Expression turned off: '+name;
    };
    const updateShortcut=(name,label)=>{
        const binding=bindings()[name];label.textContent=binding?.hotkey||'No shortcut';
    };
    const render=()=>{
        customEditor?.register();
        automatic.refresh();
        recordingName=null;recordingKind='';list.replaceChildren();
        const names=getViewer()?.allMorphNames||[],data=ensureDefaults(names);
        for(const name of names){
            const binding=data[name]||{hotkey:null,weight:1};
            const visibility=isVisibility(getViewer(),name);
            const visibilityLabel={Hide_Wings:'Hide Wings',Hide_Horns:'Hide Horns',Hide_Top:'Hide Top clothing'}[name];
            const card=document.createElement('section');card.className='expression-card';card.dataset.expression=name;
            const header=document.createElement('div');header.className='expression-card-header';
            const title=document.createElement('strong');title.className='expression-card-name';title.textContent=binding.label||visibilityLabel||getViewer()?.customExpressions?.[name]?.name||name;
            const shortcut=document.createElement('span');shortcut.className='expression-shortcut';shortcut.textContent=binding.hotkey||'No shortcut';
            header.append(title,shortcut);
            const strengthLabel=document.createElement('label');strengthLabel.textContent='Strength';
            const strength=document.createElement('input');strength.type='range';strength.min='0';strength.max='100';strength.value=Math.round(binding.weight*100);strength.setAttribute('aria-label',`${name} expression strength`);
            strength.oninput=()=>{
                const current=bindings();current[name]={...(current[name]||{}),weight:Number(strength.value)/100};save(current);
                if(isVisibility(getViewer(),name)){apply(name,Number(strength.value)/100);return;}
                if(getViewer()?.manualExpressions?.has(name)){
                    getViewer().manualExpressions.set(name,Number(strength.value)/100);
                    if(getViewer().manualExpression?.name===name)getViewer().manualExpression.weight=Number(strength.value)/100;
                    if(getViewer().live2d)getViewer().live2d.setExpression(name,Number(strength.value)/100);
                }
            };
            const actions=document.createElement('div');actions.className='expression-card-actions';
            const preview=document.createElement('button');preview.type='button';preview.textContent='Preview';preview.disabled=!!getViewer()?.areAiExpressionsAutomatic?.()&&!isVisibility(getViewer(),name);preview.onclick=()=>apply(name,Number(strength.value)/100);
            const assign=document.createElement('button');assign.type='button';assign.textContent='Set hotkey';assign.onclick=()=>{recordingName=name;recordingKind='expression';status.textContent=`Press a shortcut for ${name}…`;};
            const remove=document.createElement('button');remove.type='button';remove.textContent='Clear hotkey';remove.onclick=()=>{const current=bindings();current[name]={...current[name],hotkey:null,weight:Number(strength.value)/100,source:'manual'};save(current);updateShortcut(name,shortcut);showStatus('Shortcut cleared.');};
            const off=document.createElement('button');off.type='button';off.textContent='Turn off';off.onclick=()=>deactivate(name);
            actions.append(preview,assign,remove,off);compact(card,header,'expression',name);card.append(header,strengthLabel,strength,actions);list.append(card);
            if(visibility){
                const toggle=document.createElement('button');toggle.type='button';
                const sync=()=>{toggle.textContent=visibilityActive(getViewer(),name)?'Show part':'Hide part';toggle.setAttribute('aria-pressed',String(visibilityActive(getViewer(),name)));};
                toggle.onclick=()=>{if(visibilityActive(getViewer(),name))deactivate(name);else apply(name,1);sync();};
                const previewAction=preview.onclick,offAction=off.onclick,strengthAction=strength.oninput;
                preview.onclick=()=>{previewAction();sync();};off.onclick=()=>{offAction();sync();};strength.oninput=()=>{strengthAction();sync();};
                actions.append(toggle);sync();
                const hint=document.createElement('p');hint.className='modal-hint';hint.textContent='Model-part visibility. Works independently of facial Reactions; saved for this model.';card.append(hint);
            }
            const rename=document.createElement('input');rename.type='text';rename.maxLength=100;rename.value=title.textContent;rename.setAttribute('aria-label','Expression name');
            const renameButton=document.createElement('button');renameButton.type='button';renameButton.textContent='Rename';renameButton.onclick=()=>{const label=rename.value.trim();if(!label)return;const current=bindings();current[name]={...current[name],label};save(current);title.textContent=label;showStatus('Expression name updated.');};
            const naming=document.createElement('div');naming.className='expression-card-actions';naming.append(rename,renameButton);card.append(naming);
            if(name.startsWith('custom:')){const edit=document.createElement('button');edit.textContent='Edit';edit.onclick=()=>customEditor.open(name);const deletion=document.createElement('button');deletion.textContent='Delete custom';deletion.onclick=()=>{deactivate(name);customEditor.remove(name);};naming.append(edit,deletion);}
        }
        showStatus(getViewer()?.areAiExpressionsAutomatic?.()
            ? 'Reply emotions are automatic. Set Reply emotions to Off in Voice & speech for manual previews and hotkeys.'
            : names.length?`${names.length} imported expressions. Manual previews and hotkeys are enabled. Shortcuts work while Sakura has focus.`:'No supported expressions in the loaded model.');
        syncIdleMotions();
        renderMotionHotkeys();
        renderActionHotkeys();
    };
    const actionKey=()=> 'sakura_action_hotkeys:'+getModelKey();
    const actionBindings=()=>{
        try{const data=JSON.parse(localStorage.getItem(actionKey())||'{}');return data&&typeof data==='object'?data:{};}
        catch(_){return {};}
    };
    const saveActions=data=>{try{localStorage.setItem(actionKey(),JSON.stringify(data));}catch(_){}};
    const moveModel=(dx,dy,scale,rotate)=>{
        const viewer=getViewer();if(!viewer)return;
        if(viewer.live2d?.avatar){
            const w=viewer.container.clientWidth||1,h=viewer.container.clientHeight||1,avatar=viewer.live2d.avatar;
            viewer.live2d.pan.x+=(dx||0)*w;viewer.live2d.pan.y+=(dy||0)*h;
            if(scale&&scale!==1)viewer.setDisplaySize(viewer.camera.zoom*scale*100);
            if(rotate)avatar.rotation+=(rotate||0)*Math.PI/180;
            viewer.live2d.framingLocked=false;viewer.live2d.breathBaseY=null;viewer.live2d.fit();
            if(typeof limitLive2D==='function')limitLive2D(viewer.live2d);
            return;
        }
        if(viewer.model){
            viewer.model.position.x+=(dx||0)*10;viewer.model.position.y-=(dy||0)*10;
            if(scale&&scale!==1)viewer.model.scale.multiplyScalar(scale);
            if(rotate)viewer.model.rotation.y+=(rotate||0)*Math.PI/180;
        }
    };
    const ACTIONS={
        'clear-expressions':{label:'Clear expressions',run:()=>{getViewer()?.clearManualExpression?.();getViewer()?.manualExpressions?.clear();}},
        screenshot:{label:'Take screenshot',run:()=>takeScreenshot(getViewer)},
        'toggle-items':{label:'Show / hide stage items',run:()=>{const stage=getViewer()?.stageItems;if(stage)stage.hidden=!stage.hidden;}},
        'toggle-breathing':{label:'Toggle auto breathing',run:()=>{const viewer=getViewer(),live2d=viewer?.live2d;if(live2d)live2d.breathSettings={...(live2d.breathSettings||{}),enabled:live2d.breathSettings?.enabled===false};else if(viewer)viewer.autoBreathingEnabled=viewer.autoBreathingEnabled===false;}},
        'toggle-blink':{label:'Toggle auto blinking',run:()=>{const viewer=getViewer(),live2d=viewer?.live2d;if(live2d)live2d.blinkEnabled=live2d.blinkEnabled===false;else if(viewer){viewer.autoBlinkEnabled=viewer.autoBlinkEnabled===false;viewer.setMorph?.('Blink',0);viewer.isBlinking=false;viewer.blinkTimer=0;}}},
        'toggle-model-lock':{label:'Lock / unlock model position',run:()=>{
            if(document.body?.classList.contains('tracking-only'))document.getElementById('studio-model-lock')?.click();
            else{const controls=getViewer()?.controls;if(controls)controls.enabled=controls.enabled===false;}
        }},
        'model-left':{label:'Move model left',run:()=>moveModel(-.02,0,1,0)},
        'model-right':{label:'Move model right',run:()=>moveModel(.02,0,1,0)},
        'model-up':{label:'Move model up',run:()=>moveModel(0,-.02,1,0)},
        'model-down':{label:'Move model down',run:()=>moveModel(0,.02,1,0)},
        'model-bigger':{label:'Make model bigger',run:()=>moveModel(0,0,1.05,0)},
        'model-smaller':{label:'Make model smaller',run:()=>moveModel(0,0,.95,0)},
        'model-rotate-left':{label:'Rotate model left',run:()=>moveModel(0,0,1,-5)},
        'model-rotate-right':{label:'Rotate model right',run:()=>moveModel(0,0,1,5)},
        'cycle-background':{label:'Cycle stage background',run:()=>{
            const input=document.getElementById('obs-background-color'),enabled=document.getElementById('obs-background-enabled');
            if(!input)return;
            const palette=['#00ff00','#168fd5','#f3edf9','#122333'];
            const next=palette[(palette.indexOf(input.value)+1)%palette.length];
            input.value=next;input.dispatchEvent(new Event('input',{bubbles:true}));
            if(enabled&&!enabled.checked){enabled.checked=true;enabled.dispatchEvent(new Event('change',{bubbles:true}));}
        }},
    };
    const renderActionHotkeys=()=>{
        const list=document.getElementById('action-hotkey-list');if(!list)return;
        const data=actionBindings();list.replaceChildren();
        const importedReset=getViewer()?.live2d?.vtsSettings?.hotkeys?.find(row=>row.action==='RemoveAllExpressions');
        if(importedReset&&data['clear-expressions']?.source!=='manual'){
            data['clear-expressions']={hotkey:importedReset.hotkey,source:'vtube'};saveActions(data);
        }
        for(const [id,action]of Object.entries(ACTIONS)){
            if(id==='clear-expressions'&&!importedReset&&!data[id])continue;
            const row=document.createElement('div');row.className='expression-card';
            const title=document.createElement('strong');title.textContent=action.label;
            const key=document.createElement('span');key.className='modal-hint';key.textContent=data[id]?.hotkey||'No shortcut';
            const set=document.createElement('button');set.type='button';set.textContent='Set shortcut';
            set.onclick=()=>{recordingName=id;recordingKind='action';showStatus('Press a shortcut for '+action.label+'.');};
            const clear=document.createElement('button');clear.type='button';clear.textContent='Clear';
            clear.onclick=()=>{const current=actionBindings();current[id]={hotkey:null,source:'manual'};saveActions(current);renderActionHotkeys();};
            const run=document.createElement('button');run.type='button';run.textContent='Run action';
            run.onclick=async()=>{try{await action.run();showStatus(action.label+'.');}catch(error){showStatus(error.message||'That action could not run.');}};
            const actions=document.createElement('div');actions.className='expression-card-actions';actions.append(run,set,clear);
            const header=document.createElement('div');header.className='expression-card-header';header.append(title,key);
            compact(row,header,'action',id);row.append(header,actions);list.append(row);
        }
    };
    const applyByLabel=request=>{
        const v=getViewer();
        if(!v){status.textContent='Load a model before choosing an expression.';return false;}
        if(request?.clear){v.clearManualExpression?.();v.manualExpressions?.clear();status.textContent='All active expressions cleared.';return true;}
        const data=bindings(),labels={};
        for(const name of v.allMorphNames||[])labels[name]=data[name]?.label||v.customExpressions?.[name]?.name||name;
        const name=matchExpressionName(request?.label,v.allMorphNames||[],labels);
        if(!name){status.textContent=`No unique expression named “${String(request?.label||'').slice(0,80)}” exists in this model.`;return false;}
        return apply(name,data[name]?.weight??1,true);
    };
    customEditor=installCustomExpressions(getViewer,getModelKey,render);
    document.getElementById('expression-editor-btn').onclick=()=>{
        panel.classList.remove('hidden');
        try{render();}catch(error){showStatus('Expression controls could not load. '+error.message);}
    };
    document.getElementById('close-expression-modal').onclick=()=>{recordingName=null;recordingKind='';customEditor.clearPreview();panel.classList.add('hidden');};
    document.getElementById('expression-neutral').onclick=()=>{const v=getViewer();if(v?.areAiExpressionsAutomatic?.())return;v?.clearManualExpression();v?.manualExpressions?.clear();status.textContent='All active expressions cleared.';};
    window.addEventListener('keydown',event=>{
        const v=getViewer();if(!v||event.repeat)return;
        if(!recordingName&&event.target.closest?.('input,textarea,select,[contenteditable="true"]'))return;
        const code=hotkeyFor(event);if(!code)return;
        if(recordingName){
            event.preventDefault();event.stopImmediatePropagation();
            if(code==='Escape'){recordingName=null;recordingKind='';status.textContent='Shortcut assignment cancelled.';return;}
            if(['Ctrl+Shift+KeyT','Ctrl+Shift+KeyH','Tab'].includes(code)){status.textContent='That shortcut is reserved. Choose another.';return;}
            if(recordingKind==='action'){
                const data=actionBindings();
                for(const [id,binding]of Object.entries(data))if(binding.hotkey===code)delete data[id];
                data[recordingName]={hotkey:code,source:'manual'};
                saveActions(data);
                const expressions=bindings();let freed=false;
                for(const [name,binding]of Object.entries(expressions))if(binding.hotkey===code){expressions[name]={...binding,hotkey:null};freed=true;}
                if(freed)save(expressions);
                const motions=motionBindings();let freedMotion=false;
                for(const [name,binding]of Object.entries(motions))if(binding.hotkey===code){motions[name]={...binding,hotkey:null};freedMotion=true;}
                if(freedMotion)saveMotions(motions);
                recordingName=null;recordingKind='';render();showStatus(`Shortcut assigned: ${code}`);return;
            }
            const assignedActions=actionBindings();
            for(const [id,binding]of Object.entries(assignedActions))if(binding.hotkey===code)assignedActions[id]={hotkey:null,source:'manual'};
            saveActions(assignedActions);
            if(recordingKind==='motion'){
                const data=motionBindings();
                for(const [name,binding]of Object.entries(data))if(binding.hotkey===code)data[name]={...binding,hotkey:null};
                data[recordingName]={...data[recordingName],hotkey:code,source:'manual'};
                saveMotions(data);
                const expressions=bindings();let freed=false;
                for(const [name,binding]of Object.entries(expressions))if(binding.hotkey===code){expressions[name]={...binding,hotkey:null};freed=true;}
                if(freed)save(expressions);
                recordingName=null;recordingKind='';render();showStatus(`Shortcut assigned: ${code}`);return;
            }
            const data=bindings();
            for(const [name,binding]of Object.entries(data))if(binding.hotkey===code)data[name]={...binding,hotkey:null};
            const motions=motionBindings();let freedMotion=false;
            for(const [name,binding]of Object.entries(motions))if(binding.hotkey===code){motions[name]={...binding,hotkey:null};freedMotion=true;}
            if(freedMotion)saveMotions(motions);
            const card=[...list.children].find(item=>item.dataset.expression===recordingName);
            data[recordingName]={...data[recordingName],hotkey:code,source:'manual',weight:Number(card?.querySelector('input')?.value??100)/100};
            save(data);recordingName=null;recordingKind='';render();showStatus(`Shortcut assigned: ${code}`);return;
        }
        const action=Object.entries(actionBindings()).find(([id,binding])=>binding.hotkey===code&&ACTIONS[id]);
        if(action){
            event.preventDefault();event.stopImmediatePropagation();
            try{Promise.resolve(ACTIONS[action[0]].run()).catch(error=>showStatus(error.message||'That action could not run.'));}catch(error){showStatus(error.message||'That action could not run.');}
            return;
        }
        if(!panel.classList.contains('hidden'))return;
        const motion=Object.entries(motionBindings()).find(([name,binding])=>binding.hotkey===code&&v.live2d?.motionGroups().includes(name));
        if(motion){
            event.preventDefault();event.stopImmediatePropagation();
            playMotion(motion[0]);
            return;
        }
        const entry=Object.entries(bindings()).find(([name,binding])=>binding.hotkey===code&&v.allMorphNames.includes(name));
        if(!entry)return;
        if(v.areAiExpressionsAutomatic?.()&&!isVisibility(v,entry[0]))return;
        event.preventDefault();event.stopImmediatePropagation();
        if(visibilityActive(v,entry[0])||v.manualExpressions?.has(entry[0]))deactivate(entry[0]);else apply(entry[0],entry[1].weight);
    },true);
    window.addEventListener('sakura-reactions-changed',()=>{if(!panel.classList.contains('hidden'))render();});
    return {refresh:render,applyByLabel};
}
