import fs from 'node:fs';import vm from 'node:vm';import path from 'node:path';import assert from 'node:assert/strict';
const d=JSON.parse(fs.readFileSync(0,'utf8')),root=path.join(process.argv[2],'frappe/frappe'),read=p=>fs.readFileSync(path.join(root,p),'utf8'),billing=read('public/js/billing.bundle.js'),attach=read('public/js/frappe/form/sidebar/attachments.js'),widget=read('public/js/frappe/widgets/widget_dialog.js'),store=read('public/js/form_builder/store.js');
for(const lang of ['en','ru']){
 const c=vm.createContext({window:{},$:{},frappe:{_messages:lang==='ru'?d:{}}}),run=t=>vm.runInContext(t,c);c.jQuery=c.$;
 for(const p of ['public/js/frappe/format.js','public/js/frappe/translate.js'])run(read(p));c.__=c.window.__;
 for(const kind of ['Sidebar','Cloud']){
  const name='get'+kind+'TrialTitle';const fn=run(billing.match(new RegExp('function '+name+'\\(days_left\\) \\{[\\s\\S]*?\\n\\}'))[0]+';'+name);
  for(const n of [0,1,2,5,21]){
   const t=fn(n);let ru=kind==='Cloud'?'Ваш пробный период заканчивается':'Пробный период заканчивается',en=kind==='Cloud'?'Your trial ends':'Trial ends';assert.equal(t,lang==='en'?en+(n===0?' today':n===1?' in 1 day':' in '+n+' days'):n<2?ru+(n===0?' сегодня':' через день'):(kind==='Cloud'?'До конца вашего пробного периода осталось дней: ':'До конца пробного периода осталось дней: ')+n);
  }
 }
 const ev=attach.match(/let note = "";[\s\S]*?\n\t\t\}\n\n\t\treturn/)[0].replace(/\n\n\t\treturn$/,'');
 Object.assign(c,{format_count:n=>n,visible_row_count:5,total_rows:15,visible_column_count:4,total_columns:12});
 for(const row of [false,true])for(const col of [false,true]){
  c.is_row_truncated=row;c.is_column_truncated=col;const got=run('(()=>{'+ev+';return note})()');
  const expected=row?(col?['Showing 5 of 15 rows and 4 of 12 columns.','Показаны строки: 5 из 15, столбцы: 4 из 12.']:['Showing 5 of 15 rows.','Показаны строки: 5 из 15.']):col?['Showing 4 of 12 columns.','Показаны столбцы: 4 из 12.']:['',''];assert.equal(got,expected[lang==='ru'?1:0]);
 }
 const gt=run('({'+widget.match(/\n\s*(get_type_label\(\) \{[\s\S]*?\n\t\})\n/)[1]+'}).get_type_label');
 for(const [key,val] of Object.entries({shortcut:['shortcut','ярлык'],quick_list:['quick list','быстрый список'],number_card:['number card','числовая карточка'],custom_block:['custom block','пользовательский блок']}))assert.equal(gt.call({type:key}),val[lang==='ru'?1:0]);
 for(const [key,ct,v] of [['Delete page','Button text','Удалить страницу'],['Delete Page','Title of confirmation dialog','Удалить страницу'],['Delete entire page with fields','Button text','Удалить всю страницу вместе с полями']]){
   const expr='__('+JSON.stringify(key)+', null, '+JSON.stringify(ct)+')';assert.ok(store.includes(expr));assert.equal(run(expr),lang==='ru'?v:key);assert.equal(c.__(key),key);
 }
}
console.log('Attachment preview row/column limits, genuine keys and scoped form-builder captions, cloud trial day labels. No upload, delete, subscription or remote actions.');
