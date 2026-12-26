// VTS-style local capture: screenshots and WebM recordings of exactly the
// canvas the window shows. This reuses the compositor's retained frames
// (both renderers run with preserveDrawingBuffer), so it never adds a second
// GPU readback loop beside Spout or the virtual camera.
export function captureCanvas(getViewer){
    const v=getViewer();
    if(!v)return null;
    return v.live2d?v.live2d.app.view:v.renderer.domElement;
}

// Shared by the on-screen button and the plugin API bridge.
export async function takeScreenshot(getViewer){
    const view=captureCanvas(getViewer);
    if(!view)throw Error('Load a character before taking a screenshot.');
    const blob=await new Promise((ok,no)=>view.toBlob(b=>b&&b.size?ok(b):no(Error('The canvas produced an empty image.')),'image/png'));
    const response=await fetch('/api/media/save',{method:'POST',headers:{'Content-Type':'image/png'},body:blob});
    const data=await response.json().catch(()=>({}));
    if(!response.ok)throw Error(data.error||'The file could not be saved.');
    return data;
}

export function installRecordingControls(getViewer) {
    const shot=document.getElementById('snapshot-btn'),record=document.getElementById('record-btn'),
        reveal=document.getElementById('reveal-media-btn'),status=document.getElementById('recording-status'),
        quality=document.getElementById('record-bitrate');
    let recorder=null,stream=null,chunks=[],startedAt=0,timer=null,lastFolder='recordings';
    async function save(blob,type){
        status.textContent='Saving…';
        const response=await fetch('/api/media/save',{method:'POST',headers:{'Content-Type':type},body:blob});
        const data=await response.json().catch(()=>({}));
        if(!response.ok)throw Error(data.error||'The file could not be saved.');
        lastFolder=data.folder||lastFolder;
        status.textContent=`Saved ${Math.max(1,Math.round(data.bytes/104857.6)/10)} MB to ${data.saved}`;
    }
    shot.onclick=async()=>{
        if(!captureCanvas(getViewer)){status.textContent='Load a character before taking a screenshot.';return;}
        shot.disabled=true;
        try{
            const data=await takeScreenshot(getViewer);
            lastFolder=data.folder||lastFolder;
            status.textContent=`Saved ${Math.max(1,Math.round(data.bytes/104857.6)/10)} MB to ${data.saved}`;
        }catch(error){status.textContent=error.message;}
        finally{shot.disabled=false;}
    };
    const stopTimer=()=>{clearInterval(timer);timer=null;};
    const reset=()=>{stopTimer();recorder=null;stream?.getTracks().forEach(track=>track.stop());stream=null;record.textContent='Record video';};
    record.onclick=()=>{
        if(recorder){record.disabled=true;try{recorder.stop();}finally{record.disabled=false;}return;}
        const view=captureCanvas(getViewer);
        if(!view){status.textContent='Load a character before recording.';return;}
        if(!window.MediaRecorder||!view.captureStream){status.textContent='This app cannot record video.';return;}
        const mimeType=['video/webm;codecs=vp9','video/webm;codecs=vp8'].find(type=>MediaRecorder.isTypeSupported(type));
        if(!mimeType){status.textContent='This app cannot record WebM video.';return;}
        stream=view.captureStream(30);
        chunks=[];
        recorder=new MediaRecorder(stream,{mimeType,videoBitsPerSecond:Number(quality?.value||8000000)});
        recorder.ondataavailable=event=>{if(event.data.size)chunks.push(event.data);};
        recorder.onerror=()=>{reset();status.textContent='Recording stopped by an encoder error; nothing was saved.';};
        recorder.onstop=async()=>{
            const blob=new Blob(chunks,{type:mimeType});
            reset();
            try{await save(blob,'video/webm');}catch(error){status.textContent=error.message;}
        };
        recorder.start(1000);
        startedAt=Date.now();
        record.textContent='Stop recording';
        timer=setInterval(()=>{
            const seconds=Math.floor((Date.now()-startedAt)/1000);
            record.textContent=`Stop recording · ${Math.floor(seconds/60)}:${String(seconds%60).padStart(2,'0')}`;
        },500);
    };
    reveal.onclick=async()=>{
        try{
            if(!window.pywebview?.api?.open_media_folder){status.textContent='Open Sakura on the desktop to browse saved files.';return;}
            await window.pywebview.api.open_media_folder(lastFolder);
        }catch(error){status.textContent=error.message;}
    };
    window.addEventListener('pagehide',()=>{if(recorder){try{recorder.stop();}catch(_){}}});
}
