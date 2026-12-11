# Databricks notebook source
# MAGIC %md
# MAGIC # AutoCare | Lakeflow Bronze, Silver and Gold
# MAGIC Auto Loader ingests replay files incrementally. Expectations govern the clean layer. Gold facts retain source grain and marts aggregate each fact before joining.

# COMMAND ----------

from pyspark import pipelines as dp
from pyspark.sql import functions as F

catalog = spark.conf.get("acp.catalog", "autocare")
assert catalog.replace("_","").isalnum()
layers = lambda layer, name: f"{catalog}.{layer}.{name}"

telemetry_cols = ("event_id","vehicle_id","event_at","rpm","temperature_c","battery_v","vibration_mm_s","source_system")
valid_sensor = {
    "required_keys": "event_id is not null and vehicle_id is not null and event_at is not null",
    "sensor_range": "rpm between 0 and 8500 and temperature_c between -40 and 150 and battery_v between 8 and 16 and vibration_mm_s between 0 and 15",
}

@dp.table(name=layers("bronze", "replay_telemetry"), comment="Append-only cloud replay events with source file and ingestion timestamp.")
def replay_telemetry():
    schema = """event_id STRING, vehicle_id STRING, event_at STRING, rpm INT, temperature_c DOUBLE,
                battery_v DOUBLE, vibration_mm_s DOUBLE, source_system STRING"""
    return (spark.readStream.format("cloudFiles").option("cloudFiles.format","json").schema(schema)
        .load(f"/Volumes/{catalog}/bronze/event_landing/telemetry")
        .withColumn("event_at", F.expr("try_cast(event_at as timestamp)"))
        .withColumn("source_file", F.col("_metadata.file_path"))
        .withColumn("ingested_at", F.current_timestamp()))

@dp.materialized_view(name=layers("silver", "telemetry"), comment="Typed, deduplicated fleet measurements linked to a known vehicle.")
@dp.expect_all_or_drop(valid_sensor)
def telemetry():
    history = spark.read.table(layers("bronze","telemetry")).select(*telemetry_cols)
    live = spark.read.table(layers("bronze","replay_telemetry")).select(*telemetry_cols)
    keys = spark.read.table(layers("bronze","vehicles")).select("vehicle_id").distinct()
    return history.unionByName(live).join(keys,"vehicle_id","left_semi").dropDuplicates(["event_id"])

@dp.materialized_view(name=layers("silver","diagnostics"), comment="Historical DTC and replay DTC derived from correlated sensor faults.")
@dp.expect_all_or_drop({"valid_fault": "dtc_code is not null and severity in ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')"})
def diagnostics():
    history = spark.read.table(layers("bronze","diagnostics"))
    live = (spark.read.table(layers("silver","telemetry")).where("source_system = 'databricks_replay'")
        .withColumn("dtc_code", F.expr("""CASE WHEN temperature_c>=100 THEN 'P0217'
            WHEN battery_v<11.4 THEN 'P0562' WHEN vibration_mm_s>=5 THEN 'P0300' END"""))
        .where("dtc_code is not null")
        .withColumn("diagnostic_id", F.sha2(F.concat_ws("|","vehicle_id","event_at","dtc_code"),256))
        .withColumn("component",F.expr("CASE dtc_code WHEN 'P0217' THEN 'Cooling' WHEN 'P0562' THEN 'Electrical' ELSE 'Powertrain' END"))
        .withColumn("severity",F.expr("if(dtc_code='P0217','CRITICAL','HIGH')"))
        .select(*history.columns))
    keys = spark.read.table(layers("bronze","vehicles")).select("vehicle_id").distinct()
    return history.unionByName(live).join(keys,"vehicle_id","left_semi").dropDuplicates(["diagnostic_id"])

def silver(name, keys, rule, links=()):
    @dp.materialized_view(name=layers("silver",name), comment=f"Validated {name} source entity.")
    @dp.expect_or_drop("source_contract", rule)
    def clean():
        df = spark.read.table(layers("bronze",name))
        for column, target in links:
            reference = spark.read.table(layers("silver",target)).select(column).distinct()
            df = df.join(reference,column,"left_semi")
        return df.dropDuplicates(keys)

silver("dealers", ["dealer_id"], "dealer_id is not null and service_bays > 0")
silver("components", ["part_id"], "part_id is not null and unit_cost_usd >= 0 and lead_time_days > 0")
silver("customers", ["customer_id"], "customer_id is not null and customer_segment is not null")
silver("vehicles", ["vehicle_id"], "vehicle_id is not null and manufacture_date is not null",
       [("dealer_id","dealers"),("customer_id","customers")])
silver("vehicle_customer_map", ["vehicle_id"], "registration_date is not null",
       [("vehicle_id","vehicles"),("customer_id","customers")])
silver("service", ["service_id"], "service_id is not null and service_date is not null and cost_usd >= 0 and quantity > 0",
       [("vehicle_id","vehicles"),("dealer_id","dealers"),("part_id","components")])
silver("warranty", ["claim_id"], "claim_id is not null and claim_date is not null and claim_usd >= 0",
       [("vehicle_id","vehicles"),("dealer_id","dealers"),("part_id","components")])
silver("parts", ["dealer_id","part_id","snapshot_date"], "snapshot_date is not null and available_stock >= 0 and lead_time_days > 0",
       [("dealer_id","dealers"),("part_id","components")])

# COMMAND ----------

def g(name, query, comment):
    @dp.materialized_view(name=layers("gold",name), comment=comment)
    def model():
        return spark.sql(query.replace("{c}",catalog))

g("dim_vehicle", """
SELECT v.vehicle_id,v.model,v.variant,v.manufacture_date,v.dealer_id,v.customer_id,m.registration_date
FROM {c}.silver.vehicles v LEFT JOIN {c}.silver.vehicle_customer_map m USING(vehicle_id)
""","One row per vehicle")
for name, source, description in (
    ("dim_dealer","dealers","One row per dealer"),
    ("dim_customer","customers","One row per synthetic customer"),
    ("dim_component","components","One row per catalog part"),
):
    g(name, "SELECT * FROM {c}.silver."+source, description)
g("dim_model", "SELECT DISTINCT model,variant FROM {c}.silver.vehicles","One row per model and variant")
g("dim_date", """
WITH dates AS (
    SELECT date(event_at) AS day FROM {c}.silver.telemetry
    UNION ALL SELECT service_date FROM {c}.silver.service
    UNION ALL SELECT claim_date FROM {c}.silver.warranty
)
SELECT explode(sequence(min(day),max(day))) AS day FROM dates
""","Calendar spine for daily reports")
g("fact_telemetry", """
SELECT t.*, date(t.event_at) AS day,v.dealer_id,v.model
FROM {c}.silver.telemetry t JOIN {c}.gold.dim_vehicle v USING(vehicle_id)
""","One row per unique measurement")
g("fact_diagnostics", """
SELECT d.*, date(d.event_at) AS day,v.dealer_id,v.model
FROM {c}.silver.diagnostics d JOIN {c}.gold.dim_vehicle v USING(vehicle_id)
""","One row per unique diagnostic event")
g("fact_service","SELECT s.*,v.model FROM {c}.silver.service s JOIN {c}.gold.dim_vehicle v USING(vehicle_id)","One row per work order")
g("fact_warranty","SELECT w.*,c.part_name,c.component FROM {c}.silver.warranty w JOIN {c}.gold.dim_component c USING(part_id)","One row per warranty claim")
g("fact_parts","SELECT p.*,c.part_name,c.component FROM {c}.silver.parts p JOIN {c}.gold.dim_component c USING(part_id)","One row per date, dealer and part snapshot")

g("mart_vehicle_daily", """
WITH t AS (
 SELECT day, vehicle_id, first(dealer_id) AS dealer_id, count(*) AS readings,
        avg(temperature_c) AS avg_temp, max(temperature_c) AS peak_temp,
        min(battery_v) AS min_battery, max(vibration_mm_s) AS peak_vibration
 FROM {c}.gold.fact_telemetry GROUP BY day,vehicle_id
), d AS (
 SELECT day,vehicle_id,count(*) AS faults,
   count_if(severity in ('HIGH','CRITICAL')) AS severe_faults
 FROM {c}.gold.fact_diagnostics GROUP BY day,vehicle_id
)
SELECT t.*,coalesce(d.faults,0) AS faults,coalesce(d.severe_faults,0) AS severe_faults
FROM t LEFT JOIN d USING(day,vehicle_id)
""","Point-in-time daily features and vehicle health")

g("mart_dealer_daily", """
WITH fleet AS (
 SELECT dealer_id,count(*) fleet_size FROM {c}.gold.dim_vehicle GROUP BY dealer_id
), telemetry AS (
 SELECT day,dealer_id,count(*) readings,count(distinct if(rpm>0,vehicle_id,null)) active_vehicles
 FROM {c}.gold.fact_telemetry GROUP BY day,dealer_id
), faults AS (
 SELECT day,dealer_id,count(*) diagnostic_events,count_if(severity in ('HIGH','CRITICAL')) severe_events
 FROM {c}.gold.fact_diagnostics GROUP BY day,dealer_id
), service AS (
 SELECT service_date day,dealer_id,count(*) service_visits,sum(cost_usd) service_cost_usd,sum(quantity) parts_demand
 FROM {c}.gold.fact_service GROUP BY service_date,dealer_id
), warranty AS (
 SELECT claim_date day,dealer_id,count(*) claims,sum(claim_usd) warranty_cost_usd
 FROM {c}.gold.fact_warranty GROUP BY claim_date,dealer_id
), spine AS (
 SELECT dt.day,d.dealer_id,d.dealer_name,d.region
 FROM {c}.gold.dim_date dt CROSS JOIN {c}.gold.dim_dealer d
)
SELECT s.*,
 coalesce(f.fleet_size,0) fleet_days, coalesce(t.readings,0) readings,
 coalesce(t.active_vehicles,0) active_vehicle_days, coalesce(g.diagnostic_events,0) diagnostic_events,
 coalesce(g.severe_events,0) severe_events, coalesce(w.claims,0) claims,
 coalesce(w.warranty_cost_usd,0) warranty_cost_usd, coalesce(o.service_visits,0) service_visits,
 coalesce(o.service_cost_usd,0) service_cost_usd, coalesce(o.parts_demand,0) parts_demand
FROM spine s LEFT JOIN fleet f USING(dealer_id)
LEFT JOIN telemetry t USING(day,dealer_id) LEFT JOIN faults g USING(day,dealer_id)
LEFT JOIN service o USING(day,dealer_id) LEFT JOIN warranty w USING(day,dealer_id)
""","Nonduplicating dealer-day measures and denominators")

g("mart_parts_risk", """
WITH anchor AS (SELECT max(service_date) AS as_of FROM {c}.gold.fact_service),
demand AS (
 SELECT dealer_id,part_id,sum(quantity) units_30d
 FROM {c}.gold.fact_service CROSS JOIN anchor WHERE datediff(as_of,service_date) BETWEEN 0 AND 29
 GROUP BY dealer_id,part_id
), latest AS (
 SELECT * FROM {c}.gold.fact_parts QUALIFY row_number() OVER(PARTITION BY dealer_id,part_id ORDER BY snapshot_date DESC)=1
), inventory AS (
 SELECT l.*,coalesce(d.units_30d,0) units_30d,
    ceil(coalesce(d.units_30d,0)*l.lead_time_days/30.0) reorder_point
 FROM latest l LEFT JOIN demand d USING(dealer_id,part_id)
)
SELECT i.*, if(available_stock<=reorder_point,'AT_RISK','HEALTHY') AS stock_status
FROM inventory i
""","Latest stock compared with lead-time-weighted demand")
g("mart_component_faults", """
SELECT day,dealer_id,component,dtc_code,severity,count(*) fault_count
FROM {c}.gold.fact_diagnostics GROUP BY day,dealer_id,component,dtc_code,severity
""","Diagnostic code counts by component, dealer and day")
g("mart_replay_feed", """
SELECT event_at,vehicle_id,dealer_id,model,temperature_c,battery_v,vibration_mm_s,rpm,
  CASE WHEN temperature_c>=100 THEN 'Overtemperature' WHEN battery_v<11.4 THEN 'Low voltage'
       WHEN vibration_mm_s>=5 THEN 'High vibration' ELSE 'Normal' END AS vehicle_state
FROM {c}.gold.fact_telemetry
WHERE source_system='databricks_replay'
""","Cloud replay events for the published dashboard feed")
