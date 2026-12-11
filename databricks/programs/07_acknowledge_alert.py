# Databricks notebook source
# MAGIC %md
# MAGIC # AutoCare | Acknowledge an alert
# MAGIC Supply the full alert ID from the Alert Center and an optional note. Unity Catalog controls who has write access.

# COMMAND ----------

dbutils.widgets.text("alert_id","")
dbutils.widgets.text("note","")
alert_id=dbutils.widgets.get("alert_id").lower().strip()
note=dbutils.widgets.get("note")
assert len(alert_id)==64 and all(char in "0123456789abcdef" for char in alert_id), "Copy the complete alert ID."
assert len(note)<=500, "Use a note of at most 500 characters."
from pyspark.sql import functions as F
source=(spark.table("autocare.ops.alerts").where(F.col("alert_id")==F.lit(alert_id))
    .select("alert_id",F.lit("acknowledged").alias("action"), F.expr("current_user()").alias("actor"),
        F.current_timestamp().alias("action_at"),F.lit(note).alias("note")))
assert source.limit(1).count()==1, "Unknown alert ID."
source.createOrReplaceTempView("acp_acknowledgement")
spark.sql("""MERGE INTO autocare.ops.alert_audit t USING acp_acknowledgement s
ON t.alert_id=s.alert_id AND t.action=s.action WHEN NOT MATCHED THEN INSERT *""")
display(spark.table("autocare.gold.alert_center").where(F.col("alert_id")==F.lit(alert_id)))
