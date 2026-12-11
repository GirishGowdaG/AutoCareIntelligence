# Build AutoCare Intelligence in Databricks Free Edition

Start in your own Databricks workspace. Download the files from the [programs folder](programs/). The project generates synthetic data for 400 vehicles, turns sensor readings into fleet and dealer metrics, predicts service demand, and refreshes a dashboard. All compute and storage run in Databricks.

## 1. Create the workspace and import the programs

1. Open [Databricks Free Edition](https://www.databricks.com/learn/free-edition), sign up or sign in, and open the workspace.
2. In the left sidebar click **Workspace**, open your personal home folder, and choose **Create → Folder**. Name it exactly **AutoCare**. The ML program uses this folder for its experiment.
3. Open AutoCare. Use the folder's **⋮ → Import**, select **File**, and import the seven numbered Python files from the supplied programs folder. If the picker accepts one file at a time, repeat. Open program 01 and check that it appears as a notebook with separate cells.
4. Keep the supplied dashboard JSON for step 6.

## 2. Generate the historical data and the first telemetry batch

1. Open **01_generate_source**, select **Serverless** in the compute selector and click **Run all**. Keep the catalog widget at **autocare**. Wait for all cells to finish.
2. Click **Catalog → autocare → bronze → Tables**. Open **vehicles → Sample Data**. You should see vehicle IDs, model, variant, dealer and customer. The generator also creates customers, dealers, components, vehicle registrations, telemetry, diagnostics, service visits, warranty claims and parts inventory. The initial history includes 114,764 sensor readings.
3. Open **02_replay_vehicle_events** and click **Run all**. In **Catalog → autocare → bronze → Volumes → event_landing → telemetry**, look for an hourly JSON file. Each new hourly batch contains 120 events. Running the notebook twice within the same UTC hour reuses the file.

## 3. Build the Bronze, Silver and Gold pipeline

1. Click **Jobs & Pipelines → Create → ETL pipeline**. Choose the option to use existing source code. Name it **AutoCare | Bronze Silver Gold**.
2. In pipeline settings select **Serverless**, **Triggered** execution, default catalog **autocare**, and default schema **silver**. Select **Advanced** edition if the edition selector appears, so expectations are available.
3. Under source code or libraries, click **Add existing** and select **AutoCare/03_medallion_lakeflow**. Save and click **Start** or **Run pipeline**. This notebook uses Lakeflow pipeline decorators and runs through the pipeline editor.
4. Open the pipeline graph. Bronze records incoming JSON and its source filename. Silver links readings to known vehicles, checks ranges and deduplicates event IDs. Gold joins the clean records to dimensions and produces reporting tables.
5. In **SQL Editor → New query**, select your serverless SQL warehouse and run the following. The initial batch should appear in all three results. Later batches change the counts.

~~~sql
SELECT 'Bronze' AS layer, count(*) AS events FROM autocare.bronze.replay_telemetry
UNION ALL SELECT 'Silver', count(*) FROM autocare.silver.telemetry WHERE source_system='databricks_replay'
UNION ALL SELECT 'Gold', count(*) FROM autocare.gold.mart_replay_feed;
~~~

## 4. Validate the warehouse

Open **04_validate_warehouse → Run all**. Keep the default run key for this manual check. Look for nine passing checks. They compare Silver and Gold record counts, check event IDs, validate dealer totals, and check that vehicles exist. Results are stored in **autocare.ops.quality_checks**. If a check fails, open its row and compare expected and observed counts before continuing.

## 5. Train the models and create alerts

1. Open **05_train_vehicle_intelligence → Run all** on serverless compute. Wait for the final cell. Open **Experiments** and find **AutoCare vehicle intelligence** in your AutoCare folder. Inspect a run's parameters, metrics and model artifacts.
2. In **Catalog → autocare → ml**, inspect failure risk, model evaluation and service forecasts. The program estimates near-term diagnostic service risk, flags sensor and warranty anomalies, and forecasts seven days of dealer service visits. The scores describe synthetic project data.
3. Open **06_evaluate_alerts → Run all**. In SQL Editor run **SELECT * FROM autocare.gold.alert_center LIMIT 10**. Save one full alert ID for the optional acknowledgement exercise.

## 6. Publish the dashboard

1. Click **Dashboards → Import dashboard** (under the new-dashboard dropdown in some layouts). Choose **AutoCare Intelligence.lvdash.json** from programs. If working in the Workspace browser, import the same dashboard file into AutoCare.
2. Open the draft and choose your own **SQL warehouse**. Click **Run** or **Refresh**. Open Fleet overview, Vehicle 360, Dealer operations, Warranty & parts, Service intelligence, Live feed & operations, and Quality & model validation.
3. Click **Publish**, select individual data permissions, then confirm. Open the published link while signed in. The published dashboard has its own workspace URL.
4. On Fleet overview change the date or dealer filter. Utilization divides active vehicle-days by fleet vehicle-days. Service frequency counts visits per 100 fleet vehicle-days. Fault rate counts faults per 1,000 readings. Warranty cost sums claim dollars, dealer service value sums service charges, and parts used sums units consumed.

## 7. Schedule both workflows

Click **Jobs & Pipelines → Create → Job**. Name the first job **AutoCare | Telemetry and warehouse refresh**. Add these tasks in order. For each one choose the type and asset, set **Depends on** as shown, then click **Save task**. Notebook tasks use serverless compute.

| Task name | Type and selected asset | Depends on |
| --- | --- | --- |
| replay_events | Notebook 02 | First task |
| refresh_medallion | Pipeline created in step 3 | replay_events |
| verify_gold | Notebook 04 | refresh_medallion |
| refresh_dashboard | Dashboard published in step 6, using your SQL warehouse | verify_gold |

In **verify_gold → Parameters**, set **run_key** to **{{job.run_id}}** so each scheduled run has its own quality results. Click **Run now** once and confirm all four tasks succeed. Under **Schedules & triggers → Add trigger**, choose **Scheduled**, timezone **Asia/Kolkata**, and advanced Quartz expression **0 0 1/4 * * ?**. Save and enable. Runs start at 01:00, 05:00, 09:00, 13:00, 17:00 and 21:00 IST, subject to Free Edition compute availability.

Create a second job named **AutoCare | ML and decisions**. Add **train_models** as a Notebook task using program 05. Add **evaluate_alerts** using program 06 and set it to depend on train_models. Click **Run now**, verify both tasks, then add a daily schedule at **07:30 Asia/Kolkata**. Predictions and alerts follow this daily schedule.

## 8. Demonstrate a manual upload from start to finish

1. Pick a vehicle ID from **bronze.vehicles**. Save one JSON object per line in a new file named **friend-demo-001.json**. The following is one line. Replace the timestamp with the current UTC time and use a fresh event ID and filename for each new demonstration.

~~~json
{"event_id":"friend-demo-001","vehicle_id":"VH-00001","event_at":"2026-12-10T10:00:00Z","rpm":1800,"temperature_c":104.5,"battery_v":13.2,"vibration_mm_s":1.4,"source_system":"databricks_replay"}
~~~

2. In **Catalog → autocare → bronze → Volumes → event_landing → telemetry**, click **Upload files**, select your file, and confirm. The watched folder accepts telemetry JSON following this schema. The historical CSV exports are reference material.
3. Wait for the next scheduled refresh, or open the telemetry job and click **Run now** for a classroom demonstration. Open the run graph and check the dashboard task succeeded.
4. In SQL Editor run **SELECT * FROM autocare.gold.fact_telemetry WHERE event_id='friend-demo-001'**. Expect one row. Open the published **Live feed & operations** page and find the vehicle and timestamp among the latest 100 events. A temperature of 104.5°C produces an overtemperature event.
5. To practise an operator action, open **07_acknowledge_alert**. Run its widget setup cell, enter the full alert ID saved in step 5 and a note, then run the remaining cells. Check the returned alert status and audit history.

## If a step fails

- **Table missing** — check that the preceding notebook or pipeline finished successfully and that the catalog is autocare.
- **Experiment folder missing** — create AutoCare directly inside the signed-in user's home folder, then rerun program 05.
- **Empty dashboard page** — check the selected warehouse, clear restrictive filters, and confirm the corresponding Gold or ML table has rows.
- **Uploaded event missing** — check the exact volume folder, filename, vehicle ID, sensor values and latest job status. Search Gold by event ID even if the event has aged out of the latest 100.
- **Free compute quota reached** — resume after Databricks restores compute and rerun the affected job.

[Databricks illustrated job setup](https://docs.databricks.com/aws/en/getting-started/starter-journey/orchestration) · [Dashboard task instructions](https://docs.databricks.com/aws/en/jobs/tasks/dashboard)
