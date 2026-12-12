# RescuePulse Karachi · V3

**Academic and Teknofest simulation only.** SOS sends an exercise to this local application. It cannot dispatch a real ambulance or secure a real bed. The seven hospitals are named for demonstration. Their participation, service coverage, locations, capacity, entrance points, route times, and all vehicle positions are simulated. Do not enter real patient information or use the map for navigation.

## 1. Install

Extract the entire ZIP. Open a terminal in the extracted **RescuePulse-Karachi** folder, where this README sits alongside **backend** and **frontend**. Use Python 3.12 and Node.js 22 or 24 with npm. The first installation needs internet access. No external database, PIN configuration, map key or cloud account is required.

### Windows PowerShell

```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
cd ..\frontend
npm.cmd ci
npm.cmd run demo
```

If Windows has Python 3.12 on PATH without the Python launcher, use `python -m venv .venv` in place of the second command. No activation script is needed.

### macOS or Linux

```bash
cd backend
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pytest -q
cd ../frontend
npm ci
npm run demo
```

## 2. Open the simulation

1. Leave the terminal open. Wait for the API startup and Next.js readiness messages.
2. Visit [http://127.0.0.1:3000](http://127.0.0.1:3000). Allow browser location or select one of the quick locations. The browser selects a simulated road point locally. A denied request or a point beyond coverage defaults to Korangi Creek / Air University.
3. Stop both services with Ctrl+C. On future visits, run `npm run demo` inside **frontend**. Windows PowerShell users can use `npm.cmd` throughout.

The illustrated Karachi map, symbols and typeface are local. The optional street map requests tiles from OpenStreetMap and falls back to the illustration when unavailable. The animation uses accelerated time. Travel estimates refer to simulated road minutes.

Citizen / Patient is open. Choose Ambulance Driver or Hospital ER, select a locked unit or facility, then enter the presenter-provided PIN. Command also requires a PIN.

Use **Lock / Switch Unit** or **Lock / Switch Hospital** before selecting another desk. Every selection requires fresh authentication. The API checks the X-Scope header against the signed-in session. Sessions expire after four hours. Reloading returns to Citizen. Keep the same tab to follow a case when changing roles. For concurrent citizen demonstrations use separate browser profiles.

## 3. Try both journeys

**Auto Mode** starts selected. Choose an emergency and one of the top three eligible hospitals, or use the all-hospitals dropdown. Press SOS once. With an idle fleet and available beds the exercise takes about 39 seconds through assignment, pickup, boarding, arrival and admission. The server advances the case even when the tab changes roles.

**Manual Mode** lets one presenter walk through every handoff.

1. Choose Korangi Creek, Trauma ICU and Liaquat National Hospital from the dropdown. Select Manual Mode before SOS. The mode stays fixed for that case.
2. Open Ambulance Driver within 60 seconds. Choose Ambulance 2 if listed, or another offered unit. Press **Accept Dispatch**. Only the first valid acceptance wins. A soft reservation now appears at Liaquat National.
3. Select **Advance to pickup**, then **Patient Picked Up & Lock Bed (Hard Lock)**. The second leg begins. The lock changes without taking another bed.
4. Select **Arrived at Hospital Gate**, then open Hospital ER and select Liaquat National Hospital. Alternatively the ER can confirm physical arrival and admit together after boarding.
5. Choose **Confirm Arrival / Admit Patient**. Select the matching category to see the admission. Try a walk-in or discharge an individual patient.
6. Open Command, select a case in the history table, then inspect **Analytics & AI Lab** for the decision, route legs, simulated position updates, category totals and controlled benchmark.

**Override exercise.** Repeat steps 1–3. Before admission open the original ER and press **Head Doctor Override**. Pick an unvisited backup, enter a fictional reason, and authorize the change. Near arrival or at the gate, explicitly confirm the simulated stabilization handover first. The backend reserves a backup slot and releases the original in the same transaction. When the backup is full the entire change fails. Select the receiving ER to see the priority-zero arrival. Manual Mode waits for a human admission.

**Contention and expiry.** Up to three nearest free units receive offers by estimated travel time. An expired manual offer can be retried or cancelled in Citizen. A busy unit and a full hospital cannot be booked. If the preferred hospital fills before acceptance, the system asks for review. It never substitutes an unrequested hospital. Automatic dispatch simulates acceptance after two seconds.

## 4. Understand the counters

Each of the 35 facility and emergency-category combinations starts with a randomized census on first database creation. **Total = Available + Reserved + Occupied**. There is no time-based capacity expiry. The only 60-second timer governs offers.

| Event | Available | Reserved | Occupied |
| --- | ---: | ---: | ---: |
| Accepted dispatch | −1 | +1 | 0 |
| Pickup / hard lock | 0 | 0 | 0 |
| Arrival and admission | 0 | −1 | +1 |
| Walk-in | −1 | 0 | +1 |
| Discharge | +1 | 0 | −1 |
| Release unused reservation | +1 | −1 | 0 |

Command counts accepted dispatches, admissions including walk-ins, open requests and authorized overrides. Opening census patients are excluded from historical admissions. **Reset Active Case** releases that case's resources and archives its timeline while preserving totals. **Clear All History** needs confirmation and no active cases. It clears logs and historical counters while preserving current occupancy as an anonymous census. Data persists across restarts in **backend/rescuepulse_v3.db**. Each fresh database receives a new census.

## 5. Verify and run a presentation build

Run the following in **frontend** after stopping the development launcher.

```bash
npm run typecheck
npm run build
npm run demo -- --built
```

For a manual two-terminal setup, run the backend command from **backend** with its virtual environment's Python. Run the frontend command separately from **frontend**.

```bash
python -m uvicorn main:app --host 127.0.0.1 --port 8000
npm run dev -- --hostname 127.0.0.1
```

Check the [health endpoint](http://127.0.0.1:8000/health) and [local API documentation](http://127.0.0.1:8000/docs). If a port is already in use, close the previous instance. If the API cannot connect, verify the public base URL in **frontend/.env.local** and the allowed browser origins in **backend/.env.example**. For overrides, copy the latter to **backend/.env**. Rebuild the frontend after changing a public URL. Use a fresh V3 database.

From **backend**, run these with the virtual environment's Python, using `.venv/bin/python` on Unix or `.\.venv\Scripts\python.exe` on Windows.

```bash
python -m pytest -q
python benchmark.py --seed 2540000 --cases 50 --out reports
```

The ZIP includes the generated CSV, Markdown and JSON reports. Refresh the report inside Command after rerunning it. The benchmark uses a fixed, separate fixture with 10 cases each for normal travel, heavy traffic and closures, changed eligibility, equal costs and unreachable goals. Before/after availability pairs produce 60 snapshots and 180 algorithm results. A* and Dijkstra are compared on weighted cost. BFS minimizes hops. Timing varies by machine. The fleet placement experiment is an offline comparison.

## 6. Implementation and limits

- **backend/main.py** handles PIN sessions, role-filtered views, expected versions, idempotency keys, history and database transactions. SQLite uses an immediate transaction. PostgreSQL uses a locked state row through SQLAlchemy and psycopg. SQLite is the tested local configuration.
- **backend/dispatch.py** owns the live two-leg protocol, durable deadlines, admission ledger and transfer rules. The V3 hard lock occurs at boarding. The earlier geofence helper in **dsa_core.py** remains a separate algorithm exercise. It does not drive V3 inventory.
- **backend/ai_core.py** and **dsa_core.py** implement weighted graph searches, indexed heaps and standby optimization. A* uses the verified 80 km/h lower bound or falls back to zero. Only reachable hospitals with capacity can be booked. **data/karachi_synthetic.json** provides the live simulated network. **data/benchmark_fixture.json** keeps the experiment reproducible.
- **frontend** contains Next.js 16, React 19, strict TypeScript, Tailwind CSS, Lucide, and React Leaflet. The browser polls active screens, retries unconfirmed requests with the same key, and refreshes after conflicts. Only Command can read the benchmark API.
- These shared PINs demonstrate roles. Hospital users can switch facilities and perform the simulated Head Doctor action. For clinical deployment, real independent staff identities, facility-bound permissions, verified clinician approval, audited data protection, reliable live integrations and operational validation would be necessary. The single serialized simulation state is designed for classroom traffic. No real emergency service is connected.
