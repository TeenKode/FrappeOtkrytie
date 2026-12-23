"""Exercise the asynchronous route/render predicates in a real, offline Chromium tab."""
import shutil
import sys
import unittest
from pathlib import Path
from playwright.sync_api import sync_playwright

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / "scripts"))
from form_smoke_readiness import EXACT, STUDENT_LIST, diagnosis, exact_label, open_document, ready_list

HTML = """<main></main><script>
const en='Student Email Address', ru='Электронная почта обучающегося';
const privateName='synthetic.private.1', privateText='synthetic.private.field';
let route=[], docNo=0, destResolve, initialRoute;
window.__ = () => frappe.boot.lang==='ru' ? ru : en;
const frm=(dt,name,lang) => {
    const span=document.createElement('span');
    span.textContent=lang==='ru'?ru:en;
    document.querySelector('main').replaceChildren(span);
    window.cur_frm={doctype:dt,doc:{name,__islocal:1},fields_dict:{email:{label_span:span}}};
};
window.frappe={boot:{sysdefaults:{setup_complete:true},lang:'ru'},
    get_route:()=>route,
    model:{
      with_doctype:()=>Promise.resolve(),
      get_new_doc:dt=>({name:privateName+(++docNo)})
    },
    set_route:async (kind,dt,name)=>{
      route=[kind,dt,name];
      // Like the pinned router, route can change before its render has finished.
      await Promise.resolve();
      frm(dt,name,frappe.boot.lang);
    }};
window.startDesk=target=>{
    route=[];window.cur_frm=null;window.cur_list=null;
    // Queued at startup while router.parse() is still unresolved.
    initialRoute=new Promise(resolve=>destResolve=resolve).then(()=>{
      route=target==='list'?['List','Student','List']:['Workspaces','Home'];
      cur_frm=null;document.querySelector('main').replaceChildren();
      if(target==='list')window.cur_list={doctype:'Student'};
    });
};
window.releaseDesk=async()=>{destResolve();await initialRoute};
window.rerender=frm;
</script>"""


class Readiness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw=sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        cls.b=cls.pw.chromium.launch(executable_path=shutil.which("google-chrome"))
        cls.addClassCleanup(cls.b.close)

    def page(self):
        p=self.b.new_page()
        self.addCleanup(p.close)
        p.set_content(HTML)
        return p

    def test_boot_before_route_reproduces_lost_form_and_list_gate(self):
        p=self.page()
        for lang in ("ru","en"):
            p.evaluate("lang=>frappe.boot.lang=lang", lang)
            p.evaluate("startDesk('home')")
            p.wait_for_function("()=>!!frappe.boot.sysdefaults.setup_complete")
            stale=open_document(p,"Student")
            p.evaluate("releaseDesk()")
            args=["Student",stale,"email","Student Email Address","Электронная почта обучающегося",lang]
            self.assertFalse(p.evaluate(EXACT,args),"queued native home navigation replaced the form")
            p.evaluate("startDesk('list')")
            self.assertFalse(p.evaluate(STUDENT_LIST,lang))
            p.evaluate("releaseDesk()")
            ready_list(p,lang)
            args[1]=open_document(p,"Student")
            exact_label(p,*args)
            self.assertFalse(p.evaluate(STUDENT_LIST,"en" if lang=="ru" else "ru"))

    def test_rejects_stale_doc_locale_label_and_detached_render_without_exposing_data(self):
        p=self.page()
        en,ru="Student Email Address","Электронная почта обучающегося"
        for bad in ("cur_frm.doc.name=privateName","cur_frm.doc.__islocal=0",
                    "route=['Form','Guardian',privateName]","frappe.boot.lang='en'",
                    "cur_frm.fields_dict.email.label_span.textContent=privateText",
                    "cur_frm.fields_dict.email.label_span.remove()"):
            p.evaluate("frappe.boot.lang='ru'")
            args=["Student",open_document(p,"Student"),"email",en,ru,"ru"]
            self.assertTrue(p.evaluate(EXACT,args))
            p.evaluate(bad)
            self.assertFalse(p.evaluate(EXACT,args))
            d=diagnosis(p,args)
            self.assertNotIn("synthetic.private",repr(d))
            self.assertTrue(all(type(v) is bool or v in ("Form","List","other","ru","en") for v in d.values()))
        p.set_default_timeout(100)
        with self.assertRaisesRegex(RuntimeError,"Student.email") as caught:
            exact_label(p,*args)
        self.assertNotIn("synthetic.private",str(caught.exception))
        self.assertNotIn(ru,str(caught.exception))
