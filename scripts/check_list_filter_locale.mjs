// Read-only standalone check with pinned stock Frappe JavaScript and the
// effective merged catalogue produced by native_locale_audit.py. No site/DB.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {join} from "node:path";
import vm from "node:vm";
const [apps] = process.argv.slice(2);
const input = JSON.parse(readFileSync(0, "utf8"));
const scope = join(apps, "frappe/frappe/public/js/frappe");
globalThis.window = globalThis;
globalThis.frappe = {_messages: Object.create(null)};
vm.runInThisContext(readFileSync(join(scope,"translate.js"),"utf8"));
const moduleBytes = readFileSync(join(scope,"list/list_filter/list_filter_api.js"));
const {ListFilterAPI} = await import("data:text/javascript;base64,"+moduleBytes.toString("base64"));
assert.equal(input.length, 106);
assert.equal(new Set(input.map(r=>r.path)).size, 106);
const presets = input.map(({path,text,russian}) => {
    const doc = JSON.parse(readFileSync(join(apps,"erpnext",path),"utf8"));
    assert.equal(doc.doctype,"List Filter");
    assert.equal(doc.is_standard,1);
    assert.equal(doc.filter_name,text);
    assert.match(russian,/[а-яё]/iu);
    return [Object.freeze(doc),russian];
});
for (const [doc,label] of presets) frappe._messages[doc.filter_name]=label;
for (const [doc,label] of presets) {
    assert.equal(ListFilterAPI.get_layout_label(doc),label);
    assert.equal(ListFilterAPI.get_layout_label({...doc,is_standard:0}),doc.filter_name);
}
assert.equal(frappe._messages["In Use"],"Используется");
assert.equal(__("Asset-In Use"),"Asset-In Use");
frappe._messages=Object.create(null);
for (const [doc] of presets) assert.equal(ListFilterAPI.get_layout_label(doc),doc.filter_name);
console.log("Pinned native JS: 106/106 standard RU captions, 106/106 EN fallbacks and 106/106 personal captions; no document writes.");
