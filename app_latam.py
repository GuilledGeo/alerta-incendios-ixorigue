"""Entrada de la webapp de LATAM: `streamlit run app_latam.py`. Es la misma app que app.py
(España) en modo MERCADO=LATAM - ver src/mercado.py para todo lo que cambia entre ambas."""
import os
import runpy
from pathlib import Path

os.environ["MERCADO"] = "LATAM"
runpy.run_path(str(Path(__file__).resolve().parent / "app.py"), run_name="__main__")
