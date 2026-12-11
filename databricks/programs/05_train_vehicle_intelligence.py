# Databricks notebook source
# MAGIC %md
# MAGIC # AutoCare | Train and evaluate four models
# MAGIC The data is synthetic. Failure risk means a diagnostics-related service visit within three days. Model scores are decision-support signals.

# COMMAND ----------

from datetime import timedelta
import numpy as np
import pandas as pd
import mlflow
import mlflow.sklearn
from sklearn.ensemble import RandomForestClassifier, IsolationForest, RandomForestRegressor
from sklearn.metrics import f1_score, precision_score, recall_score, mean_absolute_error, average_precision_score

dbutils.widgets.text("catalog","autocare")
c=dbutils.widgets.get("catalog")
assert c.replace("_","").isalnum()
user = spark.sql("SELECT current_user()").first()[0]
mlflow.set_experiment(f"/Users/{user}/AutoCare/AutoCare vehicle intelligence")

def data(name):
    return spark.table(f"{c}.gold.{name}").toPandas()

def write(name, rows, schema):
    spark.createDataFrame(rows,schema).write.format("delta").mode("overwrite").saveAsTable(f"{c}.ml.{name}")

def split(frame, clock, gap=0):
    days=sorted(frame[clock].drop_duplicates())
    assert len(days)>=12, f"Too little history for {clock}"
    val_start,test_start=days[int(.6*len(days))],days[int(.8*len(days))]
    delta=pd.Timedelta(days=gap)
    return (frame[frame[clock]+delta<val_start],
            frame[(frame[clock]>=val_start)&(frame[clock]+delta<test_start)],
            frame[frame[clock]>=test_start])

metrics=[]
def track(model_name, model, pieces, parameters, scores):
    with mlflow.start_run(run_name=model_name) as run:
        mlflow.log_params({**parameters,"training_rows":len(pieces[0]),"validation_rows":len(pieces[1]),"test_rows":len(pieces[2]),"data_origin":"synthetic"})
        mlflow.log_metrics(scores)
        mlflow.sklearn.log_model(model,artifact_path="model")
        for key,value in scores.items():
            metrics.append((model_name,key,float(value),len(pieces[0]),len(pieces[1]),len(pieces[2]),run.info.run_id))

# COMMAND ----------

vehicle=data("mart_vehicle_daily")
vehicle["day"]=pd.to_datetime(vehicle.day)
vehicle=vehicle.sort_values(["day","vehicle_id"])
service=data("fact_service")
service["service_date"]=pd.to_datetime(service.service_date)
work=service.groupby("vehicle_id").service_date.apply(set).to_dict()
latest_outcome=service.service_date.max()
labeled=vehicle[vehicle.day<=latest_outcome-pd.Timedelta(days=3)].copy()
labeled["target"]=[int(any(d+pd.Timedelta(days=i) in work.get(v,set()) for i in (1,2,3))) for v,d in zip(labeled.vehicle_id,labeled.day)]
features=["readings","avg_temp","peak_temp","min_battery","peak_vibration","faults","severe_faults"]
parts=split(labeled,"day",gap=3)
train,valid,test=parts
model=RandomForestClassifier(n_estimators=70,max_depth=7,min_samples_leaf=15,class_weight="balanced",random_state=42,n_jobs=2)
model.fit(train[features],train.target)
prob_valid=model.predict_proba(valid[features])[:,1]
threshold=float(max([.2,.3,.4,.5,.6,.7,.8],key=lambda p:f1_score(valid.target,prob_valid>=p,zero_division=0)))
prob_test=model.predict_proba(test[features])[:,1]
pred=prob_test>=threshold
track("failure_risk",model,parts,{"features":",".join(features),"forecast_days":3,"threshold":threshold},
      {"precision":precision_score(test.target,pred,zero_division=0),"recall":recall_score(test.target,pred,zero_division=0),
       "f1":f1_score(test.target,pred,zero_division=0),"pr_auc":average_precision_score(test.target,prob_test)})
latest=vehicle.groupby("vehicle_id",sort=False).tail(1)
risks=model.predict_proba(latest[features])[:,1]
write("failure_risk",[(r.vehicle_id,r.dealer_id,r.day.strftime("%Y-%m-%d"),float(p),threshold,
    "Inspect within three days" if p>=threshold else "Continue monitoring")
    for r,p in zip(latest.itertuples(),risks)],
    "vehicle_id string,dealer_id string,as_of string,risk_score double,threshold double,recommendation string")

# COMMAND ----------

def anomaly(name, frame, clock, identifiers, features):
    pieces=split(frame,clock)
    train,valid,test=pieces
    model=IsolationForest(n_estimators=65,random_state=42,n_jobs=2).fit(train[features])
    threshold=float(np.quantile(-model.score_samples(valid[features]),.95))
    test_scores=-model.score_samples(test[features])
    track(name,model,pieces,{"threshold":threshold,"features":",".join(features),"threshold_quantile":.95},
          {"holdout_alert_rate":float(np.mean(test_scores>=threshold))})
    scores=-model.score_samples(frame[features])
    output=[]
    for row,score in zip(frame.itertuples(),scores):
        if score>=threshold:
            output.append(tuple(getattr(row,key) for key in identifiers)+(getattr(row,clock).strftime("%Y-%m-%d"),float(score),threshold))
    schema=",".join(key+" string" for key in identifiers)+",as_of string,anomaly_score double,threshold double"
    write(name,output,schema)

anomaly("sensor_anomalies",vehicle,"day",["vehicle_id","dealer_id"],["peak_temp","min_battery","peak_vibration"])
warranty=data("fact_warranty")
warranty["claim_date"]=pd.to_datetime(warranty.claim_date)
warranty["claim_usd"]=warranty.claim_usd.astype(float)
anomaly("warranty_anomalies",warranty,"claim_date",["claim_id","dealer_id"],["claim_usd"])

# COMMAND ----------

history=data("mart_dealer_daily")[["day","dealer_id","service_visits"]].copy()
history["day"]=pd.to_datetime(history.day)
history=history[history.day<=latest_outcome].sort_values(["dealer_id","day"])
history["weekday"]=history.day.dt.weekday
history["lag_1"]=history.groupby("dealer_id").service_visits.shift(1)
history["rolling_7"]=history.groupby("dealer_id").service_visits.transform(lambda x:x.shift().rolling(7).mean())
features=["weekday","lag_1","rolling_7"]
available=history.dropna(subset=features)
pieces=split(available,"day")
train,valid,test=pieces
estimator=RandomForestRegressor(n_estimators=65,max_depth=5,random_state=42,n_jobs=2)
estimator.fit(train[features],train.service_visits)
track("service_forecast",estimator,pieces,{"features":",".join(features),"horizon_days":7,"evaluation":"one_day_ahead"},
    {"validation_mae":mean_absolute_error(valid.service_visits,estimator.predict(valid[features])),
     "test_mae":mean_absolute_error(test.service_visits,estimator.predict(test[features]))})
estimator.fit(available[features],available.service_visits)
forecast=[]
for dealer,rows in history.groupby("dealer_id"):
    visits=list(rows.service_visits)
    anchor=rows.day.max()
    for offset in range(1,8):
        day=anchor+pd.Timedelta(days=offset)
        frame=pd.DataFrame([[day.weekday(),visits[-1],np.mean(visits[-7:])]],columns=features)
        value=float(estimator.predict(frame)[0])
        forecast.append((dealer,day.strftime("%Y-%m-%d"),round(value,2)))
        visits.append(value)
write("service_forecast",forecast,"dealer_id string,forecast_date string,expected_visits double")
write("model_evaluation",metrics,"model_name string,metric string,value double,train_rows long,validation_rows long,test_rows long,mlflow_run_id string")
display(spark.table(f"{c}.ml.model_evaluation"))
