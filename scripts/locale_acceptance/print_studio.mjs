import fs from 'node:fs';import path from 'node:path';import vm from 'node:vm';import assert from 'node:assert/strict';
const d=JSON.parse(fs.readFileSync(0,'utf8')),root=path.join(process.argv[2],'frappe/frappe'),read=p=>fs.readFileSync(path.join(root,p),'utf8');
const model=read('public/js/frappe/model/model.js'),types=model.match(/no_value_type:\s*(\[[\s\S]*?\])/);assert.ok(types);
for(const [lang,dic] of [['ru',d.new],['en',{}]]){
 const $={};const c=vm.createContext({window:{},$,jQuery:$,frappe:{_messages:dic,model:{no_value_type:vm.runInNewContext(types[1])}}});
 for(const f of ['public/js/frappe/format.js','public/js/frappe/translate.js'])vm.runInContext(read(f),c);c.__=c.window.__;
 const erp=fs.readFileSync(path.join(process.argv[2],'erpnext/erpnext/subcontracting/doctype/subcontracting_inward_order/subcontracting_inward_order.js'),'utf8');
 const menu=erp.match(/frm[.]add_custom_button\(\s*__\("Material from Customer"\),\s*\(\) => frm[.]events[.]make_stock_entry\(frm\),\s*__\("Receive"\)\s*\);/),primary=erp.match(/frm[.]page[.]set_inner_btn_group_as_primary\(__\("Receive"\)\);/);
 assert.ok(menu&&primary);let group,highlight;c.frm={events:{make_stock_entry(){throw Error('Not invoked')}},add_custom_button:(_label,_cb,g)=>group=g,page:{set_inner_btn_group_as_primary:g=>highlight=g}};vm.runInContext(menu[0]+primary[0],c);
 assert.equal(group,lang==='ru'?'Приём':'Receive');assert.equal(highlight,group);
 const vue=fs.readFileSync(path.join(process.argv[2],'frappe/ui/src/components/EmailAccounts/AccountList.vue'),'utf8'),head=vue.match(/<span[^>]*>\{\{\s*(__\("Receive"\))\s*\}\}<\/span>/),toggle=vue.match(/<Switch[^>]*?:aria-label="(__\('Receive'\))"[\s\S]*?\/>/);assert.ok(head&&toggle);
 assert.equal(vm.runInContext(head[1],c),group);assert.equal(vm.runInContext(toggle[1],c),group);
 assert.ok(toggle[0].includes('Boolean(account.enable_incoming)')&&toggle[0].includes("toggle(account, 'enable_incoming', on)"));
 assert.equal(c.__('Receive',null,'Payment Entry'),lang==='ru'?'Получение':'Receive');
 const payment=JSON.parse(fs.readFileSync(path.join(process.argv[2],'erpnext/erpnext/accounts/doctype/payment_entry/payment_entry.json'),'utf8'));assert.ok(payment.fields.find(f=>f.fieldname==='payment_type').options.split('\n').includes('Receive'));
 const dir='public/js/print_format_builder/';for(const file of ['fieldtypes.js','layout.js','utils.js']){
   let text=read(dir+file).replace(/^import[\s\S]*?from "\.\/(?:layout|fieldtypes)";/gm,'').replace(/^export /gm,'');vm.runInContext(text,c);
 }
 const meta={fields:[{fieldname:'ok',fieldtype:'Data',label:'Shown'}, {fieldname:'hidden',fieldtype:'Data',label:'Secret',print_hide:1},{fieldname:'no_caption',fieldtype:'Data',label:''},{fieldtype:'Data',label:'No fieldname'},{fieldname:'press',fieldtype:'Button',label:'Action'},{fieldname:'s',fieldtype:'Section Break',label:'Empty area'},{fieldname:'h',fieldtype:'HTML',label:'Ignored HTML'}]};
 const layout=c.create_default_layout(meta,{}),fields=Array.from(layout.sections.flatMap(s=>s.columns.flatMap(t=>t.fields.map(f=>f.fieldname))));
 assert.deepEqual(fields,['ok']);assert.equal(layout.sections.length,1);assert.equal(meta.fields[1].fieldname,'hidden');
 const setup=read(dir+'components/editor/PrintFormatSetup.vue'),k='Pre-filled with all document fields. Customize from there.';assert.ok(setup.includes(k));assert.equal(c.__(k),lang==='ru'?'В макет включены поля документа, доступные для печати. Их состав и расположение можно изменить.':k);
 const shared=read('printing/doctype/print_settings/print_settings.js'),fx=shared.match(/const formats = [^;]+;/),message=shared.match(/const message =\s*count === 1[\s\S]*?;/);assert.ok(fx&&message);
 for(const n of [1,2,5,21]){
   c.count=n;const v=vm.runInContext('(()=>{'+fx[0]+message[0]+'return message;})()',c);
   if(lang==='en')assert.equal(v,n===1?'1 print format still uses wkhtmltopdf.':n+' print formats still use wkhtmltopdf.');
   else assert.equal(v,'По-прежнему используется wkhtmltopdf ('+(n===1?'1 печатная форма':'Печатных форм: '+n)+').');
 }
}
console.log('Stock print layout excludes hidden, unprintable and unnamed fields, preserves source objects; actual composed singular/plural renderer messages RU+EN.');
