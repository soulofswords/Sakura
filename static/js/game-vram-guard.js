// Emergency desktop safeguard. Normal cloud fallback remains independent.
export class GameVramGuard{
 constructor({warn,close,now=()=>performance.now()}){this.warn=warn;this.close=close;this.now=now;this.reset();}
 reset(){this.since=null;this.last=null;this.deadline=null;this.cancelled=false;this.adapter=null;this.warn?.(null);}
 cancel(){this.cancelled=true;this.deadline=null;this.warn?.(null);}
 async sample(game,{enabled=true,rendererName=''}={}){
  const now=this.now();
  if(!enabled||!game?.detected){this.reset();return;}
  const measured=(Array.isArray(game.gpus)?game.gpus:[]).filter(g=>g&&['vram_total_bytes','vram_used_bytes','vram_percent'].every(k=>typeof g[k]==='number'&&Number.isFinite(g[k]))&&g.vram_total_bytes>0&&g.vram_used_bytes>=0&&g.vram_used_bytes<=g.vram_total_bytes&&g.vram_percent>=0&&g.vram_percent<=100&&typeof g.name==='string');
  const normalize=value=>String(value).toLowerCase().replace(/[^a-z0-9]/g,'');
  const matches=rendererName?measured.filter(g=>normalize(rendererName).includes(normalize(g.name))):[];
  const gpu=rendererName?(matches.length===1?matches[0]:null):(measured.length===1?measured[0]:null);
  const critical=gpu&&gpu.vram_percent>=97&&gpu.vram_total_bytes-gpu.vram_used_bytes<256*1024**2;
  if(!critical){this.reset();return;}
  if(this.last!==null&&(now-this.last>6000||this.adapter!==gpu.name)){this.reset();}
  this.last=now;this.adapter=gpu.name;
  if(this.cancelled)return;
  if(this.since===null)this.since=now;
  if(now-this.since<8000)return;
  this.deadline??=now+10000;
  this.warn({seconds:Math.max(0,Math.ceil((this.deadline-now)/1000)),freeMB:Math.round((gpu.vram_total_bytes-gpu.vram_used_bytes)/1024**2),name:gpu.name});
  if(now>=this.deadline){this.cancelled=true;try{const result=await this.close(gpu.name);if(!result?.ok)this.warn({error:result?.error||'Could not close Sakura. Close it manually to release VRAM.'});}catch{this.warn({error:'Could not close Sakura. Close it manually to release VRAM.'});}}
 }
}

export function installGameVramGuard(getSettings,renderer){
 let box;
 const guard=new GameVramGuard({
  warn:data=>{
   if(!data){box?.remove();box=null;return;}
   if(!box){box=document.createElement('section');box.setAttribute('role','alert');box.style.cssText='position:fixed;bottom:80px;left:12px;right:12px;z-index:10000;max-width:500px;margin:auto;padding:16px;background:#341e23;color:#fff;border:2px solid #ff9caa;border-radius:14px';const text=document.createElement('p'),cancel=document.createElement('button');cancel.type='button';cancel.textContent='Keep Sakura open this time';cancel.onclick=()=>guard.cancel();box.append(text,cancel);document.body.append(box);}
   box.firstChild.textContent=data.error||`Only ${data.freeMB} MB VRAM remains. Sakura will close in ${data.seconds}s to free memory for your game. Running tasks may stop. Your saved settings are kept.`;
  },
  close:name=>window.pywebview?.api?.quit_for_vram_pressure?.(name)
 });
 const toggle=document.getElementById('game-vram-auto-close');
 if(toggle){toggle.checked=getSettings()?.game_vram_auto_close_enabled!==false;toggle.onchange=async()=>{const desired=toggle.checked;toggle.disabled=true;try{const r=await fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({game_vram_auto_close_enabled:desired})});if(!r.ok)throw Error('Could not save the VRAM safeguard.');getSettings().game_vram_auto_close_enabled=desired;if(!desired)guard.reset();}catch(error){toggle.checked=!desired;guard.warn({error:error.message});}finally{toggle.disabled=false;}};}
 guard.check=game=>{let name='';try{const gl=renderer()?.getContext(),ext=gl?.getExtension('WEBGL_debug_renderer_info');if(ext)name=gl.getParameter(ext.UNMASKED_RENDERER_WEBGL)||'';}catch{}return guard.sample(game,{enabled:getSettings()?.game_vram_auto_close_enabled!==false,rendererName:name});};
 window.addEventListener('pagehide',()=>guard.reset(),{once:true});return guard;
}
