"""Advanced internal agency workspace records. No external side effects."""
import json
import re
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import aiosqlite
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sellbird.paths import PROJECT_ROOT
DB=PROJECT_ROOT/"data"/"sellbird.db"  # overridden by dashboard home in tests or configured installs
router=APIRouter(prefix="/api/agency",tags=["agency-advanced"])
def ident(): return uuid.uuid4().hex[:12]
def now(): return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")
def clean(v,n=500): return str(v or "").strip()[:n]
def minor_units(value):
 try:
  amount=Decimal(str(value))
  if isinstance(value,bool) or not amount.is_finite() or amount != amount.to_integral_value():
   raise ValueError("price_minor must be a finite integer")
  result=int(amount)
  if result<0 or result>999999999999:raise ValueError("price_minor is outside the allowed range")
  return result
 except (InvalidOperation,TypeError,ValueError) as e:
  raise ValueError(str(e) or "price_minor must be an integer")
async def dbopen():
 DB.parent.mkdir(parents=True,exist_ok=True); d=await aiosqlite.connect(DB,timeout=15); d.row_factory=aiosqlite.Row
 await d.execute("PRAGMA foreign_keys=ON")
 await d.executescript("""
 CREATE TABLE IF NOT EXISTS agency_milestones(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES agency_projects(id) ON DELETE CASCADE,title TEXT NOT NULL,description TEXT DEFAULT '',due_date TEXT DEFAULT '',status TEXT DEFAULT 'pending',sort_order INTEGER DEFAULT 0,created_at TEXT,updated_at TEXT);
 CREATE INDEX IF NOT EXISTS idx_milestone_project ON agency_milestones(project_id,sort_order);
 CREATE TABLE IF NOT EXISTS agency_services(id TEXT PRIMARY KEY,name TEXT NOT NULL,description TEXT DEFAULT '',category TEXT DEFAULT '',currency TEXT DEFAULT 'USD',price_minor INTEGER DEFAULT 0,billing_type TEXT DEFAULT 'one_time',active INTEGER DEFAULT 1,created_at TEXT,updated_at TEXT);
 CREATE TABLE IF NOT EXISTS agency_proposals(id TEXT PRIMARY KEY,client_id TEXT NOT NULL REFERENCES agency_clients(id),project_id TEXT REFERENCES agency_projects(id),title TEXT NOT NULL,status TEXT DEFAULT 'draft',currency TEXT DEFAULT 'USD',total_minor INTEGER DEFAULT 0,items_json TEXT DEFAULT '[]',notes TEXT DEFAULT '',valid_until TEXT DEFAULT '',created_at TEXT,updated_at TEXT);
 CREATE TABLE IF NOT EXISTS agency_onboarding_items(id TEXT PRIMARY KEY,client_id TEXT NOT NULL REFERENCES agency_clients(id) ON DELETE CASCADE,title TEXT NOT NULL,description TEXT DEFAULT '',status TEXT DEFAULT 'todo',sort_order INTEGER DEFAULT 0,completed_at TEXT DEFAULT '',created_at TEXT,updated_at TEXT);
 CREATE INDEX IF NOT EXISTS idx_onboarding_client ON agency_onboarding_items(client_id,sort_order);
 CREATE UNIQUE INDEX IF NOT EXISTS uq_agency_projects_id_client ON agency_projects(id,client_id);
 CREATE TABLE IF NOT EXISTS agency_client_services(
  id TEXT PRIMARY KEY,
  client_id TEXT NOT NULL REFERENCES agency_clients(id) ON DELETE CASCADE,
  project_id TEXT NOT NULL,
  service_id TEXT NOT NULL REFERENCES agency_services(id),
  active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(id,client_id,project_id),
  FOREIGN KEY(project_id,client_id) REFERENCES agency_projects(id,client_id) ON DELETE CASCADE
 );
 CREATE UNIQUE INDEX IF NOT EXISTS uq_agency_client_service
  ON agency_client_services(client_id,project_id,service_id);
 CREATE INDEX IF NOT EXISTS idx_agency_client_services_project
  ON agency_client_services(client_id,project_id,active);
 CREATE TABLE IF NOT EXISTS agency_work_runs(
  id TEXT PRIMARY KEY,
  client_id TEXT NOT NULL,
  project_id TEXT NOT NULL,
  client_service_id TEXT NOT NULL,
  run_type TEXT NOT NULL CHECK(run_type IN ('research','website','automation','delivery','other')),
  title TEXT NOT NULL,
  query TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'created' CHECK(status IN ('created','running','completed','failed','cancelled')),
  input_json TEXT NOT NULL DEFAULT '{}',
  result_summary TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  started_at TEXT NOT NULL DEFAULT '',
  completed_at TEXT NOT NULL DEFAULT '',
  UNIQUE(id,client_id,project_id,client_service_id),
  FOREIGN KEY(project_id,client_id) REFERENCES agency_projects(id,client_id),
  FOREIGN KEY(client_service_id,client_id,project_id)
   REFERENCES agency_client_services(id,client_id,project_id)
 );
 CREATE INDEX IF NOT EXISTS idx_agency_work_runs_client
  ON agency_work_runs(client_id,project_id,created_at DESC);
 CREATE INDEX IF NOT EXISTS idx_agency_work_runs_service
  ON agency_work_runs(client_service_id,status,created_at DESC);
 CREATE TABLE IF NOT EXISTS agency_run_artifacts(
  id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  client_id TEXT NOT NULL,
  project_id TEXT NOT NULL,
  client_service_id TEXT NOT NULL,
  artifact_type TEXT NOT NULL CHECK(artifact_type IN
   ('research_report','website','proposal','invoice','contract','message','attachment','automation','other')),
  artifact_key TEXT NOT NULL,
  record_id TEXT NOT NULL DEFAULT '',
  content_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  UNIQUE(run_id,artifact_type,artifact_key),
  FOREIGN KEY(run_id,client_id,project_id,client_service_id)
   REFERENCES agency_work_runs(id,client_id,project_id,client_service_id) ON DELETE CASCADE
 );
 CREATE INDEX IF NOT EXISTS idx_agency_run_artifacts_client
  ON agency_run_artifacts(client_id,project_id,run_id,created_at);
 CREATE UNIQUE INDEX IF NOT EXISTS uq_agency_run_artifact_record
  ON agency_run_artifacts(artifact_type,record_id)
  WHERE record_id != '';
 CREATE TRIGGER IF NOT EXISTS trg_agency_work_run_active_service
 BEFORE INSERT ON agency_work_runs
 WHEN NOT EXISTS(
  SELECT 1 FROM agency_client_services s JOIN agency_services v ON v.id=s.service_id
  WHERE s.id=NEW.client_service_id AND s.client_id=NEW.client_id
   AND s.project_id=NEW.project_id AND s.active=1 AND v.active=1
 )
 BEGIN SELECT RAISE(ABORT,'work run must use an active service assigned to its client and project'); END;
 """)
 return d
async def exists(d,t,i): return await (await d.execute(f"SELECT id FROM {t} WHERE id=?",(i,))).fetchone() is not None
def datecheck(v):
 if v is None or v == "":
  return ""
 if not isinstance(v,str):
  raise ValueError("date must be an ISO YYYY-MM-DD string")
 value=v.strip()
 parsed=date.fromisoformat(value)
 if parsed.isoformat()!=value:
  raise ValueError("date must use the canonical YYYY-MM-DD format")
 return value
@router.get("/milestones")
async def milestones(project_id:str=""):
 d=await dbopen()
 try:
  q="SELECT * FROM agency_milestones"+(" WHERE project_id=?" if project_id else "")+" ORDER BY due_date,sort_order"
  rows=await (await d.execute(q,(project_id,) if project_id else ())).fetchall()
  return {"items":[dict(x) for x in rows]}
 finally: await d.close()
@router.post("/milestones")
async def add_milestone(r:Request):
 x=await r.json(); d=await dbopen()
 try:
  p=clean(x.get("project_id"),64); title=clean(x.get("title"),180)
  if not title:return JSONResponse({"error":"title is required"},400)
  if not await exists(d,"agency_projects",p):return JSONResponse({"error":"project not found"},404)
  due=datecheck(x.get("due_date")); i=ident(); t=now()
  await d.execute("INSERT INTO agency_milestones VALUES(?,?,?,?,?,?,?,?,?)",(i,p,title,clean(x.get("description"),4000),due,"pending",int(x.get("sort_order") or 0),t,t)); await d.commit()
  row=await (await d.execute("SELECT * FROM agency_milestones WHERE id=?",(i,))).fetchone(); return {"item":dict(row)}
 except (ValueError,TypeError) as e:return JSONResponse({"error":str(e)},400)
 finally:await d.close()
@router.patch("/milestones/{i}")
async def edit_milestone(i:str,r:Request):
 x=await r.json(); d=await dbopen()
 try:
  old=await (await d.execute("SELECT * FROM agency_milestones WHERE id=?",(i,))).fetchone()
  if not old:return JSONResponse({"error":"milestone not found"},404)
  status=clean(x.get("status",old["status"]),20)
  if status not in {"pending","in_progress","blocked","done"}:return JSONResponse({"error":"invalid status"},400)
  await d.execute("UPDATE agency_milestones SET title=?,description=?,due_date=?,status=?,updated_at=? WHERE id=?",(clean(x.get("title",old["title"]),180) or old["title"],clean(x.get("description",old["description"]),4000),datecheck(x.get("due_date",old["due_date"])),status,now(),i)); await d.commit()
  return {"success":True,"status":status}
 except ValueError as e:return JSONResponse({"error":str(e)},400)
 finally:await d.close()
@router.get("/services")
async def services(active_only:bool=False):
 d=await dbopen()
 try:
  rows=await (await d.execute("SELECT * FROM agency_services"+(" WHERE active=1" if active_only else "")+" ORDER BY category,name")).fetchall(); return {"items":[dict(x) for x in rows]}
 finally:await d.close()
@router.post("/services")
async def add_service(r:Request):
 x=await r.json(); name=clean(x.get("name"),180); cur=clean(x.get("currency","USD"),3).upper(); billing=clean(x.get("billing_type","one_time"),20)
 try: price=minor_units(x.get("price_minor",0))
 except ValueError as e:return JSONResponse({"error":str(e)},400)
 if not name or len(cur)!=3 or not cur.isascii() or not cur.isalpha() or billing not in {"one_time","monthly","yearly"}:return JSONResponse({"error":"invalid service name, currency or billing type"},400)
 d=await dbopen()
 try:
  i=ident(); t=now(); await d.execute("INSERT INTO agency_services VALUES(?,?,?,?,?,?,?,?,?,?)",(i,name,clean(x.get("description"),4000),clean(x.get("category"),80),cur,price,billing,1,t,t)); await d.commit()
  row=await (await d.execute("SELECT * FROM agency_services WHERE id=?",(i,))).fetchone(); return {"item":dict(row)}
 finally:await d.close()
@router.patch("/services/{i}")
async def edit_service(i:str,r:Request):
 x=await r.json(); d=await dbopen()
 try:
  old=await (await d.execute("SELECT * FROM agency_services WHERE id=?",(i,))).fetchone()
  if not old:return JSONResponse({"error":"service not found"},404)
  try:price=minor_units(x.get("price_minor",old["price_minor"]))
  except ValueError as e:return JSONResponse({"error":str(e)},400)
  active=x.get("active",old["active"])
  if not isinstance(active,(bool,int)) or int(active) not in {0,1}:return JSONResponse({"error":"active must be a boolean"},400)
  await d.execute("UPDATE agency_services SET name=?,description=?,category=?,price_minor=?,active=?,updated_at=? WHERE id=?",(clean(x.get("name",old["name"]),180) or old["name"],clean(x.get("description",old["description"]),4000),clean(x.get("category",old["category"]),80),price,int(active),now(),i)); await d.commit(); return {"success":True}
 finally:await d.close()
@router.get("/proposals")
async def proposals(client_id:str=""):
 d=await dbopen()
 try:
  q="SELECT p.*,c.name AS client_name FROM agency_proposals p JOIN agency_clients ac ON ac.id=p.client_id JOIN companies c ON c.id=ac.company_id"+(" WHERE p.client_id=?" if client_id else "")+" ORDER BY p.created_at DESC"
  rows=await (await d.execute(q,(client_id,) if client_id else ())).fetchall(); return {"items":[dict(x) for x in rows]}
 finally:await d.close()
@router.post("/proposals")
async def add_proposal(r:Request):
 x=await r.json(); c=clean(x.get("client_id"),64); title=clean(x.get("title"),180); currency=clean(x.get("currency","USD"),3).upper(); lines=x.get("items",[])
 p=clean(x.get("project_id"),64); run_id=clean(x.get("run_id"),64); run_context=None
 if run_id:
  try:
   run_context=await get_work_run_context(run_id,client_id=c,project_id=p,
    run_types={"research","website","automation","delivery","other"})
  except LookupError as e:return JSONResponse({"error":str(e)},404)
  except ValueError as e:return JSONResponse({"error":str(e)},400)
  if not p:p=run_context["project_id"]
 if not c or not title or len(currency)!=3 or not currency.isascii() or not currency.isalpha() or not isinstance(lines,list) or not lines or len(lines)>100:return JSONResponse({"error":"client, title, currency and 1-100 items are required"},400)
 try:
  total=0; normalized=[]
  for line in lines:
   if not isinstance(line,dict):raise ValueError("each proposal line must be an object")
   desc=clean(line.get("description"),500)
   qty=Decimal(str(line.get("quantity",1)))
   unit_value=Decimal(str(line.get("unit_price_minor",0)))
   if not unit_value.is_finite() or unit_value != unit_value.to_integral_value():
    raise ValueError("unit price must be an integer minor-unit amount")
   unit=int(unit_value)
   if not qty.is_finite() or qty<=0 or qty>100000 or unit<0 or unit>999999999999 or not desc:
    raise ValueError("invalid proposal line")
   amount=int((qty*unit).quantize(Decimal("1"),rounding=ROUND_HALF_UP))
   total+=amount
   if total>999999999999:raise ValueError("proposal total is too large")
   normalized.append({"description":desc,"quantity":str(qty),"unit_price_minor":unit,"line_total_minor":amount,"service_id":line.get("service_id")})
  valid=datecheck(x.get("valid_until"))
 except (ValueError,TypeError,InvalidOperation) as e:return JSONResponse({"error":str(e)},400)
 d=await dbopen()
 try:
  if not await exists(d,"agency_clients",c):return JSONResponse({"error":"client not found"},404)
  if p:
   project=await (await d.execute("SELECT id,client_id FROM agency_projects WHERE id=?",(p,))).fetchone()
   if not project:return JSONResponse({"error":"project not found"},404)
   if project["client_id"]!=c:return JSONResponse({"error":"project does not belong to this client"},400)
  for line in normalized:
   service_id=clean(line.get("service_id"),64)
   if service_id:
    service=await (await d.execute("SELECT id,currency FROM agency_services WHERE id=?",(service_id,))).fetchone()
    if not service:return JSONResponse({"error":"proposal references an unknown service"},404)
    if service["currency"]!=currency:return JSONResponse({"error":"service currency does not match proposal currency"},400)
    line["service_id"]=service_id
   else:
    line["service_id"]=None
  i=ident(); t=now()
  await d.execute("INSERT INTO agency_proposals VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",(i,c,p or None,title,"draft",currency,total,__import__("json").dumps(normalized),clean(x.get("notes"),5000),valid,t,t)); await d.commit()
  response={"id":i,"status":"draft","currency":currency,"total_minor":total,"message":"Saved as an internal draft. Nothing was sent to the client."}
  if run_context:
   try:
    artifact_id=await append_run_artifact(
     run_id,"proposal",artifact_key=f"proposal-{i}",record_id=i,
     content={"proposal_id":i,"title":title,"currency":currency,"total_minor":total,"status":"draft"},
     client_id=c,project_id=p,
     run_types={"research","website","automation","delivery","other"})
   except (LookupError,ValueError) as e:
    return JSONResponse({"error":str(e),"proposal_id":i,"saved":True},409)
   response.update({"run_id":run_id,"artifact_id":artifact_id})
  return response
 finally:await d.close()
@router.patch("/proposals/{i}")
async def edit_proposal(i:str,r:Request):
 x=await r.json(); status=clean(x.get("status","draft"),20)
 if status not in {"draft","approved","rejected","expired"}:return JSONResponse({"error":"invalid proposal status"},400)
 d=await dbopen()
 try:
  row=await (await d.execute("SELECT status,notes FROM agency_proposals WHERE id=?",(i,))).fetchone()
  if not row:return JSONResponse({"error":"proposal not found"},404)
  allowed_transitions={
   "draft":{"draft","approved","rejected","expired"},
   "approved":{"approved","expired"},
   "rejected":{"rejected"},
   "expired":{"expired"},
  }
  if status not in allowed_transitions.get(row["status"],set()):
   return JSONResponse({"error":f"proposal cannot transition from {row['status']} to {status}"},400)
  notes=clean(x.get("notes",row["notes"]),5000)
  await d.execute("UPDATE agency_proposals SET status=?,notes=?,updated_at=? WHERE id=?",(status,notes,now(),i)); await d.commit()
  return {"success":True,"status":status,"message":"Internal status only; no client notification sent."}
 finally:await d.close()
@router.get("/onboarding")
async def onboarding(client_id:str):
 d=await dbopen()
 try:
  rows=await (await d.execute("SELECT * FROM agency_onboarding_items WHERE client_id=? ORDER BY sort_order,created_at",(client_id,))).fetchall(); return {"items":[dict(x) for x in rows]}
 finally:await d.close()
@router.post("/onboarding")
async def add_onboarding(r:Request):
 x=await r.json(); c=clean(x.get("client_id"),64); title=clean(x.get("title"),180); d=await dbopen()
 try:
  if not title:return JSONResponse({"error":"title is required"},400)
  if not await exists(d,"agency_clients",c):return JSONResponse({"error":"client not found"},404)
  i=ident(); t=now(); await d.execute("INSERT INTO agency_onboarding_items VALUES(?,?,?,?,?,?,?,?,?)",(i,c,title,clean(x.get("description"),2000),"todo",int(x.get("sort_order") or 0),"",t,t)); await d.commit()
  row=await (await d.execute("SELECT * FROM agency_onboarding_items WHERE id=?",(i,))).fetchone(); return {"item":dict(row)}
 finally:await d.close()
@router.patch("/onboarding/{i}")
async def edit_onboarding(i:str,r:Request):
 x=await r.json(); status=clean(x.get("status","todo"),20)
 if status not in {"todo","in_progress","done","blocked"}:return JSONResponse({"error":"invalid status"},400)
 d=await dbopen()
 try:
  if not await exists(d,"agency_onboarding_items",i):return JSONResponse({"error":"item not found"},404)
  await d.execute("UPDATE agency_onboarding_items SET status=?,completed_at=?,updated_at=? WHERE id=?",(status,now() if status=="done" else "",now(),i)); await d.commit(); return {"success":True,"status":status}
 finally:await d.close()


# Internal contract records. Acceptance is a manual business record, not an
# electronic signature service and never sends a document to a client.
async def _ensure_contracts(d):
 await d.executescript("""
 CREATE TABLE IF NOT EXISTS agency_contracts(
  id TEXT PRIMARY KEY,
  client_id TEXT NOT NULL REFERENCES agency_clients(id) ON DELETE CASCADE,
  project_id TEXT REFERENCES agency_projects(id),
  proposal_id TEXT REFERENCES agency_proposals(id),
  title TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft',
  currency TEXT NOT NULL DEFAULT 'USD',
  amount_minor INTEGER NOT NULL DEFAULT 0,
  terms TEXT NOT NULL DEFAULT '',
  accepted_by TEXT NOT NULL DEFAULT '',
  acceptance_note TEXT NOT NULL DEFAULT '',
  accepted_at TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
 );
 CREATE INDEX IF NOT EXISTS idx_agency_contract_client
 ON agency_contracts(client_id,created_at DESC);
 """)

@router.get("/contracts")
async def list_contracts(client_id:str=""):
 d=await dbopen()
 try:
  await _ensure_contracts(d)
  q="SELECT * FROM agency_contracts"+(" WHERE client_id=?" if client_id else "")+" ORDER BY created_at DESC"
  rows=await (await d.execute(q,(client_id,) if client_id else ())).fetchall()
  return {"items":[dict(row) for row in rows],
          "note":"Internal contract records only; no legal e-signature or client delivery is performed."}
 finally: await d.close()

@router.post("/contracts")
async def create_contract(r:Request):
 x=await r.json()
 c=clean(x.get("client_id"),64); p=clean(x.get("project_id"),64)
 proposal_id=clean(x.get("proposal_id"),64)
 title=clean(x.get("title"),180); currency=clean(x.get("currency","USD"),3).upper()
 run_id=clean(x.get("run_id"),64); run_context=None
 if run_id:
  try:
   run_context=await get_work_run_context(run_id,client_id=c,project_id=p,
    run_types={"research","website","automation","delivery","other"})
  except LookupError as e:return JSONResponse({"error":str(e)},404)
  except ValueError as e:return JSONResponse({"error":str(e)},400)
  if not p:p=run_context["project_id"]
 try: amount=minor_units(x.get("amount_minor",0))
 except ValueError as e: return JSONResponse({"error":str(e)},400)
 if not c or not title or len(currency)!=3 or not currency.isascii() or not currency.isalpha():
  return JSONResponse({"error":"client, title and three-letter currency are required"},400)
 d=await dbopen()
 try:
  await _ensure_contracts(d)
  if not await exists(d,"agency_clients",c): return JSONResponse({"error":"client not found"},404)
  if p:
   project=await (await d.execute("SELECT id,client_id FROM agency_projects WHERE id=?",(p,))).fetchone()
   if not project:return JSONResponse({"error":"project not found"},404)
   if project["client_id"]!=c:return JSONResponse({"error":"project does not belong to this client"},400)
  if proposal_id:
   proposal=await (await d.execute("SELECT client_id,project_id,currency,total_minor FROM agency_proposals WHERE id=?",(proposal_id,))).fetchone()
   if not proposal:return JSONResponse({"error":"proposal not found"},404)
   if proposal["client_id"]!=c:return JSONResponse({"error":"proposal does not belong to this client"},400)
   if p and proposal["project_id"] and proposal["project_id"]!=p:return JSONResponse({"error":"proposal belongs to a different project"},400)
   if proposal["currency"]!=currency or proposal["total_minor"]!=amount:return JSONResponse({"error":"contract currency and amount must match its proposal"},400)
   if run_context:
    proposal_run=await (await d.execute(
     """SELECT run_id FROM agency_run_artifacts
        WHERE artifact_type='proposal' AND record_id=?""",(proposal_id,))).fetchone()
    if not proposal_run or proposal_run["run_id"]!=run_id:
     return JSONResponse({"error":"proposal is not attached to this exact work run"},400)
  i=ident(); stamp=now()
  await d.execute("""INSERT INTO agency_contracts
   (id,client_id,project_id,proposal_id,title,status,currency,amount_minor,terms,created_at,updated_at)
   VALUES(?,?,?,?,?,'draft',?,?,?,?,?)""",
   (i,c,p or None,proposal_id or None,title,currency,amount,clean(x.get("terms"),20000),stamp,stamp))
  await d.commit()
  row=await (await d.execute("SELECT * FROM agency_contracts WHERE id=?",(i,))).fetchone()
  response={"item":dict(row),"message":"Saved as an internal draft. No contract was sent or signed."}
  if run_context:
   try:
    artifact_id=await append_run_artifact(
     run_id,"contract",artifact_key=f"contract-{i}",record_id=i,
     content={"contract_id":i,"title":title,"currency":currency,"amount_minor":amount,"status":"draft"},
     client_id=c,project_id=p,
     run_types={"research","website","automation","delivery","other"})
   except (LookupError,ValueError) as e:
    return JSONResponse({"error":str(e),"contract_id":i,"saved":True},409)
   response.update({"run_id":run_id,"artifact_id":artifact_id})
  return response
 finally: await d.close()

@router.patch("/contracts/{contract_id}")
async def update_contract(contract_id:str,r:Request):
 x=await r.json(); d=await dbopen()
 try:
  await _ensure_contracts(d)
  old=await (await d.execute("SELECT * FROM agency_contracts WHERE id=?",(contract_id,))).fetchone()
  if not old:return JSONResponse({"error":"contract not found"},404)
  status=clean(x.get("status",old["status"]),20)
  allowed={"draft":{"draft","review","void"},"review":{"review","draft","accepted","void"},"accepted":{"accepted"},"void":{"void"}}
  if old["status"] == "accepted":
   return JSONResponse({"error":"accepted contracts are immutable; acceptance is recorded once"},400)
  if status not in allowed.get(old["status"],set()):
   return JSONResponse({"error":f"contract cannot transition from {old['status']} to {status}"},400)
  if old["status"] == "void" and any(k in x for k in ("title","terms","amount_minor","currency","proposal_id","project_id","accepted_by","acceptance_note")):
   return JSONResponse({"error":"accepted or void contracts are immutable"},400)
  accepted_by=clean(x.get("accepted_by"),180) if status=="accepted" else old["accepted_by"]
  acceptance_note=clean(x.get("acceptance_note"),2000) if status=="accepted" else old["acceptance_note"]
  if status=="accepted" and (not accepted_by or not acceptance_note):
   return JSONResponse({"error":"record who accepted and the acceptance evidence note"},400)
  await d.execute("""UPDATE agency_contracts SET status=?,accepted_by=?,acceptance_note=?,
   accepted_at=?,updated_at=? WHERE id=?""",
   (status,accepted_by,acceptance_note,now() if status=="accepted" else old["accepted_at"],now(),contract_id))
  await d.commit()
  return {"success":True,"status":status,
   "message":"Acceptance was recorded manually; this is not an electronic signature and nothing was sent."}
 finally: await d.close()


async def get_work_run_context(
    run_id: str, *, company_id: str = "", client_id: str = "",
    project_id: str = "", run_types=None, require_open: bool = True,
) -> dict:
    """Resolve and validate one run against the real agency client/project."""
    run_id = clean(run_id, 64)
    if not run_id:
        raise ValueError("run_id is required")
    d = await dbopen()
    try:
        row = await (await d.execute(
            """SELECT r.*, c.company_id AS agency_company_id
               FROM agency_work_runs r
               JOIN agency_clients c ON c.id=r.client_id
               JOIN agency_projects p ON p.id=r.project_id AND p.client_id=r.client_id
               WHERE r.id=?""",
            (run_id,),
        )).fetchone()
        if not row:
            raise LookupError("work run not found")
        run = dict(row)
        if company_id and run["agency_company_id"] != clean(company_id, 64):
            raise ValueError("work run does not belong to this company")
        if client_id and run["client_id"] != clean(client_id, 64):
            raise ValueError("work run does not belong to this client")
        if project_id and run["project_id"] != clean(project_id, 64):
            raise ValueError("work run does not belong to this project")
        if run_types and run["run_type"] not in set(run_types):
            raise ValueError("work run type is not valid for this operation")
        if require_open and run["status"] not in {"created", "running"}:
            raise ValueError("work run is closed and cannot accept new work")
        return run
    finally:
        await d.close()


async def append_run_artifact(
    run_id: str, artifact_type: str, *, artifact_key: str,
    content: dict, record_id: str = "", company_id: str = "",
    client_id: str = "", project_id: str = "", run_types=None,
) -> str:
    """Atomically attach a generated output to the exact active run."""
    if artifact_type not in _ARTIFACT_TYPES or not isinstance(content, dict):
        raise ValueError("invalid run artifact type or content")
    try:
        content_json = json.dumps(content, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise ValueError("artifact content must be JSON serializable") from exc
    if len(content_json.encode("utf-8")) > 500_000:
        raise ValueError("artifact content exceeds 500 KB")
    artifact_key = clean(artifact_key, 120)
    if not artifact_key:
        raise ValueError("artifact_key is required")
    record_id = clean(record_id, 64)
    d = await dbopen()
    try:
        await d.execute("BEGIN IMMEDIATE")
        row = await (await d.execute(
            """SELECT r.*, c.company_id AS agency_company_id
               FROM agency_work_runs r
               JOIN agency_clients c ON c.id=r.client_id
               JOIN agency_projects p ON p.id=r.project_id AND p.client_id=r.client_id
               WHERE r.id=?""",
            (clean(run_id, 64),),
        )).fetchone()
        if not row:
            await d.rollback()
            raise LookupError("work run not found")
        run = dict(row)
        if company_id and run["agency_company_id"] != clean(company_id, 64):
            await d.rollback()
            raise ValueError("work run does not belong to this company")
        if client_id and run["client_id"] != clean(client_id, 64):
            await d.rollback()
            raise ValueError("work run does not belong to this client")
        if project_id and run["project_id"] != clean(project_id, 64):
            await d.rollback()
            raise ValueError("work run does not belong to this project")
        if run_types and run["run_type"] not in set(run_types):
            await d.rollback()
            raise ValueError("work run type is not valid for this output")
        if run["status"] not in {"created", "running"}:
            await d.rollback()
            raise ValueError("work run is closed and cannot accept new artifacts")
        valid, reason = await _validate_run_record(d, run, artifact_type, record_id)
        if not valid:
            await d.rollback()
            raise ValueError(reason)
        artifact_id = ident()
        await d.execute(
            """INSERT INTO agency_run_artifacts
               (id,run_id,client_id,project_id,client_service_id,artifact_type,
                artifact_key,record_id,content_json,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (artifact_id, run["id"], run["client_id"], run["project_id"],
             run["client_service_id"], artifact_type, artifact_key,
             record_id, content_json, now()),
        )
        await d.commit()
        return artifact_id
    except aiosqlite.IntegrityError as exc:
        await d.rollback()
        raise ValueError("artifact key or linked record is already assigned to another output") from exc
    except BaseException:
        await d.rollback()
        raise
    finally:
        await d.close()


# Client-scoped service execution. Every run is a separate operation and every
# output is attached to the exact client, project, service assignment and run.
_RUN_TYPES={"research","website","automation","delivery","other"}
_ARTIFACT_TYPES={"research_report","website","proposal","invoice","contract","message","attachment","automation","other"}
_EMAIL_RE=re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:[.][A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")


@router.get("/client-services")
async def list_client_services(client_id:str,project_id:str=""):
 d=await dbopen()
 try:
  if not await exists(d,"agency_clients",client_id):
   return JSONResponse({"error":"client not found"},404)
  q="""SELECT cs.*,s.name AS service_name,s.category,s.currency,s.price_minor,s.billing_type
       FROM agency_client_services cs JOIN agency_services s ON s.id=cs.service_id
       WHERE cs.client_id=?"""
  params=[client_id]
  if project_id:
   q+=" AND cs.project_id=?"; params.append(project_id)
  q+=" ORDER BY s.category,s.name,cs.created_at"
  rows=await (await d.execute(q,tuple(params))).fetchall()
  return {"items":[dict(x) for x in rows]}
 finally: await d.close()


@router.post("/client-services")
async def assign_client_service(r:Request):
 x=await r.json(); client_id=clean(x.get("client_id"),64)
 project_id=clean(x.get("project_id"),64); service_id=clean(x.get("service_id"),64)
 if not client_id or not project_id or not service_id:
  return JSONResponse({"error":"client_id, project_id and service_id are required"},400)
 d=await dbopen()
 try:
  if not await exists(d,"agency_clients",client_id):
   return JSONResponse({"error":"client not found"},404)
  project=await (await d.execute("SELECT id,client_id FROM agency_projects WHERE id=?",(project_id,))).fetchone()
  if not project:return JSONResponse({"error":"project not found"},404)
  if project["client_id"]!=client_id:
   return JSONResponse({"error":"project does not belong to this client"},400)
  service=await (await d.execute("SELECT id,active FROM agency_services WHERE id=?",(service_id,))).fetchone()
  if not service:return JSONResponse({"error":"service not found"},404)
  if not service["active"]:return JSONResponse({"error":"inactive services cannot be assigned"},400)
  old=await (await d.execute("""SELECT id,active FROM agency_client_services
    WHERE client_id=? AND project_id=? AND service_id=?""",(client_id,project_id,service_id))).fetchone()
  if old:
   if not old["active"]:
    await d.execute("UPDATE agency_client_services SET active=1,updated_at=? WHERE id=?",(now(),old["id"]))
    await d.commit()
    return {"item":{"id":old["id"],"client_id":client_id,"project_id":project_id,"service_id":service_id,"active":True},"created":False,"reactivated":True}
   return {"item":{"id":old["id"],"client_id":client_id,"project_id":project_id,"service_id":service_id,"active":True},"created":False}
  i=ident(); stamp=now()
  await d.execute("""INSERT INTO agency_client_services
   (id,client_id,project_id,service_id,active,created_at,updated_at)
   VALUES(?,?,?,?,1,?,?)""",(i,client_id,project_id,service_id,stamp,stamp))
  await d.commit()
  return {"item":{"id":i,"client_id":client_id,"project_id":project_id,"service_id":service_id,"active":True},"created":True}
 finally: await d.close()


@router.get("/work-runs")
async def list_work_runs(client_id:str,project_id:str="",client_service_id:str=""):
 d=await dbopen()
 try:
  if not await exists(d,"agency_clients",client_id):
   return JSONResponse({"error":"client not found"},404)
  clauses=["client_id=?"]; params=[client_id]
  if project_id: clauses.append("project_id=?"); params.append(project_id)
  if client_service_id: clauses.append("client_service_id=?"); params.append(client_service_id)
  rows=await (await d.execute(
   "SELECT * FROM agency_work_runs WHERE "+" AND ".join(clauses)+" ORDER BY created_at DESC,id",
   tuple(params))).fetchall()
  return {"items":[dict(x) for x in rows],"total":len(rows)}
 finally: await d.close()


@router.post("/work-runs")
async def create_work_run(r:Request):
 x=await r.json()
 client_id=clean(x.get("client_id"),64); project_id=clean(x.get("project_id"),64)
 assignment_id=clean(x.get("client_service_id"),64); run_type=clean(x.get("run_type","research"),24)
 title=clean(x.get("title") or x.get("query"),180); query=clean(x.get("query"),4000)
 source_input=x.get("input",{})
 if not isinstance(source_input,dict) or len(json.dumps(source_input,ensure_ascii=False))>100000:
  return JSONResponse({"error":"input must be an object no larger than 100 KB"},400)
 if not client_id or not project_id or not assignment_id or not title or run_type not in _RUN_TYPES:
  return JSONResponse({"error":"client, project, assigned service, title and a valid run_type are required"},400)
 d=await dbopen()
 try:
  row=await (await d.execute("""SELECT s.id,s.client_id,s.project_id,s.active,v.active AS service_active
   FROM agency_client_services s JOIN agency_services v ON v.id=s.service_id WHERE s.id=?""",(assignment_id,))).fetchone()
  if not row:return JSONResponse({"error":"service assignment not found"},404)
  if row["client_id"]!=client_id or row["project_id"]!=project_id:
   return JSONResponse({"error":"service assignment does not belong to this client and project"},400)
  if not row["active"] or not row["service_active"]:
   return JSONResponse({"error":"service assignment is inactive"},400)
  run_id=ident(); stamp=now()
  try:
   await d.execute("""INSERT INTO agency_work_runs
    (id,client_id,project_id,client_service_id,run_type,title,query,status,input_json,created_at)
    VALUES(?,?,?,?,?,?,?,'created',?,?)""",
    (run_id,client_id,project_id,assignment_id,run_type,title,query,
     json.dumps(source_input,ensure_ascii=False),stamp))
  except aiosqlite.IntegrityError as e:
   return JSONResponse({"error":"work run ownership validation failed"},400)
  await d.commit()
  result=await (await d.execute("SELECT * FROM agency_work_runs WHERE id=?",(run_id,))).fetchone()
  return {"run":dict(result),"message":"A separate client-scoped work run was created. No external action was taken."}
 finally: await d.close()


async def _validate_run_record(d,run,artifact_type,record_id):
 if artifact_type in {"research_report","message","automation","other"}:
  if record_id:return False,"this artifact type stores its content in the run artifact; record_id must be empty"
  return True,""
 if not record_id:return False,"record_id is required for this linked artifact type"
 table_sql={
  "website":("""SELECT p.client_id,p.id AS project_id FROM agency_websites w
               JOIN agency_projects p ON p.id=w.project_id WHERE w.id=?""",(record_id,)),
  "proposal":("SELECT client_id,project_id FROM agency_proposals WHERE id=?",(record_id,)),
  "invoice":("SELECT client_id,project_id FROM agency_invoices WHERE id=?",(record_id,)),
  "contract":("SELECT client_id,project_id FROM agency_contracts WHERE id=?",(record_id,)),
  "attachment":("SELECT client_id,project_id FROM agency_assets WHERE id=?",(record_id,)),
 }
 try:
  row=await (await d.execute(table_sql[artifact_type][0],table_sql[artifact_type][1])).fetchone()
 except aiosqlite.OperationalError:
  return False,"the referenced artifact store is not initialized"
 if not row:return False,f"{artifact_type} record not found"
 if row["client_id"]!=run["client_id"] or row["project_id"]!=run["project_id"]:
  return False,f"{artifact_type} does not belong to this run's client and project"
 existing=await (await d.execute(
  """SELECT run_id FROM agency_run_artifacts
     WHERE artifact_type=? AND record_id=? ORDER BY created_at LIMIT 1""",
  (artifact_type,record_id))).fetchone()
 if existing and existing["run_id"]!=run["id"]:
  return False,f"{artifact_type} record is already linked to a different work run"
 return True,""


@router.post("/work-runs/{run_id}/artifacts")
async def create_run_artifact(run_id:str,r:Request):
 x=await r.json(); artifact_type=clean(x.get("artifact_type"),32)
 record_id=clean(x.get("record_id"),64)
 content=x.get("content",{})
 if artifact_type not in _ARTIFACT_TYPES or not isinstance(content,dict):
  return JSONResponse({"error":"a valid artifact_type and content object are required"},400)
 try: content_json=json.dumps(content,ensure_ascii=False,separators=(",",":"))
 except (TypeError,ValueError): return JSONResponse({"error":"content must be valid JSON"},400)
 if len(content_json.encode("utf-8"))>500000:
  return JSONResponse({"error":"artifact content exceeds 500 KB"},413)
 if artifact_type=="message":
  recipient=clean(content.get("recipient_email"),254)
  subject=clean(content.get("subject"),250)
  body=content.get("body")
  if not _EMAIL_RE.fullmatch(recipient) or not subject or not isinstance(body,str) or not body.strip():
   return JSONResponse({"error":"message drafts require a valid recipient_email, subject and body"},400)
  attachment_ids=content.get("attachment_ids",[])
  if not isinstance(attachment_ids,list) or len(attachment_ids)>20 or any(not isinstance(x,str) or not x.strip() for x in attachment_ids):
   return JSONResponse({"error":"attachment_ids must be a list of at most 20 artifact IDs"},400)
  if len(set(attachment_ids))!=len(attachment_ids):
   return JSONResponse({"error":"duplicate message attachment IDs are not allowed"},400)
  content={**content,"recipient_email":recipient,"subject":subject,"body":body[:30000],"attachment_ids":attachment_ids,"status":"draft"}
  content_json=json.dumps(content,ensure_ascii=False,separators=(",",":"))
 d=await dbopen()
 try:
  run=await (await d.execute("SELECT * FROM agency_work_runs WHERE id=?",(run_id,))).fetchone()
  if not run:return JSONResponse({"error":"work run not found"},404)
  if run["status"] not in {"created","running"}:
   return JSONResponse({"error":"artifacts cannot be added to a closed work run"},409)
  if artifact_type=="message":
   if content.get("recipient_prospect_id"):
    prospect=await (await d.execute("""SELECT p.email FROM prospects p
     JOIN agency_clients c ON c.company_id=p.company_id
     WHERE p.id=? AND c.id=?""",(clean(content.get("recipient_prospect_id"),64),run["client_id"]))).fetchone()
    if not prospect or str(prospect["email"] or "").strip().lower()!=content["recipient_email"].lower():
     return JSONResponse({"error":"message recipient prospect does not belong to this client or its email does not match"},400)
   for attachment_id in content.get("attachment_ids",[]):
    attachment=await (await d.execute("""SELECT id FROM agency_run_artifacts
     WHERE id=? AND run_id=? AND client_id=? AND project_id=?
      AND client_service_id=? AND artifact_type='attachment'""",
     (attachment_id,run_id,run["client_id"],run["project_id"],run["client_service_id"]))).fetchone()
    if not attachment:
     return JSONResponse({"error":"every message attachment must be an attachment artifact from this exact run"},400)
  valid,reason=await _validate_run_record(d,run,artifact_type,record_id)
  if not valid:return JSONResponse({"error":reason},400)
  key=clean(x.get("artifact_key"),120) or ident()
  artifact_id=ident()
  try:
   await d.execute("""INSERT INTO agency_run_artifacts
    (id,run_id,client_id,project_id,client_service_id,artifact_type,artifact_key,record_id,content_json,created_at)
    VALUES(?,?,?,?,?,?,?,?,?,?)""",
    (artifact_id,run_id,run["client_id"],run["project_id"],run["client_service_id"],
     artifact_type,key,record_id,content_json,now()))
  except aiosqlite.IntegrityError:
   return JSONResponse({"error":"artifact key already exists for this run and type, or run ownership validation failed"},409)
  await d.commit()
  return {"id":artifact_id,"run_id":run_id,"artifact_type":artifact_type,"artifact_key":key,
          "record_id":record_id,"message":"Artifact stored against this exact client, project, service and run."}
 finally: await d.close()


@router.get("/work-runs/{run_id}/artifacts")
async def list_run_artifacts(run_id:str):
 d=await dbopen()
 try:
  run=await (await d.execute("SELECT id,client_id,project_id,client_service_id FROM agency_work_runs WHERE id=?",(run_id,))).fetchone()
  if not run:return JSONResponse({"error":"work run not found"},404)
  rows=await (await d.execute("""SELECT * FROM agency_run_artifacts
    WHERE run_id=? AND client_id=? AND project_id=? AND client_service_id=?
    ORDER BY created_at,id""",(run_id,run["client_id"],run["project_id"],run["client_service_id"]))).fetchall()
  items=[]
  for row in rows:
   item=dict(row)
   try:item["content"]=json.loads(item.pop("content_json"))
   except (TypeError,ValueError):item["content"]={}
   items.append(item)
  return {"items":items,"total":len(items)}
 finally: await d.close()


@router.patch("/work-runs/{run_id}")
async def update_work_run(run_id:str,r:Request):
 x=await r.json(); d=await dbopen()
 try:
  old=await (await d.execute("SELECT * FROM agency_work_runs WHERE id=?",(run_id,))).fetchone()
  if not old:return JSONResponse({"error":"work run not found"},404)
  status=clean(x.get("status",old["status"]),20)
  transitions={"created":{"created","running","failed","cancelled"},
               "running":{"running","completed","failed","cancelled"},
               "completed":{"completed"},"failed":{"failed"},"cancelled":{"cancelled"}}
  if status not in transitions.get(old["status"],set()):
   return JSONResponse({"error":f"work run cannot transition from {old['status']} to {status}"},400)
  if status=="completed":
   required={"research":"research_report","website":"website","automation":"automation"}
   required_type=required.get(old["run_type"])
   if required_type:
    found=await (await d.execute("SELECT 1 FROM agency_run_artifacts WHERE run_id=? AND artifact_type=? LIMIT 1",(run_id,required_type))).fetchone()
    if not found:return JSONResponse({"error":f"a {required_type} artifact is required before completing this run"},409)
  stamp=now()
  started_at=old["started_at"] or (stamp if status=="running" else "")
  completed_at=stamp if status in {"completed","failed","cancelled"} else old["completed_at"]
  summary=clean(x.get("result_summary",old["result_summary"]),4000)
  await d.execute("UPDATE agency_work_runs SET status=?,started_at=?,completed_at=?,result_summary=? WHERE id=?",
   (status,started_at,completed_at,summary,run_id))
  await d.commit()
  return {"success":True,"status":status,"started_at":started_at,"completed_at":completed_at}
 finally: await d.close()
