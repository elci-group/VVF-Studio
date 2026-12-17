/* One revision-aware bounded A1 waveform component for the Edit workspace. */
(() => {
  "use strict";
  const SAMPLE_RATE=48000n, SAMPLE_CAP=1048576n, BINS=320;
  const svgNS="http://www.w3.org/2000/svg";
  let panel, status, range, svg, paths, key=null, active=null, timer=null;

  function node(tag, name, text="") {
    const item=document.createElement(tag);item.className=name;item.textContent=text;return item;
  }
  function line(className) {
    const item=document.createElementNS(svgNS,"path");item.setAttribute("class",className);return item;
  }
  function buildPanel() {
    panel=node("section","a1-waveform");
    panel.setAttribute("role","group");
    panel.setAttribute("aria-label","A1 linked audio waveform");
    const header=node("div","a1-wave-header");
    status=node("span","a1-wave-status");
    status.setAttribute("role","status");status.setAttribute("aria-live","polite");status.setAttribute("aria-atomic","true");
    range=node("span","a1-wave-range");
    header.append(status,range);
    const plot=node("div","a1-wave-plot");
    const labels=node("div","a1-wave-labels");
    labels.setAttribute("aria-hidden","true");labels.append(node("span","", "L"),node("span","", "R"));
    svg=document.createElementNS(svgNS,"svg");
    svg.setAttribute("aria-hidden","true");svg.setAttribute("preserveAspectRatio","none");
    svg.setAttribute("focusable","false");
    paths=[line("a1-wave-left"),line("a1-wave-right")];svg.append(...paths);
    plot.append(labels,svg);
    panel.append(header,plot);
  }
  function stop() {
    clearTimeout(timer);timer=null;
    active?.abort();active=null;
  }
  function present(kind,text) {
    panel.dataset.state=kind;
    panel.setAttribute("aria-busy",kind==="loading"?"true":"false");
    if(status.textContent!==text)status.textContent=text;
    if(kind!=="ready"&&kind!=="silent")for(const path of paths)path.setAttribute("d","");
  }
  function windowAt(state, tick) {
    const [,,num,den]=state.format||[];
    if(!Number.isSafeInteger(num)||!Number.isSafeInteger(den)||num<1||den<1||
        !Number.isSafeInteger(state.frames)||state.frames<1)return null;
    const frameUnits=BigInt(num)*SAMPLE_RATE, denom=BigInt(den);
    // Keep an extra sample of headroom for the floor at each nonzero boundary.
    const cap=(SAMPLE_CAP-1n)*denom/frameUnits;
    if(cap<=0n)return null;
    const window=Number(cap<BigInt(state.frames)?cap:BigInt(state.frames));
    const at=Math.min(state.frames-1,Math.max(0,Number.isSafeInteger(tick)?tick:0));
    const start=Math.floor(at/window)*window, end=Math.min(state.frames,start+window);
    const sample=frame=>BigInt(frame)*frameUnits/denom;
    const first=sample(start), stop=sample(end), count=stop-first;
    if(count<1n||count>SAMPLE_CAP||stop>BigInt(Number.MAX_SAFE_INTEGER))return null;
    return {start,end,first:Number(first),stop:Number(stop),bins:Math.min(BINS,Number(count))};
  }
  function valid(reply, win, revision) {
    if(reply?.schema!=="vvf-studio.waveform/1"||reply.revision!==revision||
       reply.start_frame!==win.start||reply.end_frame!==win.end||
       reply.sample_rate!==48000||reply.channels!==2||reply.points?.length!==win.bins||
       !Array.isArray(reply.points))return false;
    const span=BigInt(win.stop-win.first), count=BigInt(win.bins);
    const boundary=i=>win.first+Number(span*BigInt(i)/count);
    const pair=p=>Array.isArray(p)&&p.length===2&&
      p.every(n=>Number.isInteger(n)&&n>=-32768&&n<=32767)&&p[0]<=p[1];
    return reply.points.every((p,i)=>p&&p.start_sample===boundary(i)&&p.end_sample===boundary(i+1)&&
       pair(p.left)&&pair(p.right));
  }
  function plot(points, win) {
    svg.setAttribute("viewBox","0 0 "+points.length+" 40");
    let silent=true;
    const overall=[];
    for(const [channel, i] of [["left",0],["right",1]]) {
      const centre=10+i*20, y=value=>centre-value*8.5/32768;
      let min=32767, max=-32768;
      const drawing=points.map((row,i)=>{
        const [lo,hi]=row[channel], x=i+.5;
        min=Math.min(min,lo);max=Math.max(max,hi);
        return "M "+x+" "+y(lo).toFixed(3)+" V "+y(hi).toFixed(3);
      }).join(" ");
      paths[i].setAttribute("d",drawing);
      overall.push([min,max]);
      if(min!==0||max!==0)silent=false;
    }
    const label="Frames "+win.start+"–"+(win.end-1)+" inclusive.";
    const desc=silent?"Silent A1 window. "+label:
      "Linked A1 peaks. "+label+" Left "+overall[0].join(" to ")+", right "+overall[1].join(" to ")+".";
    present(silent?"silent":"ready",desc);
  }
  async function fetchWindow(win, revision, token, identity, retries=0) {
    if(identity!==key||!panel.isConnected)return;
    const request=new AbortController();active=request;
    const current=()=>identity===key&&active===request&&!request.signal.aborted&&panel.isConnected;
    try {
      const query=new URLSearchParams({revision,start:win.start,end:win.end,bins:win.bins});
      const response=await fetch("/waveform?"+query,{headers:{"X-Studio-Token":token},
        signal:request.signal,credentials:"same-origin",cache:"no-store"});
      const reply=await response.json();
      if(!current())return;
      if(response.status===409&&/stale/i.test(String(reply?.error))) {
        present("stale","Waveform revision changed. Reopen Edit to refresh.");
      } else if(response.status===409&&/busy/i.test(String(reply?.error))&&retries<3) {
        timer=setTimeout(()=>{timer=null;void fetchWindow(win,revision,token,identity,retries+1);},120*(2**retries));
      } else if(!response.ok||!valid(reply,win,revision)) {
        present("unavailable","Waveform unavailable for this window.");
      } else plot(reply.points,win);
    } catch (error) {
      if(current()&&error.name!=="AbortError")present("unavailable","Could not load the A1 waveform.");
    } finally {
      if(active===request)active=null;
    }
  }
  function mount(row,state,tick,token) {
    if(!panel)buildPanel();
    if(panel.parentNode!==row)row.append(panel);
    const win=windowAt(state,tick);
    const next=win?JSON.stringify([state.revision,win.start,win.end,win.bins]):"empty";
    if(key===next)return;
    stop();key=next;
    if(!win) {
      range.textContent="48 kHz · 16-bit stereo";
      panel.removeAttribute("data-window-start");panel.removeAttribute("data-window-end");
      panel.removeAttribute("data-revision");
      present(state.frames?"unavailable":"empty",state.frames?
        "Waveform unavailable at this timeline rate.":"No timeline audio to display.");
      return;
    }
    panel.dataset.windowStart=win.start;panel.dataset.windowEnd=win.end;panel.dataset.revision=state.revision;
    range.textContent=(win.end-win.start===state.frames?"Full sequence":"Playhead window")+
      " · 48 kHz stereo · up to 21.8 s";
    present("loading","Reading A1 frames "+win.start+"–"+(win.end-1)+"…");
    timer=setTimeout(()=>{timer=null;void fetchWindow(win,state.revision,token,next);},75);
  }
  window.StudioA1Waveform=Object.freeze({
    mount,
    detach(){stop();key=null;panel?.remove();}
  });
})();
