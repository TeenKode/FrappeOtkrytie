"""Disposable synthetic native roster exercise. Not a production command."""
import csv,io,os,sys,time,hashlib
import frappe
from frappe.core.doctype.data_import.exporter import Exporter
from frappe.core.doctype.data_import.data_import import form_start_import,get_preview_from_template
from frappe.utils import cint
from otkrytie.school_foundation.education import email_plan
from otkrytie.school_foundation.year_move import plan_year_move
from otkrytie.school_foundation.year_move_review import verify_year_move
SITE="school-smoke.localhost"
if sys.argv[1:] != [SITE] or os.environ.get("OTKRYTIE_DISPOSABLE_TEST") != "1":
 raise SystemExit("Run only on the explicit disposable synthetic school site")
frappe.init(site=SITE,sites_path=os.environ["SITES_PATH"]);frappe.connect()
assert os.environ.get("OTKRYTIE_DISPOSABLE_TEST")=="1"
frappe.set_user("Administrator")
assert frappe.conf.developer_mode and frappe.get_all("Company",pluck="name")==["Smoke School"]
def new(dt,**kw):
 return frappe.get_doc(dict(doctype=dt,**kw)).insert()
def state(ids,groups):
 students={id:[str(frappe.db.get_value("Student",id,"joining_date")),str(frappe.db.get_value("Student",id,"creation")),str(frappe.db.get_value("Student",id,"date_of_leaving")),str(frappe.db.get_value("Student",id,"modified"))] for id in ids}
 old={}
 for key in groups:
  doc=frappe.get_doc("Student Group",key)
  old[key]=[(r.name,r.student,r.active,r.group_roll_number) for r in doc.students]
 return students,old
def count():
 return {k:frappe.db.count(k) for k in ("Student","Guardian","Employee","Student Group","Program Enrollment","Course Enrollment","Sales Invoice","Sales Order","User","Instructor","Customer")}
def settings():
 return {k:cint(frappe.db.get_single_value("Education Settings",k)) for k in ("validate_batch","validate_course","user_creation_skip","academic_term_reqd")}
try:
 t=time.monotonic()
 config=settings()
 print("SETTINGS",config,flush=True)
 assert not config["validate_batch"],"Configured batch validation requires enrollments; don't change settings."
 assert email_plan()["mode"]=="active"
 uid=frappe.generate_hash(length=6)
 before=count()
 dept0=frappe.get_value("Department",{"company":"Smoke School","is_group":0},"name")
 assert dept0
 # Add a second fictional teaching department; use the existing organization's root.
 root=frappe.db.get_value("Department",dept0,"parent_department")
 # A global root can be company-independent; reuse the actual existing parent.
 dept1=new("Department",department_name=f"Pilot Branch {uid}",company="Smoke School",parent_department=root,is_group=0).name
 p4=new("Program",program_name=f"Pilot 4 {uid}",department=dept0).name
 p5=new("Program",program_name=f"Pilot 5 {uid}",department=dept1).name
 pg=new("Program",program_name=f"Pilot preschool {uid}",department=dept0).name
 p1=new("Program",program_name=f"Pilot 1 {uid}",department=dept1).name
 a=new("Academic Year",academic_year_name=f"Pilot previous {uid}",year_start_date="2025-09-01",year_end_date="2026-08-31").name
 b=new("Academic Year",academic_year_name=f"Pilot next {uid}",year_start_date="2026-09-01",year_end_date="2027-08-31").name
 batchA=new("Student Batch Name",batch_name=f"Pilot A {uid}").name
 batchB=new("Student Batch Name",batch_name=f"Pilot B {uid}").name
 def child(i,join="2022-09-01"):
  return new("Student",first_name=f"Pilot{i}",last_name=uid,gender="Female",date_of_birth="2015-05-10",joining_date=join,student_email_id=None).name
 oldkids=[child(i) for i in range(120)]
 newcomers=[child(120+i,"2026-09-01") for i in range(3)]
 # Use real native source group docs and real generated child rows.
 def group(n,p,ba,kids,year=a):
  return new("Student Group",student_group_name=n,academic_year=year,group_based_on="Batch",program=p,batch=ba,students=[dict(student=s,active=1) for s in kids])
 olds=[group(f"Pilot 4A old {uid}",p4,batchA,oldkids[:40]),group(f"Pilot 4B old {uid}",p4,batchB,oldkids[40:80]),group(f"Pilot KG old {uid}",pg,batchA,oldkids[80:])]
 prior=state(oldkids+newcomers,[g.name for g in olds])
 pre=count()
 print("SOURCE",len(oldkids),len(newcomers),len(olds),"setup seconds",round(time.monotonic()-t,2),flush=True)
 # Explicit decisions (not inferred from label): leave/out -> no new group, repeat
 # -> grade 4, school transfer -> Grade 5 another department, incoming -> explicit.
 # For school use these decisions must be operator input; this is synthetic rehearsal.
 exits={oldkids[1],oldkids[41],oldkids[81]}
 repeat={oldkids[2],oldkids[42]}
 redistributed={oldkids[3],oldkids[4]}
 targets=[
  (f"Pilot 5A new {uid}",p5,batchA,[x for x in oldkids[:40] if x not in exits|repeat|redistributed]+[newcomers[0]]),
  (f"Pilot 5B new {uid}",p5,batchB,[x for x in oldkids[40:80] if x not in exits|repeat]+[x for x in oldkids[:40] if x in redistributed]+[newcomers[1]]),
  (f"Pilot 4A repeat {uid}",p4,batchA,sorted(repeat)),
  (f"Pilot 1A new {uid}",p1,batchA,[x for x in oldkids[80:] if x not in exits]+[newcomers[2]]),
 ]
 assigned=[id for _,_,_,kids in targets for id in kids]
 assert len(assigned)==len(set(assigned))==len(oldkids)-len(exits)+len(newcomers)
 assert set(assigned)==(set(oldkids)-exits)|set(newcomers)
 fields={"Student Group":["name","student_group_name","academic_year","group_based_on","program","batch"],"students":["student","active"]}
 exporter=Exporter("Student Group",fields,export_data=False)
 headings=[f.child_table_df.fieldname+'.'+f.fieldname if f.is_child_table_field else f.fieldname for f in exporter.fields]
 destinations=[dict(name=n,program=p,batch=ba) for n,p,ba,_ in targets]
 routes=[dict(source=group.name,target=destinations[idx]["name"]) for group,idx in zip(olds,(0,1,3))]
 exceptions=[dict(student=s,target=None,reason="выбыл") for s in sorted(exits)]
 exceptions += [dict(student=s,target=destinations[2]["name"],reason="повтор класса") for s in sorted(repeat)]
 exceptions += [dict(student=s,target=destinations[1]["name"],reason="смена группы") for s in sorted(redistributed)]
 new_students=[dict(student=s,target=destinations[idx]["name"]) for s,idx in zip(newcomers,(0,1,3))]
 params=dict(source_year=a,target_year=b,targets=destinations,routes=routes,exceptions=exceptions,new_students=new_students)
 frappe.db.commit()
 frappe.db.sql("START TRANSACTION READ ONLY")
 try:
  report=plan_year_move(**params)
  assert report["status"]=="ready",report["issues"]
  assert "csv" not in report
  plan=plan_year_move(**params,include_csv=True)
  assert plan["status"]=="ready",plan["issues"]
  assert plan==plan_year_move(**params,include_csv=True)
  assert len(plan["targets"])==4 and len(plan["excluded"])==3
  csv_text=plan["csv"]
  assert hashlib.sha256(csv_text.encode()).hexdigest()==plan["csv_sha256"]
  rows=list(csv.reader(io.StringIO(csv_text)))
  assert rows[0]==headings and len(rows)==121
 finally:
  frappe.db.rollback()
 def import_draft(raw):
  imp=new("Data Import",reference_doctype="Student Group",import_type="Insert New Records",mute_emails=1)
  f=new("File",file_name=f"synthetic-promotion-{frappe.generate_hash(length=6)}.csv",content=raw,is_private=1,attached_to_doctype="Data Import",attached_to_name=imp.name,attached_to_field="import_file")
  imp.import_file=f.file_url;imp.save();preview=get_preview_from_template(imp.name)
  assert not preview["warnings"],preview["warnings"];frappe.db.commit()
  return imp
 csv_bytes=csv_text.encode("utf-8-sig")
 imp=import_draft(csv_bytes)
 assert imp.payload_count==4,imp.payload_count
 start=time.monotonic();assert form_start_import(imp.name);imp.reload()
 import_seconds=time.monotonic()-start
 assert imp.status=="Success",imp.status
 log=frappe.get_all("Data Import Log",filters={"data_import":imp.name},fields=["success","docname","row_indexes"],order_by="log_index asc")
 assert len(log)==4 and all(x.success for x in log)
 for n,p,ba,kids in targets:
  group=frappe.get_doc("Student Group",n)
  assert group.academic_year==b and group.program==p and group.batch==ba
  assert set(r.student for r in group.students)==set(kids) and len(group.students)==len(kids)
  assert [r.group_roll_number for r in group.students]==list(range(1,len(kids)+1))
  assert all(r.active for r in group.students)
 assert prior==state(oldkids+newcomers,[g.name for g in olds])
 after=count()
 assert all(after[k]==pre[k] for k in after if k!="Student Group")
 assert after["Student Group"]-pre["Student Group"]==4
 assert config==settings()
 # Independent read-only verification of the imported CSV against the planned hash.
 frappe.db.commit()
 frappe.db.sql("START TRANSACTION READ ONLY")
 try:
  review=verify_year_move(data_import=imp.name,csv_sha256=plan["csv_sha256"],history=plan["history"])
  assert review["status"]=="verified" and review["issues"]==[],review
  assert review["groups"]==4 and review["members"]==120 and review["history_verified"],review
  assert verify_year_move(data_import=imp.name,csv_sha256=plan["csv_sha256"],history=plan["history"])==review
  bad=verify_year_move(data_import=imp.name,csv_sha256="0"*64)
  assert bad["status"]=="blocked" and any(x["code"]=="csv_hash_mismatch" for x in bad["issues"]),bad
  assert count()==after and config==settings()
 finally:
  frappe.db.rollback()
 # A successful log alone must not pass after a subsequent roster edit.
 try:
  changed=frappe.get_doc("Student Group",destinations[0]["name"])
  changed.students[0].active=0
  changed.save()
  drift=verify_year_move(data_import=imp.name,csv_sha256=plan["csv_sha256"],history=plan["history"])
  assert drift["status"]=="blocked" and {"code":"member_mismatch","target":changed.name,"row":2} in drift["issues"],drift
 finally:
  frappe.db.rollback()
 assert verify_year_move(data_import=imp.name,csv_sha256=plan["csv_sha256"],history=plan["history"])==review
 print("PASS read-only year move review: 4 groups, 120 memberships, repeatable, wrong SHA256 and changed roster blocked",flush=True)
 print("PASS one native CSV: 120 memberships, 4 groups, 120 old students, 3 newcomers, 3 departures excluded, 2 repeats, 2 deliberate redistribution; old 3 group IDs and 120 row IDs/order and 123 Student dates/modified unchanged. No enrollment/course/payment/account or person creation during transfer.",flush=True)
 print("IMPORT_SECONDS",round(import_seconds,2),"CSV_BYTES",len(csv_bytes),"CSV_HEADERS",headings,flush=True)
 # Re-run *planning*, not unsafe full import. Name existence catches accidental replay
 # without relying on a native duplicate error. Verify using stored imported docnames.
 assert all(frappe.db.exists("Student Group",n) for n,_,_,_ in targets)
 retry=plan_year_move(**params,include_csv=True)
 assert retry["status"]=="blocked" and "csv" not in retry
 assert sum(x["code"]=="target_exists" for x in retry["issues"])==4
 print("PASS replay blocked before any write using 4 existing target IDs",flush=True)
finally:
 frappe.destroy()
