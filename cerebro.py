from datetime import datetime
import json
import os
import numpy as np
import pandas as pd
import pytz
import yfinance as yf

ZONA_MX = pytz.timezone("America/Mexico_City")
CARPETA_DATOS = "./datos_bot"
os.makedirs(CARPETA_DATOS, exist_ok=True)

RUTA_DISPARO = os.path.join(CARPETA_DATOS, "disparo_actual.json")
RUTA_ESTADO = os.path.join(CARPETA_DATOS, "estado_bot.json")
RUTA_DIARIO = os.path.join(CARPETA_DATOS, "diario_ia_trades.csv")
RUTA_RADAR = os.path.join(CARPETA_DATOS, "handoff_radar_ia.json")

ACTIVOS = ["SOL-USD", "BTC-USD", "ETH-USD", "IONQ", "UNG", "SMH"]


def calcular_rsi(serie, periodo=14):
  delta = serie.diff()
  ganancia = delta.clip(lower=0).rolling(periodo).mean()
  perdida = (-delta.clip(upper=0)).rolling(periodo).mean()
  rs = ganancia / perdida.replace(0, np.nan)
  return 100 - (100 / (1 + rs))


def calcular_macd(serie, rapida=12, lenta=26, senal=9):
  ema_rapida = serie.ewm(span=rapida, adjust=False).mean()
  ema_lenta = serie.ewm(span=lenta, adjust=False).mean()
  macd = ema_rapida - ema_lenta
  linea_senal = macd.ewm(span=senal, adjust=False).mean()
  return macd - linea_senal


def cargar_estado():
  if os.path.exists(RUTA_ESTADO):
    with open(RUTA_ESTADO, "r", encoding="utf-8") as f:
      return json.load(f)
  return {
      "abiertas": [],
      "factores_activo": {},
      "umbral_rsi_compra": 38.0,
      "umbral_rsi_venta": 62.0,
  }


def actualizar_factores(estado):
  if not os.path.exists(RUTA_DIARIO):
    return
  df = pd.read_csv(RUTA_DIARIO)
  if df.empty or "activo" not in df.columns or "pnl_neto_mxn" not in df.columns:
    return
  promedios = df.groupby("activo")["pnl_neto_mxn"].mean().to_dict()
  factores = estado.get("factores_activo", {})
  for act, prom in promedios.items():
    if prom < -50:
      factores[act] = 0.5
    elif prom > 50:
      factores[act] = 1.2
    else:
      factores[act] = 1.0
  estado["factores_activo"] = factores


if __name__ == "__main__":
  motivo = "DIRECTO"
  if os.path.exists(RUTA_DISPARO):
    with open(RUTA_DISPARO, "r", encoding="utf-8") as f:
      d = json.load(f)
    if not d.get("activar", True):
      raise SystemExit(0)
    motivo = d.get("motivo", "DIRECTO")

  estado = cargar_estado()
  actualizar_factores(estado)

  vix_val = 18.0
  try:
    vix_df = yf.download(
        "^VIX", period="5d", interval="1d", progress=False, auto_adjust=True
    )
    c_vix = vix_df["Close"]
    if hasattr(c_vix, "columns"):
      c_vix = c_vix.iloc[:, 0]
    if not c_vix.dropna().empty:
      vix_val = round(float(c_vix.dropna().iloc[-1]), 2)
  except Exception:
    pass

  candidatos = []
  for ticker in ACTIVOS:
    try:
      data = yf.download(
          ticker, period="1mo", interval="1h", progress=False, auto_adjust=True
      )
      cierre = data["Close"]
      if hasattr(cierre, "columns"):
        cierre = cierre.iloc[:, 0]
      cierre = cierre.dropna()
      if len(cierre) < 35:
        continue

      rsi = float(calcular_rsi(cierre, 14).iloc[-1])
      hist = calcular_macd(cierre)
      h_act = float(hist.iloc[-1])
      h_prev = float(hist.iloc[-2])
      precio = float(cierre.iloc[-1])

      if any(np.isnan(x) for x in [rsi, h_act, h_prev, precio]):
        continue

      if rsi <= estado["umbral_rsi_compra"]:
        candidatos.append({
            "activo": ticker,
            "lado": "COMPRA",
            "precio": round(precio, 4),
            "rsi": round(rsi, 2),
            "macd_hist": round(h_act, 5),
            "macd_prev": round(h_prev, 5),
        })
      elif rsi >= estado["umbral_rsi_venta"]:
        candidatos.append({
            "activo": ticker,
            "lado": "VENTA",
            "precio": round(precio, 4),
            "rsi": round(rsi, 2),
            "macd_hist": round(h_act, 5),
            "macd_prev": round(h_prev, 5),
        })
    except Exception:
      pass

  with open(RUTA_ESTADO, "w", encoding="utf-8") as f:
    json.dump(estado, f, indent=2, ensure_ascii=False)

  handoff = {
      "fecha_hora": datetime.now(ZONA_MX).strftime("%Y-%m-%d %H:%M:%S"),
      "motivo": motivo,
      "vix_ref": vix_val,
      "candidatos": candidatos,
  }
  with open(RUTA_RADAR, "w", encoding="utf-8") as f:
    json.dump(handoff, f, indent=2, ensure_ascii=False)
  print(f"[Cerebro] Candidatos listos: {len(candidatos)} | VIX: {vix_val}")
