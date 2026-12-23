/* Offline display probes only. Never submit permissions, imports, settings or mail. */
import fs from 'node:fs';import path from 'node:path';import vm from 'node:vm';import assert from 'node:assert/strict';
const dic=JSON.parse(fs.readFileSync(0,'utf8')),root=path.join(process.argv[2],'frappe/frappe'),read=p=>fs.readFileSync(path.join(root,p),'utf8');
const grid=read('public/js/frappe/form/grid_import.js'),tree=read('public/js/frappe/data_import/import_tree_preview.js'),desk=read('core/page/dashboard_view/dashboard_view.js'),perms=read('public/js/frappe/ui/permission_dialog.js');
for(const lang of ['ru','en']){
 const $={};const c=vm.createContext({window:{},$,jQuery:$,frappe:{_messages:lang==='ru'?dic:{}}});const run=t=>vm.runInContext(t,c);
 for(const f of ['public/js/frappe/format.js','public/js/frappe/translate.js'])run(read(f));c.__=c.window.__;
 const sec=run(perms.match(/const PERM_SECTIONS = [\s\S]*?\n\];/)[0]+'; PERM_SECTIONS'),flags=Object.fromEntries(sec.flatMap(s=>s.flags.map(f=>[f.name,f.description])));
 assert.deepEqual(Object.keys(flags),['read','write','create','delete','submit','cancel','amend','select','mask','report','export','import','share','print','email']);
 assert.equal(flags.select,lang==='ru'?'Разрешает находить и выбирать записи в других формах. Саму запись открыть для просмотра это право не позволяет.':'Allows the user to search and select records in other forms. This does not allow the user to view the record itself.');
 assert.equal(flags.submit,lang==='ru'?'Разрешает пользователю проводить документы.':'Allows the user to submit documents.');
 const footer=tree.match(/const footer\s*=([^;]+);/)[1],warn=tree.match(/const warning_label\s*=([^;]+);/)[1];
 const gridFn=grid.match(/\n\s*(import_count_hint\(\) \{[\s\S]*?\n\t\})\n/)[1];run(grid.match(/const INSERT = [^;]+;\nconst UPDATE = [^;]+;\nconst UPSERT = [^;]+;/)[0]);let seen=0;
 for(const n of [0,1,2,5,21]){
  c.total_nodes=n;c.warning_count=n;assert.equal(run(footer),lang==='en'?(n===1?'1 node':`Tree preview of ${n} nodes`):(n===1?'1 узел':`Предпросмотр дерева (узлов: ${n})`));assert.equal(run(warn),lang==='en'?(n===1?'1 warning found.':`${n} warnings found.`):(n===1?'Найдено 1 предупреждение.':`Найдено предупреждений: ${n}.`));
  for(const mode of ['INSERT','UPDATE','UPSERT']){
   const t=run(mode);const obj={state:{import_type:t},get_rows_to_apply:()=>['ROW-X'],get_import_counts(rows){assert.deepEqual(rows,['ROW-X']);seen++;return {insert:n,update:n+1}}};
   const out=run('({'+gridFn+'}).import_count_hint').call(obj);
   const explain=mode==='INSERT'?(n===1?['1 row will be inserted.','Будет добавлена 1 строка.']:[n+' rows will be inserted.','Строк к добавлению: '+n+'.']):mode==='UPDATE'?(n===0?['1 row will be updated.','Будет обновлена 1 строка.']:[(n+1)+' rows will be updated.','Строк к обновлению: '+(n+1)+'.']):(n===1?['1 row will be inserted and 2 updated.','Будет добавлена 1 строка. Строк к обновлению: 2.']:[n+' rows will be inserted and '+(n+1)+' updated.','Строк к добавлению: '+n+', к обновлению: '+(n+1)+'.']);assert.equal(out,explain[lang==='ru'?1:0]);assert.equal(obj.state.import_type,t);
  }
 }
 assert.equal(seen,15);
 let title,crumb,route,screen;c.page={set_breadcrumbs(v){crumb=v[0].label}};c.content={append(v){screen=v}};c.frappe.utils={set_title(v){title=v}};c.frappe.ui={empty_state(v){return v}};c.frappe.set_route=(...args)=>route=args;
 run(desk.match(/function show_missing\(name\) \{[\s\S]*?\n\t\}/)[0]+';show_missing("DEMO-01")');assert.equal(crumb,'DEMO-01');assert.ok(title);assert.equal(screen.title,lang==='ru'?'Панель «DEMO-01» не найдена':'No dashboard named DEMO-01');screen.actions[0].onclick();assert.deepEqual(route,['List','Dashboard']);
}
console.log('Core: native flag descriptors, tree counts, 30 grid previews, missing dashboard navigation RU/EN; no site called.');
