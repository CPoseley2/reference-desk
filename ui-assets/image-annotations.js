/* Image-specific vector drafts and a separate marked guide for refinement. */
(()=>{
'use strict';
const NS='http://www.w3.org/2000/svg',COLOR='#ff304f';
const copy=value=>JSON.parse(JSON.stringify(value));
const same=(a,b)=>!!a&&!!b&&a.id===b.id&&a.sha256===b.sha256;
const limit=n=>Math.min(1,Math.max(0,n));
function pointInImage(x,y,rect){
 if(!rect.width||!rect.height)return null;
 return [limit((x-rect.left)/rect.width),limit((y-rect.top)/rect.height)];
}
function validMarks(marks){
 return Array.isArray(marks)&&marks.length<=64&&marks.reduce((n,m)=>n+(m?.points?.length||0),0)<=12000&&marks.every(m=>
  m&&['circle','draw'].includes(m.tool)&&Array.isArray(m.points)&&m.points.length>=2&&m.points.length<=1500&&
  (m.tool!=='circle'||m.points.length===2)&&m.points.every(p=>Array.isArray(p)&&p.length===2&&p.every(n=>typeof n==='number'&&Number.isFinite(n)&&n>=0&&n<=1)));
}
function svgMarks(svg,marks,width,height){
 const group=svg.querySelector('[data-marks]');group.replaceChildren();
 for(const mark of marks){
  const points=mark.points.map(([x,y])=>[x*width,y*height]);let node;
  if(mark.tool==='circle'){
   node=document.createElementNS(NS,'ellipse');const [[x1,y1],[x2,y2]]=points;
   for(const [key,value] of Object.entries({cx:(x1+x2)/2,cy:(y1+y2)/2,rx:Math.abs(x2-x1)/2,ry:Math.abs(y2-y1)/2}))node.setAttribute(key,value);
  }else{node=document.createElementNS(NS,'polyline');node.setAttribute('points',points.map(p=>p.join(',')).join(' '));}
  node.setAttribute('fill','none');node.setAttribute('stroke',COLOR);node.setAttribute('stroke-width',Math.max(width,height)*.004);
  node.setAttribute('stroke-linecap','round');node.setAttribute('stroke-linejoin','round');group.append(node);
 }
}
function paint(context,marks,width,height){
 context.strokeStyle=COLOR;context.lineWidth=Math.max(width,height)*.004;context.lineCap='round';context.lineJoin='round';
 for(const mark of marks){
  const points=mark.points.map(([x,y])=>[x*width,y*height]);context.beginPath();
  if(mark.tool==='circle'){
   const [[x1,y1],[x2,y2]]=points;
   context.ellipse((x1+x2)/2,(y1+y2)/2,Math.abs(x2-x1)/2,Math.abs(y2-y1)/2,0,0,Math.PI*2);
  }else{context.moveTo(...points[0]);for(const p of points.slice(1))context.lineTo(...p);}
  context.stroke();
 }
}
function create({storage,scope,onChange=()=>{}}){
 let target=null,marks=[],notes='',redo=[],locked=false,saveError='',dialog=null,preview=null;
 let width=1,height=1,tool='circle',draft=null,cursor=[.5,.5],keyboard=false;
 const key=()=>target?'desk-image-annotations-v1:'+scope+':'+target.id+':'+target.sha256:null;
 const data=()=>({version:1,parent_asset:target?{id:target.id,sha256:target.sha256}:null,marks:copy(marks),notes});
 function save(){
  if(!target)return;
  try{storage.setItem(key(),JSON.stringify(data()));saveError='';}
  catch{saveError='The marks are held in this window, but browser storage is full. Keep this window open until you submit.';}
  render();onChange();
 }
 function setTarget(asset){
  if(same(target,asset)||(!target&&!asset))return;
  if(dialog?.open)dialog.close();target=asset||null;marks=[];notes='';redo=[];saveError='';
  if(target)try{
   const saved=JSON.parse(storage.getItem(key())||'null');
   if(saved?.version===1&&same(saved.parent_asset,target)&&validMarks(saved.marks)&&typeof saved.notes==='string'&&saved.notes.length<=2000){marks=saved.marks;notes=saved.notes;}
  }catch{}
 }
 function restore(value){
  if(!value||!same(value.parent_asset,target)||!validMarks(value.marks))return;
  marks=copy(value.marks);notes=typeof value.notes==='string'?value.notes.slice(0,2000):'';redo=[];save();
 }
 function decorate(container){
  preview=container;container.querySelectorAll('.beta-annotation-overlay').forEach(el=>el.remove());
  const img=container.querySelector('figure:last-child img');if(!img||!marks.length||!target)return;
  const draw=()=>{
   if(!img.isConnected||!same(target,{id:img.dataset.annotationId,sha256:img.dataset.annotationHash}))return;
   const wrap=img.parentElement;wrap.classList.add('beta-annotated-image');
   wrap.querySelector('.beta-annotation-overlay')?.remove();
   const svg=document.createElementNS(NS,'svg');svg.classList.add('beta-annotation-overlay');svg.setAttribute('viewBox',`0 0 ${img.naturalWidth} ${img.naturalHeight}`);svg.setAttribute('aria-hidden','true');
   svg.innerHTML='<g data-marks></g>';svgMarks(svg,marks,img.naturalWidth,img.naturalHeight);wrap.append(svg);
  };
  img.dataset.annotationId=target.id;img.dataset.annotationHash=target.sha256;
  if(img.complete&&img.naturalWidth)draw();else img.addEventListener('load',draw,{once:true});
 }
 function render(){
  if(preview?.isConnected)decorate(preview);
  if(!dialog?.open)return;
  const svg=dialog.querySelector('svg');svgMarks(svg,[...marks,...(draft?[draft]:[])],width,height);
  const q=selector=>dialog.querySelector(selector);
  q('[data-annotation-status]').textContent=saveError||`${marks.length} mark${marks.length===1?'':'s'} · Saved with this starting image`;
  q('[data-undo]').disabled=locked||!marks.length;q('[data-redo]').disabled=locked||!redo.length;q('[data-clear]').disabled=locked||!marks.length;
  for(const b of dialog.querySelectorAll('[data-tool]')){b.setAttribute('aria-pressed',String(b.dataset.tool===tool));b.disabled=locked;}
  const cross=q('[data-cursor]');cross.setAttribute('cx',cursor[0]*width);cross.setAttribute('cy',cursor[1]*height);cross.style.display=keyboard?'':'none';
 }
 function commit(){
  if(!draft)return;const m=draft;draft=null;
  const first=m.points[0],last=m.points.at(-1);
  if(Math.hypot(last[0]-first[0],last[1]-first[1])<.002&&m.points.length===2){render();return;}
  if(!validMarks([...marks,m])){render();dialog.querySelector('[data-annotation-status]').textContent='Drawing limit reached. Undo or clear a mark before adding more.';return;}
  marks.push(m);redo=[];save();
 }
 async function open(){
  if(!target||locked)return;
  const source=target,image=new Image();image.src=source.asset;
  try{await image.decode();}catch{onChange('The starting image could not load. Refresh it before marking areas.');return;}
  if(!same(source,target)||locked)return;
  width=image.naturalWidth;height=image.naturalHeight;
  dialog=document.createElement('dialog');dialog.className='beta-annotation-dialog';dialog.setAttribute('aria-label','Mark areas to change');
  dialog.innerHTML=`<header><h2>Mark areas to change</h2><button type="button" data-done>Done</button></header>
   <div class="beta-annotation-toolbar" role="group" aria-label="Drawing tools"><button type="button" data-tool="circle" aria-pressed="true">Circle</button><button type="button" data-tool="draw" aria-pressed="false">Draw</button><button type="button" data-undo>Undo</button><button type="button" data-redo>Redo</button><button type="button" data-clear>Clear marks</button><button type="button" data-help aria-expanded="false">Help</button></div>
   <p class="beta-annotation-help" hidden>Drag to circle or draw. Keyboard: focus the image, use arrows to move, Space to start/finish a mark, Escape to cancel a mark. Describe the changes below or in “What should change?” Red marks are sent as a guide and kept out of the result.</p>
   <div class="beta-annotation-stage"><svg tabindex="0" role="img" aria-label="Starting image annotation canvas. Arrow keys move; Space starts and finishes a mark."><image></image><g data-marks></g><circle data-cursor fill="white" stroke="#222" stroke-width="2"></circle></svg></div>
   <label class="beta-annotation-notes">Notes about marked areas <textarea rows="2" maxlength="2000" placeholder="For example: remove the wagon inside the circle; preserve the road."></textarea></label>
   <footer role="status" data-annotation-status></footer>`;
  const svg=dialog.querySelector('svg');svg.setAttribute('viewBox',`0 0 ${width} ${height}`);
  const imageNode=svg.querySelector('image');imageNode.setAttribute('href',source.asset);imageNode.setAttribute('width',width);imageNode.setAttribute('height',height);svg.querySelector('[data-cursor]').setAttribute('r',Math.max(width,height)*.006);
  dialog.querySelector('textarea').value=notes;
  document.body.append(dialog);dialog.showModal();render();
  dialog.querySelector('textarea').oninput=e=>{notes=e.target.value;save();};
  dialog.onclick=e=>{
   const b=e.target.closest('button');if(!b)return;
   if(b.hasAttribute('data-done')){commit();dialog.close();return;}
   if(b.hasAttribute('data-help')){const p=dialog.querySelector('.beta-annotation-help');p.hidden=!p.hidden;b.setAttribute('aria-expanded',String(!p.hidden));return;}
   if(locked)return;
   if(b.dataset.tool){draft=null;tool=b.dataset.tool;render();svg.focus();}
   if(b.hasAttribute('data-undo')&&marks.length){redo.push(marks.pop());save();}
   if(b.hasAttribute('data-redo')&&redo.length){marks.push(redo.pop());save();}
   if(b.hasAttribute('data-clear')&&marks.length){redo=marks.slice().reverse();marks=[];save();}
  };
  function local(e){const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse());return [limit(p.x/width),limit(p.y/height)];}
  function append(p){
   if(draft.tool==='circle')draft.points[1]=p;
   else if(draft.points.length<1500&&Math.hypot(p[0]-draft.points.at(-1)[0],p[1]-draft.points.at(-1)[1])>.001)draft.points.push(p);
   render();
  }
  let pointer=null;
  svg.onpointerdown=e=>{
   if(locked||pointer!==null||e.button!==0)return;
   const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse());if(p.x<0||p.y<0||p.x>width||p.y>height)return;
   e.preventDefault();svg.focus();keyboard=false;pointer=e.pointerId;svg.setPointerCapture(pointer);cursor=local(e);draft={tool,points:[cursor,cursor]};render();
  };
  svg.onpointermove=e=>{if(pointer===e.pointerId&&draft){e.preventDefault();append(local(e));}};
  svg.onpointerup=e=>{if(pointer===e.pointerId){if(draft)append(local(e));pointer=null;commit();}};
  svg.onpointercancel=()=>{pointer=null;draft=null;render();};
  svg.onkeydown=e=>{
   if(locked)return;
   if(e.key==='Escape'&&draft){e.preventDefault();e.stopPropagation();draft=null;render();return;}
   if(e.code==='Space'){e.preventDefault();keyboard=true;if(draft)commit();else draft={tool,points:[cursor,cursor]};render();return;}
   const step=e.shiftKey ? .05 : .01,moves={ArrowLeft:[-step,0],ArrowRight:[step,0],ArrowUp:[0,-step],ArrowDown:[0,step]};
   if(moves[e.key]){e.preventDefault();keyboard=true;cursor=cursor.map((v,i)=>limit(v+moves[e.key][i]));if(draft)append(cursor);else render();}
  };
  const opened=dialog;
  opened.addEventListener('close',()=>{draft=null;opened.remove();if(dialog===opened)dialog=null;onChange();},{once:true});
 }
 async function payload(){
  if(!marks.length)return {};
  const source=target,value=data(),image=new Image();image.src=source.asset;
  try{await image.decode();}catch{throw Error('Cannot load the starting image for its marked guide. Your marks are still saved.');}
  if(!same(source,target))throw Error('The starting image changed. Review its marks before generating.');
  const scale=Math.min(1,1280/Math.max(image.naturalWidth,image.naturalHeight));
  const canvas=document.createElement('canvas');canvas.width=Math.max(1,Math.round(image.naturalWidth*scale));canvas.height=Math.max(1,Math.round(image.naturalHeight*scale));
  const ctx=canvas.getContext('2d');ctx.fillStyle='#fff';ctx.fillRect(0,0,canvas.width,canvas.height);ctx.drawImage(image,0,0,canvas.width,canvas.height);paint(ctx,value.marks,canvas.width,canvas.height);
  const guide=canvas.toDataURL('image/jpeg',.86);
  if(guide.length>2796227)throw Error('The marked guide is too large. Your marks are still saved.');
  return {annotations:value,annotation_guide:guide};
 }
 return {setTarget,restore,decorate,open,payload,hasMarks:()=>!!marks.length,count:()=>marks.length,notes:()=>notes,
  setLocked:value=>{locked=value;render();},status:()=>saveError||(marks.length?`${marks.length} marked area${marks.length===1?'':'s'} · Saved with this image`:'Circle or draw on the starting image'),
  close:()=>dialog?.close()};
}
window.DESKImageAnnotations={create,validMarks,pointInImage,paint};
})();
