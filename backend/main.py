"""RescuePulse V3. Synthetic demonstration only. Start from backend/ with uvicorn main:app."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
from contextlib import asynccontextmanager
from typing import Annotated, Literal
from uuid import UUID

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from sqlalchemy import (JSON, Column, Float, MetaData, String, Table, create_engine,
                        delete, insert, select, update)
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import StaticPool
from starlette.concurrency import run_in_threadpool

import dispatch as op
from dispatch import require
from dsa_core import IndexedMinHeap

load_dotenv(op.ROOT / ".env", override=False)
PINS={"driver":"1111","hospital":"2222","command":"3333"}
metadata=MetaData()
world=Table("rp3_world",metadata,Column("id",String(10),primary_key=True),Column("state",JSON))
past=Table("rp3_history",metadata,Column("id",String(32),primary_key=True),Column("owner",String(64),index=True),
           Column("closed",Float,index=True),Column("record",JSON))
receipts=Table("rp3_receipts",metadata,Column("id",String(64),primary_key=True),
               Column("fingerprint",String(64)),Column("reply",JSON),Column("until",Float))
sessions=Table("rp3_sessions",metadata,Column("id",String(64),primary_key=True),
               Column("role",String(16)),Column("scope",String(16)),Column("until",Float))


class Form(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=True,allow_inf_nan=False)


class Login(Form):
    role:Literal["driver","hospital","command"]
    pin:str=Field(min_length=4,max_length=4)
    scope:str=Field(default="",max_length=16)


class Change(Form):
    action:Literal["sos","accept","reach_pickup","board","gate","admit","walk","discharge",
                   "override","reset","clear","cancel","retry"]
    expected_version:StrictInt=Field(ge=0)
    id:str=Field(default="",max_length=64)
    pickup:str=Field(default="",max_length=32)
    hospital:str=Field(default="",max_length=32)
    category:str=Field(default="",max_length=40)
    auto:StrictBool=True
    backup:str=Field(default="",max_length=32)
    reason:str=Field(default="",max_length=400)
    stabilized:StrictBool=False
    confirmation:str=Field(default="",max_length=32)


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def verify_scope(role,scope):
    require((role=="driver" and scope in op.POSTS) or
            (role=="hospital" and scope in op.SITES) or (role=="command" and not scope),
            "Invalid role selection.",403)


def check(row,body):
    require(row["version"]==body.expected_version,"This record changed. Refresh and review.")


def release(c,d,now,reason):
    if c["lock"]:
        op.bed_change(d,c["hospital"],c["category"],"release")
    c.update(lock=None,offers=[],priority=None,expires=None)
    op.stage(c,"Reset",now,reason)


def change(conn,d,now,actor,b):
    role,scope=actor
    action=b.action
    reply={"ok":True}
    if action=="sos":
        require(role=="citizen","Open Citizen to request help.",403)
        require(b.expected_version==0,"New requests require version zero.")
        return dict(ok=True,id=op.create(d,scope,b,now)["id"])
    if action=="clear":
        require(role=="command","Command only.",403)
        require(b.confirmation=="CLEAR HISTORY","Confirmation required.",422)
        require(not d["active"],"Reset or complete all active cases first.")
        require(b.expected_version==d["revision"],"Data changed. Review first.")
        conn.execute(delete(past))
        conn.execute(delete(receipts))
        d["stats"]=dict(dispatched=0,admitted=0,overrides=0)
        d["arrivals"]={c:0 for c in op.CATEGORIES}
        d["walkins"]=[]
        for patient in d["patients"].values():
            patient.update(case=None,source="Existing admission",admitted=0)
        return reply
    if action in ("walk","discharge"):
        require(role=="hospital","Hospital only.",403)
        require(b.category in op.CATEGORIES,"Invalid category.",422)
        if action=="discharge":
            patient=d["patients"].get(b.id)
            require(not patient or patient["hospital"]==scope,"Wrong hospital.",403)
        check(d["beds"][scope][b.category],b)
        if action=="walk":
            reply["id"]=op.admit(d,scope,b.category,now)
        else:
            p=d["patients"].get(b.id)
            require(p and p["hospital"]==scope and p["category"]==b.category,"Admission not found.",404)
            op.bed_change(d,scope,b.category,"discharge")
            del d["patients"][b.id]
            if p["case"]:
                record=conn.scalar(select(past.c.record).where(past.c.id==p["case"]))
                if record:
                    op.log(record,now,"Patient discharged")
                    conn.execute(update(past).where(past.c.id==p["case"]).values(record=record))
            elif p["source"]=="Walk-in":
                for item in d["walkins"]:
                    if item["id"]==b.id:
                        item["discharged"]=now
        return reply

    c=d["active"].get(b.id)
    require(c and c["status"] not in op.FINAL,"This case is no longer active.")
    if action in ("cancel","retry"):
        require(role=="citizen" and c["owner"]==scope,"Not your incident.",403)
        check(c,b)
        require(c["status"] in ("Searching","Needs attention"),"An assigned case requires command review.")
        if action=="cancel":
            release(c,d,now,"Citizen cancelled before assignment")
        else:
            require(c["status"]=="Needs attention","An offer is already active.")
            require(d["beds"][c["hospital"]][c["category"]]["available"],"No free bed at the selected hospital.")
            op.broadcast(d,c,now)
    elif action=="reset":
        require(role=="command","Command only.",403)
        check(c,b)
        release(c,d,now,"Command reset this exercise")
    elif action in ("accept","reach_pickup","board","gate"):
        require(role=="driver","Driver only.",403)
        if action=="accept":
            require(any(u["unit"]==scope for u in c["candidates"]),"Offer belongs to another unit.",403)
        else:
            require(c["unit"]==scope,"Not assigned to this unit.",403)
        require(not c["auto"],"Automatic dispatch is managing this journey.")
        check(c,b)
        if action=="accept":
            op.claim(d,c,scope,now)
        else:
            op.travel(c,action,now)
    else:
        require(role=="hospital" and scope==c["hospital"],"Wrong receiving desk.",403)
        check(c,b)
        if action=="admit":
            op.admit(d,scope,c["category"],now,c)
        elif action=="override":
            op.divert(d,c,b,now)
        else:
            raise HTTPException(422,"Unsupported command.")
    return reply


def public_case(c):
    fields=("id","version","status","category","hospital","auto","unit","lock","created",
            "since","due","expires","priority","minutes","pickup")
    return {**{k:c[k] for k in fields},"path":op.line(c["path"]),
            "pickupName":op.PLACES[c["pickup"]]}


def case_history(c):
    return {**public_case(c), "samples":c.get("samples",[]), **{k:c[k] for k in ("events","legs","choices","original","candidates","overrides")}}


def snapshot(conn,d,actor,now,pickup,cat):
    role,scope=actor
    active=list(d["active"].values())
    reply=dict(now=now,role=role,scope=scope if role!="citizen" else "",revision=d["revision"])
    if role=="citizen":
        require(pickup in op.PICKUPS and cat in op.CATEGORIES,"Unknown pickup or category.",422)
        own=next((c for c in active if c["owner"]==scope),None)
        if not own:
            own=conn.scalar(select(past.c.record).where(past.c.owner==scope).order_by(past.c.closed.desc()).limit(1))
        reply.update(case=public_case(own) if own else None,
                     nearby=([o for o in own["candidates"] if o["unit"] in own["offers"]]
                             if own and own["status"]=="Searching" else op.nearest(d,pickup)),
                     choices=op.ranking(d,pickup,cat),pickup=pickup,category=cat)
    elif role=="driver":
        unit=next((c for c in active if c["unit"]==scope),None)
        reply.update(case=public_case(unit) if unit else None,
                     offers=[public_case(c) for c in active if scope in c["offers"]],
                     post=op.G.get_coordinates(op.POSTS[scope]))
    elif role=="hospital":
        incoming={c["id"]:c for c in active if c["hospital"]==scope and c["lock"]}
        # FIFO within each priority tier. A critical transfer always precedes routine arrivals.
        queue=IndexedMinHeap.from_items((key,(0 if c["priority"]==0 else 1,
                 c.get("transfer_at",c["created"]),key)) for key,c in incoming.items())
        arrivals=[]
        while queue:
            c=incoming[queue.pop()[0]]
            fields=("id","version","status","category","hospital","unit","lock","priority","minutes","since","due","auto")
            arrivals.append({**{k:c[k] for k in fields},
                             "alternatives":[h for h in op.SITES if h not in c["visited"]],
                             "late":c["status"]=="At gate" or
                               (c["status"]=="To hospital" and (op.route(op.current_node(c,now),scope).cost_min<=2
                                or (c["auto"] and c["due"]-now<=2)))})
        reply.update(beds=d["beds"][scope],incoming=arrivals,
                     patients=[p for p in d["patients"].values() if p["hospital"]==scope])
    else:
        cases=[case_history(c) for c in active]
        archived=[case_history(c) for c in conn.scalars(select(past.c.record).order_by(past.c.closed.desc()))]
        reply.update(active=cases,history=archived,stats=d["stats"],arrivals=d["arrivals"],
                     walkins=d["walkins"],units=[dict(unit=k,post=op.G.get_coordinates(v)) for k,v in op.POSTS.items()],
                     inventory=d["beds"])
    return reply


class Store:
    def __init__(self,url,clock,seed):
        url=make_url(url)
        if url.drivername in ("postgres","postgresql"):
            url=url.set(drivername="postgresql+psycopg")
        self.sqlite=url.get_backend_name()=="sqlite"
        if not self.sqlite and url.get_backend_name()!="postgresql":
            raise RuntimeError("SQLite or PostgreSQL required.")
        options={}
        if self.sqlite:
            options["connect_args"]={"timeout":15,"check_same_thread":False}
            if url.database in ("",None,":memory:"):
                options["poolclass"]=StaticPool
        self.engine=create_engine(url,hide_parameters=True,pool_pre_ping=True,**options)
        self.clock=clock
        self.seed=seed
        self.mutex=threading.RLock()
        self.failures={}
        self.clean_at=0

    def init(self):
        with self.engine.begin() as conn:
            if self.sqlite:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            else:
                conn.exec_driver_sql("SELECT pg_advisory_xact_lock(2540003)")
            metadata.create_all(conn)
            if conn.scalar(select(world.c.id)) is None:
                conn.execute(insert(world).values(id="demo",state=op.seed(self.seed)))
        self.run("tick")

    def actor(self,conn,token,visitor,now,scopes):
        if token:
            row=conn.execute(select(sessions).where(sessions.c.id==digest(token))).first()
            require(row and row.until>now,"Please enter the PIN again.",401)
            # A scope is an assertion about an existing session, never a selector.
            expected=[row.scope] if row.role in ("driver","hospital") else []
            require(scopes==expected,"Unlock the selected unit or facility first.",403)
            return row.role,row.scope
        require(visitor,"A visitor session is required.",401)
        require(not scopes,"A visitor cannot use a staff scope.",403)
        return "citizen",digest(str(visitor))

    def persist(self,conn,d,now):
        for key,c in list(d["active"].items()):
            if c["status"] in op.FINAL:
                conn.execute(insert(past).values(id=key,owner=c["owner"],closed=now,record=c))
                del d["active"][key]
        op.validate(d)
        d["revision"]+=1
        conn.execute(update(world).where(world.c.id=="demo").values(state=d))

    def run(self,operation,token="",visitor=None,body=None,key=None,pickup="0",cat="Trauma ICU",ip="",scopes=None):
        # A single row is the serialization point for the five-unit simulation.
        with self.mutex,self.engine.begin() as conn:
            if self.sqlite:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            stmt=select(world.c.state).where(world.c.id=="demo")
            if not self.sqlite:
                stmt=stmt.with_for_update()
            d=conn.scalar(stmt)
            now=self.clock()
            if now>=self.clean_at:
                for table in (sessions,receipts):
                    conn.execute(delete(table).where(table.c.until<=now))
                self.clean_at=now+300
            if operation=="login":
                attempts=[t for t in self.failures.get(ip,[]) if now-t<60]
                require(len(attempts)<10,"Too many incorrect PINs. Wait one minute.",429)
                if not hmac.compare_digest(body.pin.encode(),PINS[body.role].encode()):
                    self.failures[ip]=attempts+[now]
                    raise HTTPException(401,"Incorrect demo PIN.")
                verify_scope(body.role,body.scope)
                return self.issue(conn,body.role,body.scope,now)
            if operation!="tick":
                actor=self.actor(conn,token,visitor,now,scopes or [])
            if operation=="logout":
                conn.execute(delete(sessions).where(sessions.c.id==digest(token)))
                return {"ok":True}
            if any(c["due"] and now>=c["due"] for c in d["active"].values()):
                op.tick(d,now)
                self.persist(conn,d,now)
            if operation=="tick":
                return
            if operation=="state":
                return snapshot(conn,d,actor,now,pickup,cat)
            rid=digest("|".join([*actor,str(key)]))
            payload=digest(body.model_dump_json())
            receipt=conn.execute(select(receipts).where(receipts.c.id==rid)).first()
            if receipt:
                require(receipt.fingerprint==payload,"Request key already used for another change.")
                return receipt.reply
            result=change(conn,d,now,actor,body)
            self.persist(conn,d,now)
            conn.execute(insert(receipts).values(id=rid,fingerprint=payload,reply=result,until=now+86400))
            return result

    @staticmethod
    def issue(conn,role,scope,now):
        value=secrets.token_urlsafe(32)
        conn.execute(insert(sessions).values(id=digest(value),role=role,scope=scope,until=now+14400))
        return dict(token=value,role=role,scope=scope)


def token(req):
    value=req.headers.get("Authorization","")
    if not value:
        return ""
    require(value.startswith("Bearer ") and 7<len(value)<200,"Invalid session.",401)
    return value[7:]


def create_app(database_url=None,*,clock=time.time,background=True,seed=None):
    cloud = os.getenv("VERCEL") == "1" and database_url is None
    fallback = ("sqlite:////tmp/rescuepulse_v3.db" if cloud
                else "sqlite:///./rescuepulse_v3.db")
    url = database_url or os.getenv("DATABASE_URL") or fallback
    if cloud and url.startswith("sqlite"):
        url = fallback
    init_lock = threading.Lock()

    def initialize(app):
        with init_lock:
            if not hasattr(app.state, "store"):
                store = Store(url, clock, seed)
                store.init()
                app.state.store = store

    @asynccontextmanager
    async def lifespan(app):
        if cloud:
            yield
            return
        store = Store(url, clock, seed)
        app.state.store = store
        stop=asyncio.Event()
        async def worker():
            while not stop.is_set():
                try:
                    await asyncio.wait_for(stop.wait(),timeout=0.5)
                except TimeoutError:
                    try:
                        await run_in_threadpool(store.run,"tick")
                    except Exception:
                        logging.exception("Could not advance the demo. Retrying.")
        try:
            await run_in_threadpool(store.init)
            task=asyncio.create_task(worker()) if background else None
            yield
        finally:
            stop.set()
            if 'task' in locals() and task:
                await task
            store.engine.dispose()

    app=FastAPI(title="RescuePulse Karachi · V3 simulation",lifespan=lifespan)
    origins=os.getenv("ALLOWED_ORIGINS","http://localhost:3000,http://127.0.0.1:3000")
    app.add_middleware(CORSMiddleware,allow_origins=[s.strip() for s in origins.split(",") if s.strip()!="*"],
        allow_methods=["GET","POST"],allow_headers=["Authorization","Content-Type","Idempotency-Key","X-Visitor","X-Scope"])
    @app.middleware("http")
    async def headers(req,call_next):
        if cloud and not hasattr(app.state, "store"):
            await run_in_threadpool(initialize, app)
        res=await call_next(req)
        res.headers["Cache-Control"]="no-store"
        res.headers["X-Content-Type-Options"]="nosniff"
        return res

    @app.exception_handler(SQLAlchemyError)
    async def db_failure(req,error):
        return JSONResponse({"detail":"Database unavailable. Retry shortly."},503)

    @app.get("/health")
    def health(request:Request):
        with request.app.state.store.engine.connect() as conn:
            if not conn.scalar(select(world.c.id)):
                raise HTTPException(503,"Database not ready")
        return {"status":"ready"}

    @app.get("/api/catalog")
    def catalog():
        return op.CATALOG

    @app.post("/api/login")
    def login(request:Request,body:Login):
        return request.app.state.store.run("login",body=body,ip=request.client.host if request.client else "local")

    @app.post("/api/scope")
    def scope():
        # Explicitly reject older clients that rotate a token without a fresh PIN.
        raise HTTPException(403,"Lock this workspace and sign in to the requested unit or facility.")

    @app.post("/api/logout")
    def logout(request:Request):
        return request.app.state.store.run("logout",token(request),scopes=request.headers.getlist("x-scope"))

    @app.get("/api/state")
    def state(request:Request,pickup:str="0",category:str="Trauma ICU",x_visitor:Annotated[UUID|None,Header()]=None):
        return request.app.state.store.run("state",token(request),x_visitor,pickup=pickup,cat=category,
                                           scopes=request.headers.getlist("x-scope"))

    @app.post("/api/action")
    def action(request:Request,body:Change,idempotency_key:Annotated[UUID,Header()],
               x_visitor:Annotated[UUID|None,Header()]=None):
        return request.app.state.store.run("change",token(request),x_visitor,body,idempotency_key,
                                           scopes=request.headers.getlist("x-scope"))

    @app.get("/api/benchmarks")
    def report(request:Request):
        store=request.app.state.store
        with store.engine.connect() as conn:
            role,_=store.actor(conn,token(request),None,store.clock(),request.headers.getlist("x-scope"))
        require(role=="command","Command only.",403)
        try:
            return json.loads((op.ROOT/"reports"/"benchmark.json").read_text(encoding="utf-8"))
        except (OSError,ValueError):
            return dict(status="NOT_GENERATED",metadata={},rows=[],summary={},failures=[],fleet={})
    return app


app=create_app()

