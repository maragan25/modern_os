# Erin Su Öz 230504010
# Ömer Altan Ünal 230504052

"""Measurements for the final report. Run on the PC where Mosquitto, subscriber.py, api.py and
PostgreSQL run, with the real ESP32s powered on. It only watches and reads: it never changes the
database and never publishes anything to the broker.

    python eval/measure.py live --minutes 60      readings, gaps, save round trip, offline detection
    python eval/measure.py storage                database size per day and per week
    python eval/measure.py api --requests 200     api.py response times

Each run prints a summary and saves everything to eval/results/<mode>-<date-time>.json.

What "live" measures (it subscribes to sensors/+/data, sensors/+/saved and sensors/+/status):
  - interval:  time between two readings of the same board (the sketch sends every 5 s)
  - delivery:  readings received / readings expected in the time the board was online, and gaps
               (more than 2 intervals without a reading)
  - save round trip: from a reading arriving at the broker to the "saved" message that subscriber.py
               publishes after writing it to PostgreSQL (broker -> subscriber -> database -> broker).
               With the default --every 100 only every 20th reading is saved, so for many samples
               start the subscriber with  python subscriber.py --every 0  during this run.
  - offline detection: unplug a board during the run. The script measures the time from its last
               reading to the "offline" message the broker publishes for it (its Last Will).
  - resources: CPU and memory of subscriber.py and api.py every 5 s (only if psutil is installed:
               pip install psutil)
The board's own clock is not synchronised with the PC, so the time from the ESP32 to the broker
itself cannot be measured here; everything is timed on the PC.
"""

import argparse
import json
import statistics
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))   # for dbconfig.py (database login, same as subscriber.py and api.py)

READ_INTERVAL_S = 5             # READ_INTERVAL_MS in esp32_mqtt.ino
GAP_AFTER_S = 2 * READ_INTERVAL_S


def stats(values):
    """count, mean, median, p95, min, max (None when there are no values)."""
    if not values:
        return None
    v = sorted(values)
    p95 = v[min(len(v) - 1, int(round(0.95 * (len(v) - 1))))]
    return {"n": len(v), "mean": statistics.fmean(v), "median": statistics.median(v), "p95": p95,
            "min": v[0], "max": v[-1], "stdev": statistics.stdev(v) if len(v) > 1 else 0.0}


def fmt(s, unit="", scale=1.0, digits=1):
    if not s:
        return "no samples"
    f = lambda x: f"{x * scale:.{digits}f}{unit}"
    return f"median {f(s['median'])}, mean {f(s['mean'])}, p95 {f(s['p95'])}, min {f(s['min'])}, max {f(s['max'])} (n={s['n']})"


def save(mode, data):
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    path = out / f"{mode}-{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    print(f"\nSaved: {path}")


# ---------------------------------------------------------------- live

def live(args):
    import paho.mqtt.client as mqtt

    lock = threading.Lock()
    boards = {}   # device -> {"data": [t...], "saved_rtt": [s...], "offline": [...], "online": [...]}
    events = []   # (time, device, what) for the log

    def board(d):
        return boards.setdefault(d, {"data": [], "saved_rtt": [], "offline_delay": [], "status": []})

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            print(f"Could not connect to the broker: {reason_code}")
            return
        client.subscribe([("sensors/+/data", 0), ("sensors/+/saved", 0), ("sensors/+/status", 1)])
        print(f"Listening on {args.host}:{args.port} for {args.minutes} min ... (Ctrl+C stops early and still reports)\n")

    def on_message(client, userdata, msg):
        t = time.monotonic()
        parts = msg.topic.split("/")
        if len(parts) != 3:
            return
        device, kind = parts[1], parts[2]
        payload = msg.payload.decode(errors="replace").strip()
        with lock:
            b = board(device)
            if kind == "data":
                b["data"].append(t)
            elif kind == "saved" and b["data"]:
                b["saved_rtt"].append(t - b["data"][-1])
            elif kind == "status":
                if msg.retain:   # the broker's stored value from before this run: not an event
                    b["status"].append({"at": 0, "value": payload, "retained": True})
                    return
                b["status"].append({"at": t, "value": payload})
                events.append((datetime.now().strftime("%H:%M:%S"), device, payload))
                print(f"[{datetime.now():%H:%M:%S}] {device}: {payload}")
                if payload == "offline" and b["data"]:
                    b["offline_delay"].append(t - b["data"][-1])

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"eval-measure-{int(time.time())}")
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(args.host, args.port)
    client.loop_start()

    resources = []
    try:
        import psutil
    except ImportError:
        psutil = None
        print("(psutil is not installed: CPU and memory are not measured. pip install psutil to add them.)")

    def sample_resources():
        procs = {}
        for p in psutil.process_iter(["pid", "cmdline"]):
            cmd = " ".join(p.info["cmdline"] or [])
            for name in ("subscriber.py", "api.py"):
                if name in cmd and "measure.py" not in cmd:
                    procs[name] = p
        for p in procs.values():
            try:
                p.cpu_percent(None)   # the first call only starts the measurement
            except psutil.Error:
                pass
        return procs

    start = time.monotonic()
    end = start + args.minutes * 60
    procs = sample_resources() if psutil else {}
    try:
        while time.monotonic() < end:
            time.sleep(5)
            if psutil:
                for name, p in list(procs.items()):
                    try:
                        resources.append({"proc": name, "cpu_percent": p.cpu_percent(None), "rss_mb": p.memory_info().rss / 2**20})
                    except psutil.Error:
                        procs.pop(name)
                if len(procs) < 2:
                    procs.update({k: v for k, v in sample_resources().items() if k not in procs})
            left = int(end - time.monotonic())
            with lock:
                n = sum(len(b["data"]) for b in boards.values())
            print(f"\r  {n} readings from {len(boards)} board(s), {left // 60} min {left % 60:02d} s left   ", end="", flush=True)
    except KeyboardInterrupt:
        print("\nStopped early.")
    client.loop_stop()
    client.disconnect()
    duration = time.monotonic() - start
    print("\n")

    result = {"mode": "live", "started": datetime.now().isoformat(), "duration_s": duration, "boards": {}, "events": events}
    all_iv, all_rtt, all_off = [], [], []
    for device, b in sorted(boards.items()):
        ts = b["data"]
        iv = [b2 - a for a, b2 in zip(ts, ts[1:])]
        gaps = [g for g in iv if g > GAP_AFTER_S]
        normal = [g for g in iv if g <= GAP_AFTER_S]
        # expected readings: the time the board was sending, minus the gaps, divided by the interval
        sending = (ts[-1] - ts[0]) if len(ts) > 1 else 0
        expected = (sending - sum(gaps)) / READ_INTERVAL_S + 1 if ts else 0
        r = {
            "readings": len(ts),
            "interval_s": stats(normal),
            "gaps": {"count": len(gaps), "longest_s": max(gaps) if gaps else 0, "total_s": sum(gaps)},
            "delivery_ratio_while_online": (len(normal) + 1) / expected if expected else None,
            "save_round_trip_s": stats(b["saved_rtt"]),
            "offline_detection_s": stats(b["offline_delay"]),
            "status_events": [s["value"] for s in b["status"] if not s.get("retained")],
        }
        result["boards"][device] = r
        all_iv += normal
        all_rtt += b["saved_rtt"]
        all_off += b["offline_delay"]
        print(f"== {device}")
        print(f"   readings: {len(ts)}   gaps (>{GAP_AFTER_S} s): {len(gaps)}" + (f", longest {max(gaps):.1f} s" if gaps else ""))
        if r["delivery_ratio_while_online"] is not None:
            print(f"   delivered while online: {100 * r['delivery_ratio_while_online']:.1f} %")
        print(f"   interval: {fmt(stats(normal), ' s', digits=3)}")
        print(f"   save round trip: {fmt(stats(b['saved_rtt']), ' ms', 1000)}")
        if b["offline_delay"]:
            print(f"   offline detected after: {fmt(stats(b['offline_delay']), ' s')}")
    result["all"] = {"interval_s": stats(all_iv), "save_round_trip_s": stats(all_rtt), "offline_detection_s": stats(all_off)}
    if resources:
        by = {}
        for s in resources:
            by.setdefault(s["proc"], []).append(s)
        result["resources"] = {name: {"cpu_percent": stats([s["cpu_percent"] for s in v]), "rss_mb": stats([s["rss_mb"] for s in v])}
                               for name, v in by.items()}
        for name, v in result["resources"].items():
            print(f"== {name}: CPU {fmt(v['cpu_percent'], ' %')}; memory {fmt(v['rss_mb'], ' MB')}")
    print("\n== all boards")
    print(f"   interval: {fmt(result['all']['interval_s'], ' s', digits=3)}")
    print(f"   save round trip: {fmt(result['all']['save_round_trip_s'], ' ms', 1000)}")
    print(f"   offline detection: {fmt(result['all']['offline_detection_s'], ' s')}")
    save("live", result)


# ---------------------------------------------------------------- storage

def storage(args):
    import dbconfig
    with dbconfig.connect() as db:
        per = db.execute(
            """SELECT device_id, count(*), min(recorded_at), max(recorded_at)
               FROM readings GROUP BY device_id ORDER BY device_id""").fetchall()
        total_rows = sum(r[1] for r in per)
        size = dict(zip(["table_total", "table_data", "indexes"], db.execute(
            """SELECT pg_total_relation_size('readings'), pg_relation_size('readings'),
                      pg_indexes_size('readings')""").fetchone()))
        devices = db.execute("SELECT count(*), count(room_id) FROM devices").fetchone()
        # Size of one row from its contents, used while the table is still small (there PostgreSQL's fixed
        # page overhead makes "table size / rows" meaningless):
        #   heap:  the stored row (pg_column_size includes its header) + 4 B line pointer, pages ~98 % full
        #   index: primary key (8 B id + 8 B tuple header + 4 B pointer) and readings_device_time
        #          (device_id + 8 B timestamp + 8 B header + 4 B pointer), B-tree pages ~70 % full.
        # Checked against a 20,000-row table: 153 B estimated, 156 B measured.
        est = db.execute(
            """SELECT (avg(pg_column_size(r.*)) + 4) / 0.98,
                      (20 + avg(pg_column_size(r.device_id)) + 20) / 0.70
               FROM readings r""").fetchone()
    result = {"mode": "storage", "at": datetime.now().isoformat(), "rows": total_rows, "bytes": size,
              "devices": {"known": devices[0], "with_room": devices[1]}, "per_device": []}
    print(f"readings: {total_rows} rows, {size['table_total'] / 2**20:.2f} MB on disk "
          f"(data {size['table_data'] / 2**20:.2f} MB, index {size['indexes'] / 2**20:.2f} MB)")
    print(f"devices: {devices[0]} known, {devices[1]} placed in a room")
    for device, n, first, last in per:
        days = max((last - first).total_seconds() / 86400, 1e-9)
        result["per_device"].append({"device": device, "rows": n, "first": first, "last": last, "rows_per_day": n / days})
        print(f"  {device}: {n} rows from {first:%Y-%m-%d %H:%M} to {last:%Y-%m-%d %H:%M} ({n / days:.0f} rows/day)")
    if total_rows:
        measured = size["table_total"] / total_rows
        estimated = float(est[0]) + float(est[1])
        per_row = measured if total_rows >= 10000 else estimated
        result["bytes_per_row"] = {"measured_total_div_rows": measured, "estimated_from_row_contents": estimated, "used": per_row}
        print(f"\nbytes per row: {measured:.0f} measured (table size / rows), {estimated:.0f} estimated from the row contents")
        if total_rows < 10000:
            print("  (fewer than 10,000 rows: the fixed page overhead dominates the measured value, so the estimate is used)")
        print("projection for ONE board, kept 7 days (the clean-up deletes older rows):")
        result["projection_7_days_one_board"] = {}
        for every in (5, 30, 100, 900):
            rows = 7 * 86400 / every
            result["projection_7_days_one_board"][f"every_{every}s"] = {"rows": rows, "mb": rows * per_row / 2**20}
            print(f"  save every {every:>3} s: {rows:>8.0f} rows, {rows * per_row / 2**20:6.2f} MB")
    save("storage", result)


# ---------------------------------------------------------------- api

def api(args):
    base = args.url.rstrip("/")
    with urllib.request.urlopen(f"{base}/api/devices", timeout=10) as r:
        devices = json.load(r)
    device = args.device or (devices[0]["device"] if devices else None)
    urls = {"/api/devices": f"{base}/api/devices"}
    if device:
        for rng in ("1h", "24h", "7d"):
            urls[f"/api/history {rng}"] = f"{base}/api/history?device={device}&range={rng}"
    result = {"mode": "api", "at": datetime.now().isoformat(), "device": device, "requests": args.requests, "endpoints": {}}
    for name, url in urls.items():
        times, size, points = [], 0, None
        for _ in range(args.requests):
            t = time.perf_counter()
            with urllib.request.urlopen(url, timeout=10) as r:
                body = r.read()
            times.append(time.perf_counter() - t)
            size = len(body)
        if "history" in name:
            points = len(json.loads(body)["points"])
        result["endpoints"][name] = {"time_s": stats(times), "bytes": size, "points": points}
        print(f"{name:<20} {fmt(stats(times), ' ms', 1000, 2)}; {size} bytes" + (f", {points} points" if points is not None else ""))
    save("api", result)


def main():
    ap = argparse.ArgumentParser(description="Measurements for the final report (read-only)")
    sub = ap.add_subparsers(dest="mode", required=True)
    p = sub.add_parser("live", help="watch the broker: intervals, gaps, save round trip, offline detection")
    p.add_argument("--minutes", type=float, default=60)
    p.add_argument("--host", default="localhost")
    p.add_argument("--port", type=int, default=1883)
    sub.add_parser("storage", help="database size and projections")
    p = sub.add_parser("api", help="api.py response times")
    p.add_argument("--requests", type=int, default=200)
    p.add_argument("--url", default="http://localhost:8000")
    p.add_argument("--device", help="device for /api/history (default: the first one)")
    args = ap.parse_args()
    {"live": live, "storage": storage, "api": api}[args.mode](args)


if __name__ == "__main__":
    main()
