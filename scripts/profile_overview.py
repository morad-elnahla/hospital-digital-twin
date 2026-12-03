"""Profile the full Overview service on a disposable copy with retained preview history."""
import json
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
import tracemalloc
from contextlib import closing
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from hospital_agents.service import App


def main():
    with tempfile.TemporaryDirectory() as tmp:
        runtime = Path(tmp)/"runtime"
        runtime.mkdir()
        dbfile = runtime/"hdt.sqlite"
        with closing(sqlite3.connect((ROOT/"runtime/hdt.sqlite").as_uri()+"?mode=ro",uri=True)) as source:
            with closing(sqlite3.connect(dbfile)) as dest:
                source.backup(dest)
        app = App(ROOT/"data", runtime, Path(tmp)/"policies")
        query = {"as_of":["2026-10-17T08:00:00"]}
        sample = app.simulate({"as_of":query["as_of"][0],"unit":"WARD","multiplier":1.5}, persist=False)
        app.overview(query)
        count = 0
        for target in (0,100,1000):
            with closing(sqlite3.connect(dbfile)) as db:
                for i in range(count,target):
                    db.execute("""INSERT INTO simulation_runs
                        (simulation_id,created_at,scenario_name,scenario_type,baseline_or_scenario,random_seed,start_time,end_time,status,parameters_json,results_json,notes)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (f"profile-{i}","2026-12-03","profile","deterministic","scenario",0,
                        query["as_of"][0],query["as_of"][0],"completed","{}",json.dumps(sample),"retained fixture"))
                db.commit()
            count = target
            elapsed = []
            for _ in range(3):
                start = time.perf_counter()
                result = json.dumps(app.overview(query),ensure_ascii=False).encode()
                elapsed.append((time.perf_counter()-start)*1000)
            tracemalloc.start()
            app.overview(query)
            peak = tracemalloc.get_traced_memory()[1]
            tracemalloc.stop()
            print(json.dumps(dict(added=target,median_ms=round(statistics.median(elapsed),2),bytes=len(result),
                                  python_peak_bytes=peak,sqlite_bytes=dbfile.stat().st_size)),flush=True)


if __name__=="__main__":
    main()
