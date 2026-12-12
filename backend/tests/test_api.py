"""HTTP contract, invariants, restart recovery and contention tests. No external server."""
import concurrent.futures
import threading
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

import dispatch as op
import main

CAT=op.CATEGORIES[0]


@pytest.fixture
def config(tmp_path):
    clock=[1800000000.]
    return dict(database_url="sqlite:///"+str(tmp_path/"test.db"),clock=lambda:clock[0],
                background=False,seed=123),clock


@pytest.fixture
def app(config):
    with TestClient(main.create_app(**config[0])) as c:
        yield c


def ok(r):
    assert r.status_code==200,r.text
    return r.json()


def login(c,role,scope=""):
    result=ok(c.post("/api/login",json=dict(role=role,pin=main.PINS[role],scope=scope)))
    return {"Authorization":"Bearer "+result["token"],**({"X-Scope":scope} if scope else {})}


def visitor():
    return {"X-Visitor":str(uuid4())}


def state(c,headers,**params):
    return ok(c.get("/api/state",headers=headers,params=params))


def call(c,h,action,version=0,key=None,**kwargs):
    return c.post("/api/action",headers={**h,"Idempotency-Key":key or str(uuid4())},
                  json=dict(action=action,expected_version=version,**kwargs))


def sos(c,h,site="h4",auto=False,cat=CAT,pickup="0",key=None):
    return ok(call(c,h,"sos",key=key,auto=auto,hospital=site,category=cat,pickup=pickup))["id"]


def act(c,h,action,record,**kwargs):
    return call(c,h,action,record["version"],id=record["id"],**kwargs)


def mine(c,v):
    return state(c,v)["case"]


def start(c,site="h4",cat=CAT,pickup="0"):
    v=visitor()
    unit=state(c,v,pickup=pickup)["nearby"][0]["unit"]
    driver=login(c,"driver",unit)
    sos(c,v,site,cat=cat,pickup=pickup)
    ok(act(c,driver,"accept",mine(c,v)))
    return v,driver


def board(c,site="h4",cat=CAT,pickup="0"):
    v,driver=start(c,site,cat,pickup)
    for cmd in ("reach_pickup","board"):
        ok(act(c,driver,cmd,mine(c,v)))
    return v,driver


def verify(b):
    assert b["available"]+b["occupied"]+b["reserved"]==b["total"]
    assert min(b.values())>=0


def test_permissions(app):
    assert ok(app.get("/health"))=={"status":"ready"}
    assert app.get("/api/state").status_code==401
    assert app.post("/api/login",json=dict(role="command",pin="1111")).status_code==401
    assert app.post("/api/login",json=dict(role="driver",pin="1111",scope="7")).status_code==403
    assert app.get("/api/benchmarks",headers=login(app,"hospital","h1")).status_code==403
    assert app.get("/api/benchmarks",headers=login(app,"command")).status_code==200
    assert call(app,visitor(),"clear").status_code==403
    assert app.post("/api/action",headers=visitor(),json={"action":"sos","expected_version":0}).status_code==422
    assert app.post("/api/action",headers={**visitor(),"Idempotency-Key":str(uuid4())},
                    json=dict(action="sos")).status_code==422


@pytest.mark.parametrize("role,scopes",[("hospital",list(op.SITES)),("driver",list(op.POSTS))])
def test_lock_requires_fresh_login(app,role,scopes):
    for i,scope in enumerate(scopes):
        h=login(app,role,scope)
        assert state(app,h)["scope"]==scope
        other=scopes[(i+1)%len(scopes)]
        assert app.post("/api/scope",headers=h,json={"scope":other}).status_code==403
        assert state(app,h)["scope"]==scope
        ok(app.post("/api/logout",headers=h))
        assert app.get("/api/state",headers=h).status_code==401
        assert app.get("/api/state",headers={**h,"X-Scope":other}).status_code==401


@pytest.mark.parametrize("role,scope,other",[("hospital","h4","h5"),("driver","2","1")])
def test_invalid_scope_on_reads_actions_and_logout(app,role,scope,other):
    h=login(app,role,scope)
    valid=state(app,h)
    for bad in [None,"",other,"h7" if role=="driver" else "3",scope+","+other]:
        auth={"Authorization":h["Authorization"]}
        if bad is not None:
            auth["X-Scope"]=bad
        assert app.get("/api/state",headers=auth).status_code==403
        assert call(app,auth,"walk" if role=="hospital" else "accept",1,category=CAT).status_code==403
        assert app.post("/api/logout",headers=auth).status_code==403
    duplicate=list(h.items())+[("X-Scope",scope)]
    assert app.get("/api/state",headers=duplicate).status_code==403
    assert state(app,h)==valid


def test_scope_checked_before_idempotent_replay(app):
    a=login(app,"hospital","h2")
    key=str(uuid4())
    version=state(app,a)["beds"][CAT]["version"]
    initial=ok(call(app,a,"walk",version,key=key,category=CAT))
    forged={**a,"X-Scope":"h3"}
    assert call(app,forged,"walk",version,key=key,category=CAT).status_code==403
    assert ok(call(app,a,"walk",version,key=key,category=CAT))==initial


def test_unscoped_roles_and_cors(app):
    for h in [visitor(),login(app,"command")]:
        assert app.get("/api/state",headers={**h,"X-Scope":"h1"}).status_code==403
    response=app.options("/api/action",headers={"Origin":"http://localhost:3000",
        "Access-Control-Request-Method":"POST","Access-Control-Request-Headers":"X-Scope, Authorization"})
    assert response.status_code==200
    assert "x-scope" in response.headers["access-control-allow-headers"].lower()


def test_catalog_and_all_routes(app):
    catalog=ok(app.get("/api/catalog"))
    assert len(catalog["sites"])==7 and len(catalog["categories"])==5 and len(catalog["units"])==5
    d=op.seed(4)
    for p in op.PICKUPS:
        crew=op.nearest(d,p)
        assert len(crew)==3 and [u["eta"] for u in crew]==sorted(u["eta"] for u in crew)
        for h in op.SITES:
            assert op.route(p,h).goal==h
    assert op.G.bound_80_verified()


@pytest.mark.parametrize("h",list(op.SITES))
def test_exact_facility_isolation_and_admit(app,h):
    er=login(app,"hospital",h)
    before=state(app,er)["beds"][CAT]
    v,driver=start(app,h)
    assert mine(app,v)["lock"]=="Soft"
    assert mine(app,visitor()) is None
    for site in op.SITES:
        other=login(app,"hospital",site)
        view=state(app,other)
        assert len(view["incoming"])==int(site==h)
        assert all(p["hospital"]==site for p in view["patients"])
        assert "history" not in view and "units" not in view
        if site!=h:
            assert act(app,other,"admit",mine(app,v)).status_code==403
    assert act(app,er,"admit",mine(app,v)).status_code==409
    assert act(app,driver,"board",mine(app,v)).status_code==409
    for cmd in ["reach_pickup","board"]:
        ok(act(app,driver,cmd,mine(app,v)))
    assert mine(app,v)["lock"]=="Hard"
    b=state(app,er)["beds"][CAT]
    assert b["reserved"]==1 and b["available"]==before["available"]-1
    ok(act(app,er,"admit",mine(app,v)))
    assert mine(app,v)["status"]=="Admitted"
    assert state(app,driver)["case"] is None
    view=state(app,er)
    b=view["beds"][CAT]
    assert b["reserved"]==0 and b["occupied"]==before["occupied"]+1
    patient=next(p for p in view["patients"] if p["source"]=="Ambulance")
    ok(call(app,er,"discharge",b["version"],category=CAT,id=patient["id"]))
    assert state(app,er)["beds"][CAT]["available"]==before["available"]
    assert call(app,er,"discharge",b["version"]+1,category=CAT,id=patient["id"]).status_code==404


@pytest.mark.parametrize("category",op.CATEGORIES)
def test_independent_walkin_discharge_and_no_expiry(app,config,category):
    er=login(app,"hospital","h2")
    before=state(app,er)["beds"]
    b=before[category]
    pid=ok(call(app,er,"walk",b["version"],category=category))["id"]
    config[1][0]+=3601
    changed=state(app,er)["beds"]
    assert changed[category]["available"]==b["available"]-1
    for k in before:
        if k!=category:
            assert before[k]==changed[k]
    assert call(app,er,"walk",b["version"],category=category).status_code==409
    other=login(app,"hospital","h1")
    assert call(app,other,"discharge",1,id=pid,category=category).status_code==403
    ok(call(app,er,"discharge",b["version"]+1,id=pid,category=category))
    verify(state(app,er)["beds"][category])


def test_sixty_second_boundary_and_retry(app,config):
    v=visitor()
    sos(app,v)
    driver=login(app,"driver","1")
    config[1][0]+=59.99
    assert len(state(app,driver)["offers"])==1
    config[1][0]+=.02
    assert not state(app,driver)["offers"]
    assert mine(app,v)["status"]=="Needs attention"
    ok(act(app,v,"retry",mine(app,v)))
    assert mine(app,v)["status"]=="Searching"
    ok(act(app,v,"cancel",mine(app,v)))
    assert mine(app,v)["status"]=="Reset"


def test_concurrent_accept_two_workers(app,config):
    v=visitor()
    sos(app,v)
    case=mine(app,v)
    h=[login(app,"driver",u["unit"]) for u in state(app,v)["nearby"]]
    assert not state(app,login(app,"driver","5"))["offers"]
    fence=threading.Barrier(2,timeout=6)
    def run(c,driver):
        fence.wait()
        return act(c,driver,"accept",case).status_code
    with TestClient(main.create_app(**config[0])) as other, concurrent.futures.ThreadPoolExecutor(2) as pool:
        jobs=[pool.submit(run,client,head) for client,head in zip([app,other],h)]
        assert sorted(j.result(timeout=10) for j in jobs)==[200,409]
    assert sum(bool(state(app,head)["case"]) for head in h)==1
    assert not any(state(app,head)["offers"] for head in h)
    assert state(app,login(app,"hospital","h4"))["beds"][CAT]["reserved"]==1


def test_one_remaining_bed_two_requests(app,config):
    er=login(app,"hospital","h1")
    while (b:=state(app,er)["beds"][CAT])["available"]>1:
        ok(call(app,er,"walk",b["version"],category=CAT))
    requests=[]
    for u in ("1","2"):
        v=visitor()
        sos(app,v,"h1")
        requests.append((login(app,"driver",u),mine(app,v)))
    with TestClient(main.create_app(**config[0])) as other, concurrent.futures.ThreadPoolExecutor(2) as pool:
        jobs=[pool.submit(act,c,auth,"accept",record) for c,(auth,record) in zip([app,other],requests)]
        assert sorted(j.result().status_code for j in jobs)==[200,409]
    b=state(app,er)["beds"][CAT]
    assert (b["available"],b["reserved"])==(0,1)
    assert call(app,er,"walk",b["version"],category=CAT).status_code==409
    assert call(app,visitor(),"sos",category=CAT,pickup="0",hospital="h1").status_code==409


def test_restart_auto_progress_and_replay(config):
    opts,clock=config
    v,key=visitor(),str(uuid4())
    with TestClient(main.create_app(**opts)) as c:
        first=sos(c,v,auto=True,key=key)
        assert sos(c,v,auto=True,key=key)==first
        assert call(c,v,"sos",key=key,category=CAT,hospital="h1",pickup="0").status_code==409
        assert call(c,v,"sos",category=CAT,hospital="h4",pickup="0").status_code==409
        clock[0]+=2
        assert mine(c,v)["lock"]=="Soft"
    clock[0]+=12
    with TestClient(main.create_app(**opts)) as c:
        assert mine(c,v)["lock"]=="Hard"
        clock[0]+=18
        assert mine(c,v)["status"]=="At gate"
        clock[0]+=7
        assert mine(c,v)["status"]=="Admitted"
        view=state(c,login(c,"command"))
        assert view["stats"]==dict(admitted=1,dispatched=1,overrides=0)
        assert len(view["history"][0]["legs"])==2
        assert view["history"][0]["id"]==first


def test_authorized_diversion_and_priority(app):
    v,driver=board(app)
    original=login(app,"hospital","h4")
    backup=login(app,"hospital","h5")
    before=state(app,backup)["beds"][CAT]
    case=mine(app,v)
    assert act(app,driver,"override",case,backup="h5",reason="Walk-in").status_code==403
    assert act(app,original,"override",case,backup="h5",reason=" ").status_code==422
    assert act(app,original,"override",case,backup="h4",reason="Test").status_code==422
    ok(act(app,original,"override",case,backup="h5",reason="Simulated walk-in"))
    assert act(app,original,"override",case,backup="h5",reason="Repeated").status_code==403
    assert not state(app,original)["incoming"]
    assert state(app,original)["beds"][CAT]["reserved"]==0
    view=state(app,backup)
    assert view["incoming"][0]["priority"]==0
    assert view["beds"][CAT]["available"]==before["available"]-1
    assert mine(app,v)["hospital"]=="h5"
    ok(act(app,backup,"admit",mine(app,v)))
    assert state(app,login(app,"command"))["stats"]["overrides"]==1


def test_late_override_requires_human_confirmation(app):
    v,driver=board(app)
    ok(act(app,driver,"gate",mine(app,v)))
    er=login(app,"hospital","h4")
    case=mine(app,v)
    assert act(app,er,"override",case,backup="h3",reason="Test").status_code==409
    assert mine(app,v)["hospital"]=="h4"
    ok(act(app,er,"override",case,backup="h3",reason="Test",stabilized=True))
    assert mine(app,v)["hospital"]=="h3"


def test_failed_backup_and_transaction_rollback(app,monkeypatch):
    v,_=board(app)
    er=login(app,"hospital","h4")
    back=login(app,"hospital","h5")
    while (b:=state(app,back)["beds"][CAT])["available"]:
        ok(call(app,back,"walk",b["version"],category=CAT))
    assert act(app,er,"override",mine(app,v),backup="h5",reason="Test").status_code==409
    assert state(app,er)["incoming"][0]["lock"]=="Hard"
    with monkeypatch.context() as patch:
        def fail(data):
            raise SQLAlchemyError("commit failure")
        patch.setattr(op,"validate",fail)
        assert act(app,er,"override",mine(app,v),backup="h2",reason="Test").status_code==503
    assert mine(app,v)["hospital"]=="h4"
    assert state(app,login(app,"hospital","h2"))["beds"][CAT]["reserved"]==0


def test_dual_reset_preserves_counts_and_active_admissions(app):
    v,driver=board(app)
    command=login(app,"command")
    er=login(app,"hospital","h4")
    ok(call(app,er,"walk",state(app,er)["beds"][CAT]["version"],category=CAT))
    revision=state(app,command)["revision"]
    assert call(app,command,"clear",revision,confirmation="CLEAR HISTORY").status_code==409
    ok(act(app,command,"reset",mine(app,v)))
    s=state(app,command)
    assert len(s["history"])==1 and s["stats"]["dispatched"]==1
    assert s["stats"]["admitted"]==1 and s["inventory"]["h4"][CAT]["reserved"]==0
    assert call(app,command,"clear",s["revision"]).status_code==422
    ok(call(app,command,"clear",s["revision"],confirmation="CLEAR HISTORY"))
    empty=state(app,command)
    assert not empty["history"] and not empty["walkins"] and not any(empty["stats"].values())
    assert empty["inventory"]==s["inventory"]
    assert not state(app,driver)["case"]



def test_manual_offers_follow_remaining_original_recipients(app):
    a,b=visitor(),visitor()
    first=sos(app,a)
    second=sos(app,b,site="h5")
    advertised=[r["unit"] for r in state(app,a)["nearby"]]
    drivers={i:login(app,"driver",i) for i in op.POSTS}
    for unit,auth in drivers.items():
        expected={first,second} if unit in advertised else set()
        assert {o["id"] for o in state(app,auth)["offers"]}==expected
    ok(act(app,drivers[advertised[1]],"accept",mine(app,b)))
    assert [r["unit"] for r in state(app,a)["nearby"]]==[advertised[0],advertised[2]]
    assert state(app,drivers[advertised[1]])["case"]["id"]==second
    outsider=next(x for x in drivers if x not in advertised)
    assert act(app,drivers[outsider],"accept",mine(app,a)).status_code==403
    assert act(app,drivers[outsider],"reach_pickup",mine(app,b)).status_code==403


def test_command_only_milestones_and_automatic_ownership(app,config):
    v=visitor()
    sos(app,v,auto=True)
    unit=state(app,v)["nearby"][0]["unit"]
    actor=login(app,"driver",unit)
    assert act(app,actor,"accept",mine(app,v)).status_code==409
    config[1][0]+=3
    assert mine(app,v)["unit"]==unit
    assert act(app,actor,"reach_pickup",mine(app,v)).status_code==409
    assert "samples" not in state(app,actor)["case"]
    config[1][0]+=50
    assert "samples" not in mine(app,v)
    cmd=state(app,login(app,"command"))
    assert not cmd["active"]
    samples=cmd["history"][0]["samples"]
    assert [p["stage"] for p in samples]==["To pickup","At pickup","To hospital","At gate","Admitted"]
    assert samples[-1]["remaining"]==0
    assert [samples[-1][x] for x in ("lat","lon")]==list(op.G.get_coordinates("h4"))


def test_backup_critical_arrival_precedes_existing_incoming_case(app):
    a,_=start(app,"h5")
    b,_=board(app,"h4")
    src,dest=login(app,"hospital","h4"),login(app,"hospital","h5")
    ok(act(app,src,"override",mine(app,b),backup="h5",reason="Demo bed closure",stabilized=True))
    queue=state(app,dest)["incoming"]
    assert [r["id"] for r in queue]==[mine(app,b)["id"],mine(app,a)["id"]]
    assert [r["priority"] for r in queue]==[0,None]
    assert state(app,src)["incoming"]==[]
    assert act(app,src,"admit",mine(app,b)).status_code==403


def test_clear_rejected_during_live_traffic(app):
    v,driver=board(app)
    cmd=login(app,"command")
    before=state(app,cmd)
    assert call(app,cmd,"clear",before["revision"],confirmation="CLEAR HISTORY").status_code==409
    assert mine(app,v)["lock"]=="Hard"
    assert state(app,cmd)["stats"]==before["stats"]
    assert state(app,driver)["case"]["id"]==mine(app,v)["id"]
