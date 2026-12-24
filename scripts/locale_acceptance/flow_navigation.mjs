import fs from 'node:fs';import path from 'node:path';import vm from 'node:vm';import assert from 'node:assert/strict';
const dic=JSON.parse(fs.readFileSync(0,'utf8')),root=path.join(process.argv[2],'frappe/frappe'),read=p=>fs.readFileSync(path.join(root,p),'utf8');
const settings=read('public/js/frappe/ui/user_settings_dialog.js'),compose=read('public/js/frappe/views/communication.js'),bars=read('public/js/frappe/ui/sidebar/sidebar_manager.js'),dock=read('public/js/frappe/ui/sidebar/dock_manager.js');
for(const lang of ['ru','en']){
 let c=vm.createContext({window:{},$: {},frappe:{_messages:lang==='ru'?dic:{}}});c.jQuery=c.$;const run=t=>vm.runInContext(t,c);
 for(const f of ['public/js/frappe/format.js','public/js/frappe/translate.js'])run(read(f));c.__=c.window.__;
 const visible=read('public/js/frappe/ui/sidebar/sidebar.js').match(/name: "my-space",\s*label: (__\("My Space"\)),\s*icon: "user",\s*href: "(.*?)"/);assert.ok(visible);assert.equal(run(visible[1]),lang==='ru'?'Моё пространство':'My Space');assert.equal(visible[2],'/desk/private');
 const choice=settings.match(/\{ value: "Floating", label: (__\("Floating"\)) \}/);assert.ok(choice);assert.equal(run(choice[1]),lang==='ru'?'Выдвижная':'Floating');
 const switches=run(settings.match(/function _switches\(\) \{[\s\S]*?\n\}/)[0]+';_switches()').email;
 assert.deepEqual(Array.from(switches,s=>s.fieldname),['thread_notify','send_me_a_copy','send_read_receipt']);
 assert.equal(switches[2].description,lang==='ru'?'При отправке письма запрашивать у получателя уведомление о прочтении.':'Get notified when a recipient opens an email you send.');
 let value,hidden;const banner={find:()=>({text:s=>value=s}),toggleClass:(k,v)=>{assert.equal(k,'hidden');hidden=v;}};c.$banner=banner;
 const txt=compose.match(/const updateBanner = \(\) => \{[\s\S]*?\n\t\t\};/)[0];run(txt);
 for(const copy of [false,true])for(const receipt of [false,true]){
  c.fields={send_me_a_copy:{get_value:()=>copy},send_read_receipt:{get_value:()=>receipt}};run('updateBanner()');assert.equal(hidden,!copy&&!receipt);
  let en=copy&&receipt?'You will receive a copy of this email and a read receipt':copy?'You will receive a copy of this email':receipt?'You will receive a read receipt':'';
  let ru=copy&&receipt?'Вам будет отправлена копия письма, а у получателя будет запрошено уведомление о прочтении':copy?'Вам будет отправлена копия письма':receipt?'У получателя будет запрошено уведомление о прочтении':'';
  assert.equal(value,lang==='ru'?ru:en);
 }
 const fn=run('({'+bars.match(/\n\s*(copy\(\) \{[\s\S]*?\n\t\})\n/)[1]+'}).copy');
 const below={user:['the site\'s','вариант сайта'],site:['what the apps ship','вариант из приложений'],app:['the sidebar generated from this module\'s contents','панель, собранную из содержимого модуля']};
 for(const layer of ['user','site','app']){
  let v=fn.call({layer,app_of_sidebar:()=> 'APP-ID'});assert.equal(v.reset_title,lang==='ru'?'Сбросить эти настройки и восстановить '+below[layer][1]+'.':'Drop this arrangement and go back to '+below[layer][0]+'.');
  if(layer==='app')assert.ok(v.reset_confirm.includes('APP-ID')&&v.reset_done.includes('APP-ID'));
 }
 const tool=run('({'+dock.match(/\n\s*(hide_tooltip\(key, hidden\) \{[\s\S]*?\n\t\})\n/)[1]+'}).hide_tooltip');
 assert.equal(tool.call({layer:'app'},'ITEM-19',false),lang==='ru'?'Скрывать по умолчанию в приложении':'Ship this off by default');
 assert.equal(tool.call({layer:'site'},'ITEM-19',false),c.__('Hide'));assert.equal(tool.call({layer:'app'},'ITEM-19',true),c.__('Show'));
}
console.log('Actual sidebar/dock labels for 3 different layers; 8 mail banner combinations and native settings descriptors. No saved settings or mail.');
