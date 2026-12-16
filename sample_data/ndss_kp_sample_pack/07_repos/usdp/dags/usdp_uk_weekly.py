from airflow import DAG
from airflow.operators.python import PythonOperator
import pendulum
with DAG("usdp_uk_weekly", schedule="0 2 * * MON", start_date=pendulum.datetime(2026, 1, 5, tz="UTC"), catchup=False, tags=["ndss", "usdp"]) as dag:
    tasks = {t: PythonOperator(task_id=t, python_callable=lambda **_: None) for t in [
        "extract_plannet", "uchronia_forecast", "metro_gea_planning", "pop_planning", "supercore_planning",
        "cdn_planning", "pnt_planning", "dorset_port_allocation", "publish"]}
    tasks["extract_plannet"] >> tasks["uchronia_forecast"] >> tasks["metro_gea_planning"] >> tasks["pop_planning"]
    tasks["uchronia_forecast"] >> [tasks["supercore_planning"], tasks["cdn_planning"], tasks["pnt_planning"]]
    [tasks["pop_planning"], tasks["supercore_planning"], tasks["cdn_planning"], tasks["pnt_planning"]] >> tasks["dorset_port_allocation"] >> tasks["publish"]
