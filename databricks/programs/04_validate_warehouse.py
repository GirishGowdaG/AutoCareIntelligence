# Databricks notebook source
# MAGIC %md
# MAGIC # AutoCare | Warehouse verification
# MAGIC Reconcile Gold facts to Silver and compare raw replay to the scored feed. A failed check blocks publishing new decisions.

# COMMAND ----------

dbutils.widgets.text("catalog","autocare")
dbutils.widgets.text("run_key","manual")
c=dbutils.widgets.get("catalog")
run_key=dbutils.widgets.get("run_key")
assert c.replace("_","").isalnum()
assert run_key.replace("_","").isalnum()

checks=[]
for label, left, right in (
    ("telemetry_reconciles","silver.telemetry","gold.fact_telemetry"),
    ("diagnostics_reconcile","silver.diagnostics","gold.fact_diagnostics"),
    ("service_reconciles","silver.service","gold.fact_service"),
    ("warranty_reconciles","silver.warranty","gold.fact_warranty"),
    ("inventory_reconciles","silver.parts","gold.fact_parts"),
    ("incremental_events_reconcile","bronze.replay_telemetry","gold.mart_replay_feed"),
):
    checks.append(f"""SELECT '{label}' AS check_name,
      (SELECT count(*) FROM {c}.{left}) AS expected,
      (SELECT count(*) FROM {c}.{right}) AS observed""")
checks.extend([
  f"""SELECT 'unique_telemetry_event_ids', count(*), count(DISTINCT event_id)
      FROM {c}.gold.fact_telemetry""",
  f"""SELECT 'valid_dealer_day_denominators', cast(0 as bigint), count(*)
      FROM {c}.gold.mart_dealer_daily WHERE active_vehicle_days>fleet_days OR severe_events>diagnostic_events""",
  f"""SELECT 'known_telemetry_vehicles', cast(0 as bigint), count(*)
      FROM {c}.gold.fact_telemetry t LEFT ANTI JOIN {c}.gold.dim_vehicle v USING(vehicle_id)""",
])
from pyspark.sql import functions as F
result=(spark.sql(" UNION ALL ".join(checks))
    .withColumn("run_key",F.lit(run_key))
    .withColumn("checked_at",F.current_timestamp())
    .withColumn("passed",F.col("expected")==F.col("observed")))
result.createOrReplaceTempView("acp_quality_results")
spark.sql(f"""CREATE TABLE IF NOT EXISTS {c}.ops.quality_checks USING DELTA
AS SELECT * FROM acp_quality_results WHERE false""")
spark.sql(f"""MERGE INTO {c}.ops.quality_checks t USING acp_quality_results s
ON t.run_key=s.run_key AND t.check_name=s.check_name
WHEN MATCHED THEN UPDATE SET *
WHEN NOT MATCHED THEN INSERT *""")
display(result)
bad=[r.check_name for r in result.filter("not passed").select("check_name").collect()]
assert not bad, f"Data quality failures: {bad}"
assert spark.table(f"{c}.gold.fact_telemetry").limit(1).count()==1, "Telemetry warehouse is unexpectedly empty"
