import fs from 'node:fs';import path from 'node:path';import vm from 'node:vm';import assert from 'node:assert/strict';
const d=JSON.parse(fs.readFileSync(0,'utf8')),apps=process.argv[2],f=path.join(apps,'frappe/frappe'),read=x=>fs.readFileSync(path.join(f,x),'utf8');
for(const [lang,dict] of [['ru',d.new],['en',{}]]){
 let shown,html,logMessage,defs;
 const $=arg=>({appendTo(target){if(typeof arg==='string'&&arg.startsWith('<div>'))logMessage=arg;return this}});$.extend=Object.assign;$.fn={};
 const c=vm.createContext({window:{},$,jQuery:$,hrms:{},cur_list:{page:{sidebar:{}}},frappe:{_messages:dict,provide(){},boot:{developer_mode:false},ui:{form:{on:(key,v)=>{if(key==='Workspace')defs=v},ControlData:class{}}},model:{can_write:()=>true},utils:{logtypes:{},comma_and:x=>x.join(', ')},msgprint:v=>shown=v,router:{slug:()=> 'sample-workspace'}},is_null:v=>v==null,cstr:String});
 for(const p of ['public/js/frappe/format.js','public/js/frappe/translate.js','public/js/frappe/form/controls/select.js','desk/doctype/workspace/workspace.js','public/js/frappe/logtypes.js'])vm.runInContext(read(p),c);c.__=c.window.__;
 for(const r of d.rows)assert.equal(c.__(r.source),lang==='ru'?r.russian:r.source);
 // Actual stock forms; objects record output but cannot route, change a document, or send mail.
 const link={attr(){return this}};defs.refresh({enable_save(){},trigger(){},doc:{public:false,name:'0001',for_user:''},sidebar:{add_user_action(){return link}},layout:{message:{empty(){}},show_message:m=>html=m}});
 assert.ok(html.includes('<a href="/desk/private/sample-workspace">'+(lang==='ru'?'откройте рабочую область':'visit the workspace')+'</a>'));assert.ok(html.includes(lang==='ru'?'нажмите на три точки':'click on the three dots'));
 for(const ndays of [1,2,21]){
  c.frappe.db={get_value:()=>Promise.resolve({message:{days:ndays}})};c.frappe.utils.logtypes.show_log_retention_message('Log-01');await new Promise(r=>setImmediate(r));
  assert.ok(logMessage.includes(lang==='ru'?'Срок хранения записей «Log-01»: '+ndays+' дн.':'Log-01 records are retained for '+ndays+' days.'));
  assert.ok(logMessage.includes('/desk/log-settings'));
 }
 vm.runInContext(fs.readFileSync(path.join(apps,'hrms/hrms/public/js/utils/index.js'),'utf8'),c);
 for(const process of [false,true]){
  c.hrms.notify_bulk_action_status('Raw DocType',['Employee-01'],[],process);
  const action=c.__(process?'process':'create/submit');
  assert.ok(shown.message.includes(lang==='ru'?'операция: '+action+'; документ: Raw DocType':'Failed to '+action+' Raw DocType for employees:'));
  assert.ok(shown.message.includes('Error Log?reference_doctype=Raw DocType'));assert.ok(shown.message.includes('Employee-01'));assert.equal(shown.indicator,'red');
 }
 c.raw='Employee Advance';c.ctx='Journal Entry Account';const opt=vm.runInContext('parse_option(raw,ctx)',c);
 assert.equal(opt.label,lang==='ru'?'Аванс сотруднику на расходы':'Employee Advance');assert.equal(opt.value,'Employee Advance');
 // Reuse the actual no-rows notification branch including the disabled state.
 const notes=read('desk/page/notifications/notifications.vue'),mx=notes.match(/!view\s*\? __\("Notifications are turned off for you"\)\s*:\s*active_tab === "Unread"\s*\? __\("You're caught up"\)\s*:\s*__\("No read notifications"\)/);assert.ok(mx);
 for(const [v,tab,k] of [[false,'Unread','Notifications are turned off for you'],[true,'Unread',"You're caught up"],[true,'Read','No read notifications']]){c.view=v;c.active_tab=tab;assert.equal(vm.runInContext(mx[0],c),c.__(k))}
 const grid=read('public/js/frappe/form/grid.js');
 assert.ok(grid.includes('frappe.model.set_value(doc.doctype, doc.name, fieldname, update_value)')&&grid.includes('this.frm && this.frm.dirty()'));
 for(const n of [1,2,5]){const name=c.__(n===1?'row':'rows'),s=c.__('Updated {0} selected {1}. Save the form to keep changes.',[n,name]);assert.ok(s.includes(String(n)));assert.ok(s.includes(name));if(lang==='ru')assert.ok(s.endsWith('Сохраните форму.'))}
}
console.log('Real Desk Workspace, HR failure, retention & Select displays exercised RU/EN; raw IDs and links unchanged.');
