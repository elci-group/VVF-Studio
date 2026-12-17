"use strict";
const $=id=>document.getElementById(id);
const token=document.querySelector('meta[name="studio-session"]').content;
const scene=$('scene');
let collection,state,view,tick=0,assetId=null,choice=null,track=1,playing=false,
    pending=false,notice="",browserRun=0,browserJob="",lastPreview="",previewURL=null,exportName="Master-N0.vvf";
const fetchJSON=async(path,options={})=>{
  const res=await fetch(path,options);
  const json=await res.json();
  if(!res.ok)throw Error(json.error||("HTTP "+res.status));
  return json;
};
const post=(path,value)=>fetchJSON(path,{method:"POST",headers:{"X-Studio-Token":token,"Content-Type":"application/json"},body:JSON.stringify(value)});
const nodeText=(id,text)=>{const e=$(id);if(e)e.textContent=text;};
const tell=(s)=>{notice=s;nodeText("notice",s);$('alert').textContent=s;};
const label=(id)=>state.assets.find(a=>a.id===id)?.label||"Offline source";
const idempotency=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");
const sourceStates=new Map();
let sourcePaint=0,lastSourceKey="",sourceURL=null,sourceProxyAsset=null,sourceProxyPoll=0,sourceProxyRequest=false;
const sourceProxyFor=a=>a&&state.source_proxy?.asset===a.id?state.source_proxy:null;
const sourceProxySelected=a=>sourceProxyAsset===a?.id&&sourceProxyFor(a)?.status==="ready";
let movie=null, movieRevision=null, previewPoll=0;
function sourceState(){
 if(!assetId)return null;
 if(!sourceStates.has(assetId))sourceStates.set(assetId,{tick:0,in:null,out:null});
 return sourceStates.get(assetId);
}
function baseLength(){return state.graph.clips.reduce((n,c)=>n+c.out-c.in,0);}
const pageNames={library:"Library",edit:"Edit",deliver:"Deliver",operations:"Operations"};
function ratio(){return state.format?state.format[3]/state.format[2]:24;}
function clock(n){
  const base=Math.ceil(ratio());
  const sec=Math.floor(n/base), ff=n%base;
  return [Math.floor(sec/3600),Math.floor(sec/60)%60,sec%60,ff].map(x=>String(x).padStart(2,"0")).join(":");
}
function ranges(){
  let where=0;
  const bases=state.graph.clips.map((a,i)=>{const b={...a,track:0,at:where,index:i,group:"base"};where+=a.out-a.in;return b;});
  return bases.concat((state.graph.layers||[]).map((c,i)=>({...c,index:i,group:"layer"})));
}
const selected=()=>ranges().find(a=>a.group===choice?.group&&a.index===choice?.index);
function clamp(v){return Math.max(0,Math.min(state.frames,v));}
function guardedInt(v){if(!/^\d{1,9}$/.test(String(v)))throw Error("Enter a non-negative frame number.");return Number(v);}
function select(c, seek=true){choice=c?{group:c.group,index:c.index}:null;if(c&&seek)tick=clamp(c.at);}
function selectAt(n){
  const list=ranges().filter(c=>n>=c.at&&n<c.at+c.out-c.in).sort((a,b)=>b.track-a.track);
  select(list[0],false);
}
async function refresh(){
 const s=await fetchJSON("/state");
 if(state&&state.revision!==s.revision){choice=null;pause();previewPoll++;}
 state=s; tick=clamp(tick);
 if(!state.assets.some(x=>x.id===assetId))assetId=state.assets[0]?.id||null;
 if(choice&&!selected())choice=null;
}
function resize(){
 if(!collection)return;
 const scale=Math.min(1.18,Math.max(.76,innerWidth/collection.width));
 scene.style.width=collection.width+"px";
 scene.style.height=collection.height+"px";
 scene.style.zoom=scale;
 $('viewport').style.minHeight=collection.height*scale+"px";
}
window.addEventListener("resize",resize);
function build(){
  window.StudioA1Waveform?.detach();
  lastPreview=""; lastSourceKey=""; sourcePaint++;
  if(sourceURL){URL.revokeObjectURL(sourceURL);sourceURL=null;}
  cancelTimelineScrub?.();
  scene.replaceChildren(); scene.setAttribute("aria-label",pageNames[view]+" workspace");
  for(const n of collection.nodes[view]){
    const e=document.createElement(n.kind==="button"?"button":n.kind==="input"?"input":"div");
    e.id=n.id;e.className="node "+n.kind;
    Object.assign(e.style,{left:n.x+"px",top:n.y+"px",width:n.w+"px",height:n.h+"px",fontSize:n.size+"px"});
    if(n.stroke)e.style.border="1px solid "+n.stroke;
    if(n.label)e.setAttribute("aria-label",n.label);
    if(n.hint)e.title=n.hint;
    if(n.kind==="button"){
      e.type="button";e.textContent=n.text;e.style.backgroundColor=n.fill||"#22384c";
      if(n.fill==="#54e2c0"||n.fill==="#54E2C0")e.style.color="#071b1d";
      if(n.id.startsWith("nav_")&&n.id.slice(4)===view)e.setAttribute("aria-current","page");
      if(n.id==="keyboard_help"||n.id==="slip_edit"||n.id==="slide_edit")e.setAttribute("aria-haspopup","dialog");
      if(n.id==="timeline_markers"){
        e.setAttribute("aria-haspopup","dialog");
        e.hidden=!state.timeline_markers;
      }
      if(n.id==="snap_toggle"){
        e.setAttribute("aria-label","Snap to edit points");
        e.title="Snap to nearby edit points while scrubbing. Hold Shift to bypass.";
      }
      e.addEventListener("click",()=>act(n.action));
    }else if(n.kind==="input"){
      e.style.backgroundColor=n.fill||"#101c28";
      e.placeholder=n.text;
      if(n.id==="seek_value"){
        e.inputMode="numeric";
        e.addEventListener("keydown",event=>{if(event.key==="Enter"){event.preventDefault();$("seek").click();}});
      }
      if(n.id==="source_seek_value"){
        e.inputMode="numeric";
        e.addEventListener("keydown",event=>{if(event.key==="Enter"){event.preventDefault();$("source_seek").click();}});
      }
      if(n.id==="export_path"){
        e.value=exportName;
        e.addEventListener("input",()=>{exportName=e.value;});
      }
    }else{
      if(n.text){
        e.textContent=n.text;e.classList.add("label");e.style.color=n.ink||n.fill||"#dce7f2";
        if(n.align==="middle"||n.align==="center")e.style.justifyContent="center";
        if(n.align==="end")e.style.justifyContent="flex-end";
      }else if(n.fill)e.style.backgroundColor=n.fill;
    }
    if(view==="edit"&&(n.id==="source_monitor_surface"||n.id==="monitor_surface")){
      const source=n.id==="source_monitor_surface";
      e.tabIndex=0;
      e.setAttribute("role","group");
      e.setAttribute("aria-label",source?"Source monitor":"Program monitor");
      e.setAttribute("aria-keyshortcuts",keyboardLabels(source?"source":"program"));
    }
    if(n.id==="destination_detail")e.setAttribute("aria-live","polite");
    if(n.id==="roll_back"||n.id==="roll_forward")e.setAttribute("aria-describedby","roll_detail");
    if(n.id==="patch_layer")e.setAttribute("aria-describedby","patch_scope");
    if(n.id==="insert_range"||n.id==="overwrite_range"){
      e.setAttribute("aria-describedby","destination_detail "+(n.id==="insert_range"?"insert_effect":"overwrite_effect")+" edit_drag_hint");
      e.setAttribute("aria-label",n.text);
      e.classList.add("edit-drag-action");
      const title=document.createElement("span"),hint=document.createElement("small");
      title.textContent=n.text;hint.textContent="Click or drag to ruler";
      e.replaceChildren(title,hint);
      setupEditDrag(e,n.id);
    }
    scene.append(e);
  }
  for(const id of ["project_name","revision","notice","asset_name","asset_info","clip_info","track_info",
                   "playhead","duration","source_playhead","source_range","export_status","export_receipt","audit_status","audit_details"]){
    $(id)?.classList.add("label");
  }
  resize(); draw();
}
function drawAssets(){
 const box=$("asset_list");if(!box)return;
 box.classList.add("asset-list");
 const key=JSON.stringify([assetId,state.assets]);
 if(key===box.dataset.assetKey)return;
 box.dataset.assetKey=key;
 box.replaceChildren();
 if(!state.assets.length){const p=document.createElement("div");p.className="asset-empty";p.textContent="No media imported. Choose a local source to start.";box.append(p);}
 for(const a of state.assets){
   const b=document.createElement("button"),name=document.createElement("strong"),meta=document.createElement("small");
   b.title=a.label;name.textContent=a.label;
   meta.textContent=(a.representation==="RGBV"&&/\.(mp4|m4v|mov|mkv|webm)$/i.test(a.label)?"NORMALIZED RGBV":a.representation)+" · "+a.video.width+" × "+a.video.height+" · "+a.video.count+" frames";
   b.className="asset-item";b.setAttribute("type","button");b.setAttribute("aria-pressed",a.id===assetId);
   b.append(name,meta);b.onclick=()=>{assetId=a.id;draw();box.querySelector('[aria-pressed="true"]')?.focus();};
   box.append(b);
 }
}
let timelineFocusKey=null;
const clipFocusKey=c=>c.group+"-"+c.index;
function clipName(c){
 return label(c.asset)+" · V"+(c.track+1)+" · timeline frames "+c.at+"–"+(c.at+c.out-c.in-1)+
   " · source frames "+c.in+"–"+(c.out-1)+" (inclusive)";
}
function setTimelineFocus(host,button){
 if(!button)return;
 // Keep exactly one clip in the regular Tab sequence.
 for(const current of host.querySelectorAll("button[data-clip-row][tabindex='0']"))
   if(current!==button)current.tabIndex=-1;
 button.tabIndex=0;
 timelineFocusKey=button.dataset.trackFocus;
}
function browseTimelineClips(event,host,button){
 if(event.defaultPrevented||event.isComposing||event.altKey||event.ctrlKey||event.metaKey||event.shiftKey)return;
 const action=keyboardBinding("timeline",keyChord(event));
 if(!action)return;
 event.preventDefault();
 const all=[...host.querySelectorAll("button[data-clip-row]")];
 const row=Number(button.dataset.clipRow);
 const start=b=>Number(b.dataset.clipStart);
 const byStart=(a,b)=>start(a)-start(b);
 let next;
 if(["clip_focus_left","clip_focus_right","clip_focus_first","clip_focus_last"].includes(action)){
   const lane=all.filter(b=>Number(b.dataset.clipRow)===row).sort(byStart);
   const i=lane.indexOf(button);
   next=action==="clip_focus_first"?lane[0]:action==="clip_focus_last"?lane.at(-1):lane[i+(action==="clip_focus_left"?-1:1)];
 }else{
   const rows=[...new Set(all.map(b=>Number(b.dataset.clipRow)))].sort((a,b)=>b-a);
   const target=rows[rows.indexOf(row)+(action==="clip_focus_up"?-1:1)];
   const when=start(button);
   const distance=b=>Math.max(0,start(b)-when,when-Number(b.dataset.clipLast));
   next=all.filter(b=>Number(b.dataset.clipRow)===target)
      .sort((a,b)=>distance(a)-distance(b)||byStart(a,b))[0];
 }
 if(next&&next!==button)next.focus();
}
const SNAP_PIXELS=10;
let timelineSnap=true,cancelTimelineScrub=null;
function nearestBoundary(boundaries,raw,pxPerFrame){
 if(!boundaries.length||!(pxPerFrame>0))return null;
 let lo=0,hi=boundaries.length;
 while(lo<hi){const m=(lo+hi)>>1;if(boundaries[m]<raw)lo=m+1;else hi=m;}
 const earlier=boundaries[lo-1],later=boundaries[lo];
 const frame=later===undefined||(earlier!==undefined&&raw-earlier<=later-raw+1e-9)?earlier:later;
 return Math.abs(raw-frame)*pxPerFrame<=SNAP_PIXELS+1e-9?frame:null;
}
function timelineBoundaries(clips,limit){
 return [...new Set([0,limit,...clips.flatMap(c=>[c.at,c.at+c.out-c.in])])]
   .filter(frame=>frame<=limit).sort((a,b)=>a-b);
}
function timelineTarget(lane,total,boundaries,x,bypass){
 const box=lane.getBoundingClientRect();
 const raw=Math.max(0,Math.min(state.frames,(x-box.left)/Math.max(1,box.width)*total));
 const snap=timelineSnap&&!bypass?nearestBoundary(boundaries,raw,box.width/total):null;
 return {frame:snap??Math.floor(raw),snapped:snap!==null,box};
}
function timelineGuide(host){
 const guide=document.createElement("div");
 guide.className="timeline-snap-guide";
 guide.setAttribute("aria-hidden","true");
 guide.append(document.createElement("span"));
 host.append(guide);
 return guide;
}
function paintTimelineGuide(host,total,guide,{frame,snapped,box},text){
 const area=host.getBoundingClientRect(),scale=area.width/Math.max(1,host.offsetWidth);
 guide.dataset.frame=frame;guide.dataset.snapped=snapped;
 guide.style.left=((box.left-area.left+frame/total*box.width)/scale-host.clientLeft+host.scrollLeft)+"px";
 guide.style.top=host.scrollTop+"px";
 guide.style.height=host.clientHeight+"px";
 guide.firstChild.textContent=text;
 guide.dataset.edge=frame/total>.82?"right":"left";
}
function setupTimelineScrub(lane,host,total,boundaries){
 let drag=null;
 const result=(x,bypass)=>timelineTarget(lane,total,boundaries,x,bypass);
 function preview(x,bypass){
   if(!drag)return;
   drag.x=x;
   const target=result(x,bypass);
   paintTimelineGuide(host,total,drag.guide,target,(target.snapped?"Snap · frame ":"Frame ")+target.frame);
 }
 function clear(){
   if(!drag)return;
   drag.events.abort();
   drag.guide.remove();
   drag=null;
   if(cancelTimelineScrub===clear)cancelTimelineScrub=null;
 }
 lane.addEventListener("pointerdown",event=>{
   if(cancelTimelineScrub||pending||!state.frames||!event.isPrimary||event.button!==0||event.target.closest("button"))return;
   event.preventDefault();
   pause();
   const guide=timelineGuide(host);
   const events=new AbortController();
   drag={id:event.pointerId,revision:state.revision,guide,events,x:event.clientX};
   cancelTimelineScrub=clear;
   try{lane.setPointerCapture(event.pointerId);}catch{clear();return;}
   preview(event.clientX,event.shiftKey);
   const shift=e=>{if(drag&&e.key==="Shift")preview(drag.x,e.shiftKey);};
   document.addEventListener("keydown",shift,{signal:events.signal});
   document.addEventListener("keyup",shift,{signal:events.signal});
   window.addEventListener("blur",clear,{signal:events.signal});
 });
 lane.addEventListener("pointermove",event=>{
   if(drag?.id===event.pointerId)preview(event.clientX,event.shiftKey);
 });
 lane.addEventListener("pointerup",event=>{
   if(drag?.id!==event.pointerId)return;
   const final=result(event.clientX,event.shiftKey), revision=drag.revision;
   clear();
   if(!lane.isConnected||pending||state.revision!==revision)return;
   tick=final.frame;
   selectAt(tick);
   tell("Program position "+tick+" · "+clock(tick)+(final.snapped?" · snapped to edit point":""));
   draw();
 });
 for(const type of ["pointercancel","lostpointercapture"])
   lane.addEventListener(type,event=>{if(drag?.id===event.pointerId)clear();});
}
function setupEditDrag(button,id){
 const name=id==="insert_range"?"Insert":"Overwrite";
 let draft=null, blockClick=false;
 function hit(x,y,bypass){
   if(!draft||!draft.lane.isConnected)return null;
   const box=draft.lane.getBoundingClientRect();
   if(x<box.left||x>box.right||y<box.top||y>box.bottom)return null;
   const snap=timelineTarget(draft.lane,draft.total,draft.boundaries,x,bypass);
   return {...snap,valid:snap.frame<=draft.end};
 }
 function preview(x,y,bypass){
   const target=hit(x,y,bypass);
   if(!target){draft.guide?.remove();draft.guide=null;restoreEditImpact();return;}
   if(!draft.guide)draft.guide=timelineGuide(draft.host);
   // Pointer previews shouldn't flood the accessibility live region.
   $("destination_detail")?.setAttribute("aria-live","off");
   paintEditImpact(editPlan({id:draft.source.asset},
     {in:draft.source.in,out:draft.source.out-1},target.frame));
   draft.guide.dataset.editMode=name.toLowerCase();
   draft.guide.dataset.valid=target.valid;
   const text=target.valid?(name+" · "+(target.snapped?"snap · ":"")+"frame "+target.frame):"Outside V1";
   paintTimelineGuide(draft.host,draft.total,draft.guide,target,text);
 }
 function clear(){
   if(!draft)return;
   if(draft.moved){blockClick=true;restoreEditImpact();}
   draft.events.abort();
   draft.guide?.remove();
   draft=null;
   if(cancelTimelineScrub===clear)cancelTimelineScrub=null;
 }
 button.addEventListener("pointerdown",event=>{
   if(cancelTimelineScrub||pending||button.disabled||!event.isPrimary||event.button!==0)return;
   blockClick=false;
   const source=editPlan(state.assets.find(a=>a.id===assetId),sourceState()).source;
   const host=$("timeline_surface"),lane=host?.querySelector(".ruler .track-stage");
   if(!source||!lane||!state.frames)return;
   const events=new AbortController(),end=baseLength();
   draft={source:{...source},revision:state.revision,host,lane,total:Math.max(1,state.frames),end,events,
     boundaries:timelineBoundaries(ranges(),end),id:event.pointerId,x0:event.clientX,y0:event.clientY,moved:false};
   cancelTimelineScrub=clear;
   try{button.setPointerCapture(event.pointerId);}catch{clear();return;}
   const Keys=e=>{
     if(!draft?.moved)return;
     if(e.key==="Escape"){e.preventDefault();clear();return;}
     if(e.key==="Shift")preview(draft.x,draft.y,e.shiftKey);
   };
   document.addEventListener("keydown",Keys,{signal:events.signal});
   document.addEventListener("keyup",Keys,{signal:events.signal});
   window.addEventListener("blur",clear,{signal:events.signal});
 });
 button.addEventListener("pointermove",e=>{
   if(draft?.id!==e.pointerId)return;
   if(!draft.moved&&Math.hypot(e.clientX-draft.x0,e.clientY-draft.y0)<8)return;
   draft.moved=true;draft.x=e.clientX;draft.y=e.clientY;
   preview(e.clientX,e.clientY,e.shiftKey);
 });
 button.addEventListener("pointerup",e=>{
   if(draft?.id!==e.pointerId)return;
   const frozen=draft, target=draft.moved?hit(e.clientX,e.clientY,e.shiftKey):null;
   clear();
   if(target?.valid&&button.isConnected&&!pending)
     void act(id,{drag:true,revision:frozen.revision,source:frozen.source,at:target.frame});
 });
 for(const type of ["pointercancel","lostpointercapture"])
   button.addEventListener(type,event=>{if(draft?.id===event.pointerId)clear();});
 button.addEventListener("click",event=>{
   if(blockClick&&event.detail!==0){blockClick=false;event.preventDefault();event.stopImmediatePropagation();}
 },true);
}
function drawTimeline(){
 const host=$("timeline_surface");if(!host)return;
 host.classList.add("timeline");host.setAttribute("aria-label","Picture and linked audio timeline");
 host.setAttribute("role","group");
 host.tabIndex=-1;
 const clips=ranges(), total=Math.max(1,state.frames), scroll=host.scrollTop;
 const boundaries=timelineBoundaries(clips,state.frames);
 const key=JSON.stringify([state.revision,tick,choice,track,total]);
 if(host.dataset.trackKey===key)return;
 host.dataset.trackKey=key;
 const oldFocus=host.contains(document.activeElement)?document.activeElement.dataset.trackFocus:null;
 const oldClip=oldFocus&&document.activeElement.dataset.clipRow!==undefined;
 cancelTimelineScrub?.();
 host.replaceChildren();
 const h=(tag,klass,label)=>{const a=document.createElement(tag);a.className=klass;if(label)a.textContent=label;return a;};
 function line(row,isRuler=false){
   const bar=h("div",isRuler?"track ruler":"track");
   const name=h(isRuler||!row?"div":"button","track-name",isRuler?"FRAME":"V"+(row+1));
   if(!isRuler&&row>0){
     name.type="button";name.setAttribute("aria-pressed",track===row);
     name.dataset.trackFocus="track-"+row;
     name.onclick=()=>{track=row;draw();};
   }
   const lane=h("div","track-stage");
   setupTimelineScrub(lane,host,total,boundaries);
   if(isRuler&&state.frames){
     const marks=Math.min(5,total);
     for(let i=0;i<marks;i++){
       const t=Math.floor(i*total/marks),tag=h("span","ticklabel",String(t).padStart(3,"0"));
       tag.style.left=100*t/total+"%";lane.append(tag);
     }
   }
   for(const c of isRuler?[]:clips.filter(q=>q.track===row)){
     const b=h("button","clip"+(row?" layer":""),label(c.asset));
     b.type="button";b.style.left=100*c.at/total+"%";b.style.width=100*(c.out-c.in)/total+"%";
     const name=clipName(c);
     b.setAttribute("aria-label",name);
     b.setAttribute("aria-describedby","timeline_keyboard_hint");
     b.setAttribute("aria-keyshortcuts",keyboardLabels("timeline")+" Enter Space");
     b.setAttribute("aria-pressed",choice?.group===c.group&&choice?.index===c.index);
     b.dataset.trackFocus=clipFocusKey(c);
     b.dataset.clipRow=c.track;
     b.dataset.clipStart=c.at;
     b.dataset.clipLast=c.at+c.out-c.in-1;
     b.tabIndex=-1;
     b.title=name;
     b.onfocus=()=>setTimelineFocus(host,b);
     b.onkeydown=event=>browseTimelineClips(event,host,b);
     b.onclick=event=>{event.stopPropagation();pause();setTimelineFocus(host,b);select(c);tell("Selected "+name);draw();};
     lane.append(b);
   }
   if(state.frames){const p=h("div","play-line");p.style.left=100*tick/total+"%";lane.append(p);}
   bar.append(name,lane);host.append(bar);
 }
 line(0,true);
 for(const row of [...new Set([0,track,...clips.map(c=>c.track)])].sort((a,b)=>b-a))line(row);
 const audioRow=h("div","track audio-row");
 const audioName=h("div","track-name","A1");
 audioName.title="Audio follows the base picture track. Upper video tracks do not replace it.";
 const audioLane=h("div","track-stage");
 for(const c of clips.filter(q=>q.track===0)){
   const asset=state.assets.find(a=>a.id===c.asset);
   const block=h("span","audio-block"+(asset?.audio?"":" silent"),asset?.audio?"Linked PCM":"Silence");
   block.style.left=100*c.at/total+"%";block.style.width=100*(c.out-c.in)/total+"%";
   block.title=label(c.asset)+(asset?.audio?" · linked source audio":" · no source audio");
   audioLane.append(block);
 }
 audioRow.append(audioName,audioLane);host.append(audioRow);
 window.StudioA1Waveform?.mount(audioRow,state,tick,token);
 host.scrollTop=scroll;
 const buttons=[...host.querySelectorAll("button")];
 const clipButtons=buttons.filter(b=>b.dataset.clipRow!==undefined);
 const entry=clipButtons.find(b=>b.dataset.trackFocus===timelineFocusKey)
   ||clipButtons.find(b=>b.getAttribute("aria-pressed")==="true")
   ||clipButtons.find(b=>b.dataset.clipRow==="0")||clipButtons[0];
 setTimelineFocus(host,entry);
 if(oldFocus){
   const restore=buttons.find(b=>b.dataset.trackFocus===oldFocus)||(oldClip?(entry||host):null);
   restore?.focus({preventScroll:true});
 }
}
async function requestMonitor(){
 const m=$("monitor_surface");
 if(!m)return;
 m.classList.add("monitor");m.setAttribute("aria-label","Program monitor");
 if(movie&&movieRevision===state.revision&&movie.parentNode===m)return;
 const revision=state.revision,frame=tick,tag=revision+":"+frame;
 if(tag===lastPreview)return;
 lastPreview=tag;
 const run=++browserRun;
 const isCurrent=()=>run===browserRun&&$("monitor_surface")===m&&
    state.revision===revision&&tick===frame;
 // Once the requested position changes, superseded pixels are not Program output.
 if(previewURL){URL.revokeObjectURL(previewURL);previewURL=null;}
 if(!state.frames||frame===state.frames){
   m.replaceChildren();m.removeAttribute("aria-busy");
   const blank=document.createElement("span");blank.textContent=state.frames?"End of sequence":"Append media to see the program frame.";m.append(blank);return;
 }
 const loading=document.createElement("span");
 loading.className="frame-loading";
 loading.textContent="Reading frame "+frame+"…";
 m.replaceChildren(loading);
 m.setAttribute("aria-busy","true");
 try{
   const r=await fetch("/frame?revision="+revision+"&tick="+frame);
   if(!r.ok)throw Error((await r.json()).error);
   const blob=await r.blob();
   if(!isCurrent())return;
   const next=URL.createObjectURL(blob),im=document.createElement("img");
   im.alt="Program frame "+frame;
   im.dataset.previewRevision=revision;im.dataset.previewFrame=frame;
   im.src=next;
   try{await im.decode();}catch(e){URL.revokeObjectURL(next);throw e;}
   if(!isCurrent()){URL.revokeObjectURL(next);return;}
   m.replaceChildren(im);
   previewURL=next;
 }catch(e){
   if(!isCurrent())return;
   if(playing)pause();
   const blank=document.createElement("span");blank.setAttribute("role","status");blank.textContent=e.message;
   m.replaceChildren(blank);
   // A failed attempt is not a displayed frame. Let an explicit reseek retry it.
   lastPreview="";
 }finally{
   if(isCurrent())m.removeAttribute("aria-busy");
 }
}
async function renderSource(a,ss){
 const m=$("source_monitor_surface");
 if(!m)return;
 m.classList.add("monitor");m.setAttribute("aria-label","Source monitor");
 const useProxy=sourceProxySelected(a);
 const key=a?.id+":"+ss?.tick+":"+(useProxy?"proxy":"original");
 if(key===lastSourceKey)return;
 lastSourceKey=key;
 const generation=++sourcePaint;
 const stale=()=>generation!==sourcePaint||$("source_monitor_surface")!==m;
 const label=document.createElement("span");
 label.textContent=a?(useProxy?"Reading source proxy frame ":"Reading source frame ")+ss.tick+"…":"Select a source in Media.";
 m.replaceChildren(label);
 if(!a)return;
 m.setAttribute("aria-busy","true");
 try{
   let response;
   for(let attempts=0;attempts<5;attempts++){
     if(stale())return;
     const route=useProxy?"/source-proxy-frame":"/source-frame";
     response=await fetch(route+"?asset="+encodeURIComponent(a.id)+"&tick="+ss.tick,
       useProxy?{headers:{"X-Studio-Token":token}}:{});
     if(response.status!==409)break;
     await new Promise(resolve=>setTimeout(resolve,90));
   }
   if(!response.ok)throw Error((await response.json()).error);
   const blob=await response.blob();
   if(stale())return;
   const url=URL.createObjectURL(blob),img=document.createElement("img");
   img.alt=(useProxy?"Source proxy frame ":"Source frame ")+ss.tick;img.src=url;
   try{await img.decode();}catch(err){URL.revokeObjectURL(url);throw err;}
   if(stale()){URL.revokeObjectURL(url);return;}
   if(sourceURL)URL.revokeObjectURL(sourceURL);
   sourceURL=url;m.replaceChildren(img);
   if(useProxy){
     const badge=document.createElement("span");
     const info=sourceProxyFor(a);
     badge.textContent="SOURCE PROXY · "+info.width+"×"+info.height+" · preview only";
     badge.style.cssText="position:absolute;bottom:6px;left:8px;z-index:1;background:#fbd879;color:#241e0d;padding:3px 6px;font-size:12px;font-weight:700;pointer-events:none";
     m.append(badge);
   }
 }catch(e){
   if(stale())return;
   if(!useProxy){label.textContent=e.message;return;}
   sourceProxyAsset=null;
   label.textContent="Source proxy unavailable. Returning to original…";
   try{await refresh();}catch{}
   if(stale())return;
   tell("Source proxy unavailable; original selected.");draw();
 }
 finally{if(!stale())m.removeAttribute("aria-busy");}
}
async function watchSourceProxy(asset,watch){
 for(let attempt=0;attempt<360;attempt++){
   if(view!=="edit"||watch!==sourceProxyPoll)return;
   await new Promise(resolve=>setTimeout(resolve,500));
   try{
     const fresh=await fetchJSON("/state");
     if(view!=="edit"||watch!==sourceProxyPoll)return;
     const proxy=fresh.source_proxy;
     if(proxy?.asset===asset&&["running","cancelling"].includes(proxy.status))continue;
     await refresh();
     if(view!=="edit"||watch!==sourceProxyPoll)return;
     if(asset===assetId)tell(proxy?.status==="ready"?"Source proxy ready. Original still active.":
       proxy?.status==="cancelled"?"Source proxy cancelled. Original still active.":proxy?.error||"Source proxy unavailable.");
     draw();return;
   }catch(e){if(watch===sourceProxyPoll&&asset===assetId)tell(e.message);return;}
 }
}
async function toggleSourceProxy(){
 const a=state.assets.find(x=>x.id===assetId);
 if(!a)return;
 const info=sourceProxyFor(a);
 if(sourceProxySelected(a)){
   sourceProxyAsset=null;
   tell("Original source active.");
 }else if(info?.status==="ready"){
   sourceProxyAsset=a.id;
   tell("Source proxy active for viewing only.");
 }else if(info?.status==="running"&&info.can_cancel){
   const next=await post("/source-proxy-cancel",{asset:a.id,build:info.build});
   if(view!=="edit")return;
   state.source_proxy=next;
   if(a.id===assetId)tell("Cancelling source proxy. Original remains active.");
   void watchSourceProxy(a.id,++sourceProxyPoll);
 }else{
   const next=await post("/source-proxy",{asset:a.id});
   if(view!=="edit")return;
   state.source_proxy=next;
   if(a.id===assetId)tell("Source proxy queued. Original remains active.");
   if(next.status==="running")void watchSourceProxy(a.id,++sourceProxyPoll);
 }
 draw();
}
function receiptLine(r){
 if(!r)return "";
 if(r.format==="MP4"){
   const delta=Number(r.verification?.sync_end_delta_ms||0);
   return "H.264 picture + AAC audio · end timing Δ "+delta.toFixed(2)+" ms · lossy";
 }
 if(r.format==="VVF+PCM ZIP")return "Verified N0 picture · exact edited PCM · member hashes checked";
 return r.verification||"Verified local output";
}
function editPlan(a,ss,at=tick){
 const length=baseLength();
 if(!a||!ss||ss.in===null||ss.out===null||ss.in>ss.out)
   return {reason:"Mark Source In and Out to preview an edit."};
 if(at>length)return {reason:"Outside V1 · seek to V1 or its end."};
 const count=ss.out-ss.in+1, replaced=Math.min(count,length-at), extension=count-replaced;
 const layers=state.graph.layers||[];
 const shifted=layers.filter(c=>c.at>=at).length;
 const split=layers.filter(c=>c.at<at&&c.at+c.out-c.in>at).length;
 const span=n=>n===1?"1 frame":n+" frames";
 const ripple=[shifted?shifted+" shift":null,split?split+" split":null].filter(Boolean).join(" · ");
 return {
   source:{asset:a.id,in:ss.in,out:ss.out+1,at},
   destination:"V1 destination · "+(count===1?"frame "+at:"frames "+at+"–"+(at+count-1)+" inclusive"),
   insert:"Adds "+span(count)+" · V1 "+length+" → "+(length+count)+" · "+(ripple?"Upper clips: "+ripple:"Upper clips unaffected"),
   overwrite:[replaced?"Replaces "+span(replaced):null,extension?"extends "+span(extension):null].filter(Boolean).join(" + ")+" · Upper clips unchanged",
 };
}
function rollInfo(right){
 if(!right||right.group!=="base"||right.index===0||tick!==right.at)return null;
 const left=state.graph.clips[right.index-1];
 const frameCount=state.assets.find(a=>a.id===left.asset)?.video.count;
 if(!frameCount)return null;
 return {back:Math.min(left.out-left.in-1,right.in),
         forward:Math.min(frameCount-left.out,right.out-right.in-1),
         at:right.at,right:right.index};
}
function patchPlan(source){
 const name="V"+(track+1);
 if(!source)return {detail:name+" · mark Source In/Out"};
 const end=source.at+source.out-source.in;
 if(end>baseLength())return {detail:name+" · range must fit V1"};
 const lane=(state.graph.layers||[]).filter(c=>c.track===track).sort((a,b)=>a.at-b.at);
 let priorEnd=0,affected=0;
 for(const c of lane){
   if(c.at<priorEnd)return {detail:name+" · resolve overlaps first"};
   priorEnd=c.at+c.out-c.in;
   if(c.at<end&&priorEnd>source.at)affected++;
 }
 return {source:{...source,track},
   detail:name+" · frames "+source.at+"–"+(end-1)+"\n"+affected+" affected · A1 unchanged"};
}
function paintEditImpact(plan){
 const details={
   destination_detail:plan.destination||plan.reason,
   insert_effect:plan.insert||"Insert makes room on V1 and ripples upper video.",
   overwrite_effect:plan.overwrite||"Overwrite replaces V1 without moving upper video.",
 };
 for(const [id,value] of Object.entries(details))
   if($(id)?.textContent!==value)nodeText(id,value);
}
function restoreEditImpact(){
 $("destination_detail")?.setAttribute("aria-live","polite");
 paintEditImpact(editPlan(state.assets.find(a=>a.id===assetId),sourceState()));
}
let slipDraft=null;
function slipInfo(clip){
 if(!clip||clip.group!=="base")return null;
 const frames=state.assets.find(a=>a.id===clip.asset)?.video.count;
 if(!frames)return null;
 return {clip:clip.index,revision:state.revision,at:clip.at,start:clip.in,end:clip.out,
     minimum:-clip.in,maximum:frames-clip.out,label:label(clip.asset)};
}
function slideInfo(clip){
 if(!clip||clip.group!=="base"||clip.index===0||clip.index===state.graph.clips.length-1)return null;
 const left=state.graph.clips[clip.index-1],right=state.graph.clips[clip.index+1];
 const frameCount=state.assets.find(a=>a.id===left.asset)?.video.count;
 if(!frameCount)return null;
 return {clip:clip.index,revision:state.revision,at:clip.at,start:clip.in,end:clip.out,
     minimum:-Math.min(left.out-left.in-1,right.in),
     maximum:Math.min(frameCount-left.out,right.out-right.in-1),label:label(clip.asset)};
}
function buildTrimDialog(kind){
 const {width,height,nodes}=collection.trim_dialogs;
 const form=$("trim_form");
 form.replaceChildren();
 form.style.setProperty("--trim-width",width+"px");
 form.style.height=height+"px";
 const backdrop=nodes[kind].find(n=>n.id==="trim_panel");
 form.style.backgroundColor=backdrop.fill;
 for(const n of nodes[kind]){
   if(n===backdrop)continue;
   const tag=n.kind==="input"?"input":n.kind==="button"?"button":n.id==="slip_title"?"h1":"p";
   const e=document.createElement(tag);
   e.id=n.id;
   Object.assign(e.style,{left:n.x/width*100+"%",top:n.y+"px",width:n.w/width*100+"%",
      height:n.h+"px",fontSize:n.size+"px"});
   if(n.kind==="button"){
     e.type="submit";e.value=n.action;e.textContent=n.text;e.style.backgroundColor=n.fill;
     if(n.id==="slip_apply")e.className="primary";
   }else if(n.kind==="input"){
     e.inputMode="numeric";e.autocomplete="off";e.placeholder=n.text;
     e.setAttribute("aria-label",n.label);
     e.setAttribute("aria-describedby","slip_bounds slip_direction slip_result");
     e.addEventListener("input",drawSlip);
     e.addEventListener("keydown",event=>{
       if(event.key!=="Enter"||event.isComposing)return;
       event.preventDefault();
       if(!$("slip_apply").disabled)$("slip_apply").click();
     });
   }else{
     e.textContent=n.text;e.style.color=n.fill;
     if(n.id==="slip_result"){
       e.dataset.emptyText=n.text;e.setAttribute("aria-live","polite");
     }
   }
   form.append(e);
 }
}
function readSlipDelta(){
 const raw=$("slip_delta").value;
 return /^-?[0-9]{1,10}$/.test(raw)?Number(raw):0;
}
function drawSlip(){
 if(!slipDraft)return;
 const d=slipDraft, delta=readSlipDelta(), count=d.end-d.start, slide=d.kind==="slide";
 const allowed=delta!==0&&delta>=d.minimum&&delta<=d.maximum;
 $("slip_apply").disabled=!allowed;
 nodeText("slip_context",d.label+" · V1 timeline frames "+d.at+"–"+(d.at+count-1)+" inclusive");
 nodeText("slip_bounds","Available shift: "+d.minimum+" to "+d.maximum+" frames.");
 const time=slide?
   "V1 frames "+d.at+"–"+(d.at+count-1)+" → "+(d.at+delta)+"–"+(d.at+delta+count-1)+" inclusive":
   "Source "+d.start+"–"+(d.end-1)+" → "+(d.start+delta)+"–"+(d.end-1+delta)+" inclusive · "+count+" frames";
 nodeText("slip_result",allowed?time:$("slip_result").dataset.emptyText);
}
function draw(){
 const a=state.assets.find(x=>x.id===assetId), c=selected(), t=c?c.in+tick-c.at:-1;
 const layer=c?.group==="layer", inClip=!!c&&t>=c.in&&t<c.out, inside=inClip&&t>c.in;
 const ss=sourceState(), job=state.jobs.at(-1), sourceProxy=sourceProxyFor(a);
 if(sourceProxyAsset&&sourceProxyAsset!==a?.id)sourceProxyAsset=null;
 const marked=!!a&&ss.in!==null&&ss.out!==null&&ss.in<=ss.out;
 const range=ss ? "In "+(ss.in??"—")+" · Out "+(ss.out??"—")+(marked?" · "+(ss.out-ss.in+1)+" frames":"") : "No source range";
 const plan=editPlan(a,ss), canEdit=!!plan.source, roll=rollInfo(c), slip=slipInfo(c), slide=slideInfo(c);
 const patch=patchPlan(plan.source);
 const binding={
   project_name:state.project, revision:"REV "+String(state.revision).padStart(3,"0"),
   asset_audio_info:a?(a.audio?"Stereo PCM 48 kHz · follows V1":"Picture only · silence on V1"):"No source",
   monitor_mode:movie?"PROXY":"FRAME",
   snap_toggle:timelineSnap?"Snap on":"Snap off",
   preview_audio:"Audio follows V1 · upper tracks are picture only",
   preview_status:state.proxy?.status==="ready"?"Ready · playback proxy · "+state.proxy.prepare_seconds.toFixed(2)+" s to build":
      state.proxy?.status==="running"?"Building audible proxy…":state.proxy?.status==="failed"?state.proxy.error:"No proxy for this revision",
   asset_name:a?a.label:"No media selected",asset_info:a? a.representation+" / "+a.video.width+" × "+a.video.height+" / "+a.video.count+" F":"No source",
   clip_info:c?label(c.asset)+" · source "+c.in+"–"+c.out+" · "+(c.out-c.in)+" frames":"Select a timeline clip.",
   track_info:"TARGET V"+(track+1)+(c?" / SELECTED V"+(c.track+1):""),
   patch_layer:"Overwrite V"+(track+1),patch_scope:patch.detail,
   playhead:clock(tick),duration:state.frames+" frames",
   source_proxy_toggle:sourceProxySelected(a)?"Use original":sourceProxy?.status==="ready"?"Use proxy":
      sourceProxy?.status==="running"?(sourceProxy.can_cancel?"Cancel proxy":"Preparing…"):
      sourceProxy?.status==="cancelling"?"Cancelling…":sourceProxy?.status==="failed"?"Retry proxy":"Prepare proxy",
   source_proxy_status:sourceProxy?.status==="running"?"Preparing proxy · original active":
      sourceProxy?.status==="cancelling"?"Cancelling proxy · original active":
      sourceProxy?.status==="cancelled"?"Proxy cancelled · original active":
      sourceProxy?.status==="ready"?(sourceProxySelected(a)?"Proxy active · preview only":"Proxy ready · original active"):
      sourceProxy?.status==="failed"?"Proxy unavailable · original active":"",
   source_playhead:ss?"F "+String(ss.tick).padStart(5,"0"):"No source",source_range:range,
   roll_detail:roll?"V1 cut "+roll.at+" · Earlier "+roll.back+" / Later "+roll.forward+" frames":
     "Select the start of a V1 clip after the first.",
   notice:notice||"Local project · no cloud delivery",
   export_status:job?(job.revision!==state.revision?"EARLIER EXPORT · ":"")+job.status.toUpperCase()+"  /  REV "+job.revision:"READY TO QUEUE",
   export_receipt:job?.receipt?"SHA-256  "+job.receipt.output_sha256+"\n"+job.receipt.frames+" frames  ·  "+job.receipt.bytes.toLocaleString()+" bytes\n"+receiptLine(job.receipt):
     job?.error|| (job?"Checking reconstruction before publication.":"No verified output in this session."),
   audit_status:"Project readable  ·  "+state.assets.length+" assets  ·  "+state.frames+" frames",
   audit_details:state.recent.length?state.recent.join("\n"):"No operations in this session."
 };
 for(const [id,text] of Object.entries(binding))nodeText(id,text);
 paintEditImpact(plan);
 if(view==="edit")nodeText("clip_title",layer?"Selected layer":"Base clip");
 $("snap_toggle")?.setAttribute("aria-pressed",timelineSnap);
 $("source_proxy_toggle")?.setAttribute("aria-pressed",sourceProxySelected(a));
 const markerControl=$("timeline_markers");
 if(markerControl){
   markerControl.hidden=!state.timeline_markers;
   markerControl.disabled=pending||!state.timeline_markers;
   markerControl.textContent=state.timeline_markers?"Markers ("+(state.graph.markers?.length||0)+")":"Markers";
 }
 $("source_proxy_status")?.setAttribute("role","status");
 const receipt=$("export_receipt");
 if(receipt&&!$("download_export")){
   const completed=state.jobs.filter(x=>x.status==="verified").slice(-3).reverse();
   if(completed.length){
      const links=document.createElement("span");links.className="delivery-links";
      completed.forEach((row,n)=>{
        const link=document.createElement("a");
        link.href="/download?job="+encodeURIComponent(row.id);link.textContent="Download "+row.name;
        link.title="Verified export · revision "+row.revision;
        if(n===0)link.id="receipt_download";
        links.append(link);
      });
      receipt.replaceChildren(document.createTextNode(binding.export_receipt+"\n"),links);
   }
 }

 if($("seek_value")&&document.activeElement!==$("seek_value"))$("seek_value").value=String(tick);
 if($("source_seek_value")&&document.activeElement!==$("source_seek_value"))$("source_seek_value").value=ss?String(ss.tick):"";
 if($("play_toggle"))$("play_toggle").textContent=playing?"Pause":(state.proxy?.status==="ready"?"Play preview":"Step playback");
 if($("preview_timeline"))$("preview_timeline").textContent=state.proxy?.status==="ready"?(playing?"Pause audible preview":"Play with audio"):
       state.proxy?.status==="running"?"Building…":"Build audible preview";
 if($("ops_gbr_prepare"))$("ops_gbr_prepare").style.visibility=state.gbr_preview?.enabled?"visible":"hidden";
 const controls={asset_previous:state.assets.length>1,asset_next:state.assets.length>1,append:!!a,
   clip_previous:state.graph.clips.length>1,clip_next:state.graph.clips.length>1,previous:tick>0,next:state.frames>0&&tick<state.frames,
   source_previous:!!a&&ss.tick>0,source_next:!!a&&ss.tick<a.video.count-1,
   source_seek:!!a,source_proxy_toggle:!!a&&!sourceProxyRequest&&state.source_proxy?.status!=="cancelling"&&
      (state.source_proxy?.status!=="running"||sourceProxy?.can_cancel===true),source_mark_in:!!a,source_mark_out:!!a,source_clear_marks:!!ss&&(ss.in!==null||ss.out!==null),
   insert_range:canEdit,overwrite_range:canEdit,roll_back:(roll?.back||0)>0,roll_forward:(roll?.forward||0)>0,
   slip_edit:!!slip&&(slip.minimum<0||slip.maximum>0),
   slide_edit:!!slide&&(slide.minimum<0||slide.maximum>0),
   seek:state.frames>0,play_toggle:state.frames>0,split:inside&&!layer,trim_begin:inClip&&!layer,trim_end:inClip&&!layer,delete:!!c&&!layer,
   undo:state.undo,redo:state.redo,layer_next:ranges().some(c=>c.group==="layer"),place_layer:!!a,patch_layer:!!patch.source,
   move_layer:!!layer,split_layer:inside&&layer,delete_layer:!!layer,
   render:!!state.codec&&state.frames>0&&job?.status!=="running",
   export_master:!!state.codec&&state.frames>0&&job?.status!=="running",
   export_mp4:state.frames>0&&job?.status!=="running",
   preview_timeline:state.frames>0&&!state.proxy_running,
   ops_gbr_prepare:!!state.gbr_preview?.enabled&&state.frames>0,
   download_export:!!job&&job.status==="verified",import_local:!state.ingesting};
 for(const [id,enabled] of Object.entries(controls))if($(id))$(id).disabled=pending||!enabled;
 drawAssets();drawTimeline();void renderSource(a,ss);return requestMonitor();
}
function pause(){
 playing=false;
 if(movie){movie.pause();movie.removeAttribute("src");movie.load();movie=null;movieRevision=null;
    lastPreview="";browserRun++;}
}
async function audible(){
 if(movie&&movieRevision===state.revision){
   if(movie.paused){try{await movie.play();}catch(e){tell(e.message);}}
   else movie.pause();
   return;
 }
 const monitor=$("monitor_surface");
 if(!monitor||state.proxy?.status!=="ready")return;
 browserRun++;lastPreview="";
 const v=document.createElement("video");movie=v;movieRevision=state.revision;
 v.controls=true;v.playsInline=true;v.preload="auto";v.setAttribute("aria-label","Audible program preview proxy");
 v.addEventListener("loadedmetadata",()=>{if(movie===v&&tick>0&&tick<state.frames)v.currentTime=tick/ratio();});
 v.addEventListener("play",()=>{if(movie===v){playing=true;nodeText("play_toggle","Pause");nodeText("preview_timeline","Pause audible preview");}});
 v.addEventListener("pause",()=>{if(movie===v){playing=false;nodeText("play_toggle","Play preview");nodeText("preview_timeline","Play with audio");}});
 v.addEventListener("timeupdate",()=>{
    if(movie!==v)return;
    tick=clamp(Math.floor(v.currentTime*ratio()));nodeText("playhead",clock(tick));
    if($("seek_value")&&document.activeElement!==$("seek_value"))$("seek_value").value=String(tick);
    nodeText("destination_detail","V1 destination · frame "+tick);drawTimeline();
 });
 v.addEventListener("error",()=>{if(movie===v)tell("Browser could not play the proxy.");});
 v.src="/proxy-media?revision="+encodeURIComponent(state.revision);
 monitor.removeAttribute("aria-busy");monitor.replaceChildren(v);nodeText("monitor_mode","PROXY");
 try{await v.play();}catch(e){if(movie===v)tell("Preview loaded. Press Play on the video to enable sound.");}
}
async function watchPreview(revision,serial){
 while(view==="edit"&&serial===previewPoll&&state.revision===revision){
   await new Promise(r=>setTimeout(r,350));
   if(view!=="edit"||serial!==previewPoll)break;
   try{
     await refresh();draw();
     if(state.revision!==revision||state.proxy?.status!=="running"){
       if(state.revision===revision&&state.proxy?.status==="ready")tell("Audible preview ready. Press Play with audio.");
       else if(state.proxy?.status==="failed")tell(state.proxy.error);
       break;
     }
   }catch(e){tell(e.message);break;}
 }
}
async function play(){
 if(state.proxy?.status==="ready")return audible();
 if(playing){pause();draw();return;}
 if(tick>=state.frames-1)tick=0;
 playing=true;await draw();
 // Sequential preview: never promise real-time; no overlapping reconstruction.
 while(playing&&tick<state.frames-1&&view==="edit"){
   const start=performance.now();await new Promise(r=>setTimeout(r,Math.max(32,1000/ratio()-(performance.now()-start))));
   if(!playing||view!=="edit")break;
   tick++;await draw();
 }
 pause();draw();
}
async function act(id, payload){
 if(id.startsWith("nav_")){
   pause();browserRun++;sourceProxyPoll++;const next=id.slice(4);if(!collection.nodes[next])return;
   view=next;build();$("nav_"+view)?.focus({preventScroll:true});
   if(view==="edit")void refresh().then(()=>{
     if(view!=="edit")return;
     draw();if(state.proxy?.status==="running")void watchPreview(state.revision,++previewPoll);
     if(["running","cancelling"].includes(state.source_proxy?.status))
       void watchSourceProxy(state.source_proxy.asset,++sourceProxyPoll);
   }).catch(e=>tell(e.message));
   return;
 }
 if(id==="keyboard_help"){
   if(!$("keyboard_dialog").open)$("keyboard_dialog").showModal();
   return;
 }
 if(id==="timeline_markers"){
   if(!pending&&state.timeline_markers&&!$("marker_dialog").open){
     pause();draw();$("marker_label").value="";fillMarkerDialog();
     $("marker_dialog").showModal();
   }
   return;
 }
 if(id==="snap_toggle"){
   timelineSnap=!timelineSnap;
   nodeText("snap_toggle",timelineSnap?"Snap on":"Snap off");
   $("snap_toggle")?.setAttribute("aria-pressed",timelineSnap);
   tell(timelineSnap?"Timeline snapping on. Hold Shift to bypass.":"Timeline snapping off.");
   return;
 }
 if(pending||$(id)?.disabled)return;
 if(id==="source_proxy_toggle"){
   if(sourceProxyRequest)return;
   sourceProxyRequest=true;draw();
   try{await toggleSourceProxy();}catch(e){await refresh().catch(()=>{});tell(e.message);}
   finally{sourceProxyRequest=false;draw();}
   return;
 }
 const rollControl=(id==="roll_back"||id==="roll_forward")&&document.activeElement===$(id);

 const c=selected(),t=c?c.in+tick-c.at:0, a=state.assets.find(a=>a.id===assetId);
 const ss=sourceState();
 const boundary=c?{[c.group==="layer"?"layer":"clip"]:c.index}:{};
 let command=null;
 try{
   if(id!=="play_toggle"&&id!=="preview_timeline")pause();
   switch(id){
     case "asset_previous":case "asset_next":{
       const i=state.assets.indexOf(a);assetId=state.assets[(i+(id==="asset_next"?1:-1)+state.assets.length)%state.assets.length].id;break;
     }
     case "clip_previous":case "clip_next":{
       const list=ranges().filter(c=>c.group==="base");
       const i=list.findIndex(q=>c?.group===q.group&&c.index===q.index);
       const n=i<0?0:(i+(id==="clip_next"?1:-1)+list.length)%list.length;
       select(list[n]);break;
     }
     case "previous":case "next": tick=clamp(tick+(id==="next"?1:-1));if(!c)selectAt(tick);break;
     case "seek":{
       const desired=guardedInt($("seek_value")?.value);
       if(desired>state.frames)throw Error("Choose a program frame from 0 to "+state.frames+".");
       tick=desired;if(!c)selectAt(tick);tell("Program position "+tick+" · "+clock(tick));break;
     }
     case "source_previous":case "source_next":
       if(!a||!ss)return;
       ss.tick=Math.max(0,Math.min(a.video.count-1,ss.tick+(id==="source_next"?1:-1)));break;
     case "source_seek":{
       if(!a||!ss)return;
       const frame=guardedInt($("source_seek_value")?.value);
       if(frame>=a.video.count)throw Error("Source frame must be from 0 to "+(a.video.count-1)+".");
       ss.tick=frame;break;
     }
     case "source_mark_in":case "source_mark_out":
       if(!ss)return;
       if(id==="source_mark_in"){
         if(ss.out!==null&&ss.tick>ss.out)throw Error("Source In cannot be after Out. Clear marks to start again.");
         ss.in=ss.tick;
       }else{
         if(ss.in!==null&&ss.tick<ss.in)throw Error("Source Out cannot be before In. Clear marks to start again.");
         ss.out=ss.tick;
       }
       tell("Source "+(id==="source_mark_in"?"In":"Out (inclusive)")+" · frame "+ss.tick+".");
       break;
     case "source_clear_marks":
       if(!ss)return;ss.in=null;ss.out=null;tell("Source marks cleared.");break;
     case "insert_range":case "overwrite_range":{
       const op=id==="insert_range"?"insert-range":"overwrite-range";
       if(payload?.drag){
         if(payload.revision!==state.revision)throw Error("The project changed. Start the drag again.");
         command={op,...payload.source,at:payload.at};
       }else{
         const plan=editPlan(a,ss);
         if(!plan.source)throw Error(plan.reason);
         command={op,...plan.source};
       }
       break;
     }
     case "play_toggle":return play();
     case "preview_timeline":{
       if(state.proxy?.status==="ready")return audible();
       await post("/proxy",{revision:state.revision});await refresh();draw();
       void watchPreview(state.revision,++previewPoll);break;
     }
     case "track_next":track=track%31+1;break;
     case "layer_next":{
       const list=ranges().filter(q=>q.group==="layer");
       const i=list.findIndex(q=>c?.group===q.group&&q.index===c.index);
       select(list[(i+1)%list.length]);break;
     }
     case "append":command={op:"append",asset:a.id,in:0,out:a.video.count};break;
     case "place_layer":command={op:"place",track,at:tick,asset:a.id,in:0,out:a.video.count};break;
     case "split":case "split_layer":
       if(!c||t<=c.in||t>=c.out)throw Error("Place the playhead inside the selected clip.");
       command={op:c.group==="layer"?"split-layer":"split",...boundary,at:t};break;
     case "trim_begin":case "trim_end":
       command={op:c.group==="layer"?"trim-layer":"trim",...boundary,
                in:id==="trim_begin"?t:c.in,out:id==="trim_end"?t+1:c.out};break;
     case "delete":case "delete_layer":command={op:c.group==="layer"?"delete-layer":"delete",...boundary};break;
     case "move_layer":command={op:"move-layer",layer:c.index,track,at:tick};break;
     case "patch_layer":{
       const patch=patchPlan(editPlan(a,ss).source);
       if(!patch.source)throw Error(patch.detail);
       command={op:"overwrite-layer-range",...patch.source};break;
     }
     case "slip_edit":case "slide_edit":{
       const kind=id==="slide_edit"?"slide":"slip";
       const draft=kind==="slide"?slideInfo(c):slipInfo(c);
       if(!draft||(!draft.minimum&&!draft.maximum))throw Error("No source footage remains to "+kind+" this V1 clip.");
       slipDraft={...draft,kind};
       buildTrimDialog(kind);
       $("slip_delta").value=draft.maximum>0?"1":"-1";
       $("slip_dialog").returnValue="";
       drawSlip();
       $("slip_dialog").showModal();
       $("slip_delta").focus();
       break;
     }
     case "slip_apply":
       if(!payload||payload.revision!==state.revision)throw Error("The project changed. Select the clip and try the edit again.");
       command={op:payload.kind,clip:payload.clip,delta:payload.delta};break;
     case "roll_back":case "roll_forward":{
       const roll=rollInfo(c),delta=id==="roll_back"?-1:1;
       if(!roll||(delta===-1?roll.back:roll.forward)<1)throw Error("No source handle in that direction.");
       command={op:"roll",right:roll.right,delta};break;
     }
     case "undo":case "redo":command={op:id};break;
     case "ops_refresh":await refresh();tell("Project status refreshed.");break;
     case "ops_gbr_prepare":{
       const start=Math.min(tick,state.frames-1), [width,height]=state.format;
       const count=Math.max(1,Math.min(4,Math.floor(64*1024*1024/(width*height*3))));
       pending=true;draw();
       tell("Verifying a small preview range against native VVF. This runs once.");
       const report=await post("/gbr-preview",{revision:state.revision,start,end:Math.min(state.frames,start+count)});
       await refresh();
       tell(report.admitted?"Verified reusable frames "+report.start+"–"+(report.end-1)+". Exact export is unchanged.":
             "Native preview retained: "+report.reason+".");
       break;
     }
     case "ops_recovery":location.href="/recovery";break;
     case "export_mp4":case "export_master":case "render":{
       pending=true;draw();
       const suffix={export_mp4:".mp4",export_master:".zip",render:".vvf"}[id];
       const name=exportName.replace(/\.(?:vvf|mp4|zip)$/i,"")+suffix;
       const result=await post("/export",{name,revision:state.revision});
       browserJob=result.job;await refresh();
       tell("Export queued against revision "+state.revision+".");
       monitorJob();break;
     }
     case "download_export":location.href="/download?job="+encodeURIComponent(state.jobs.at(-1).id);break;
     case "asset_catalog":location.href="/asset-catalog";break;
     case "import_local":$("file").click();break;
     default:throw Error("This control has no bound action.");
   }
   if(command){
     pending=true;draw();
     const expected=payload?.drag?payload.revision:state.revision;
     const committed=await post("/edit",{command,revision:expected,id:idempotency()});
     await refresh();
     if(command.op==="roll"&&state.revision===committed.revision){
       const right=ranges().find(r=>r.group==="base"&&r.index===command.right);
       select(right);
     }else if((command.op==="slip"||command.op==="slide")&&state.revision===committed.revision){
       // Retain the selected V1 clip and playhead, even under an upper layer.
       select(ranges().find(r=>r.group==="base"&&r.index===command.clip),false);
     }else{
       if(payload?.drag&&state.revision===committed.revision)tick=clamp(payload.at);
       selectAt(tick);
     }
     tell("Committed "+command.op.replaceAll("-"," ")+" · revision "+state.revision+".");
   }
 }catch(e){
   if(e.message.includes("stale"))await refresh();
   tell(e.message);
 }finally{
   pending=false;draw();
   const e=$(id);
   if(rollControl&&document.activeElement===document.body){
     const restore=e&&!e.disabled?e:$(id==="roll_back"?"roll_forward":"roll_back");
     if(restore&&!restore.disabled)restore.focus({preventScroll:true});
   }
   if(id==="slip_apply"&&document.activeElement===document.body){
     const control=$(payload?.kind==="slide"?"slide_edit":"slip_edit");
     if(control&&!control.disabled)control.focus({preventScroll:true});
   }
   if(e?.disabled&&document.activeElement===document.body)$("nav_"+view)?.focus({preventScroll:true});
 }
}
async function monitorJob(){
 const job=browserJob;
 while(job===browserJob){
   await new Promise(r=>setTimeout(r,550));
   try{
     await refresh();draw();
     const j=state.jobs.find(x=>x.id===job);
     if(!j||j.status!=="running"){if(j)tell(j.status==="verified"?"Export checked · "+receiptLine(j.receipt):j.error);break;}
   }catch(e){tell(e.message);break;}
 }
}
let inputFile=null;
$("file").addEventListener("change",()=>{
 inputFile=$("file").files[0];if(!inputFile)return;
 $("import_name").textContent=inputFile.name;$("discard_audio").checked=false;$("import_dialog").showModal();
});
$("import_dialog").addEventListener("close",async()=>{
 const f=inputFile;
 inputFile=null;$("file").value="";
 if($("import_dialog").returnValue!=="import"||!f)return;
 pending=true;tell("Importing "+f.name+"…");draw();
 try{
   const res=await fetchJSON("/import",{method:"POST",headers:{"X-Studio-Token":token,"X-File-Name":encodeURIComponent(f.name),
     "X-Frame-Rate":$("import_fps").value,"X-Discard-Audio":$("discard_audio").checked?"yes":"no"},body:f});
   assetId=res.asset;await refresh();tell("Imported "+f.name+(state.assets.find(a=>a.id===res.asset)?.audio?" with stereo audio.":" (picture only)."));
 }catch(e){tell(e.message);}
 finally{pending=false;draw();}
});
$("keyboard_dialog").addEventListener("close",()=>{
 // showModal restores the prior focus. Only intervene if the browser lost it;
 // a delayed close event must not steal focus from the next editing action.
 if(document.activeElement===document.body||$("keyboard_dialog").contains(document.activeElement))
   $("keyboard_help")?.focus({preventScroll:true});
});
$("slip_dialog").addEventListener("close",()=>{
 const draft=slipDraft, delta=readSlipDelta();
 slipDraft=null;
 if(draft&&$("slip_dialog").returnValue==="trim_apply_"+draft.kind&&delta!==0&&delta>=draft.minimum&&delta<=draft.maximum)
   void act("slip_apply",{...draft,delta});
 else $(draft?.kind==="slide"?"slide_edit":"slip_edit")?.focus({preventScroll:true});
});
// Only this modal handles marker changes; no editing shortcut leaks through it.
let markerDraft=null,markerBusy=false;
function buildMarkerDialog(){
 const {width,height,nodes}=collection.marker_dialog;
 const form=$("marker_form");
 form.style.setProperty("--marker-width",width+"px");
 form.style.height=height+"px";
 const backdrop=nodes.find(n=>n.id==="marker_panel");
 form.style.backgroundColor=backdrop.fill;
 for(const n of nodes){
   if(n===backdrop||n.id.startsWith("marker_row_"))continue;
   const tag=n.kind==="input"?"input":n.kind==="button"?"button":
     n.id==="marker_title"?"h1":n.id==="marker_list"?"ul":n.id==="marker_field_label"?"label":"p";
   const e=document.createElement(tag);
   e.id=n.id;
   Object.assign(e.style,{left:n.x/width*100+"%",top:n.y+"px",width:n.w/width*100+"%",
       height:n.h+"px",fontSize:n.size+"px"});
   if(n.label)e.setAttribute("aria-label",n.label);
   if(n.kind==="input"){
     e.maxLength=256;e.autocomplete="off";e.required=true;e.autofocus=true;e.placeholder=n.text;
   }else{
     e.textContent=n.text;
     if(n.kind==="button"){
       e.type="submit";e.value=n.action;e.style.backgroundColor=n.fill;
       e.formNoValidate=n.action==="marker_close";
       if(n.action==="marker_add"){e.className="primary";e.dataset.defaultText=n.text;}
     }else if(n.id==="marker_list")e.style.backgroundColor=n.fill;
     else e.style.color=n.fill;
   }
   if(n.id==="marker_field_label")e.htmlFor="marker_label";
   if(n.id==="marker_status")e.setAttribute("role","status");
   form.append(e);
 }
}
function fillMarkerDialog(message=""){
 const draft=state.timeline_markers?{revision:state.revision,digest:state.timeline_markers.before_sha256,
   frame:tick,frames:state.frames,rows:state.graph.markers||[]}:null;
 markerDraft=draft;
 const list=$("marker_list");
 const rowId=id=>collection.marker_dialog.nodes.find(n=>n.id===id);
 const seek=rowId("marker_row_seek"), removeStyle=rowId("marker_row_remove");
 list.replaceChildren();
 for(const marker of draft?.rows||[]){
   const li=document.createElement("li"), go=document.createElement("button"), remove=document.createElement("button");
   go.type=remove.type="button";
   go.textContent=marker.label+" · F"+marker.frame;
   go.title=seek.text+" "+marker.frame;
   remove.textContent=removeStyle.text;
   remove.setAttribute("aria-label",removeStyle.text+" "+marker.label+" at frame "+marker.frame);
   for(const [button,n] of [[go,seek],[remove,removeStyle]]){
     button.style.backgroundColor=n.fill;button.style.fontSize=n.size+"px";
     button.value=n.action;
   }
   go.addEventListener("click",async()=>{
     if(markerBusy||go.value!=="marker_seek")return;
     markerBusy=true;
     // A second tab may have removed or changed the marker.
     try{
       await refresh();
       if(view!=="edit"||!$("marker_dialog").open)return;
       const current=state.graph.markers?.find(x=>x.id===marker.id);
       if(!current){fillMarkerDialog("This marker was removed. List refreshed.");$("marker_label").focus();return;}
       tick=clamp(current.frame);selectAt(tick);$("marker_dialog").close();
       tell("At Program frame "+tick+" · "+current.label);draw();
     }catch(e){nodeText("marker_status",e.message);}
     finally{markerBusy=false;}
   });
   remove.addEventListener("click",()=>{
     if(remove.value==="marker_remove")void saveMarkerList(draft,draft.rows.filter(x=>x.id!==marker.id));
   });
   li.append(go,remove); list.append(li);
 }
 const canAdd=draft&&draft.frame<draft.frames&&draft.rows.length<512;
 $("marker_add").disabled=!canAdd;
 $("marker_label").disabled=!canAdd;
 if(canAdd)$("marker_add").textContent="Add at frame "+draft.frame;
 else $("marker_add").textContent=$("marker_add").dataset.defaultText;
 nodeText("marker_status",message||(!draft?"Markers are not available in this project.":
   draft.rows.length===512?"Marker limit reached. Remove an existing marker to add another.":
   draft.frame>=draft.frames?"Seek to a picture frame to add a marker.":draft.rows.length?
   draft.rows.length+(draft.rows.length===1?" marker":" markers")+" · Program frame "+draft.frame:"No markers · Program frame "+draft.frame));
}
async function saveMarkerList(draft,rows){
 if(markerBusy||!draft||draft!==markerDraft||!$("marker_dialog").open)return;
 markerBusy=true;
 const modal=$("marker_dialog");
 modal.querySelectorAll("button,input").forEach(e=>e.disabled=true);
 try{
   const committed=await post("/markers-edit",{command:{op:"set-markers",before_sha256:draft.digest,markers:rows},
      revision:draft.revision,id:idempotency()});
   await refresh();
   modal.close();
   tell("Markers saved · revision "+committed.revision+".");
 }catch(e){
   let message=e.message;
   if(message.includes("stale")){
     try{await refresh();message="Project changed; no marker edit was applied. Review the refreshed list and try again.";}
     catch(err){message+=" "+err.message;}
   }
   if(modal.open)fillMarkerDialog(message);
 }finally{
   markerBusy=false;
   $("marker_close").disabled=false;
   draw();
   if(modal.open)($("marker_label").disabled?$("marker_close"):$("marker_label")).focus();
 }
}
$("marker_form").addEventListener("submit",event=>{
 event.preventDefault();
 if(markerBusy)return;
 if(event.submitter?.value==="marker_close"){$("marker_dialog").close();return;}
 if(event.submitter?.value!=="marker_add")return;
 const label=$("marker_label").value.trim();
 if(!label||/[\p{C}]/u.test(label)||new TextEncoder().encode(label).length>256){
   nodeText("marker_status","Enter a plain-text label of at most 256 UTF-8 bytes.");return;
 }
 const draft=markerDraft;
 if(!draft||draft.frame>=draft.frames||draft.rows.length>=512)return;
 const rows=[...draft.rows,{id:idempotency(),frame:draft.frame,label,kind:"comment"}];
 rows.sort((a,b)=>a.frame-b.frame||(a.id<b.id?-1:a.id>b.id?1:0));
 void saveMarkerList(draft,rows);
});
$("marker_dialog").addEventListener("cancel",event=>{if(markerBusy)event.preventDefault();});
$("marker_dialog").addEventListener("close",()=>{$("timeline_markers")?.focus({preventScroll:true});});
// DOM and OS key semantics are adapters; only Goya-compiled rows route commands.
function keyChord(event){
 if(event.altKey)return "";
 const key=event.key===" "?"Space":event.key?.length===1?event.key.toUpperCase():event.key;
 return (event.ctrlKey||event.metaKey?"Mod+":"")+(event.shiftKey?"Shift+":"")+(key||"");
}
function keyboardBinding(scope,chord){
 const bindings=collection?.keyboard_dialog.groups[scope];
 return bindings&&Object.hasOwn(bindings,chord)?bindings[chord].action:null;
}
function keyboardLabels(scope){
 const keys=Object.keys(collection.keyboard_dialog.groups[scope]);
 return keys.flatMap(k=>k.includes("Mod+")?[k.replace("Mod+","Control+"),k.replace("Mod+","Meta+")]:[k]).join(" ");
}
function buildKeyboardDialog(){
 const dlg=$("keyboard_dialog"), cfg=collection.keyboard_dialog;
 const nodes=Object.fromEntries(cfg.nodes.map(n=>[n.id,n]));
 const make=(tag,id)=>{
   const n=nodes[id], e=document.createElement(tag);
   e.id=id;e.textContent=n.text;
   e.style.fontSize=n.size+"px";
   return e;
 };
 const details=document.createElement("div");
 details.className="shortcut-list";
 for(const title of cfg.nodes.filter(n=>n.id.startsWith("title_")).sort((a,b)=>a.y-b.y)){
   const scope=title.id.slice(6), byKey=cfg.groups[scope];
   const section=document.createElement("section"), list=document.createElement("dl");
   section.append(make("h2","title_"+scope));
   for(const n of Object.values(byKey).sort((a,b)=>a.y-b.y)){
     const chord=n.label;
     const row=document.createElement("div"),key=document.createElement("dt");
     const kbd=document.createElement("kbd"),meaning=document.createElement("dd");
     kbd.textContent=chord.replace("Mod+","Ctrl / Cmd + ");
     meaning.textContent=n.text;
     key.append(kbd);row.append(key,meaning);list.append(row);
   }
   section.append(list);details.append(section);
 }
 const controls=document.createElement("div"), close=make("button","keyboard_close");
 close.type="button";close.autofocus=true;
 close.addEventListener("click",()=>{if(nodes.keyboard_close.action==="keyboard_close")dlg.close();});
 controls.className="modal-actions";controls.append(close);
 dlg.style.setProperty("--keyboard-width",cfg.width+"px");
 dlg.replaceChildren(make("h1","keyboard_title"),make("p","keyboard_intro"),
   details,make("p","keyboard_extra"),controls);
}
document.addEventListener("keydown",event=>{
 if(event.defaultPrevented||event.isComposing||event.repeat||view!=="edit"||document.querySelector("dialog[open]"))return;
 const target=event.target;
 if(target instanceof Element&&(target.closest("input,textarea,select")||target.isContentEditable))return;
 const chord=keyChord(event), inSource=target instanceof Element&&!!target.closest("#source_monitor_surface");
 if(chord==="Space"&&(inSource||(target instanceof Element&&target.closest("button,video"))))return;
 // Focused timeline clip navigation never falls through to Program seeking.
 const inClip=target instanceof Element&&!!target.closest("button[data-clip-row]");
 if(inClip&&event.key?.startsWith("Arrow"))return;
 const action=keyboardBinding("edit",chord)||keyboardBinding(inSource?"source":"program",chord);
 if(!action)return;
 event.preventDefault();
 act(action==="split_selection"?(selected()?.group==="layer"?"split_layer":"split"):action);
});
(async()=>{
 try{collection=await fetchJSON("/collection");view=collection.start;buildMarkerDialog();buildKeyboardDialog();await refresh();build();document.body.dataset.ready="true";}
 catch(e){scene.textContent="Studio could not open the project: "+e.message;}
})();
