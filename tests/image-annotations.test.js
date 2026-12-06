/* Offline checks of coordinate scaling, draft persistence and API guide composition. */
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const calls=[],ctx={fillRect(){},drawImage(){calls.push('original')},beginPath(){},ellipse(...args){calls.push(args)},stroke(){calls.push('mark')}};
const canvas={getContext:()=>ctx,toDataURL:()=> 'data:image/jpeg;base64,fixture'};
const env={window:{},Image:class{naturalWidth=2000;naturalHeight=1000;async decode(){}},document:{createElement:()=>canvas}};
vm.runInNewContext(fs.readFileSync('ui-assets/image-annotations.js','utf8'),env);
const api=env.window.DESKImageAnnotations;
const marks=[{tool:'circle',points:[[.2,.3],[.4,.6]]}];
assert(api.validMarks(marks));assert(!api.validMarks([{tool:'circle',points:[[NaN,0],[1,1]]}]));
assert(!api.validMarks(Array(65).fill(marks[0])));
const map=new Map(),storage={setItem:(k,v)=>map.set(k,v),getItem:k=>map.get(k)};
const first={id:'a',sha256:'v1',asset:'parent.png'},second={...first,sha256:'v2'};
const editor=api.create({storage,scope:'camp'});editor.setTarget(first);
editor.restore({parent_asset:first,marks,notes:'Keep road'});assert.equal(editor.count(),1);
editor.setTarget(second);assert.equal(editor.count(),0);assert.equal(editor.notes(),'');
const reopened=api.create({storage,scope:'camp'});reopened.setTarget(first);
assert.equal(reopened.count(),1);assert.equal(reopened.notes(),'Keep road');
(async()=>{
 const payload=await reopened.payload();
 assert.equal(payload.annotations.parent_asset.sha256,'v1');assert.equal(payload.annotations.marks.length,1);
 assert.equal(canvas.width,1280);assert.equal(canvas.height,640);
 assert.equal(calls[0],'original');assert.equal(calls.at(-1),'mark');
 assert.deepEqual(calls[1].slice(0,4),[384,288,128,96]);
 const empty=api.create({storage,scope:'another'});empty.setTarget(first);assert.equal(Object.keys(await empty.payload()).length,0);
 console.log('Passed: image version isolation, saved marks and notes, scaled guide and original-first rendering.');
})().catch(e=>{console.error(e);process.exitCode=1});
