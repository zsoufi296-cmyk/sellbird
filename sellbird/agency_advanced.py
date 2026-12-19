"""Advanced internal agency workspace records. No external side effects."""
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
 """)
 return d
async def exists(d,t,i): return await (await d.execute(f"SELECT id FROM {t} WHERE id=?",(i,))).fetchone() is not None
def datecheck(v):
 v=clean(v,10)
 if v: date.fromisoformat(v)
 return v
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
  p=clean(x.get("project_id"),64)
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
  return {"id":i,"status":"draft","currency":currency,"total_minor":total,"message":"Saved as an internal draft. Nothing was sent to the client."}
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
  i=ident(); stamp=now()
  await d.execute("""INSERT INTO agency_contracts
   (id,client_id,project_id,proposal_id,title,status,currency,amount_minor,terms,created_at,updated_at)
   VALUES(?,?,?,?,?,'draft',?,?,?,?,?)""",
   (i,c,p or None,proposal_id or None,title,currency,amount,clean(x.get("terms"),20000),stamp,stamp))
  await d.commit()
  row=await (await d.execute("SELECT * FROM agency_contracts WHERE id=?",(i,))).fetchone()
  return {"item":dict(row),"message":"Saved as an internal draft. No contract was sent or signed."}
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
