const fs=require('node:fs'),p=require('node:path'),vm=require('node:vm'),a=require('node:assert/strict');let n=0;const [apps,fixture]=process.argv.slice(2),{D,options}=JSON.parse(fs.readFileSync(fixture));let truth=0;
for(const lg of ['ru','en']){const root=p.join(apps,'frappe'),F={_messages:lg==='ru'?D:{},automation_flow:{},provide:()=>{},ui:{form:{on:()=>{}}}},ctx=vm.createContext({frappe:F,jQuery:{},URLSearchParams});ctx.$=ctx.jQuery;ctx.window=ctx;
 for(const f of ['format.js','translate.js'])vm.runInContext(fs.readFileSync(p.join(root,'frappe/public/js/frappe',f),'utf8'),ctx);
 vm.runInContext(fs.readFileSync(p.join(root,'frappe/automation/doctype/automation_flow/automation_flow.js'),'utf8'),ctx);let selects={},rendered;
 const frm={set_df_property:(name,prop,x)=>{selects[name]=x},fields_dict:{actions:{grid:{update_docfield_property:(name,prop,x)=>{a.equal(name,'action_type');a.equal(prop,'options');n+=2;rendered=x}}}}};
 F.automation_flow.set_select_options(frm,{actions:options,fields:[{fieldname:'demo_date',fieldtype:'Date',label:'Demo Date'}]});a.equal(rendered.length,8);a.equal(rendered[0],'');n+=2;
 options.forEach(({label,action_type},i)=>{a.equal(rendered[i+1].label,lg==='ru'?D[label]:label);a.equal(rendered[i+1].value,action_type);n+=2;});
 a.equal(selects.trigger_field[1].value,'demo_date');a.ok(selects.date_field.some(x=>x.value==='demo_date'));n+=2;truth++;
}console.log(JSON.stringify({desk_states:truth,assertions:n,executed_actions:0,requests:0}));
