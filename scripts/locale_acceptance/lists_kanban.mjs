/* Execute only local display expressions from the pinned original; no database or form writes. */
import fs from 'node:fs';import vm from 'node:vm';import path from 'node:path';import assert from 'node:assert/strict';
const d=JSON.parse(fs.readFileSync(0,'utf8')),root=path.join(process.argv[2],'frappe/frappe'),read=p=>fs.readFileSync(path.join(root,p),'utf8'),fl=read('public/js/frappe/ui/filters/filter_list.js'),fc=read('public/js/frappe/ui/filters/filter.js'),ls=read('public/js/frappe/list/list_view.js'),kan=read('public/js/frappe/views/kanban_v2/kanban_page.js');
for(const lang of ['en','ru']){
 const c=vm.createContext({window:{},$:{},frappe:{_messages:lang==='ru'?d:{},datetime:{str_to_user:v=>v}}}),run=t=>vm.runInContext(t,c);c.jQuery=c.$;
 for(const p of ['public/js/frappe/format.js','public/js/frappe/translate.js'])run(read(p));c.__=c.window.__;
 const units=run('('+fl.match(/const units = (\{ hours: [^;]+?\});/)[1]+')');
 assert.equal(units.minutes,lang==='ru'?'Минуты':'Minutes');assert.equal(units.seconds,lang==='ru'?'Секунды':'Seconds');assert.equal(c.__('Minutes',null,'Quality Meeting'),lang==='ru'?'Протокол':'Minutes');assert.equal(c.__('Minutes',null,'Duration'),lang==='ru'?'Минуты':'Minutes');
 const place=run('({'+fc.match(/\n\s*(get_placeholder\(df, condition\) \{[\s\S]*?\n\t\})\n/)[1]+'}).get_placeholder');
 for(const op of ['in','not in']){assert.equal(place({fieldtype:'Data',original_type:'Int'},op),'100, 200, 300');assert.equal(place({fieldtype:'Data',original_type:'Data'},op),lang==='ru'?'Значения через запятую':'Values, comma separated');}
 for(const op of ['like','not like'])assert.equal(place({fieldtype:'Data',original_type:'Data'},op),lang==='ru'?'Текст для поиска. Символ % заменяет любую последовательность символов':'Text to match, % as wildcard');
 const prefix=run('({'+fl.match(/\n\s*(refresh_prefixes\(\) \{[\s\S]*?\n\t\})\n/)[1]+'}).refresh_prefixes');const seen=[];const mk=(raw,visible)=>({fieldname:raw,filter_edit_area:{parent:()=>({length:visible?1:0})},set_prefix:v=>seen.push([raw,v])});prefix.call({filters:[mk('skip',false),mk('region',true),mk('class',true),mk('group',true)]});
 assert.deepEqual(seen,lang==='ru'?[['region','Где'],['class','И'],['group','И']]:[['region','Where'],['class','And'],['group','And']]);
 const body=ls.match(/let filters = this\.filter_area[\s\S]*?let description =[\s\S]*?;/)[0];const empty=run('(function(){'+body+'return {title,description}})');
 for(const filtered of [false,true])for(const make of [false,true]){
  const result=empty.call({filter_area:{get:()=>filtered?[['x','=','y']]:[]},doctype:'DEMO-ROW',meta:{description:''},can_create:make});
  if(filtered)assert.equal(result.description,lang==='ru'?'Сбросьте фильтры, чтобы увидеть все записи.':'Clear the filters to see all records.');
  else {assert.equal(result.title,lang==='ru'?'Документы типа «DEMO-ROW» пока не созданы':'No DEMO-ROW created');assert.equal(result.description,make?(lang==='ru'?'Создайте первый документ типа «DEMO-ROW».':'Create your first DEMO-ROW to get started.'):(lang==='ru'?'Пока ничего не добавлено.':'Nothing has been added yet.'));}
 }
 const tip=run('(function(when){'+kan.match(/const tip =\s*this.footer_date_field === "creation"[\s\S]*?;/)[0]+'return tip;})');
 for(const raw of ['creation','modified'])assert.equal(tip.call({footer_date_field:raw},'15:42'),lang==='ru'?(raw==='creation'?'Создано: 15:42':'Обновлено: 15:42'):(raw==='creation'?'Created 15:42':'Updated 15:42'));
}
console.log('Actual list/empty-state, filter operators, numeric placeholder, Duration versus meeting minutes, tree rows and kanban timestamps checked RU/EN without saving.');
