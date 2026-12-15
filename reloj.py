from datetime import datetime
import json
import os
import subprocess
import sys
import time
import pytz
import yfinance as yf

ZONA_MX = pytz.timezone("America/Mexico_City")
CARPETA_DATOS = "./datos_bot"
os.makedirs(CARPETA_DATOS, exist_ok=True)

RUTA_DISPARO = os.path.join(CARPETA_DATOS, "disparo_actual.json")

VENTANAS_HORARIAS = [
    (7, 30, 9, 0),
    (11, 0, 12, 0),
    (15, 30, 16, 0),
    (18, 0, 20, 0),
    (23, 0, 23, 59),
    (1, 0, 3, 0),
]

UMBRAL_BTC_PCT = 1.8
UMBRAL_VIX_PCT = 4.0


def esta_en_ventana(ahora):
  mins = ahora.hour * 60 + ahora.minute
  for h1, m1, h2, m2 in VENTANAS_HORARIAS:
    if (h1 * 60 + m1) <= mins <= (h2 * 60 + m2):
      return True
  return False


def revisar_liquidez():
  motivos = []
  for ticker, umbral in [("BTC-USD", UMBRAL_BTC_PCT), ("^VIX", UMBRAL_VIX_PCT)]:
    try:
      df = yf.download(
          ticker, period="5d", interval="1h", progress=False, auto_adjust=True
      )
      cierre = df["Close"]
      if hasattr(cierre, "columns"):
        cierre = cierre.iloc[:, 0]
      cierre = cierre.dropna()
      if len(cierre) >= 2:
        var_pct = (
            (float(cierre.iloc[-1]) - float(cierre.iloc[-2]))
            / float(cierre.iloc[-2])
        ) * 100.0
        if abs(var_pct) >= umbral:
          motivos.append(f"{ticker}_{var_pct:+.2f}%")
    except Exception:
      pass
  return motivos


def lanzar_cadena(motivo):
  ahora_str = datetime.now(ZONA_MX).strftime("%Y-%m-%d %H:%M:%S")
  disparo = {"activar": True, "fecha_hora": ahora_str, "motivo": motivo}
  with open(RUTA_DISPARO, "w", encoding="utf-8") as f:
    json.dump(disparo, f, indent=2, ensure_ascii=False)

  base_dir = os.path.dirname(os.path.abspath(__file__))
  subprocess.run(
      [sys.executable, os.path.join(base_dir, "cerebro.py")], check=False
  )
  subprocess.run(
      [sys.executable, os.path.join(base_dir, "quirurgico.py")], check=False
  )


if __name__ == "__main__":
  if "--forzar" in sys.argv:
    lanzar_cadena("PRUEBA_MANUAL")
    sys.exit(0)

  while True:
    ahora = datetime.now(ZONA_MX)
    liq = revisar_liquidez()
    if esta_en_ventana(ahora):
      lanzar_cadena("VENTANA_HORARIA")
    elif liq:
      lanzar_cadena("+".join(liq))
    else:
      print(
          f"[{ahora.strftime('%Y-%m-%d %H:%M:%S')}] Reloj en espera (sin"
          " ventana ni salto de liquidez)."
      )
    time.sleep(300)
