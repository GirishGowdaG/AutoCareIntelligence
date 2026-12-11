# Databricks notebook source
# MAGIC %md
# MAGIC # AutoCare | Generate the synthetic source snapshots
# MAGIC Fleet, sensor events, diagnostics, dealer service, warranty and parts. Synthetic data only.

# COMMAND ----------

dbutils.widgets.text("catalog", "autocare")
catalog = dbutils.widgets.get("catalog")
assert catalog.replace("_", "").isalnum()
spark.sql(f"CREATE CATALOG IF NOT EXISTS {catalog} COMMENT 'AutoCare Intelligence capstone with synthetic data'")
for layer in ("bronze", "silver", "gold", "ops", "ml"):
    spark.sql(f"CREATE SCHEMA IF NOT EXISTS {catalog}.{layer}")
spark.sql(f"CREATE VOLUME IF NOT EXISTS {catalog}.bronze.event_landing")

def seed(table, query):
    spark.sql(f"CREATE TABLE IF NOT EXISTS {catalog}.bronze.{table} USING DELTA AS {query}")
    print(table, spark.table(f"{catalog}.bronze.{table}").count())

# COMMAND ----------

seed("dealers", """
SELECT * FROM VALUES
('DLR-01','Metro Apex Motors','North',12),
('DLR-02','Sunbelt AutoCare','South',16),
('DLR-03','Pacific Coast Mobility','West',10),
('DLR-04','Tri-State Automotive','East',14),
('DLR-05','Midwest Fleet Center','Midwest',20)
AS t(dealer_id,dealer_name,region,service_bays)
""")

seed("components", """
SELECT * FROM VALUES
('PART-01','Water pump','Cooling',5,320.00),
('PART-02','12V battery','Electrical',3,210.00),
('PART-03','Brake rotor set','Braking',4,290.00),
('PART-04','Engine sensor','Powertrain',7,160.00),
('PART-05','Suspension strut','Chassis',8,550.00),
('PART-06','Alternator','Electrical',6,480.00)
AS t(part_id,part_name,component,lead_time_days,unit_cost_usd)
""")

seed("customers", """
SELECT format_string('CUST-%04d',id + 1) AS customer_id,
  element_at(array('Consumer','Commercial fleet','Ride share'), cast(pmod(id,3)+1 as int)) AS customer_segment
FROM range(320)
""")

seed("vehicles", """
SELECT format_string('VH-%05d',id+1) AS vehicle_id,
  element_at(array('Apex','Titan','Pulse','Horizon'),cast(pmod(id,4)+1 as int)) AS model,
  element_at(array('Standard','Premium','Fleet'),cast(pmod(id,3)+1 as int)) AS variant,
  date_sub(date'2026-12-01',cast(200+pmod(id*19,800) as int)) AS manufacture_date,
  format_string('DLR-%02d',pmod(id*7,5)+1) AS dealer_id,
  format_string('CUST-%04d',pmod(id,320)+1) AS customer_id
FROM range(400)
""")

seed("vehicle_customer_map", f"""
SELECT vehicle_id, customer_id, date_add(manufacture_date,14) AS registration_date
FROM {catalog}.bronze.vehicles
""")

# COMMAND ----------

seed("telemetry", f"""
WITH vehicle_days AS (
    SELECT v.*, date_add(date'2026-09-01',cast(d.id as int)) AS event_date,
      cast(pmod(xxhash64(v.vehicle_id,d.id,'condition'),100) as int) AS condition,
      cast(pmod(xxhash64(v.vehicle_id,d.id,'activity'),100) as int) AS activity
    FROM {catalog}.bronze.vehicles v CROSS JOIN range(90) d
), samples AS (
    SELECT *, s.id AS sample_no,
      to_timestamp(concat(cast(event_date as string),' ',format_string('%02d:00:00',8+s.id*2))) AS event_at
    FROM vehicle_days CROSS JOIN range(4) s
    WHERE activity < 80
)
SELECT sha2(concat_ws('|',vehicle_id,cast(event_at as string)),256) AS event_id,
    vehicle_id, event_at,
    cast(1100+pmod(xxhash64(vehicle_id,event_at,'rpm'),2200) as int) AS rpm,
    cast(72+pmod(xxhash64(vehicle_id,event_at,'temperature'),150)/10.0+if(condition<7,28,0) AS double) AS temperature_c,
    cast(12.8+pmod(xxhash64(vehicle_id,event_at,'voltage'),12)/10.0-if(condition between 7 and 11,2.9,0) AS double) AS battery_v,
    cast(0.8+pmod(xxhash64(vehicle_id,event_at,'vibration'),10)/10.0+if(condition between 12 and 16,4.8,0) AS double) AS vibration_mm_s,
    'synthetic_history' AS source_system
FROM samples
""")

seed("diagnostics", f"""
WITH codes AS (
SELECT vehicle_id,event_at,
    CASE WHEN temperature_c>=100 THEN 'P0217' WHEN battery_v<11.4 THEN 'P0562'
         WHEN vibration_mm_s>=5 THEN 'P0300' END AS dtc_code
FROM {catalog}.bronze.telemetry
WHERE hour(event_at)=14
)
SELECT sha2(concat_ws('|',vehicle_id,cast(event_at as string),dtc_code),256) AS diagnostic_id,
    vehicle_id,event_at,dtc_code,
    CASE dtc_code WHEN 'P0217' THEN 'Cooling' WHEN 'P0562' THEN 'Electrical' ELSE 'Powertrain' END AS component,
    CASE dtc_code WHEN 'P0217' THEN 'CRITICAL' ELSE 'HIGH' END AS severity
FROM codes WHERE dtc_code IS NOT NULL
""")

seed("service", f"""
WITH work AS (
SELECT d.diagnostic_id,d.vehicle_id,v.dealer_id,date_add(cast(d.event_at as date),2) AS service_date,d.dtc_code,
    CASE d.dtc_code WHEN 'P0217' THEN 'PART-01' WHEN 'P0562' THEN 'PART-02' ELSE 'PART-04' END AS part_id
FROM {catalog}.bronze.diagnostics d INNER JOIN {catalog}.bronze.vehicles v USING(vehicle_id)
WHERE pmod(xxhash64(d.diagnostic_id,'service'),100)<16
)
SELECT concat('SRV-',substr(diagnostic_id,1,20)) AS service_id, vehicle_id,dealer_id,service_date,
    concat('Repair after ',dtc_code) AS issue,part_id,1 AS quantity,
    cast(c.unit_cost_usd+90+pmod(xxhash64(diagnostic_id,'cost'),200) as decimal(12,2)) AS cost_usd
FROM work INNER JOIN {catalog}.bronze.components c USING(part_id)
""")

seed("warranty", f"""
SELECT concat('CLM-',substr(s.service_id,5)) AS claim_id,s.vehicle_id,s.dealer_id,s.part_id,
    date_add(s.service_date,1) AS claim_date,
    cast(s.cost_usd*(0.72+pmod(xxhash64(s.service_id,'amount'),18)/100.0)
      * if(pmod(xxhash64(s.service_id,'outlier'),40)=0,3.5,1) as decimal(12,2)) AS claim_usd
FROM {catalog}.bronze.service s
WHERE pmod(xxhash64(s.service_id,'claim'),100)<36
""")

seed("parts", f"""
SELECT d.dealer_id,c.part_id,date'2026-12-01' AS snapshot_date,
    cast(pmod(xxhash64(d.dealer_id,c.part_id,'stock'),30) AS int) AS available_stock,c.lead_time_days
FROM {catalog}.bronze.dealers d CROSS JOIN {catalog}.bronze.components c
""")
