// Channel point redemptions arrive from the backend EventSub listener;
// this only surfaces them as a stage banner and status line.
export function installTwitchPoints(onReward) {
    const toggle=document.getElementById('points-enabled'),status=document.getElementById('points-status'),banner=document.getElementById('points-banner');
    if(!toggle||!status||!banner)return;
    let timer=null,hideTimer=null,generation=0;
    function show(event){
        banner.textContent=`★ ${event.user} redeemed ${event.reward}`;
        banner.hidden=false;
        clearTimeout(hideTimer);
        hideTimer=setTimeout(()=>{banner.hidden=true;},6000);
        try{onReward?.(event);}catch(_){}
    }
    async function poll(g){
        if(g!==generation)return;
        try{
            const response=await fetch('/api/points/status');
            const data=await response.json();
            if(g!==generation)return;
            if(!response.ok)throw Error(data.error||'Points status failed.');
            status.textContent=data.status;
            for(const event of data.events||[])show(event);
        }catch(error){
            if(g!==generation)return;
            clearInterval(timer);timer=null;toggle.checked=false;
            status.textContent=error.message;
        }
    }
    toggle.onchange=async()=>{
        toggle.disabled=true;
        try{
            if(toggle.checked){
                const response=await fetch('/api/points/configure',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled:true})});
                const data=await response.json();if(!response.ok)throw Error(data.error||'Points could not start.');
                status.textContent='Connecting to Twitch points…';
                generation++;poll(generation);timer=setInterval(()=>poll(generation),2500);
            }else{
                generation++;clearInterval(timer);timer=null;banner.hidden=true;
                await fetch('/api/points/configure',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled:false})});
                status.textContent='Disconnected';
            }
        }catch(error){toggle.checked=false;status.textContent=error.message;}
        finally{toggle.disabled=false;}
    };
    window.addEventListener('pagehide',()=>{
        generation++;clearInterval(timer);
        if(toggle.checked)navigator.sendBeacon('/api/points/configure',new Blob([JSON.stringify({enabled:false})],{type:'application/json'}));
    });
}
