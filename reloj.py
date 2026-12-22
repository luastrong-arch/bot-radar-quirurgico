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

# Ventanas en hora de México (CST = UTC-6) alineadas con bot_horario.yml
VENTANAS_HORARIAS = [
    (2, 0, 2, 15),    # Londres (02:00-02:15 MX)
    (6, 0, 6, 15),    # Tokio (06:00-06:15 MX)
    (7, 30, 7, 45),   # Pre-apertura NY (07:30-07:45 MX)
    (8, 30, 8, 45),   # Apertura NY (08:30-08:45 MX)
    (18, 0, 18, 15),  # Revisión vespertina (18:00-18:15 MX)
    (23, 0, 23, 15),  # Cierre / revisión nocturna (23:00-23:15 MX)
]

UMBRAL_BTC_PCT = 1.8
UMBRAL_VIX_PCT = 4.0
INTERVALO_ESPERA_SEG = 300


def obtener_ventana_activa(ahora):
  mins = ahora.hour * 60 + ahora.minute
  for h1, m1, h2, m2 in VENTANAS_HORARIAS:
    if (h1 * 60 + m1) <= mins <= (h2 * 60 + m2):
      return f"{h1:02d}:{m1:02d}-{h2:02d}:{m2:02d}"
  return None


def revisar_liquidez():
  motivos = []
  for ticker, umbral in [("BTC-USD", UMBRAL_BTC_PCT), ("^VIX", UMBRAL_VIX_PCT)]:
    try:
      df = yf.download(
          ticker, period="5d", interval="1h", progress=False, auto_adjust=True
      )
      if df is None or df.empty or "Close" not in df:
        print(f"[Reloj] Sin datos de {ticker}")
        continue
      cierre = df["Close"]
      if hasattr(cierre, "columns"):
        cierre = cierre.iloc[:, 0]
      cierre = cierre.dropna()
      if len(cierre) >= 2:
        p_prev = float(cierre.iloc[-2])
        p_act = float(cierre.iloc[-1])
        if p_prev != 0:
          var_pct = ((p_act - p_prev) / p_prev) * 100.0
          if abs(var_pct) >= umbral:
            motivos.append(f"{ticker}_{var_pct:+.2f}%")
    except Exception as exc:
      print(f"[Reloj] Error consultando {ticker}: {exc}")
  return motivos


def lanzar_cadena(motivo, tipo_disparo="AUTOMATICO", ventana=None):
  ahora_str = datetime.now(ZONA_MX).strftime("%Y-%m-%d %H:%M:%S")
  disparo = {
      "activar": True,
      "fecha_hora": ahora_str,
      "tipo_disparo": tipo_disparo,
      "ventana_horaria": ventana,
      "motivo": motivo,
  }
  with open(RUTA_DISPARO, "w", encoding="utf-8") as f:
    json.dump(disparo, f, indent=2, ensure_ascii=False)
  print(f"[Reloj] Disparo guardado: {disparo}")

  base_dir = os.path.dirname(os.path.abspath(__file__))
  for script in ("cerebro.py", "quirurgico.py", "analista.py"):
    ruta_script = os.path.join(base_dir, script)
    if os.path.exists(ruta_script):
      res = subprocess.run([sys.executable, ruta_script], check=False)
      if res.returncode != 0:
        print(f"[Reloj] Aviso: {script} terminó con código {res.returncode}")


def lanzar_backtest():
  base_dir = os.path.dirname(os.path.abspath(__file__))
  ruta_bt = os.path.join(base_dir, "backtest_rapido.py")
  if os.path.exists(ruta_bt):
    subprocess.run([sys.executable, ruta_bt], check=False)


if __name__ == "__main__":
  if "--backtest" in sys.argv:
    lanzar_backtest()
    sys.exit(0)

  if "--forzar" in sys.argv:
    lanzar_cadena("PRUEBA_MANUAL", tipo_disparo="MANUAL")
    sys.exit(0)

  try:
    while True:
      ahora = datetime.now(ZONA_MX)
      ventana = obtener_ventana_activa(ahora)
      liq = revisar_liquidez()
      if ventana:
        motivo_final = (
            f"VENTANA_HORARIA+{'+'.join(liq)}" if liq else "VENTANA_HORARIA"
        )
        lanzar_cadena(motivo_final, tipo_disparo="AUTOMATICO", ventana=ventana)
      elif liq:
        lanzar_cadena("+".join(liq), tipo_disparo="LIQUIDEZ", ventana=None)
      else:
        print(f"[Reloj] Sin ventana ni liquidez ({ahora:%Y-%m-%d %H:%M:%S} MX)")
      time.sleep(INTERVALO_ESPERA_SEG)
  except KeyboardInterrupt:
    sys.exit(0)
