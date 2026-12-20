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
  subject_company_id TEXT NOT NULL DEFAULT '',
  project_id TEXT NOT NULL,
  client_service_id TEXT NOT NULL,
  service_id TEXT NOT NULL DEFAULT '',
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
  UNIQUE(id,client_id,project_id,client_service_id,service_id),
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
  service_id TEXT NOT NULL DEFAULT '',
  artifact_type TEXT NOT NULL CHECK(artifact_type IN
   ('research_report','research_brief','website','website_audit','prospect_demo','lead_decision','personalization','proposal','invoice','contract','message','attachment','automation','other')),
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
 """)
 # Additive compatibility columns for databases created before the explicit
 # subject-company/service fields existed.
 for table, definitions in {
  "agency_work_runs": {
   "subject_company_id": "TEXT NOT NULL DEFAULT ''",
   "service_id": "TEXT NOT NULL DEFAULT ''",
  },
  "agency_run_artifacts": {
   "service_id": "TEXT NOT NULL DEFAULT ''",
  },
 }.items():
  columns={row[1] for row in await (await d.execute(f"PRAGMA table_info({table})")).fetchall()}
  for column, definition in definitions.items():
   if column not in columns:
    try:
     await d.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    except aiosqlite.OperationalError:
     columns={row[1] for row in await (await d.execute(f"PRAGMA table_info({table})")).fetchall()}
     if column not in columns:
      raise
  await d.commit()
 await d.execute("""
  UPDATE agency_work_runs
  SET subject_company_id=COALESCE((SELECT c.company_id FROM agency_clients c
                                  WHERE c.id=agency_work_runs.client_id),''),
      service_id=COALESCE((SELECT s.service_id FROM agency_client_services s
                          WHERE s.id=agency_work_runs.client_service_id),'')
  WHERE subject_company_id='' OR service_id=''
 """)
 await d.execute("""
  UPDATE agency_run_artifacts
  SET service_id=COALESCE((SELECT r.service_id FROM agency_work_runs r
                           WHERE r.id=agency_run_artifacts.run_id),'')
  WHERE service_id=''
 """)
 # Upgrade the artifact discriminator CHECK constraint on databases created
 # by the earlier work-run foundation. CREATE TABLE IF NOT EXISTS alone does
 # not update SQLite CHECK constraints, so preserve every existing row while
 # rebuilding this child table when the old allowed-value list is detected.
 # Recover a staging table from an interrupted migration. The CREATE TABLE
 # above recreates the destination if the process stopped after dropping the
 # old table; copy every staged row back before removing the staging table.
 staging_exists=await (await d.execute(
  "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agency_run_artifacts__new'"
 )).fetchone()
 if staging_exists:
  staging_columns={row[1] for row in await (await d.execute("PRAGMA table_info(agency_run_artifacts__new)")).fetchall()}
  target_columns={row[1] for row in await (await d.execute("PRAGMA table_info(agency_run_artifacts)")).fetchall()}
  recovery_columns=("id","run_id","client_id","project_id","client_service_id","service_id",
                    "artifact_type","artifact_key","record_id","content_json","created_at")
  if not set(recovery_columns).issubset(staging_columns) or not set(recovery_columns).issubset(target_columns):
   raise RuntimeError("interrupted agency artifact migration has an unexpected schema; preserve the staging table and repair manually")
  conflict=await (await d.execute("""
   SELECT s.id FROM agency_run_artifacts__new s
   JOIN agency_run_artifacts t ON t.id=s.id
   WHERE t.run_id!=s.run_id OR t.client_id!=s.client_id OR t.project_id!=s.project_id
    OR t.client_service_id!=s.client_service_id OR t.service_id!=s.service_id
    OR t.artifact_type!=s.artifact_type OR t.artifact_key!=s.artifact_key
    OR t.record_id!=s.record_id OR t.content_json!=s.content_json OR t.created_at!=s.created_at
   LIMIT 1
  """)).fetchone()
  if conflict:
   raise RuntimeError("interrupted agency artifact migration has conflicting duplicate IDs; preserve both tables for manual repair")
  key_conflict=await (await d.execute("""
   SELECT s.id FROM agency_run_artifacts__new s
   JOIN agency_run_artifacts t
    ON t.run_id=s.run_id AND t.artifact_type=s.artifact_type AND t.artifact_key=s.artifact_key
   WHERE t.id!=s.id LIMIT 1
  """)).fetchone()
  if key_conflict:
   raise RuntimeError("interrupted agency artifact migration has conflicting artifact keys; preserve both tables for manual repair")
  await d.execute("""
   INSERT OR IGNORE INTO agency_run_artifacts
    (id,run_id,client_id,project_id,client_service_id,service_id,artifact_type,
     artifact_key,record_id,content_json,created_at)
   SELECT id,run_id,client_id,project_id,client_service_id,service_id,artifact_type,
          artifact_key,record_id,content_json,created_at
   FROM agency_run_artifacts__new
  """)
  missing=await (await d.execute("""
   SELECT s.id FROM agency_run_artifacts__new s
   LEFT JOIN agency_run_artifacts t ON t.id=s.id
   WHERE t.id IS NULL LIMIT 1
  """)).fetchone()
  if missing:
   raise RuntimeError("interrupted agency artifact migration could not restore every staged row")
  await d.execute("DROP TABLE agency_run_artifacts__new")
 schema_row=await (await d.execute(
  "SELECT sql FROM sqlite_master WHERE type='table' AND name='agency_run_artifacts'"
 )).fetchone()
 artifact_sql=str(schema_row["sql"] or "") if schema_row else ""
 required_types=("research_brief","website_audit","prospect_demo","lead_decision","personalization")
 if any(f"'{kind}'" not in artifact_sql for kind in required_types):
  await d.execute("DROP TRIGGER IF EXISTS trg_agency_run_artifact_service")
  await d.execute("DROP INDEX IF EXISTS idx_agency_run_artifacts_client")
  await d.execute("DROP INDEX IF EXISTS uq_agency_run_artifact_record")
  await d.execute("""
   CREATE TABLE agency_run_artifacts__new(
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    client_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    client_service_id TEXT NOT NULL,
    service_id TEXT NOT NULL DEFAULT '',
    artifact_type TEXT NOT NULL CHECK(artifact_type IN
     ('research_report','research_brief','website','website_audit','prospect_demo',
      'lead_decision','personalization','proposal','invoice','contract','message',
      'attachment','automation','other')),
    artifact_key TEXT NOT NULL,
    record_id TEXT NOT NULL DEFAULT '',
    content_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    UNIQUE(run_id,artifact_type,artifact_key),
    FOREIGN KEY(run_id,client_id,project_id,client_service_id)
     REFERENCES agency_work_runs(id,client_id,project_id,client_service_id) ON DELETE CASCADE
   )
  """)
  await d.execute("""
   INSERT INTO agency_run_artifacts__new
    (id,run_id,client_id,project_id,client_service_id,service_id,artifact_type,
     artifact_key,record_id,content_json,created_at)
   SELECT id,run_id,client_id,project_id,client_service_id,service_id,artifact_type,
          artifact_key,record_id,content_json,created_at
   FROM agency_run_artifacts
  """)
  await d.execute("DROP TABLE agency_run_artifacts")
  await d.execute("ALTER TABLE agency_run_artifacts__new RENAME TO agency_run_artifacts")
 await d.execute("CREATE INDEX IF NOT EXISTS idx_agency_run_artifacts_client ON agency_run_artifacts(client_id,project_id,run_id,created_at)")
 duplicate=await (await d.execute("""
  SELECT artifact_type,record_id,COUNT(*) AS n FROM agency_run_artifacts
  WHERE record_id!='' GROUP BY artifact_type,record_id HAVING COUNT(*)>1 LIMIT 1
 """)).fetchone()
 if duplicate:
  raise RuntimeError(
   "agency artifact migration found an existing record linked to multiple work runs; "
   "repair duplicate run links before continuing"
  )
 await d.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_agency_run_artifact_record ON agency_run_artifacts(artifact_type,record_id) WHERE record_id!=''")
 await d.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_agency_work_runs_full_scope ON agency_work_runs(id,client_id,project_id,client_service_id,service_id)")
 await d.execute("""
  CREATE TRIGGER IF NOT EXISTS trg_agency_work_run_active_service
  BEFORE INSERT ON agency_work_runs
  WHEN NOT EXISTS(
   SELECT 1 FROM agency_client_services s JOIN agency_services v ON v.id=s.service_id
   WHERE s.id=NEW.client_service_id AND s.client_id=NEW.client_id
    AND s.project_id=NEW.project_id AND s.active=1 AND v.active=1
  )
  BEGIN SELECT RAISE(ABORT,'work run must use an active service assigned to its client and project'); END
 """)
 await d.execute("""
  CREATE TRIGGER IF NOT EXISTS trg_agency_work_run_company
  BEFORE INSERT ON agency_work_runs
  WHEN NOT EXISTS(
   SELECT 1 FROM agency_clients c
   WHERE c.id=NEW.client_id AND c.company_id=NEW.subject_company_id
  )
  BEGIN SELECT RAISE(ABORT,'work run subject company must belong to its client'); END
 """)
 await d.execute("""
  CREATE TRIGGER IF NOT EXISTS trg_agency_work_run_service
  BEFORE INSERT ON agency_work_runs
  WHEN NOT EXISTS(
   SELECT 1 FROM agency_client_services s JOIN agency_services v ON v.id=s.service_id
   WHERE s.id=NEW.client_service_id AND s.client_id=NEW.client_id
    AND s.project_id=NEW.project_id AND s.service_id=NEW.service_id
    AND s.active=1 AND v.active=1
  )
  BEGIN SELECT RAISE(ABORT,'work run service id must match the assigned active service'); END
 """)
 await d.execute("""
  CREATE TRIGGER IF NOT EXISTS trg_agency_run_artifact_service
  BEFORE INSERT ON agency_run_artifacts
  WHEN NOT EXISTS(
   SELECT 1 FROM agency_work_runs r
   WHERE r.id=NEW.run_id AND r.client_id=NEW.client_id
    AND r.project_id=NEW.project_id AND r.client_service_id=NEW.client_service_id
    AND r.service_id=NEW.service_id
  )
  BEGIN SELECT RAISE(ABORT,'artifact ownership must match the exact work run and service'); END
 """)
 await d.execute("""
  CREATE TRIGGER IF NOT EXISTS trg_agency_run_artifact_open_status
  BEFORE INSERT ON agency_run_artifacts
  WHEN NOT EXISTS(
   SELECT 1 FROM agency_work_runs r
   WHERE r.id=NEW.run_id
    AND (r.status IN ('created','running')
         OR (r.status='completed' AND NEW.artifact_type='message'))
  )
  BEGIN SELECT RAISE(ABORT,'closed work runs cannot receive new artifacts'); END
 """)
 await d.execute("""
  CREATE TRIGGER IF NOT EXISTS trg_agency_work_run_identity_immutable
  BEFORE UPDATE OF client_id,subject_company_id,project_id,client_service_id,service_id ON agency_work_runs
  BEGIN SELECT RAISE(ABORT,'work run client, project and service identity is immutable'); END
 """)
 await d.execute("""
  CREATE TRIGGER IF NOT EXISTS trg_agency_client_service_identity_immutable
  BEFORE UPDATE OF client_id,project_id,service_id ON agency_client_services
  BEGIN SELECT RAISE(ABORT,'client service identity is immutable'); END
 """)
 await d.execute("""
  CREATE TRIGGER IF NOT EXISTS trg_agency_run_artifact_immutable
  BEFORE UPDATE ON agency_run_artifacts
  BEGIN SELECT RAISE(ABORT,'run artifacts are immutable; append a new version instead'); END
 """)
 await d.execute("""
  CREATE TRIGGER IF NOT EXISTS trg_agency_work_run_terminal_immutable
  BEFORE UPDATE ON agency_work_runs
  WHEN OLD.status IN ('completed','failed','cancelled')
  BEGIN SELECT RAISE(ABORT,'terminal work runs are immutable'); END
 """)
 await d.execute("""
  CREATE TRIGGER IF NOT EXISTS trg_agency_work_run_transition_guard
  BEFORE UPDATE OF status ON agency_work_runs
  WHEN NOT (
    (OLD.status='created' AND NEW.status IN ('created','running','failed','cancelled'))
    OR (OLD.status='running' AND NEW.status IN ('completed','failed','cancelled'))
  )
  BEGIN SELECT RAISE(ABORT,'invalid work run status transition'); END
 """)
 await d.execute("""
  CREATE TRIGGER IF NOT EXISTS trg_agency_work_run_completion_evidence
  BEFORE UPDATE OF status ON agency_work_runs
  WHEN NEW.status='completed' AND NOT (
    (NEW.run_type='research' AND EXISTS(
       SELECT 1 FROM agency_run_artifacts a WHERE a.run_id=NEW.id AND a.client_id=NEW.client_id
        AND a.project_id=NEW.project_id AND a.client_service_id=NEW.client_service_id
        AND a.service_id=NEW.service_id AND a.artifact_type IN ('research_report','research_brief')
    ))
    OR (NEW.run_type='website' AND EXISTS(
       SELECT 1 FROM agency_run_artifacts a WHERE a.run_id=NEW.id AND a.client_id=NEW.client_id
        AND a.project_id=NEW.project_id AND a.client_service_id=NEW.client_service_id
        AND a.service_id=NEW.service_id AND a.artifact_type IN ('website','website_audit','prospect_demo')
    ))
    OR (NEW.run_type='automation' AND EXISTS(
       SELECT 1 FROM agency_run_artifacts a WHERE a.run_id=NEW.id AND a.client_id=NEW.client_id
        AND a.project_id=NEW.project_id AND a.client_service_id=NEW.client_service_id
        AND a.service_id=NEW.service_id AND a.artifact_type='automation'
    ))
    OR (NEW.run_type='delivery' AND EXISTS(
       SELECT 1 FROM agency_run_artifacts a WHERE a.run_id=NEW.id AND a.client_id=NEW.client_id
        AND a.project_id=NEW.project_id AND a.client_service_id=NEW.client_service_id
        AND a.service_id=NEW.service_id AND a.artifact_type IN ('website','proposal','invoice','contract','other')
    ))
    OR NEW.run_type='other'
  )
  BEGIN SELECT RAISE(ABORT,'work run completion requires an output artifact for its run type'); END
 """)
 await d.commit()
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
    if not p:return JSONResponse({"error":"a project is required when proposal lines are tied to catalogue services"},400)
    service=await (await d.execute("SELECT id,currency,active FROM agency_services WHERE id=?",(service_id,))).fetchone()
    if not service:return JSONResponse({"error":"proposal references an unknown service"},404)
    if not service["active"]:return JSONResponse({"error":"inactive services cannot be added to new proposals"},400)
    if service["currency"]!=currency:return JSONResponse({"error":"service currency does not match proposal currency"},400)
    if p:
     assigned=await (await d.execute("""SELECT 1 FROM agency_client_services
      WHERE client_id=? AND project_id=? AND service_id=? AND active=1""",(c,p,service_id))).fetchone()
     if not assigned:return JSONResponse({"error":"proposal line service is not assigned to this client project"},400)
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


# Client-scoped service execution. Every run is a separate operation and every
# output is attached to the exact client, project, service assignment and run.
_RUN_TYPES={"research","website","automation","delivery","other"}
_ARTIFACT_TYPES={"research_report","research_brief","website","website_audit","prospect_demo","lead_decision","personalization","proposal","invoice","contract","message","attachment","automation","other"}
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
  try:
   await d.execute("""INSERT INTO agency_client_services
    (id,client_id,project_id,service_id,active,created_at,updated_at)
    VALUES(?,?,?,?,1,?,?)""",(i,client_id,project_id,service_id,stamp,stamp))
   await d.commit()
   return {"item":{"id":i,"client_id":client_id,"project_id":project_id,"service_id":service_id,"active":True},"created":True}
  except aiosqlite.IntegrityError:
   await d.rollback()
   # A concurrent request may have assigned the same service first.
   existing=await (await d.execute("""SELECT id,active FROM agency_client_services
     WHERE client_id=? AND project_id=? AND service_id=?""",
     (client_id,project_id,service_id))).fetchone()
   if not existing:return JSONResponse({"error":"service assignment could not be created because an ownership constraint failed"},409)
   if not existing["active"]:
    await d.execute("UPDATE agency_client_services SET active=1,updated_at=? WHERE id=?",(now(),existing["id"]))
    await d.commit()
   return {"item":{"id":existing["id"],"client_id":client_id,"project_id":project_id,
     "service_id":service_id,"active":True},"created":False}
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
   """SELECT r.*,svc.name AS service_name,svc.category AS service_category,
      svc.currency AS service_currency,svc.price_minor AS service_price_minor,
      (SELECT a.id FROM agency_run_artifacts a
       WHERE a.run_id=r.id AND a.client_id=r.client_id AND a.project_id=r.project_id
        AND a.client_service_id=r.client_service_id AND a.service_id=r.service_id
        AND a.artifact_type='message'
       ORDER BY a.created_at DESC,a.id DESC LIMIT 1) AS latest_message_artifact_id
      FROM agency_work_runs r
      LEFT JOIN agency_client_services cs ON cs.id=r.client_service_id
       AND cs.client_id=r.client_id AND cs.project_id=r.project_id AND cs.service_id=r.service_id
      LEFT JOIN agency_services svc ON svc.id=r.service_id
      WHERE """+" AND ".join(
        clause.replace("client_id=","r.client_id=").replace("project_id=","r.project_id=").replace("client_service_id=","r.client_service_id=")
        for clause in clauses
      )+" ORDER BY r.created_at DESC,r.id",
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
  row=await (await d.execute("""SELECT s.id,s.client_id,s.project_id,s.service_id,s.active,
      v.active AS service_active,ac.company_id AS subject_company_id
   FROM agency_client_services s JOIN agency_services v ON v.id=s.service_id
   JOIN agency_clients ac ON ac.id=s.client_id WHERE s.id=?""",(assignment_id,))).fetchone()
  if not row:return JSONResponse({"error":"service assignment not found"},404)
  if row["client_id"]!=client_id or row["project_id"]!=project_id:
   return JSONResponse({"error":"service assignment does not belong to this client and project"},400)
  if not row["active"] or not row["service_active"]:
   return JSONResponse({"error":"service assignment is inactive"},400)
  run_id=ident(); stamp=now()
  try:
   await d.execute("""INSERT INTO agency_work_runs
    (id,client_id,subject_company_id,project_id,client_service_id,service_id,run_type,title,query,status,input_json,created_at)
    VALUES(?,?,?,?,?,?,?,?,?,'created',?,?)""",
    (run_id,client_id,row["subject_company_id"],project_id,assignment_id,row["service_id"],
     run_type,title,query,json.dumps(source_input,ensure_ascii=False),stamp))
  except aiosqlite.IntegrityError as e:
   return JSONResponse({"error":"work run ownership validation failed"},400)
  await d.commit()
  result=await (await d.execute("SELECT * FROM agency_work_runs WHERE id=?",(run_id,))).fetchone()
  return {"run":dict(result),"message":"A separate client-scoped work run was created. No external action was taken."}
 finally: await d.close()


async def _validate_run_record(d,run,artifact_type,record_id):
 text_only={"message","automation","other"}
 if artifact_type in text_only:
  if record_id:return False,"this artifact type stores its content in the run artifact; record_id must be empty"
  return True,""
 if artifact_type=="research_report" and not record_id:
  return True,""  # Backward-compatible operator-entered report text.
 if not record_id:return False,"record_id is required for this linked artifact type"
 table_sql={
  "website":("""SELECT p.client_id,p.id AS project_id FROM agency_websites w
               JOIN agency_projects p ON p.id=w.project_id WHERE w.id=?""",(record_id,)),
  "proposal":("SELECT client_id,project_id,items_json FROM agency_proposals WHERE id=?",(record_id,)),
  "invoice":("SELECT client_id,project_id,items_json FROM agency_invoices WHERE id=?",(record_id,)),
  "contract":("SELECT client_id,project_id,proposal_id FROM agency_contracts WHERE id=?",(record_id,)),
  "attachment":("SELECT client_id,project_id FROM agency_assets WHERE id=?",(record_id,)),
  "research_report":("SELECT company_id,run_id FROM agency_research_briefs WHERE id=?",(record_id,)),
  "research_brief":("SELECT company_id,run_id FROM agency_research_briefs WHERE id=?",(record_id,)),
  "website_audit":("SELECT company_id,run_id FROM agency_website_audits WHERE id=?",(record_id,)),
  "lead_decision":("SELECT company_id,run_id FROM agency_lead_decisions WHERE id=?",(record_id,)),
  "personalization":("SELECT company_id,run_id FROM agency_personalization_drafts WHERE id=?",(record_id,)),
  "prospect_demo":("""SELECT company_id,run_id FROM agency_prospect_demos WHERE id=?
                         UNION ALL
                         SELECT d.company_id,d.run_id FROM agency_prospect_demo_versions v
                         JOIN agency_prospect_demos d ON d.id=v.demo_id WHERE v.id=? LIMIT 1""",
                  (record_id,record_id)),
 }
 if artifact_type not in table_sql:return False,"unsupported linked artifact type"
 try:
  row=await (await d.execute(table_sql[artifact_type][0],table_sql[artifact_type][1])).fetchone()
 except aiosqlite.OperationalError:
  return False,"the referenced artifact store is not initialized"
 if not row:return False,f"{artifact_type} record not found"
 if artifact_type in {"research_report","research_brief","website_audit","lead_decision","personalization","prospect_demo"}:
  if row["company_id"]!=run["subject_company_id"] or row["run_id"]!=run["id"]:
   return False,f"{artifact_type} was not produced for this exact client company and work run"
 else:
  if row["client_id"]!=run["client_id"] or row["project_id"]!=run["project_id"]:
   return False,f"{artifact_type} does not belong to this run's client and project"
  if artifact_type in {"proposal","invoice"}:
   try:
    lines=json.loads(row["items_json"])
   except (TypeError,ValueError):
    return False,f"{artifact_type} line items are unreadable"
   if not isinstance(lines,list) or not lines or any(not isinstance(line,dict) for line in lines):
    return False,f"{artifact_type} line items are missing or malformed"
   line_services={clean(line.get("service_id"),64) for line in lines}
   if len(line_services)!=1 or "" in line_services or None in line_services or next(iter(line_services))!=run["service_id"]:
    return False,f"{artifact_type} line items do not all match this work run's assigned service"
  elif artifact_type=="contract":
   proposal_id=clean(row["proposal_id"],64)
   if not proposal_id:
    return False,"a contract must be linked to a service-scoped proposal before attaching it to a work run"
   proposal=await (await d.execute(
    "SELECT client_id,project_id,items_json FROM agency_proposals WHERE id=?",
    (proposal_id,)
   )).fetchone()
   if not proposal or proposal["client_id"]!=run["client_id"] or proposal["project_id"]!=run["project_id"]:
    return False,"the contract proposal does not belong to this exact client project"
   try:
    lines=json.loads(proposal["items_json"])
   except (TypeError,ValueError):
    return False,"the contract proposal line items are unreadable"
   if not isinstance(lines,list) or not lines or any(not isinstance(line,dict) for line in lines):
    return False,"the contract proposal line items are missing or malformed"
   line_services={clean(line.get("service_id"),64) for line in lines}
   if len(line_services)!=1 or "" in line_services or None in line_services or next(iter(line_services))!=run["service_id"]:
    return False,"the contract proposal does not match this work run's assigned service"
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
  content={**content,"recipient_email":recipient,"recipient_prospect_id":clean(content.get("recipient_prospect_id"),64),
           "subject":subject,"body":body.strip()[:30000],
           "attachment_ids":attachment_ids,"status":"draft"}
  content_json=json.dumps(content,ensure_ascii=False,separators=(",",":"))
 d=await dbopen()
 try:
  run=await (await d.execute("SELECT * FROM agency_work_runs WHERE id=?",(run_id,))).fetchone()
  if not run:return JSONResponse({"error":"work run not found"},404)
  if run["status"] not in {"created","running"} and not (
   run["status"]=="completed" and artifact_type=="message"
  ):
   return JSONResponse({"error":"only append-only client message drafts may be added after a work run is completed"},409)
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
    (id,run_id,client_id,project_id,client_service_id,service_id,artifact_type,artifact_key,record_id,content_json,created_at)
    VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
    (artifact_id,run_id,run["client_id"],run["project_id"],run["client_service_id"],run["service_id"],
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
  run=await (await d.execute("SELECT id,client_id,project_id,client_service_id,service_id FROM agency_work_runs WHERE id=?",(run_id,))).fetchone()
  if not run:return JSONResponse({"error":"work run not found"},404)
  rows=await (await d.execute("""SELECT * FROM agency_run_artifacts
    WHERE run_id=? AND client_id=? AND project_id=? AND client_service_id=? AND service_id=?
    ORDER BY created_at,id""",(run_id,run["client_id"],run["project_id"],run["client_service_id"],run["service_id"]))).fetchall()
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
               "running":{"completed","failed","cancelled"},
               "completed":set(),"failed":set(),"cancelled":set()}
  if status not in transitions.get(old["status"],set()):
   return JSONResponse({"error":f"work run cannot transition from {old['status']} to {status}"},400)
  if status=="completed":
   required={
    "research":("research_report","research_brief"),
    "website":("website","website_audit","prospect_demo"),
    "automation":("automation",),
    "delivery":("website","proposal","invoice","contract","other"),
   }.get(old["run_type"],())
   if required:
    placeholders=",".join("?" for _ in required)
    found=await (await d.execute(
     f"SELECT 1 FROM agency_run_artifacts WHERE run_id=? AND artifact_type IN ({placeholders}) LIMIT 1",
     (run_id,*required))).fetchone()
    if not found:return JSONResponse({"error":"this operation needs at least one matching output artifact before completion"},409)
  stamp=now()
  started_at=old["started_at"] or (stamp if status=="running" else "")
  completed_at=stamp if status in {"completed","failed","cancelled"} else old["completed_at"]
  summary=clean(x.get("result_summary",old["result_summary"]),4000)
  await d.execute("UPDATE agency_work_runs SET status=?,started_at=?,completed_at=?,result_summary=? WHERE id=?",
   (status,started_at,completed_at,summary,run_id))
  await d.commit()
  return {"success":True,"status":status,"started_at":started_at,"completed_at":completed_at}
 finally: await d.close()


@router.post("/work-runs/{run_id}/messages/{artifact_id}/queue")
async def queue_agency_message_for_approval(run_id: str, artifact_id: str):
 d=await dbopen()
 try:
  row=await (await d.execute("""SELECT a.*,r.status AS run_status,r.service_id AS run_service_id,
       r.subject_company_id,r.client_id AS run_client_id,r.project_id AS run_project_id,
       r.client_service_id AS run_client_service_id
       FROM agency_run_artifacts a JOIN agency_work_runs r ON r.id=a.run_id
       WHERE a.id=? AND a.run_id=?""",(artifact_id,run_id))).fetchone()
  if not row:return JSONResponse({"error":"message artifact not found in this work run"},404)
  if row["artifact_type"]!="message":
   return JSONResponse({"error":"only a message artifact can be queued"},400)
  if row["run_status"]!="completed":
   return JSONResponse({"error":"complete the exact work run before queuing its client message"},409)
  try: content=json.loads(row["content_json"])
  except (TypeError,ValueError):return JSONResponse({"error":"saved message draft is unreadable"},400)
  if not isinstance(content,dict):return JSONResponse({"error":"saved message draft is invalid"},400)
  if content.get("attachment_ids"):
   return JSONResponse({"error":"the configured mail provider supports text-only messages; remove attachments before queueing"},400)
  recipient_id=clean(content.get("recipient_prospect_id"),64)
  recipient_email=clean(content.get("recipient_email"),254).lower()
  subject=clean(content.get("subject"),250)
  body=content.get("body")
  if not recipient_id or not recipient_email or not subject or not isinstance(body,str) or not body.strip():
   return JSONResponse({"error":"message draft must name a saved contact, verified recipient email, subject and body"},400)
  prospect=await (await d.execute("""SELECT p.id,p.email,p.email_verified,p.email_status
      FROM prospects p JOIN agency_clients c ON c.company_id=p.company_id
      WHERE p.id=? AND c.id=? AND c.company_id=?""",
      (recipient_id,row["run_client_id"],row["subject_company_id"]))).fetchone()
  if not prospect:
   return JSONResponse({"error":"recipient contact is not part of this client's company"},400)
  if str(prospect["email"] or "").strip().lower()!=recipient_email:
   return JSONResponse({"error":"message recipient email does not match the saved contact"},400)
  if not bool(prospect["email_verified"]) or str(prospect["email_status"] or "").lower()!="verified":
   return JSONResponse({"error":"recipient contact email must be verified before it can enter the approval outbox"},400)
  existing=await (await d.execute(
   "SELECT id,status FROM outbox WHERE agency_message_artifact_id=?",(artifact_id,)
  )).fetchone()
  if existing:
   return JSONResponse({"error":"this message artifact has already been queued","outbox_item_id":existing["id"],"status":existing["status"]},409)
  prior_contact_message=await (await d.execute(
   """SELECT id,status FROM outbox
      WHERE agency_client_id=? AND prospect_id=?
       AND (
        status IN ('pending_review','approved','sending','sent')
        OR (status='failed' AND error LIKE 'may have gone out:%')
       )
      ORDER BY created_at DESC LIMIT 1""",
   (row["run_client_id"],recipient_id)
  )).fetchone()
  if prior_contact_message:
   return JSONResponse({
    "error":"this client contact already has a queued or sent agency message; review that item before creating another",
    "outbox_item_id":prior_contact_message["id"],
    "status":prior_contact_message["status"],
   },409)
  from sellbird.state import StateManager
  state=StateManager(db_path=str(DB))
  await state.init_db()
  item_id=await state.add_outbox_item(
   prospect_id=recipient_id,to_email=recipient_email,subject=subject,body=body.strip(),
   send_at=now(),status="pending_review",kind="sequence",approved_by="",
   agency_client_id=row["run_client_id"],agency_project_id=row["run_project_id"],
   agency_client_service_id=row["run_client_service_id"],
   agency_service_id=row["run_service_id"],agency_run_id=run_id,
   agency_message_artifact_id=artifact_id,
  )
  if not item_id:
   return JSONResponse({"error":"message artifact was already queued or could not be queued"},409)
  item=await state.get_outbox_item(item_id)
  return {"success":True,"outbox_item_id":item_id,"status":item["status"],
          "approved_by":item.get("approved_by",""),
          "message":"Queued for human approval only. Nothing was sent."}
 finally: await d.close()
