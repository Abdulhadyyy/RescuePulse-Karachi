"""V3 domain logic. All writes take place inside one serialized DB transaction."""
from __future__ import annotations

import json
import random
import secrets
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException
from ai_core import astar
from dsa_core import IndexedMinHeap, load_graph

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "data" / "karachi_synthetic.json"
DATA = json.loads(SOURCE.read_text(encoding="utf-8"))
G = load_graph(SOURCE).snapshot()
SITES = {h["id"]: h for h in DATA["hospitals"]}
CATEGORIES = DATA["categories"]
PLACES = {k: v.landmark for k,v in G.nodes.items()}
ROADS = [dict(id=k, name=n.landmark, lat=n.lat, lon=n.lon)
         for k,n in G.nodes.items() if not n.er_gate]
PICKUPS = {p["id"] for p in ROADS}
POSTS = {str(i): n for i,n in enumerate(DATA["posts"], 1)}
CATALOG = dict(sites=list(SITES.values()), places=ROADS, categories=CATEGORIES,
               units=list(POSTS), simulation=True)
FINAL = {"Admitted", "Reset"}
OFFER_SECONDS = 60
DURATIONS = {"Searching": 2, "To pickup": 9, "At pickup": 3,
             "To hospital": 18, "At gate": 7}


def require(ok, text, status=409):
    if not ok:
        raise HTTPException(status, text)


def uid():
    return secrets.token_hex(8)


@lru_cache(maxsize=6000)
def route(start, end):
    return astar(G, start, (end,))


def line(path):
    return [G.get_coordinates(k) for k in path]


def seed(seed_value=None):
    rng = random.Random(seed_value)
    inventory = {}
    people = {}
    for h in SITES:
        inventory[h] = {}
        for j,cat in enumerate(CATEGORIES):
            total = rng.randint(*[(6,16),(5,12),(3,9),(14,35),(4,12)][j])
            used = rng.randint(1,total-2)
            inventory[h][cat] = dict(total=total, available=total-used,
                                     reserved=0, occupied=used, version=1)
            for _ in range(used):
                k=uid()
                people[k]=dict(id=k, hospital=h, category=cat, source="Initial census",
                               case=None, admitted=0)
    return dict(beds=inventory,patients=people,active={},revision=0,
                stats=dict(dispatched=0,admitted=0,overrides=0),
                arrivals={c:0 for c in CATEGORIES},walkins=[])


def bed_change(d, site, category, event):
    b = d["beds"][site][category]
    delta = {"reserve":(-1,1,0), "release":(1,-1,0), "admit":(0,-1,1),
             "walk":(-1,0,1), "discharge":(1,0,-1)}[event]
    for key, n in zip(("available","reserved","occupied"),delta):
        require(b[key]+n >= 0, "Capacity changed. Review the latest bed count.")
        b[key] += n
    b["version"] += 1


def validate(d):
    occupied, held, busy = {}, {}, set()
    for p in d["patients"].values():
        k = p["hospital"], p["category"]
        occupied[k] = occupied.get(k,0)+1
    for c in d["active"].values():
        if c["lock"]:
            k=c["hospital"],c["category"]
            held[k]=held.get(k,0)+1
            if not c["unit"] or c["unit"] in busy:
                raise RuntimeError("Invalid crew allocation")
            busy.add(c["unit"])
    for h,beds in d["beds"].items():
        for cat,b in beds.items():
            if not (b["total"] == b["available"] + b["reserved"] + b["occupied"]
                    and min(b["available"],b["reserved"],b["occupied"]) >= 0
                    and b["reserved"] == held.get((h,cat),0)
                    and b["occupied"] == occupied.get((h,cat),0)):
                raise RuntimeError("Inventory invariant failed")


def ranking(d, pickup, category):
    choices = []
    for h in SITES:
        b = d["beds"][h][category]
        result = route(pickup,h)
        choices.append(dict(id=h, free=b["available"], eta=result.cost_min))
    return sorted(choices, key=lambda x:(x["eta"] is None, x["eta"] or 0,x["id"]))


def nearest(d, pickup):
    busy = {c["unit"] for c in d["active"].values() if c["unit"]}
    best = []
    for unit,post in POSTS.items():
        if unit in busy:
            continue
        path=route(post,pickup)
        if path.goal:
            best.append(dict(unit=unit,eta=path.cost_min,position=G.get_coordinates(post)))
    return sorted(best,key=lambda v:(v["eta"],v["unit"]))[:3]


def log(c, now, text):
    c["events"].append(dict(time=now,text=text))
    c["version"]+=1


def stage(c, state, now, message):
    c.update(status=state,since=now)
    duration = DURATIONS.get(state) if c["auto"] else (OFFER_SECONDS if state=="Searching" else None)
    c["due"]=now+duration if duration else None
    log(c,now,message)
    if c["unit"] and state != "Reset":
        node=current_node(c,now)
        lat,lon=G.get_coordinates(node)
        c.setdefault("samples",[]).append(dict(time=now,stage=state,place=PLACES[node],
            lat=lat,lon=lon,remaining=c["minutes"] if state in ("To pickup","To hospital") else 0))


def record_route(c,start,end,leg,now):
    result=route(start,end)
    require(result.goal,"No reachable route. Contact command.")
    c["path"]=list(result.path)
    c["legs"].append(dict(time=now,leg=leg,algorithm="A*",minutes=result.cost_min,
                          path=[PLACES[n] for n in result.path],expanded=result.expanded,
                          peak=result.peak_queue,heuristic=result.heuristic_mode))
    c["minutes"]=result.cost_min


def current_node(c,now):
    path=c["path"]
    if c["status"] not in ("To hospital","To pickup") or not c["auto"] or not c["due"]:
        return path[-1] if c["status"] in ("At gate","At pickup","Admitted") else path[0]
    return path[int(max(0,min(1,(now-c["since"])/(c["due"]-c["since"])))*(len(path)-1))]


def broadcast(d,c,now):
    offers=nearest(d,c["pickup"])
    require(offers,"All ambulances are busy. Try again as soon as a unit returns.")
    c["candidates"]=offers
    c["offers"]=[o["unit"] for o in offers]
    c["expires"]=now+OFFER_SECONDS
    stage(c,"Searching",now,"Request offered to "+str(len(offers))+" nearby units")


def create(d,visitor,body,now):
    pickup,cat,h=body.pickup,body.category,body.hospital
    require(pickup in PICKUPS and cat in CATEGORIES and h in SITES,"Choose a listed location, service and hospital.",422)
    require(not any(c["owner"]==visitor for c in d["active"].values()),"This tab already has an active request.")
    choices=ranking(d,pickup,cat)
    require(d["beds"][h][cat]["available"]>0 and route(pickup,h).goal,
            "Your chosen hospital is unavailable. Select a different hospital.")
    c=dict(id=uid(),owner=visitor,auto=body.auto,created=now,version=0,pickup=pickup,
           category=cat,hospital=h,original=h,unit=None,lock=None,priority=None,
           events=[],legs=[],path=[pickup],minutes=0,visited=[h],choices=choices,
           overrides=[],expires=None)
    log(c,now,"SOS received at "+PLACES[pickup]+" · "+cat)
    log(c,now,"Citizen destination · "+SITES[h]["name"])
    broadcast(d,c,now)
    d["active"][c["id"]]=c
    return c


def cancel_offers(c,now,message):
    c.update(offers=[],expires=None)
    stage(c,"Needs attention",now,message)


def claim(d,c,unit,now):
    require(c["status"]=="Searching" and unit in c["offers"] and now<c["expires"],
            "Offer expired or another ambulance already accepted.")
    require(not any(other["unit"]==unit for other in d["active"].values()),"Unit is already busy.")
    h,cat=c["hospital"],c["category"]
    bed_change(d,h,cat,"reserve")
    c.update(unit=unit,lock="Soft",offers=[],expires=None)
    d["stats"]["dispatched"]+=1
    record_route(c,POSTS[unit],c["pickup"],"Pickup",now)
    stage(c,"To pickup",now,"Ambulance "+unit+" accepted · one bed reserved at "+SITES[h]["name"])
    for other in d["active"].values():
        if other["status"]!="Searching":
            continue
        if other["hospital"]==h and other["category"]==cat and not d["beds"][h][cat]["available"]:
            cancel_offers(other,now,"Chosen hospital's last bed was reserved. No alternate selected.")
        elif unit in other["offers"]:
            other["offers"].remove(unit)
            log(other,now,"Ambulance "+unit+" assigned elsewhere")
            if not other["offers"]:
                cancel_offers(other,now,"All offered units are now busy.")


def travel(c,action,now):
    if action=="reach_pickup":
        require(c["status"]=="To pickup","The unit is not travelling to pickup.")
        stage(c,"At pickup",now,"Ambulance reached the pickup point")
    elif action=="board":
        require(c["status"]=="At pickup" and c["lock"]=="Soft","Confirm arrival at pickup first.")
        record_route(c,c["pickup"],c["hospital"],"Hospital",now)
        c["lock"]="Hard"
        stage(c,"To hospital",now,"Patient on board · reservation hard locked")
    elif action=="gate":
        require(c["status"]=="To hospital","The ambulance is not travelling to this gate.")
        stage(c,"At gate",now,"Arrived at "+SITES[c["hospital"]]["name"])
    else:
        raise HTTPException(422,"Unknown movement")


def admit(d,h,cat,now,c=None):
    key=uid()
    if c:
        require(c["hospital"]==h and c["lock"]=="Hard" and c["status"] in ("To hospital","At gate"),
                "An arriving hard-locked case is required.")
        if c["status"]=="To hospital":
            travel(c,"gate",now)
        bed_change(d,h,cat,"admit")
        c.update(lock=None,priority=None)
        stage(c,"Admitted",now,"Admission confirmed at "+SITES[h]["name"])
    else:
        bed_change(d,h,cat,"walk")
        d["walkins"].append(dict(time=now,category=cat,hospital=h,id=key))
    d["patients"][key]=dict(id=key,hospital=h,category=cat,admitted=now,
                            source="Ambulance" if c else "Walk-in",case=c["id"] if c else None)
    d["stats"]["admitted"]+=1
    d["arrivals"][cat]+=1
    return key


def divert(d,c,body,now):
    require(c["lock"]=="Hard" and c["status"] in ("To hospital","At gate"),"Only a hard lock can be overridden.")
    require(body.reason.strip(),"Enter the clinical reason.",422)
    dest,src,cat=body.backup,c["hospital"],c["category"]
    require(dest in SITES and dest not in c["visited"],"Choose a new receiving hospital.",422)
    require(d["beds"][dest][cat]["available"]>0,"No free bed at the backup hospital.")
    start=current_node(c,now)
    late=c["status"]=="At gate" or route(start,src).cost_min<=2 or (
        c["auto"] and c["due"]-now <= 2)
    require(not late or body.stabilized,"Confirm stabilization and explicit transfer authorization at the current gate.")
    if late:
        start=src
        log(c,now,"Stabilization handover at "+SITES[src]["name"]+" · onward transfer authorized")
    record_route(c,start,dest,"Critical transfer",now)
    bed_change(d,dest,cat,"reserve")
    bed_change(d,src,cat,"release")
    c["visited"].append(dest)
    c["overrides"].append(dict(time=now,origin=src,destination=dest,reason=body.reason.strip(),
                               priority=0,stabilized=late))
    c.update(hospital=dest,priority=0,transfer_at=now)
    d["stats"]["overrides"]+=1
    stage(c,"To hospital",now,"Head Doctor · priority 0 transfer to "+SITES[dest]["name"])


def tick(d,now):
    # Rebuild due times from durable state, so missed transitions survive restarts.
    due=IndexedMinHeap.from_items((c["id"],(c["due"],c["id"])) for c in d["active"].values() if c["due"])
    while due and due.peek()[1][0]<=now:
        key,(at,_)=due.pop()
        c=d["active"][key]
        if c["due"]!=at:
            continue
        state=c["status"]
        if state=="Searching":
            if c["auto"] and c["offers"] and d["beds"][c["hospital"]][c["category"]]["available"]:
                claim(d,c,c["offers"][0],at)
            else:
                cancel_offers(c,at,"Offer expired or preferred bed unavailable. Request review.")
        elif state=="At gate":
            admit(d,c["hospital"],c["category"],at,c)
        else:
            travel(c,{"To pickup":"reach_pickup","At pickup":"board","To hospital":"gate"}[state],at)
        if c["due"]:
            due.push(key,(c["due"],key))

