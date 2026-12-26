// Programmatic stage-item API used by the VTube Studio dialect (ItemList / ItemLoad / ItemMove /
// ItemPin / ItemSort / ItemAnimationControl). The UI keeps owning the item state; these methods
// only add, move, order and remove the same records, then save them like the editor does.

export function stageItemsApi(modelUrl){
    const snapshot=(item,stage)=>{
        const w=stage.viewer.container.clientWidth||1,h=stage.viewer.container.clientHeight||1;
        const rect=stage.rect(item);
        return{itemInstanceID:item.id,itemName:item.name,itemFile:item.name,
            kind:item.kind||'image',layer:item.layer,
            positionX:rect.x/w,positionY:rect.y/h,size:rect.width,
            rotation:item.angle||0,pinned:!!item.follow,locked:!!item.locked,
            onTop:item.layer==='above'};
    };
    return {
        apiList(){
            const stage=this;
            return (stage.items||[]).map(item=>snapshot(item,stage));
        },
        apiMove(id,args){
            const stage=this,item=stage.items.find(entry=>entry.id===id);
            if(!item)throw Error('Unknown itemInstanceID: '+id);
            const w=stage.viewer.container.clientWidth||1,h=stage.viewer.container.clientHeight||1;
            if(Number.isFinite(Number(args.positionX)))item.x=Math.max(-.5,Math.min(1.5,Number(args.positionX)));
            if(Number.isFinite(Number(args.positionY)))item.y=Math.max(-.5,Math.min(1.5,Number(args.positionY)));
            if(Number.isFinite(Number(args.size)))item.width=Math.max(.01,Math.min(3,Number(args.size)));
            if(Number.isFinite(Number(args.rotation)))item.angle=Math.max(-180,Math.min(180,Number(args.rotation)));
            if(args.layer==='above'||args.layer==='below')item.layer=args.layer;
            if(typeof args.pinned==='boolean')item.follow=args.pinned;
            if(typeof args.locked==='boolean')item.locked=args.locked;
            if(item.follow)stage.attach(item);
            else item.anchor=null;
            void stage.save(item);
            stage.sync();
            stage.viewer.container.dispatchEvent(new CustomEvent('sakura-item-changed',{detail:{id}}));
            return snapshot(item,stage);
        },
        apiSort(items){
            const stage=this,order=(items||[]).map(entry=>String(entry?.itemInstanceID||entry?.id||''));
            const byId=new Map(stage.items.map(item=>[item.id,item]));
            const sorted=[...order.map(id=>byId.get(id)).filter(Boolean),
                ...stage.items.filter(item=>!order.includes(item.id))];
            stage.items=sorted;
            for(const entry of items||[]){
                const item=byId.get(String(entry?.itemInstanceID||entry?.id||''));
                if(item&&(entry.onTop===true||entry.layer==='above'))item.layer='above';
                else if(item&&(entry.onTop===false||entry.layer==='below'))item.layer='below';
            }
            void Promise.all(sorted.map(item=>stage.save(item)));
            stage.sync();
            return{items:stage.items.map(item=>snapshot(item,stage))};
        },
        apiUnload(id){
            const stage=this,item=stage.items.find(entry=>entry.id===id);
            if(!item)throw Error('Unknown itemInstanceID: '+id);
            stage.items=stage.items.filter(entry=>entry!==item);
            stage.dispose(item);
            stage.selected=stage.items[0]||null;
            void stage.transaction('readwrite',store=>store.delete(item.id));
            stage.sync();
            stage.viewer.container.dispatchEvent(new CustomEvent('sakura-item-changed',{detail:{id,removed:true}}));
        },
        async apiLoad(args){
            const stage=this;
            const name=String(args.fileName||args.itemFile||args.name||'item');
            const layer=args.layer==='below'?'below':'above';
            const base={x:Number.isFinite(Number(args.positionX))?Number(args.positionX):.5,
                y:Number.isFinite(Number(args.positionY))?Number(args.positionY):.5,
                width:Number.isFinite(Number(args.size))?Math.max(.01,Math.min(3,Number(args.size))):.25,
                angle:Number.isFinite(Number(args.rotation))?Number(args.rotation):0,
                layer,follow:args.pinned===true,locked:args.locked===true};
            let data;
            const dataUrl=String(args.customDataBase64||args.dataUrl||'');
            const isLive2D=/\.model3\.json$/i.test(name)||/\.model3\.json$/i.test(String(args.itemFile||''));
            if(dataUrl.startsWith('data:image/')){
                const blob=await (await fetch(dataUrl)).blob();
                if(blob.size>20*1024**2)throw Error('Item image must be under 20 MB.');
                data={kind:'image',blob,name};
            }else if(isLive2D){
                const path=String(args.modelPath||name).replace(/^\/?models\//,'');
                data={kind:'live2d',url:modelUrl(path),name};
            }else{
                throw Error('Send a data:image/... item, or a Live2D .model3.json item. File paths are not read by the API.');
            }
            const item=await stage.add({...base,...data});
            return snapshot(item,stage);
        },
        apiAnimate(id,args){
            const stage=this,item=stage.items.find(entry=>entry.id===id);
            if(!item)throw Error('Unknown itemInstanceID: '+id);
            const avatar=item.avatar||item.app?.avatar;
            if(!avatar||!avatar.motion)throw Error('Only Live2D items can play an animation.');
            if(args.play===false){avatar.internalModel?.motionManager?.stopAllMotions?.(true);return{playing:false};}
            const groups=Object.keys(avatar.internalModel?.settings?.motions||{});
            const group=String(args.motionGroup||args.animationName||groups[0]||'');
            if(!group||!groups.includes(group))throw Error('Unknown animation. This item has: '+(groups.join(', ')||'none'));
            avatar.motion(group,void 0,args.loop===false?2:3);
            return{playing:true,motionGroup:group};
        }
    };
}
