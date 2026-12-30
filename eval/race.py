# Erin Su Öz 230504010
# Ömer Altan Ünal 230504052

"""Does the database let only ONE of several simultaneous requests put a board in the same room?

    python eval/race.py            (api.py must be running; takes about a minute)
    python eval/race.py --rounds 200 --clients 2 4 8

api.py puts a board in a room with a single INSERT ... ON CONFLICT statement and relies on the UNIQUE
constraint on devices.room_id (see set_room in api.py). It does not first check whether the room is
free, because between such a check and the write another request could take the room (a
time-of-check-to-time-of-use race). This script tests that claim.

In every round, k clients each send "put my board in room TEST-RACE" at the same moment: every client
is a thread with its own connection, and all of them wait at a barrier and are released together.
Exactly one of them must get 200 (placed) and all the others 409 (room taken). After every round the
script also asks the database how many boards hold the room: it must be exactly one.

Unlike eval/measure.py, this script WRITES to the database. It creates boards called race-test-1,
race-test-2, ... in a room called TEST-RACE (not a room of the floor plan) and deletes all of them
again at the end, also when it is stopped early. Real boards and rooms are never touched. If the
dashboard is open while it runs, test boards may flash by there for a moment.

Each run prints a summary and saves it to eval/results/race-<date-time>.json.
"""

import argparse
import http.client
import json
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))   # for dbconfig.py (database login, same as subscriber.py and api.py)
import dbconfig  # noqa: E402

ROOM = "TEST-RACE"
PREFIX = "race-test-"
PATH = "/api/devices/room"


def clean(db):
    """Removes every test board (and anything else in the test room). Returns how many rows went."""
    return db.execute("DELETE FROM devices WHERE device_id LIKE %s OR room_id = %s", (PREFIX + "%", ROOM)).rowcount


def one_round(host, port, k):
    """k clients send their request at the same moment. Returns [(status, start, end), ...]."""
    barrier = threading.Barrier(k)
    out = [None] * k

    def client(i):
        conn = http.client.HTTPConnection(host, port, timeout=15)
        body = json.dumps({"device": f"{PREFIX}{i + 1}", "room": ROOM})
        try:
            conn.connect()                       # connect first, so only the request itself is raced
            barrier.wait(timeout=15)
            t0 = time.perf_counter()
            conn.request("POST", PATH, body=body, headers={"Content-Type": "application/json"})
            r = conn.getresponse()
            r.read()
            out[i] = (r.status, t0, time.perf_counter())
        except Exception as e:  # noqa: BLE001 - any failure is a result of the round, not a crash
            out[i] = (f"error: {type(e).__name__}", None, None)
        finally:
            conn.close()

    threads = [threading.Thread(target=client, args=(i,)) for i in range(k)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


def save(data):
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    path = out / f"race-{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"\nSaved: {path}")


def main():
    ap = argparse.ArgumentParser(description="Simultaneous room assignments against api.py (writes test rows, removes them)")
    ap.add_argument("--url", default="http://127.0.0.1:8000", help="api.py address (127.0.0.1 avoids the 2 s localhost delay on Windows)")
    ap.add_argument("--rounds", type=int, default=100, help="rounds for each number of clients")
    ap.add_argument("--clients", type=int, nargs="+", default=[2, 8], help="how many clients race in a round")
    args = ap.parse_args()
    u = urlparse(args.url)
    host, port = u.hostname, u.port or 80

    try:
        conn = http.client.HTTPConnection(host, port, timeout=10)
        conn.request("GET", "/api/devices")
        status = conn.getresponse().status
        conn.close()
        if status != 200:
            raise OSError(f"answered HTTP {status}")
    except OSError as e:
        raise SystemExit(f"api.py is not reachable at {args.url} ({e}). Start it first (start.bat).")

    db = dbconfig.connect(autocommit=True)
    result = {"mode": "race", "at": datetime.now().isoformat(), "url": args.url, "room": ROOM, "phases": []}
    all_ok = True
    print(f"Racing for room {ROOM} on {args.url}: {args.rounds} rounds each with {args.clients} clients\n")
    try:
        for k in args.clients:
            ph = {"clients": k, "rounds": args.rounds, "one_winner": 0, "wrong_winners": 0, "errors": 0,
                  "overlapping": 0, "database_has_one": 0, "wins_per_client": [0] * k}
            for _ in range(args.rounds):
                clean(db)
                out = one_round(host, port, k)
                holders = db.execute("SELECT count(*) FROM devices WHERE room_id = %s", (ROOM,)).fetchone()[0]
                statuses = [o[0] for o in out]
                won, refused = statuses.count(200), statuses.count(409)
                if won + refused < k:
                    ph["errors"] += 1
                elif won == 1:
                    ph["one_winner"] += 1
                    ph["wins_per_client"][statuses.index(200)] += 1
                else:
                    ph["wrong_winners"] += 1
                if all(o[1] is not None for o in out) and max(o[1] for o in out) < min(o[2] for o in out):
                    ph["overlapping"] += 1           # every request was in flight while all the others were
                if holders == 1:
                    ph["database_has_one"] += 1
            result["phases"].append(ph)
            ok = ph["one_winner"] == ph["rounds"] and ph["database_has_one"] == ph["rounds"]
            all_ok = all_ok and ok
            print(f"{k} clients x {ph['rounds']} rounds:")
            print(f"   exactly one 200 and {k - 1} x 409: {ph['one_winner']} rounds"
                  f"   (zero or several winners: {ph['wrong_winners']}, failed requests: {ph['errors']})")
            print(f"   database held exactly one board in the room: {ph['database_has_one']} rounds")
            print(f"   requests really overlapping in time: {ph['overlapping']} rounds")
            print(f"   winner by client number: {ph['wins_per_client']}   -> {'OK' if ok else 'PROBLEM'}\n")
    except KeyboardInterrupt:
        print("\nStopped early.")
        all_ok = False
    finally:
        removed = clean(db)
        print(f"Removed {removed} test row(s) from the database.")
        db.close()
    result["removed_test_rows"] = removed
    result["passed"] = all_ok
    print("RESULT: " + ("PASSED - in every round exactly one request got the room." if all_ok else "NOT PASSED - see above."))
    save(result)


if __name__ == "__main__":
    main()
