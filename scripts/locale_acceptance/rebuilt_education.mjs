import fs from 'node:fs';import path from 'node:path';import vm from 'node:vm';import assert from 'node:assert/strict';
const a=process.argv[2],d=JSON.parse(fs.readFileSync(0,'utf8')),root=path.join(a,'frappe/frappe'),read=(f)=>fs.readFileSync(path.join(root,f),'utf8');
for(const [lang,dic] of [['en',{}],['ru-before',d.old],['ru',d.new]]){
 const $={},c=vm.createContext({window:{},$,jQuery:$,frappe:{_messages:dic,ui:{form:{Control:class{}}},listview_settings:{}}});
 for(const f of ['public/js/frappe/format.js','public/js/frappe/translate.js','public/js/frappe/microtemplate.js','public/js/frappe/form/controls/html.js'])vm.runInContext(read(f),c);c.__=c.window.__;
 for(const [k,v] of Object.entries(d.pairs))assert.equal(c.__(k),lang==='ru'?v:k);
 for(const [context,key,v] of d.coreRows)assert.equal(c.__(key,null,context||null),lang==='ru'?v:key);
 const hr=fs.readFileSync(path.join(a,'hrms/hrms/public/js/erpnext/employee_overview.js'),'utf8'),span=hr.match(/center:\s*(\{\s*value: String\(a\.marked\),\s*label: a\.marked === 1 \? __\("day"\) : __\("days"\),\s*\})/);assert.ok(span);
 for(const n of [0,1,2,5,21]){c.a={marked:n};const center=vm.runInContext('('+span[1]+')',c);assert.equal(center.value,String(n));assert.equal(center.label,lang==='ru'?(n===1?'день':'дн.'):(n===1?'day':'days'))}
 for(const [f,id] of [['email/doctype/notification/notification.json','html_7'],['integrations/doctype/webhook/webhook.json','html_condition']]){
   const df=JSON.parse(read(f)).fields.find(r=>r.fieldname===id),ctrl=new c.frappe.ui.form.ControlHTML();ctrl.df=df;const html=ctrl.get_content();
   assert.ok(html.includes('<strong>'+(lang==='ru'?'Примеры условий':'Condition Examples')+':</strong>'));
   assert.ok(html.includes('doc.status=="Open"')&&html.includes('doc.due_date==nowdate()')&&html.includes('doc.total &gt; 40000'));
 }
 const s=fs.readFileSync(path.join(a,'education/education/education/doctype/student_applicant/student_applicant_list.js'),'utf8');vm.runInContext(s,c);let indicator=c.frappe.listview_settings['Student Applicant'].get_indicator({application_status:'Applied'});assert.deepEqual(Array.from(indicator),['Applied','orange','application_status,=,Applied']);
}
console.log('All native JS lookups; two true stock nested forms and unchanged applicant status/filter.');
