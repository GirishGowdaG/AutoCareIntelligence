# Databricks notebook source
# MAGIC %md
# MAGIC # AutoCare | Decision rules and audit trail
# MAGIC Model risk, warranty trends, parts shortage and diagnostic events become reviewable alerts.

# COMMAND ----------

dbutils.widgets.text("catalog","autocare")
c=dbutils.widgets.get("catalog")
assert c.replace("_","").isalnum()

spark.sql(f"""CREATE TABLE IF NOT EXISTS {c}.ops.alerts (
    alert_id STRING, rule STRING, entity_id STRING, dealer_id STRING, severity STRING,
    evidence_key STRING, owner STRING, reason STRING, opened_at TIMESTAMP
) USING DELTA""")
spark.sql(f"""CREATE TABLE IF NOT EXISTS {c}.ops.alert_audit (
    alert_id STRING, action STRING, actor STRING, action_at TIMESTAMP, note STRING
) USING DELTA""")

events=f"""
WITH warranty_baseline AS (
 SELECT day,dealer_id,warranty_cost_usd,
  avg(warranty_cost_usd) OVER(PARTITION BY dealer_id ORDER BY day ROWS BETWEEN 7 PRECEDING AND 1 PRECEDING) baseline
 FROM {c}.gold.mart_dealer_daily
), candidates AS (
 SELECT 'failure_risk' rule, vehicle_id entity_id, dealer_id, 'HIGH' severity, cast(as_of as string) evidence_key,
      'Service planning' owner, concat('Inspect within three days. Risk ',round(risk_score*100,1),'%.') reason
 FROM {c}.ml.failure_risk WHERE risk_score>=threshold
 UNION ALL
 SELECT 'parts_shortage',concat_ws('/',dealer_id,part_id),dealer_id,'MEDIUM',
      concat_ws('/',cast(snapshot_date as string),available_stock,reorder_point),'Inventory operations',
      concat(part_name, ' has ', available_stock, ' units available versus reorder point ',reorder_point,'.')
 FROM {c}.gold.mart_parts_risk WHERE stock_status='AT_RISK'
 UNION ALL
 SELECT 'warranty_spike',dealer_id,dealer_id,'HIGH',cast(day as string),'Warranty review',
      concat('Warranty cost $',round(warranty_cost_usd,2),' versus baseline $',round(baseline,2),'.')
 FROM warranty_baseline
 WHERE day=(SELECT max(claim_date) FROM {c}.gold.fact_warranty)
   AND warranty_cost_usd>=750 AND warranty_cost_usd>=2*baseline
 UNION ALL
 SELECT 'severe_diagnostic',vehicle_id,dealer_id,severity,concat_ws('/',cast(day as string),dtc_code),
      'Service operations',concat(dtc_code,' in ',component,'. Review the service case.')
 FROM {c}.gold.fact_diagnostics WHERE severity in ('HIGH','CRITICAL')
   AND day=(SELECT max(day) FROM {c}.gold.fact_diagnostics)
)
SELECT DISTINCT sha2(concat_ws('|',rule,entity_id,evidence_key),256) alert_id,rule,entity_id,dealer_id,
    severity,evidence_key,owner,reason,current_timestamp() opened_at
FROM candidates
"""
spark.sql(events).dropDuplicates(["alert_id"]).createOrReplaceTempView("acp_alert_candidates")
spark.sql(f"""MERGE INTO {c}.ops.alerts t USING acp_alert_candidates s ON t.alert_id=s.alert_id
WHEN NOT MATCHED THEN INSERT *""")
spark.sql(f"""MERGE INTO {c}.ops.alert_audit t
USING (SELECT alert_id, 'created' action, 'AutoCare rules' actor, opened_at action_at, reason note FROM {c}.ops.alerts) s
ON t.alert_id=s.alert_id AND t.action=s.action
WHEN NOT MATCHED THEN INSERT *""")
spark.sql(f"""CREATE OR REPLACE VIEW {c}.gold.alert_center AS
SELECT a.*, coalesce(x.status,'OPEN') status,x.acknowledged_at
FROM {c}.ops.alerts a LEFT JOIN (
 SELECT alert_id,'ACKNOWLEDGED' status,min(action_at) acknowledged_at
 FROM {c}.ops.alert_audit WHERE action='acknowledged' GROUP BY alert_id
) x USING(alert_id)""")
display(spark.table(f"{c}.gold.alert_center").orderBy("opened_at",ascending=False).limit(20))
