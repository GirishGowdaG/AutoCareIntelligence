# Databricks notebook source
# MAGIC %md
# MAGIC # AutoCare | Replay telemetry into the managed landing volume
# MAGIC Each hourly file is immutable. A rerun in the same hour reuses the same payload.

# COMMAND ----------

from datetime import datetime, timedelta, timezone
import hashlib
import json
import random

dbutils.widgets.text("catalog", "autocare")
catalog = dbutils.widgets.get("catalog")
assert catalog.replace("_","").isalnum()
volume = f"/Volumes/{catalog}/bronze/event_landing"
hour = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
batch = hour.strftime("%Y%m%dT%H")
root = f"{volume}/telemetry"
dbutils.fs.mkdirs(root)
file_name = f"{batch}.json"
if any(entry.name == file_name for entry in dbutils.fs.ls(root)):
    print(f"Reused replay batch {batch}")
else:
    vehicles = [r.vehicle_id for r in spark.table(f"{catalog}.bronze.vehicles").select("vehicle_id").orderBy("vehicle_id").limit(400).collect()]
    rand = random.Random(batch)
    rows = []
    for i in range(120):
        vehicle = rand.choice(vehicles)
        event_at = (hour + timedelta(seconds=i * 19)).strftime("%Y-%m-%dT%H:%M:%SZ")
        scenario = rand.random()
        rows.append({
            "event_id": hashlib.sha256(f"{vehicle}|{event_at}|replay".encode()).hexdigest(),
            "vehicle_id": vehicle, "event_at": event_at, "rpm": rand.randint(1300,3200),
            "temperature_c": round(rand.uniform(75,91) + (27 if scenario < .13 else 0),2),
            "battery_v": round(rand.uniform(12.6,14.1) - (3.0 if .13 <= scenario < .2 else 0),2),
            "vibration_mm_s": round(rand.uniform(.9,1.8) + (5.0 if .2 <= scenario < .25 else 0),2),
            "source_system": "databricks_replay",
        })
    dbutils.fs.put(f"{root}/{file_name}", "\n".join(map(json.dumps,rows))+"\n", False)
    print(f"Wrote {len(rows)} replay events for batch {batch}")
