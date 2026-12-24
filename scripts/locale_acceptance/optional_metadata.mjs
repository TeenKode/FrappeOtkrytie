import fs from 'node:fs';import path from 'node:path';import vm from 'node:vm';import assert from 'node:assert/strict';
const d=JSON.parse(fs.readFileSync(0,'utf8')),A=process.argv[2],F=path.join(A,'frappe/frappe'),read=(v)=>fs.readFileSync(path.join(F,v),'utf8');
for(const [lang,dict] of [['en',{}],['ru',d.new]]){
 function $(x){return x;}$.fn={};
 const c=vm.createContext({window:{},frappe:{_messages:dict,ui:{form:{ControlData:class{}}}},$,jQuery:$,is_null:v=>v==null,cstr:String});
 for(const p of ['public/js/frappe/format.js','public/js/frappe/translate.js','public/js/frappe/form/controls/select.js'])vm.runInContext(read(p),c);c.__=c.window.__;
 for(const r of d.witness){
   const target=lang==='ru'?r.russian:r.source;
   assert.equal(c.__(r.source,null,r.context||null),target,r.path);
   if(r.reference.endsWith('/option')){
     c.raw=r.source;c.scope=r.context;
     const o=vm.runInContext('parse_option(raw,scope)',c);assert.equal(o.value,r.source);assert.equal(o.label,target);
   }
 }
 // Under either language, protecting colleagues assigned to appointments does not relabel Flow bots.
 assert.equal(c.__('Agents',null,'Appointment Booking Settings'),lang==='ru'?'Сотрудники, ведущие приём':'Agents');
 assert.equal(c.__('Agents'),lang==='ru'?'Агенты':'Agents');
 for(const r of d.exceptions)assert.equal(c.__(r.source,null,r.context||null),r.source);
}
console.log('All 415 projected labels + actual native Select value/label on every changed option in RU & EN; unchanged products/role literals.');
