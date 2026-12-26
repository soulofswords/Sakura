import * as THREE from 'three';
import Live2DViewer from './live2d-viewer.js?v=blink12';
import {PmxStage} from './pmx-stage.js?v=scenery1028';
import {stageItemsApi} from './stage-items-api.js?v=vtsapi1';

const modelUrl=path=>'/models/'+path.split('/').map(encodeURIComponent).join('/');
export function installStageItems(viewer){
    if(viewer.stageItems)return viewer.stageItems;
    viewer.pmxStage=new PmxStage(viewer);
    return viewer.stageItems=new StageItems(viewer);
}
class StageItems {
    constructor(viewer){
        this.viewer=viewer;this.items=[];this.selected=null;this.drag=null;this.closed=false;
        this.throwEnabled=localStorage.getItem('sakura_stage_item_throw')!=='false';
        this.canvases=['below','above'].map((side,i)=>{const c=document.createElement('canvas');c.dataset.stageItems=side;c.style.cssText=`position:absolute;inset:0;width:100%;height:100%;pointer-events:none;z-index:${i?3:0}`;viewer.container.append(c);return c;});
        // A transparent renderer sits between the two item layers.
        viewer.renderer.domElement.style.position='relative';viewer.renderer.domElement.style.zIndex='1';
        this.db=new Promise((resolve,reject)=>{const r=indexedDB.open('sakura-stage-items',1);r.onupgradeneeded=()=>r.result.createObjectStore('items',{keyPath:'id'});r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(r.error);});
        this.card=document.createElement('section');this.card.className='studio-card';this.card.id='stage-items-card';
        this.card.innerHTML=`<h3>Stage items</h3><button type="button" id="stage-add-item" aria-expanded="false">Add item</button><div id="stage-item-import" hidden><label>Transparent image<input id="stage-item-image" type="file" accept="image/png,image/webp,image/jpeg"></label><label>Live2D asset folder<input id="stage-item-folder" type="file" webkitdirectory multiple></label><label>Or use an imported Live2D asset<select id="stage-item-library"></select></label><button type="button" id="stage-item-use-live2d">Add selected Live2D asset</button></div><label for="stage-item-list">Items</label><select id="stage-item-list"></select><div id="stage-item-controls" hidden><label>Layer<select id="stage-item-layer"><option value="above">Above model</option><option value="below">Below model</option></select></label><label>Size<input id="stage-item-size" type="range" min="3" max="150" value="25"></label><label>Rotation<input id="stage-item-angle" type="range" min="-180" max="180" value="0"></label><label><input type="checkbox" id="stage-item-follow" style="width:auto"> Attach to model movement and size</label><label><input type="checkbox" id="stage-item-locked" style="width:auto"> Lock item position</label><label><input type="checkbox" id="stage-item-throw" style="width:auto" checked> Throw items (physics)</label><button type="button" id="stage-item-up">Move up</button><button type="button" id="stage-item-down">Move down</button><label>Animation<select id="stage-item-motion"></select></label><button type="button" id="stage-item-play">Play</button><button type="button" id="stage-item-stop">Stop</button><button type="button" id="stage-item-remove">Remove item</button></div><p id="stage-item-status" role="status">Add an image or complete Live2D asset. Drag the item to position it. Items are saved on this PC and included in Spout and Virtual Camera.</p>`;
        this.$=id=>this.card.querySelector('#'+id);
        this.$('stage-add-item').onclick=()=>{const p=this.$('stage-item-import');p.hidden=!p.hidden;this.$('stage-add-item').setAttribute('aria-expanded',String(!p.hidden));if(!p.hidden)void this.library();};
        this.$('stage-item-image').onchange=async e=>{try{const f=e.target.files[0];if(!f)return;if(!['image/png','image/webp','image/jpeg'].includes(f.type)||f.size>20*1024**2)throw Error('Choose a PNG, WebP or JPEG under 20 MB.');await this.add({kind:'image',blob:f,name:f.name});}catch(e){this.notice(e.message);}finally{e.target.value='';}};
        this.$('stage-item-folder').onchange=e=>void this.importFolder(e.target);
        this.$('stage-item-use-live2d').onclick=async()=>{try{const select=this.$('stage-item-library');if(!select.value)throw Error('Choose an imported Live2D asset first.');await this.add({kind:'live2d',url:modelUrl(select.value),name:select.selectedOptions[0].textContent});}catch(e){this.notice(e.message);}};
        this.$('stage-item-list').onchange=e=>{this.selected=this.items.find(i=>i.id===e.target.value);this.sync();};
        for(const [id,key]of [['stage-item-layer','layer'],['stage-item-size','width'],['stage-item-angle','angle'],['stage-item-locked','locked']])this.$(id).oninput=()=>{const i=this.selected;if(!i)return;const input=this.$(id);if(i.follow){const current=this.rect(i);i.x=current.x;i.y=current.y;i.width=current.width;}i[key]=key==='locked'?input.checked:key==='width'?Number(input.value)/100:key==='angle'?Number(input.value):input.value;if(i.follow)this.attach(i);void this.save(i);this.syncLock();};
        this.$('stage-item-follow').onchange=e=>{const i=this.selected;if(!i)return;const current=this.rect(i);i.x=current.x;i.y=current.y;i.width=current.width;i.follow=e.target.checked;this.attach(i);void this.save(i);};
        const pinLabel=document.createElement('label');pinLabel.textContent='Pin to Live2D ArtMesh';
        this.pinSelect=document.createElement('select');this.pinSelect.add(new Option('Whole model',''));
        this.pinSelect.setAttribute('aria-label','Pin item to a Live2D ArtMesh');
        pinLabel.append(this.pinSelect);this.$('stage-item-controls').append(pinLabel);
        this.pinSelect.onfocus=()=>this.syncPins();
        this.pinSelect.onchange=()=>{
            const item=this.selected;if(!item)return;
            const current=this.rect(item);item.x=current.x;item.y=current.y;item.width=current.width;
            item.pinMesh=this.pinSelect.value;item.pinModel=this.viewer.lastModelUrl||'';
            item.follow=!!item.pinMesh||item.follow;this.attach(item);void this.save(item);this.sync();
        };
        this.$('stage-item-remove').onclick=()=>void this.remove();
        this.$('stage-item-up').onclick=()=>this.reorder(-1);
        this.$('stage-item-down').onclick=()=>this.reorder(1);
        this.$('stage-item-play').onclick=()=>{const i=this.selected;if(!i)return;try{this.apiAnimate(i.id,{motionGroup:this.$('stage-item-motion').value,loop:true});this.notice('Playing an animation on “'+i.name+'”.');}catch(e){this.notice(e.message);}};
        this.$('stage-item-stop').onclick=()=>{const i=this.selected;if(!i)return;try{this.apiAnimate(i.id,{play:false});this.notice('Stopped the item animation.');}catch(e){this.notice(e.message);}};
        const mount=()=>{
            const destination=document.body.classList.contains('tracking-only')?document.querySelector('[data-studio-content="background"]'):document.querySelector('[data-companion-content="background"]');
            if(destination&&this.card.parentNode!==destination)destination.append(this.card);
            const big=document.getElementById('studio-model-lock');
            if(big&&!this.lock){this.lock=document.createElement('button');this.lock.type='button';this.lock.id='studio-item-lock';this.lock.className='studio-dock-button';this.lock.innerHTML=big.innerHTML;this.lock.style.cssText='width:34px;height:34px;flex-basis:34px;padding:8px;margin:-7px auto 0;--dock-tint:#fff0b8;--dock-ink:#9c7a16';this.lock.onclick=()=>{if(this.selected){this.selected.locked=!this.selected.locked;this.$('stage-item-locked').checked=this.selected.locked;void this.save(this.selected);this.syncLock();}};big.after(this.lock);this.syncLock();}
        };
        this.observer=new MutationObserver(mount);this.observer.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['class']});mount();
        const throwToggle=this.$('stage-item-throw');
        if(throwToggle){throwToggle.checked=this.throwEnabled;throwToggle.onchange=()=>{this.throwEnabled=throwToggle.checked;try{localStorage.setItem('sakura_stage_item_throw',String(this.throwEnabled));}catch(_){}};}
        const container=viewer.container;
        container.addEventListener('pointerdown',e=>{if(e.button!==0)return;const hit=this.hit(e.clientX,e.clientY);if(!hit)return;this.selected=hit;this.sync();e.stopImmediatePropagation();e.preventDefault();if(!hit.locked){hit.vx=0;hit.vy=0;const r=container.getBoundingClientRect();this.drag={id:e.pointerId,x:e.clientX,y:e.clientY,r,lastX:e.clientX,lastY:e.clientY,lastT:performance.now(),vx:0,vy:0};container.setPointerCapture(e.pointerId);}},true);
        container.addEventListener('pointermove',e=>{if(this.drag?.id===e.pointerId){const i=this.selected,r=this.rect(i);i.x=r.x+(e.clientX-this.drag.x)/this.drag.r.width;i.y=r.y+(e.clientY-this.drag.y)/this.drag.r.height;i.width=r.width;if(i.follow)this.attach(i);const now=performance.now(),dt=Math.max(.001,(now-this.drag.lastT)/1000);this.drag.vx=(e.clientX-this.drag.lastX)/this.drag.r.width/dt;this.drag.vy=(e.clientY-this.drag.lastY)/this.drag.r.height/dt;this.drag.lastX=e.clientX;this.drag.lastY=e.clientY;this.drag.lastT=now;this.drag.x=e.clientX;this.drag.y=e.clientY;e.stopImmediatePropagation();e.preventDefault();}else{const hit=this.hit(e.clientX,e.clientY);if(hit){e.target.style.cursor=hit.locked?'default':'grab';e.stopImmediatePropagation();}}},true);
        for(const type of ['pointerup','pointercancel','lostpointercapture'])container.addEventListener(type,e=>{if(this.drag?.id===e.pointerId){const item=this.selected,drag=this.drag;this.drag=null;if(item&&this.throwEnabled&&type==='pointerup'){item.vx=Math.max(-3,Math.min(3,drag.vx||0));item.vy=Math.max(-3,Math.min(3,drag.vy||0));setTimeout(()=>{if(item)void this.save(item);},1600);}void this.save(item);}},true);
        const original=viewer.captureSpoutFrame.bind(viewer);viewer.captureSpoutFrame=size=>this.composite(original(size));
        this.ready=this.restore();this.previous=performance.now();this.draw();
        window.addEventListener('pagehide',()=>{this.closed=true;cancelAnimationFrame(this.raf);this.observer.disconnect();for(const i of this.items)this.dispose(i);this.db.then(db=>db.close());},{once:true});
    }
    notice(text){this.$('stage-item-status').textContent=text;}
    async transaction(mode,operation){const db=await this.db;return new Promise((resolve,reject)=>{const tx=db.transaction('items',mode),request=operation(tx.objectStore('items'));tx.oncomplete=()=>resolve(request?.result);tx.onerror=()=>reject(tx.error);});}
    async save(i){if(!i)return;try{const {image,app,avatar,...record}=i;await this.transaction('readwrite',s=>s.put(record));}catch(e){this.notice('Item could not be saved: '+e.message);}}
    async restore(){try{const records=await this.transaction('readonly',s=>s.getAll());for(const record of records.slice(0,8)){try{this.items.push(await this.load(record));}catch(e){this.notice(record.name+': '+e.message);}}this.selected=this.items[0]||null;this.sync();}catch(e){this.notice('Saved items unavailable: '+e.message);}}
    async load(i){
        if(i.kind==='image'){const url=URL.createObjectURL(i.blob);try{i.image=await new Promise((resolve,reject)=>{const img=new Image();img.onload=()=>resolve(img);img.onerror=()=>reject(Error('Image cannot be read.'));img.src=url;});if(i.image.naturalWidth>8192||i.image.naturalHeight>8192)throw Error('Image dimensions must be at most 8192 px.');}finally{URL.revokeObjectURL(url);}}
        else{const runtime=await Live2DViewer.createStageItem(i.url);Object.assign(i,runtime);}
        return i;
    }
    async add(data){if(this.items.length>=8)throw Error('Use at most eight stage items.');this.notice('Loading item…');const i=await this.load({id:crypto.randomUUID(),x:.5,y:.5,width:.25,angle:0,layer:'above',locked:false,follow:false,...data});this.items.push(i);this.selected=i;await this.save(i);this.sync();this.notice('Item added. Drag it, set its layer, or attach it to the model.');return i;}
    async library(){try{const r=await fetch('/api/models');if(!r.ok)throw Error('Could not read Live2D library.');const data=await r.json(),select=this.$('stage-item-library');select.replaceChildren(new Option('Choose Live2D asset',''));for(const m of data.live2d_models||[])if(m.path)select.add(new Option(m.name||m.path,m.path));}catch(e){this.notice(e.message);}}
    async importFolder(input){input.disabled=true;try{const files=[...input.files];if(!files.length)return;if(!files.some(f=>/\.model3\.json$/i.test(f.name)))throw Error('Choose a complete Live2D folder with its model3.json, moc3 and textures.');const form=new FormData();form.append('model_format','live2d');for(const f of files)form.append('files',f,f.webkitRelativePath||f.name);this.notice('Importing Live2D asset…');const r=await fetch('/api/models/import',{method:'POST',body:form}),result=await r.json();if(!r.ok)throw Error(result.error||'Import failed.');const path=result.models?.find(p=>/\.model3\.json$/i.test(p));if(!path)throw Error('No renderable Live2D asset was imported.');await this.add({kind:'live2d',url:modelUrl(path),name:files[0].webkitRelativePath.split('/')[0]||'Live2D asset'});await this.library();}catch(e){this.notice(e.message);}finally{input.disabled=false;input.value='';}}
    frame(){const v=this.viewer,w=v.container.clientWidth||1,h=v.container.clientHeight||1;if(v.live2d?.avatar)return{x:v.live2d.avatar.x/w,y:v.live2d.avatar.y/h,scale:v.live2d.avatar.scale.x};if(v.model){v.model.updateMatrixWorld(true);v.camera.updateMatrixWorld(true);if(this.root!==v.model){this.root=v.model;this.center=new THREE.Box3().setFromObject(v.model).getCenter(new THREE.Vector3());}const p=this.center.clone().project(v.camera);return{x:(p.x+1)/2,y:(1-p.y)/2,scale:v.camera.zoom/Math.max(.01,v.camera.position.distanceTo(this.center))};}return{x:.5,y:.5,scale:1};}
    pinFrame(item){
        const frame=this.frame(),live=this.viewer.live2d;
        if(!item.pinMesh||!live?.avatar||item.pinModel!==(this.viewer.lastModelUrl||''))return frame;
        const internal=live.avatar.internalModel;
        const ids=Array.from(internal.coreModel?._model?.drawables?.ids||[]).map(String);
        const index=ids.indexOf(item.pinMesh);if(index<0)return frame;
        const vertices=internal.getDrawableVertices?.(index);if(!vertices?.length)return frame;
        let x=0,y=0;for(let n=0;n<vertices.length;n+=2){x+=vertices[n];y+=vertices[n+1];}
        const point=live.avatar.toGlobal({x:x/(vertices.length/2),y:y/(vertices.length/2)});
        return{...frame,x:point.x/(this.viewer.container.clientWidth||1),y:point.y/(this.viewer.container.clientHeight||1)};
    }
    syncPins(){
        const core=this.viewer.live2d?.avatar?.internalModel?.coreModel;
        this.pinSelect.replaceChildren(new Option('Whole model',''));
        for(const id of Array.from(core?._model?.drawables?.ids||[]))this.pinSelect.add(new Option(String(id),String(id)));
        this.pinSelect.disabled=!this.selected||!core;
        this.pinSelect.value=this.selected?.pinMesh||'';
    }
    attach(i){const f=this.pinFrame(i);i.anchor={x:(i.x-f.x)/f.scale,y:(i.y-f.y)/f.scale,width:i.width/f.scale};}
    rect(i){if(!i.follow||!i.anchor||!this.viewer.model&&!this.viewer.live2d)return{x:i.x,y:i.y,width:i.width};const f=this.pinFrame(i);return{x:f.x+i.anchor.x*f.scale,y:f.y+i.anchor.y*f.scale,width:i.anchor.width*f.scale};}
    dimensions(i,w,h){const r=this.rect(i),source=i.image||i.app?.view;return{x:r.x*w,y:r.y*h,width:r.width*w,height:r.width*w*(source.height||source.naturalHeight)/(source.width||source.naturalWidth),source};}
    hit(x,y){if(this.hidden)return null;const r=this.viewer.container.getBoundingClientRect();x-=r.left;y-=r.top;for(const i of [...this.items].sort((a,b)=>(a.layer==='above')-(b.layer==='above')).reverse()){if(i.layer==='below'&&(this.viewer.live2d?.hitTestPoint?.(x+r.left,y+r.top)||!this.viewer.live2d&&this.viewer._hitModelAt?.(x+r.left,y+r.top)))continue;const d=this.dimensions(i,r.width,r.height),angle=-i.angle*Math.PI/180,dx=x-d.x,dy=y-d.y,u=(dx*Math.cos(angle)-dy*Math.sin(angle))/d.width+.5,v=(dx*Math.sin(angle)+dy*Math.cos(angle))/d.height+.5;if(u<0||u>1||v<0||v>1)continue;try{this.pickCanvas||=document.createElement('canvas');this.pickCanvas.width=this.pickCanvas.height=1;const c=this.pickCanvas.getContext('2d',{willReadFrequently:true});c.drawImage(d.source,u*d.source.width,v*d.source.height,1,1,0,0,1,1);if(c.getImageData(0,0,1,1).data[3]>20)return i;}catch(_){return i;}}return null;}
    sync(){const list=this.$('stage-item-list');list.replaceChildren(new Option('Select an item',''));for(const i of this.items)list.add(new Option(i.name,i.id));list.value=this.selected?.id||'';this.$('stage-item-controls').hidden=!this.selected;if(this.selected){const i=this.selected;this.$('stage-item-layer').value=i.layer;this.$('stage-item-size').value=this.rect(i).width*100;this.$('stage-item-angle').value=i.angle;this.$('stage-item-follow').checked=i.follow;this.$('stage-item-locked').checked=i.locked;const groups=i.avatar?.internalModel?.settings?.motions?Object.keys(i.avatar.internalModel.settings.motions):[];this.$('stage-item-motion').replaceChildren(...groups.map(g=>new Option(g,g)));for(const id of ['stage-item-motion','stage-item-play','stage-item-stop'])this.$(id).disabled=!groups.length;}this.syncLock();}
    syncLock(){if(!this.lock)return;this.lock.disabled=!this.selected;this.lock.setAttribute('aria-pressed',String(!!this.selected?.locked));const label=this.selected?(this.selected.locked?'Unlock selected item':'Lock selected item'):'Select an item to lock';this.lock.setAttribute('aria-label',label);this.lock.title=label;this.lock.dataset.label=label;}
    dispose(i){i.app?.destroy(true,{children:true,texture:true,baseTexture:true});}
    async remove(){const i=this.selected;if(!i)return;this.items=this.items.filter(item=>item!==i);this.dispose(i);this.selected=this.items[0]||null;await this.transaction('readwrite',s=>s.delete(i.id));this.sync();}
    reorder(delta){const i=this.selected;if(!i)return;const index=this.items.indexOf(i),target=index+delta;if(target<0||target>=this.items.length)return;const order=[...this.items];[order[index],order[target]]=[order[target],order[index]];this.apiSort(order.map(item=>({itemInstanceID:item.id})));this.notice('Moved “'+i.name+'” '+(delta<0?'up':'down')+' in the item order.');}
    paint(context,side,w,h){if(this.hidden)return;for(const i of this.items.filter(i=>i.layer===side)){const d=this.dimensions(i,w,h);context.save();context.translate(d.x,d.y);context.rotate(i.angle*Math.PI/180);context.drawImage(d.source,-d.width/2,-d.height/2,d.width,d.height);context.restore();}}
    draw(){if(this.closed)return;if(this.hidden){if(this.hadItems){for(const c of this.canvases)c.getContext('2d').clearRect(0,0,c.width,c.height);this.hadItems=false;}this.raf=requestAnimationFrame(()=>this.draw());return;}const now=performance.now(),dt=Math.min(.05,(now-this.previous)/1000);this.previous=now;if(window.sakuraNativeHidden||!this.items.length){if(this.hadItems){for(const c of this.canvases)c.getContext('2d').clearRect(0,0,c.width,c.height);this.hadItems=false;}this.raf=requestAnimationFrame(()=>this.draw());return;}this.hadItems=true;const w=this.viewer.container.clientWidth||1,h=this.viewer.container.clientHeight||1,ratio=Math.min(devicePixelRatio||1,2);
        for(const i of this.items){if(!i.vx&&!i.vy)continue;const gravity=1.8,friction=0.985,bounce=0.55;i.vy+=gravity*dt;i.x+=i.vx*dt;i.y+=i.vy*dt;i.vx*=friction;i.vy*=friction;if(i.x<0){i.x=0;i.vx=Math.abs(i.vx)*bounce;}if(i.x>1){i.x=1;i.vx=-Math.abs(i.vx)*bounce;}if(i.y<0){i.y=0;i.vy=Math.abs(i.vy)*bounce;}if(i.y>1){i.y=1;i.vy=-Math.abs(i.vy)*bounce;}if(Math.abs(i.vx)<.01&&Math.abs(i.vy)<.01&&i.y>=.999){i.vx=0;i.vy=0;}}for(const i of this.items)if(i.app){i.avatar.update(dt*1000);i.app.renderer.render(i.app.stage);}for(let n=0;n<2;n++){const c=this.canvases[n],width=Math.round(w*ratio),height=Math.round(h*ratio);if(c.width!==width||c.height!==height){c.width=width;c.height=height;}const context=c.getContext('2d');context.clearRect(0,0,width,height);this.paint(context,n?'above':'below',width,height);}this.raf=requestAnimationFrame(()=>this.draw());}
    composite(frame){if(this.hidden||!frame||!this.items.length)return frame;const {width:w,height:h}=frame;this.exportCanvas||=document.createElement('canvas');this.modelCanvas||=document.createElement('canvas');for(const c of [this.exportCanvas,this.modelCanvas]){if(c.width!==w||c.height!==h){c.width=w;c.height=h;}}const context=this.exportCanvas.getContext('2d',{willReadFrequently:true});context.clearRect(0,0,w,h);this.paint(context,'below',w,h);this.modelCanvas.getContext('2d').putImageData(new ImageData(new Uint8ClampedArray(frame.pixels),w,h),0,0);context.drawImage(this.modelCanvas,0,0);this.paint(context,'above',w,h);return{...frame,pixels:new Uint8Array(context.getImageData(0,0,w,h).data)};}
}

// VTube Studio item requests are answered by these methods on the same class.
Object.assign(StageItems.prototype,stageItemsApi(modelUrl));
