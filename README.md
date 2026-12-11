# AutoCare Intelligence

AutoCare Intelligence is an automotive after-sales analytics capstone built on Databricks Free Edition. It processes synthetic vehicle telemetry, diagnostics, service, warranty, and parts data into a published dashboard, predictive models, and an auditable alert workflow.

## Architecture

```mermaid
flowchart LR
  A[Historical generator] --> B[Bronze Delta tables]
  J[Telemetry JSON] --> V[Unity Catalog volume]
  V --> L[Auto Loader] --> B
  B --> S[Silver validation and deduplication]
  S --> G[Gold facts, dimensions and marts]
  G --> Q[Warehouse checks] --> D[AI/BI dashboard]
  G --> M[Daily ML workflow] --> R[Alert rules]
  G --> R
  R --> O[Alert Center and audit history] --> D
  M --> D
```

The historical generator produces ten source tables, including 400 vehicles and 114,764 sensor readings. The replay notebook writes 120 synthetic events per new hourly JSON file. Auto Loader ingests these files incrementally during a triggered Lakeflow run. Silver validates keys, ranges, and relationships and deduplicates events. Gold aggregates facts at the appropriate grain before joining them for reporting.

## Screenshots

### Fleet overview

![Published Databricks Fleet overview with six KPI cards](databricks/screenshots/fleet-overview.png)

### Bronze, Silver, and Gold ETL pipeline

![Databricks Lakeflow pipeline graph and completed update](databricks/screenshots/bronze-silver-gold.png)

[Browse the ETL pipeline source](databricks/programs/03_medallion_lakeflow.py) or follow the [Databricks setup guide](databricks/README.md) to recreate it in your workspace.

## Reproduce the project

Follow the [click-by-click Databricks setup guide](databricks/README.md). The [seven notebook exports and dashboard definition](databricks/programs/) are ready to import into your own workspace.

| Notebook | Purpose |
| --- | --- |
| 01_generate_source | Create schemas, the landing volume, and historical tables |
| 02_replay_vehicle_events | Generate an hourly telemetry JSON batch |
| 03_medallion_lakeflow | Define Bronze ingestion, Silver checks, and Gold models |
| 04_validate_warehouse | Reconcile data across layers and record nine checks |
| 05_train_vehicle_intelligence | Train and evaluate four models and track them in MLflow |
| 06_evaluate_alerts | Generate alerts and record their creation |
| 07_acknowledge_alert | Record an operator acknowledgement with its actor, time, and note |

## Analytics and operations

The dashboard has seven pages covering fleet, vehicles, dealers, warranty and parts, service intelligence, live telemetry and operations, and quality and evaluation. The headline KPIs are vehicle utilization, service visits per 100 fleet vehicle-days, warranty cost, diagnostic faults per 1,000 readings, dealer service value, and parts used.

The telemetry job runs every four hours in Asia/Kolkata. It generates replay data, updates the pipeline, validates the warehouse, and refreshes the dashboard. The daily ML job runs at 07:30 IST. It scores three-day service-visit risk, identifies sensor and warranty anomalies, and forecasts seven days of dealer service demand. Model scores reflect synthetic data. Alert rules cover service risk, low parts stock, warranty cost spikes, and severe diagnostic faults.

A scheduled test ingested a separate three-event upload. All three events reached Bronze, Silver, Gold, and the Live Feed dataset. One test reading generated a cooling fault. All nine warehouse checks and the dashboard refresh succeeded. A separate operator demo verified alert acknowledgement and its audit history.

## Technology

Databricks, Unity Catalog, Delta Lake, Auto Loader, Lakeflow Spark Declarative Pipelines, Lakeflow Jobs, Python, PySpark, Spark SQL, pandas, NumPy, scikit-learn, MLflow, and Databricks AI/BI.
