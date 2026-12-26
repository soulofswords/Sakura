let selection='';
export const companionTaskSelection=()=>selection;
const choose=id=>{selection=id;window.dispatchEvent(new CustomEvent('sakura-companion-task-selected',{detail:{id}}));};

export function installCompanionTaskCard(parent,task){
    choose(task.id);
    const card=document.createElement('section'),stateText=document.createElement('p'),details=document.createElement('pre');
    const progress=document.createElement('progress'),stepText=document.createElement('p');
    stateText.setAttribute('role','status');
    progress.setAttribute('aria-label','Completed task steps');progress.style.width='100%';progress.hidden=true;
    const observation=document.createElement('p'),image=document.createElement('img'),controls=document.createElement('div'),actions=document.createElement('div');
    card.className='companion-task-card';details.style.cssText='white-space:pre-wrap;max-height:220px;overflow:auto;font-size:12px';
    image.alt='Sakura-controlled task webpage';image.hidden=true;image.style.cssText='width:100%;max-height:360px;object-fit:contain;border-radius:8px';
    observation.setAttribute('role','status');card.append(stateText,progress,stepText,details,observation,image,controls,actions);parent.append(card);
    const endpoint='/api/companion/agent-tasks/'+encodeURIComponent(task.id);
    let stopped=false,timer=null,lastSnapshot='',controlsKey='',confirmation=task.delete_confirmation||'';
    const send=async(suffix,body)=>{
        const response=await fetch(endpoint+suffix,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
        const result=await response.json();if(!response.ok)throw Error(result.error||'Task operation failed.');
        if(result.task_deleted){stopped=true;clearTimeout(timer);stateText.textContent=result.reply;details.textContent='';stepText.textContent='';progress.hidden=true;observation.textContent='';actions.replaceChildren();controls.replaceChildren();image.hidden=true;if(selection===task.id)selection='';}
        if(result.agent_task?.delete_confirmation)confirmation=result.agent_task.delete_confirmation;
        return result;
    };
    const button=(target,label,handler)=>{
        const b=document.createElement('button');b.type='button';b.textContent=label;
        b.onclick=async()=>{
            const disabled=[...card.querySelectorAll('button')].map(item=>[item,item.disabled]);
            for(const [item] of disabled)item.disabled=true;
            try{await handler();if(!stopped){controlsKey='';await refresh();}}
            catch(error){stateText.textContent=error.message;for(const [item,wasDisabled] of disabled)item.disabled=wasDisabled;}
        };
        target.append(b);return b;
    };
    const control=(operation,extra={})=>send('/control',{operation,...extra});
    const propose=(tool,args)=>send('/page-action',{tool,arguments:args});
    const refresh=async()=>{
        clearTimeout(timer);if(stopped||!card.isConnected)return;
        try{
            const response=await fetch(endpoint,{cache:'no-store'}),state=await response.json();
            if(!response.ok){if(response.status===404||response.status===409)stopped=true;throw Error(state.error||'Could not read task progress.');}
            stateText.textContent=state.error||('Task: '+(state.planning?'planning / running':state.pending?'awaiting approval':state.run.status));
            const steps=state.run.steps||[],completed=steps.filter(s=>s.status==='completed').length;
            const failures=steps.filter(s=>s.status==='failed');
            const failed=failures.at(-1);
            progress.hidden=!steps.length;progress.max=Math.max(1,steps.length);progress.value=completed;
            stepText.textContent=steps.length?`${completed} of ${steps.length} steps completed${failures.length?' · '+failures.length+' failed':''}`:'';
            details.textContent=state.run.goal+'\nWorkspace: '+state.run.workspace+'\n'+(state.pending?state.pending.tool+'\n'+JSON.stringify(state.pending.arguments,null,2):failed?.result?.error||state.run.summary||state.run.plan||'');
            observation.textContent=state.observation?.reply||'';actions.replaceChildren();
            if(state.pending&&!state.planning)for(const [label,approved] of [['Approve step',true],['Reject step',false]])button(actions,label,()=>send('/decide',{action:state.pending.id,approved}));
            if(!state.planning&&!state.pending){
                button(actions,'Inspect task page',()=>control('inspect'));
                if(!['completed','cancelled','paused'].includes(state.run.status))button(actions,'Pause',()=>control('pause'));
                button(actions,'Resume',()=>control('resume'));
                button(actions,confirmation?'Confirm delete task':'Delete task',()=>control('delete',confirmation?{confirmation}:{}));
            }
            if(!['completed','cancelled'].includes(state.run.status))button(actions,'Cancel task',()=>control('cancel'));
            if(task.schedule_minutes&&state.run.status==='completed')button(actions,'Approve repeat every '+task.schedule_minutes+' minutes',async()=>{const result=await send('/schedule',{approved:true});stateText.textContent='Scheduled every '+result.minutes+' minutes. Sakura must remain running.';});
            button(actions,'Open Agent mode',()=>document.getElementById('agent-mode-toggle')?.click());
            if(state.observation?.reply)button(actions,'Read result aloud',()=>window.sakuraAgentSpeak?.(state.observation.reply));
            const closed=(state.run.steps||[]).findLast(s=>s.tool?.startsWith('local_app.')&&s.status==='completed')?.tool==='local_app.close';
            if(closed){lastSnapshot='';image.hidden=true;image.removeAttribute('src');observation.textContent='Task page closed. Inspect it again to obtain a fresh view.';}
            const view=!closed&&steps.findLast(s=>s.tool?.startsWith('local_app.')&&s.status==='completed'&&s.result?.snapshot);
            const nextControlsKey=JSON.stringify([view?.result?.snapshot,view?.result?.elements,state.pending?.id,!!state.planning]);
            const rebuildControls=nextControlsKey!==controlsKey;
            if(rebuildControls){controlsKey=nextControlsKey;controls.replaceChildren();}
            if(view){
                if(lastSnapshot!==view.result.snapshot){lastSnapshot=view.result.snapshot;image.src=endpoint+'/preview?snapshot='+encodeURIComponent(lastSnapshot);image.hidden=false;}
                if(rebuildControls)for(const item of view.result.elements||[]){
                    const row=document.createElement('div');row.style.cssText='display:flex;gap:6px;flex-wrap:wrap;margin:5px 0';
                    const secret=['password','file','hidden'].includes(String(item.type).toLowerCase());
                    const click=button(row,item.element+' · '+String(item.label||item.text||item.name||item.tag).slice(0,90),()=>propose('local_app.click',{snapshot:lastSnapshot,element:item.element}));click.disabled=secret||!!state.pending||state.planning;
                    if(['INPUT','TEXTAREA'].includes(item.tag)&&!secret){const input=document.createElement('input');input.maxLength=4000;input.placeholder='Text for this control';input.setAttribute('aria-label','Text for task control '+item.element);row.append(input);const fill=button(row,'Fill',()=>propose('local_app.fill',{snapshot:lastSnapshot,element:item.element,text:input.value}));fill.disabled=!!state.pending||state.planning;}
                    controls.append(row);
                }
                if(rebuildControls)for(const [label,dy] of [['Scroll / zoom in',-400],['Scroll / zoom out',400]]){const b=button(controls,label,()=>propose('local_app.scroll',{snapshot:lastSnapshot,dy}));b.disabled=!!state.pending||state.planning;}
            }
            if(!stopped)timer=setTimeout(refresh,state.planning?1200:4000);
        }catch(error){stateText.textContent=error.message;if(!stopped)timer=setTimeout(refresh,5000);}
    };
    image.onerror=()=>{image.hidden=true;};
    window.addEventListener('pagehide',()=>{stopped=true;clearTimeout(timer);},{once:true});
    timer=setTimeout(refresh,0);
    return {refresh,card};
}

export function installCompanionTaskList(parent,tasks){
    const list=document.createElement('div');parent.append(list);
    for(const task of tasks){
        const b=document.createElement('button');b.type='button';b.textContent=task.title+' · '+task.status;
        b.onclick=async()=>{
            b.disabled=true;
            try{const response=await fetch('/api/companion/agent-tasks/'+encodeURIComponent(task.id)+'/control',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({operation:'select'})});const result=await response.json();if(!response.ok)throw Error(result.error||'Could not select task');installCompanionTaskCard(parent,{id:task.id});}
            catch(error){const message=document.createElement('p');message.textContent=error.message;parent.append(message);}
            finally{b.disabled=false;}
        };list.append(b);
    }
}
