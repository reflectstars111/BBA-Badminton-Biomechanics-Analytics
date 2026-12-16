// This camera lab maps time only. It does not assign training eligibility or reconstruct 3D.
const anchors=[],samples=[];
let clock=null;
function solveClock(points,hz0,hz1){
 if(points.length<3)return {error:'需要至少 3 个同步点。'};
 const pts=points.slice().sort((a,b)=>a[0]-b[0]);
 if(pts.some((v,i)=>i&&(v[0]<=pts[i-1][0]||v[1]<=pts[i-1][1])))return {error:'两路同步点需要严格同序，不能重复。'};
 const lo=pts[0][0],hi=pts.at(-1)[0];
 if((hi-lo)/hz0<3)return {error:'请扩大同步点跨度至 3 秒以上。'};
 const xy=pts.map(([a,b])=>[a/hz0,b/hz1]);
 const mean=arr=>arr.reduce((s,n)=>s+n,0)/arr.length;
 function fit(rows){
  const x0=mean(rows.map(e=>e[0])),y0=mean(rows.map(e=>e[1]));
  const slope=mean(rows.map(([x,y])=>(x-x0)*(y-y0)))/mean(rows.map(([x])=>(x-x0)**2));
  return {slope,offset:y0-slope*x0}
 }
 const model=fit(xy),maxError=Math.max(...xy.map(([x,y],i)=>{
  const test=fit(xy.filter((_,j)=>i!==j));return 1000*Math.abs(test.slope*x+test.offset-y)
 }));
 if(!Number.isFinite(maxError)||Math.abs(model.slope-1)>.02||maxError>1500/Math.min(hz0,hz1))
  return {error:'同步偏差过大。请复核帧率与同一触球时刻，避免切镜或变速。'};
 return {...model,maxError,lo,hi}
}
const cams=['高机位','低机位'].map((title,i)=>{
 const box=el('div',''),bar=el('div','','bar'),v=el('video',''),file=el('input',''),fps=el('input',''),counter=el('small','');
 file.type='file';file.accept='video/*';file.setAttribute('aria-label',title+'文件');
 fps.type='number';fps.min=1;fps.max=240;fps.step='any';fps.value=30;fps.style.width='85px';fps.setAttribute('aria-label',title+'帧率');
 v.controls=true;v.muted=true;v.playsInline=true;
 const camera={v,file,hz:()=>+fps.value,ref:()=>file.files[0],
  frame:()=>Math.max(0,Math.min(Math.ceil(v.duration*+fps.value)-1,Math.floor(v.currentTime*+fps.value+.0001))),
  jump:f=>{if(!v.readyState)return;v.pause();v.currentTime=Math.max(0,Math.min(v.duration-.001,(f+.08)/+fps.value))}};
 const update=()=>{counter.textContent=Number.isFinite(camera.frame())?'第 '+camera.frame()+' 帧':''};
 const reset=()=>{anchors.length=0;samples.length=0;syncDisplay();update()};
 file.onchange=()=>{
  if(camera.url)URL.revokeObjectURL(camera.url);
  if(camera.ref()){camera.url=URL.createObjectURL(camera.ref());v.src=camera.url}
  else{v.removeAttribute('src');v.load()}reset()
 };
 v.ontimeupdate=v.onseeked=v.onloadedmetadata=update;fps.onchange=reset;
 v.onerror=()=>txt('syncHint','视频无法解码，请检查本地文件。');
 bar.append(el('b',title),fps,el('small','帧 / 秒'));
 for(let n of [-1,1]){const b=el('button',n<0?'−1 帧':'+1 帧');b.onclick=()=>{if(camera.hz()>0)camera.jump(camera.frame()+n)};bar.append(b)}
 bar.append(counter);box.append(file,v,bar);$('cameras').append(box);
 return camera
});
function syncDisplay(msg=''){
 const model=solveClock(anchors,cams[0].hz(),cams[1].hz());clock=model.error?null:model;
 txt('fit',model.error||('低机位时间 ≈ 高机位时间 × '+model.slope.toFixed(6)+' '+(model.offset<0?'−':'+')+' '+Math.abs(model.offset).toFixed(3)+' 秒。留一检查最大偏差 '+model.maxError.toFixed(1)+' 毫秒。'));
 txt('anchors',anchors.map(([a,b])=>a+' → '+b+' 帧').join('　'));
 txt('syncHint',msg||('已记录 '+samples.length+' 个待核样本。'));
 txt('pairsSaved',samples.slice(-4).map(s=>s.high_frame+' → '+s.low_frame+' · '+s.shot).join('　'));
 $('mapFrame').disabled=$('mark').disabled=!clock;$('syncFile').disabled=!clock;
 $('anchor').disabled=$('pop').disabled=$('reverse').disabled=!!samples.length;
 $('discard').disabled=!samples.length
}
function checkCams(){
 if(!cams.every(c=>c.ref()&&c.v.readyState>=2&&!c.v.seeking&&c.v.paused&&Number.isFinite(c.v.duration)&&c.hz()>=1&&c.hz()<=240)){
  txt('syncHint','请选择两段视频，检查帧率并暂停在目标帧。');return false
 }
 const [a,b]=cams.map(c=>c.ref());
 if(a.name===b.name&&a.size===b.size&&a.lastModified===b.lastModified){txt('syncHint','请使用两路不同的视频。');return false}
 return true
}
$('goSync').onclick=()=>showView('sync');
$('anchor').onclick=()=>{if(checkCams()){anchors.push(cams.map(c=>c.frame()));syncDisplay()}};
$('pop').onclick=()=>{anchors.pop();syncDisplay()};
function mapped(){
 if(!checkCams()||!clock)return;
 const h=cams[0].frame(),t=clock.slope*h/cams[0].hz()+clock.offset,low=Math.round(t*cams[1].hz());
 if(h<clock.lo||h>clock.hi||low<0||low/cams[1].hz()>=cams[1].v.duration){
  txt('syncHint','目标不在有效同步区间。');return
 }
 return [h,low]
}
$('mapFrame').onclick=()=>{
 const q=mapped();if(!q)return;cams[1].jump(q[1]);txt('syncHint','预计低机位第 '+q[1]+' 帧，请用画面核对。')
};
$('shotHigh').add(new Option('球种待核','待核'));for(const k of data.strokes)$('shotHigh').add(new Option(k,k));
$('mark').onclick=()=>{
 const pair=mapped();if(!pair)return;
 const [h,estimate]=pair,l=cams[1].frame(),side=$('whoHigh').value;
 if(anchors.some(([a,b])=>a===h||b===l)||samples.some(s=>(s.high_frame-h)*(s.low_frame-l)<=0)){
  txt('syncHint','请另选未用过的触球，避免同步点复用或时间顺序冲突。');return
 }
 if(Math.abs(l-estimate)>2){txt('syncHint','与估计时刻相差超过两帧，请检查同步点。');return}
 samples.push({high_frame:h,low_frame:l,predicted_low_frame:estimate,high_side:side,
  low_side:$('reverse').checked?(side==='near'?'far':'near'):side,
  shot:$('shotHigh').value,status:'pending',training_eligible:false});
 syncDisplay()
};
$('discard').onclick=()=>{samples.pop();syncDisplay()};
$('syncFile').onclick=()=>{
 if(!clock||!checkCams())return;
 const study={format:'BBA-paired-view-v1',views:cams.map(c=>({file:c.ref().name,size:c.ref().size,fps:c.hz()})),
  clock,anchors,opposite_ends:$('reverse').checked,samples};
 const a=el('a','');a.href=URL.createObjectURL(new Blob([JSON.stringify(study,null,2)],{type:'application/json'}));
 a.download='BBA-paired-views.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)
};
syncDisplay();
