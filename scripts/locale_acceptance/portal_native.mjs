import fs from 'node:fs';import path from 'node:path';import vm from 'node:vm';import assert from 'node:assert/strict';
const d=JSON.parse(fs.readFileSync(0,'utf8')),apps=process.argv[2],fr=path.join(apps,'frappe/frappe'),read=p=>fs.readFileSync(path.join(fr,p),'utf8'),html=read('public/js/frappe/form/controls/html.js'),screen=read('public/js/frappe/list/list_view.js'),ex=read('core/page/component_explorer/component_explorer.js'),wf=JSON.parse(read('website/doctype/web_form/web_form.json')),hr=JSON.parse(fs.readFileSync(path.join(apps,'hrms/hrms/hr/doctype/hr_telemetry_milestone/hr_telemetry_milestone.json'),'utf8'));
assert.equal(hr.autoname,'field:event');assert.equal(hr.allow_rename,0);assert.ok(hr.fields.some(f=>f.fieldname==='event'&&f.unique===1));assert.ok(hr.permissions.some(p=>p.role==='System Manager'&&p.read===1&&p.report===1&&p.print===1));
for(const lang of ['ru','en']){
 const c=vm.createContext({window:{},$:{},frappe:{_messages:lang==='ru'?d:{},boot:{},ui:{form:{Control:class {}}},render:s=>s}}),run=t=>vm.runInContext(t,c);c.jQuery=c.$;
 for(const p of ['public/js/frappe/format.js','public/js/frappe/translate.js'])run(read(p));c.__=c.window.__;
 const captions=Array.from(ex.matchAll(/__\("Components"\)/g),m=>m[0]);assert.equal(captions.length,6);
 for(const expression of captions)assert.equal(run(expression),lang==='ru'?'Компоненты':'Components');
 for(const [app,dt,scope,ru] of [['education','fee_schedule','Fee Schedule','Позиции начисления'],['education','fee_structure','Fee Structure','Позиции начисления'],['education','fees','Fees','Позиции начисления'],['erpnext','bom','BOM','Компоненты']]){
  const rel=app==='education'?'education/education':'erpnext/manufacturing';
  const meta=JSON.parse(fs.readFileSync(path.join(apps,app,rel,'doctype',dt,dt+'.json'),'utf8'));
  const field=meta.fields.find(f=>f.label==='Components');assert.ok(field);assert.equal(meta.name,scope);
  assert.equal(c.__(field.label,null,meta.name),lang==='ru'?ru:'Components');
 }
 for(const p of ['public/js/frappe/ui/chart.js','public/js/frappe/widgets/chart_widget.js','public/js/frappe/widgets/number_card_widget.js']){
  const term='Its assets are missing. Build the app that ships it.';const expr=read(p).match(/description:\s*(frappe.boot.developer_mode\s*\? error.message\s*: __\("Its assets are missing. Build the app that ships it."\))/);assert.ok(expr,p);
  for(const developer_mode of [true,false]){c.frappe.boot.developer_mode=developer_mode;c.error={message:'UPSTREAM-DEMO'};assert.equal(run(expr[1]),developer_mode?'UPSTREAM-DEMO':lang==='ru'?'Нет необходимых файлов интерфейса. Соберите приложение, в которое входит этот компонент.':term);}
 }
 run(html);for(const f of ['condition_description','dynamic_filters_label']){
  const field=wf.fields.find(q=>q.fieldname===f);assert.equal(field.fieldtype,'HTML');const control=new c.frappe.ui.form.ControlHTML();control.df={...field};const out=control.get_content();assert.equal(control.df.options,field.options);
  assert.ok(out.startsWith('<label class="control-label">'+(lang==='ru'?(f==='condition_description'?'Фильтры':'Динамические фильтры'):(f==='condition_description'?'Filters':'Dynamic Filters'))+'</label>'));if(f==='condition_description')assert.ok(out.includes('<b>year = 2023</b>'));
 }
 const e=run('(function(){'+screen.match(/let filters = this\.filter_area[\s\S]*?let description =[\s\S]*?;/)[0]+'return {title,description}})');
 const src={filter_area:{get:()=>[]},doctype:hr.name,meta:{description:hr.description},can_create:false};const out=e.call(src);assert.equal(src.doctype,'HR Telemetry Milestone');assert.equal(out.description,lang==='ru'?d[hr.description]:hr.description);assert.ok(out.title.includes(lang==='ru'?'Отметка активации для телеметрии HR':'HR Telemetry Milestone'));
 const grouped=ex.match(/search_placeholder: (__\("Search 412 accounts\.\.\."\)),\s*options: (\[[\s\S]*?\n\t\t\t\t\t\t\t\]),/);assert.ok(grouped);const accts=run(grouped[2]);assert.deepEqual(Array.from(accts,g=>g.options.length),[2,1]);assert.equal(run(grouped[1]),lang==='ru'?'Поиск по счетам…':'Search 412 accounts...');assert.ok(ex.includes('Array.from({ length: 143 }'));
}
console.log('ControlHTML native + raw filter example, chart/card asset fallback, HR list metadata without telemetry, demodata 3 distinct accounts versus separate example of 143.');
