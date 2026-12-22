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
UMBRAL_RSI_COMPRA_DEF = 38.0
UMBRAL_RSI_VENTA_DEF = 62.0
MIN_TRADES_FACTOR = 3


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


def _a_float(valor, defecto):
  if valor is None or isinstance(valor, bool):
    return defecto
  try:
    return float(valor)
  except Exception:
    return defecto


def cargar_estado():
  base = {
      "abiertas": [],
      "factores_activo": {},
      "umbral_rsi_compra": UMBRAL_RSI_COMPRA_DEF,
      "umbral_rsi_venta": UMBRAL_RSI_VENTA_DEF,
  }
  if os.path.exists(RUTA_ESTADO):
    try:
      with open(RUTA_ESTADO, "r", encoding="utf-8") as f:
        data = json.load(f)
      if isinstance(data, dict):
        base.update(data)
        if not isinstance(base.get("abiertas"), list):
          base["abiertas"] = []
        if not isinstance(base.get("factores_activo"), dict):
          base["factores_activo"] = {}
        base["umbral_rsi_compra"] = _a_float(
            base.get("umbral_rsi_compra"), UMBRAL_RSI_COMPRA_DEF
        )
        base["umbral_rsi_venta"] = _a_float(
            base.get("umbral_rsi_venta"), UMBRAL_RSI_VENTA_DEF
        )
    except Exception as exc:
      print(f"[Cerebro] Aviso leyendo estado_bot.json: {exc}")
  return base


def actualizar_factores(estado):
  if not os.path.exists(RUTA_DIARIO):
    return
  try:
    df = pd.read_csv(RUTA_DIARIO)
  except Exception as exc:
    print(f"[Cerebro] Aviso leyendo diario_ia_trades.csv: {exc}")
    return
  if df.empty or "activo" not in df.columns or "pnl_neto_mxn" not in df.columns:
    return
  df_valid = df.copy()
  df_valid["pnl_neto_mxn"] = pd.to_numeric(
      df_valid["pnl_neto_mxn"], errors="coerce"
  )
  df_valid = df_valid.dropna(subset=["pnl_neto_mxn"])
  if df_valid.empty:
    return

  factores = dict(estado.get("factores_activo", {}))
  for act, grupo in df_valid.groupby("activo"):
    n_trades = int(len(grupo))
    prom = float(grupo["pnl_neto_mxn"].mean())
    if n_trades < MIN_TRADES_FACTOR:
      factores.setdefault(str(act), 1.0)
      continue
    if prom < -50:
      factores[str(act)] = 0.5
    elif prom > 50:
      factores[str(act)] = 1.2
    else:
      factores[str(act)] = 1.0
  estado["factores_activo"] = factores


if __name__ == "__main__":
  ahora_str = datetime.now(ZONA_MX).strftime("%Y-%m-%d %H:%M:%S")
  motivo = "DIRECTO"
  if os.path.exists(RUTA_DISPARO):
    try:
      with open(RUTA_DISPARO, "r", encoding="utf-8") as f:
        d = json.load(f)
      if isinstance(d, dict):
        if not d.get("activar", True):
          print("[Cerebro] Disparo desactivado; saliendo.")
          raise SystemExit(0)
        motivo = str(d.get("motivo", "DIRECTO"))
    except SystemExit:
      raise
    except Exception as exc:
      print(f"[Cerebro] Aviso leyendo disparo_actual.json: {exc}")

  estado = cargar_estado()
  actualizar_factores(estado)
  umbral_compra = _a_float(
      estado.get("umbral_rsi_compra"), UMBRAL_RSI_COMPRA_DEF
  )
  umbral_venta = _a_float(
      estado.get("umbral_rsi_venta"), UMBRAL_RSI_VENTA_DEF
  )
  factores = estado.get("factores_activo", {})

  vix_val = 18.0
  try:
    vix_df = yf.download(
        "^VIX", period="5d", interval="1d", progress=False, auto_adjust=True
    )
    if vix_df is not None and not vix_df.empty and "Close" in vix_df:
      c_vix = vix_df["Close"]
      if hasattr(c_vix, "columns"):
        c_vix = c_vix.iloc[:, 0]
      c_vix = c_vix.dropna()
      if not c_vix.empty:
        vix_val = round(float(c_vix.iloc[-1]), 2)
  except Exception as exc:
    print(f"[Cerebro] Aviso consultando ^VIX: {exc}")

  candidatos = []
  evaluados = 0
  for ticker in ACTIVOS:
    try:
      data = yf.download(
          ticker, period="1mo", interval="1h", progress=False, auto_adjust=True
      )
      if data is None or data.empty or "Close" not in data:
        print(f"[Cerebro] Sin datos para {ticker}")
        continue
      cierre = data["Close"]
      if hasattr(cierre, "columns"):
        cierre = cierre.iloc[:, 0]
      cierre = cierre.dropna()
      if len(cierre) < 35:
        continue

      evaluados += 1
      rsi = float(calcular_rsi(cierre, 14).iloc[-1])
      hist = calcular_macd(cierre)
      h_act = float(hist.iloc[-1])
      h_prev = float(hist.iloc[-2])
      precio = float(cierre.iloc[-1])

      if any(np.isnan(x) for x in [rsi, h_act, h_prev, precio]):
        continue

      tendencia_macd = "SUBIENDO" if h_act >= h_prev else "BAJANDO"
      factor_act = _a_float(factores.get(ticker), 1.0)

      if rsi <= umbral_compra:
        candidatos.append({
            "activo": ticker,
            "lado": "COMPRA",
            "fecha_hora": ahora_str,
            "precio": round(precio, 4),
            "rsi": round(rsi, 2),
            "macd_hist": round(h_act, 5),
            "macd_prev": round(h_prev, 5),
            "tendencia_macd": tendencia_macd,
            "factor_activo": factor_act,
            "motivo_senal": f"RSI_BAJO_{umbral_compra:.1f}",
        })
      elif rsi >= umbral_venta:
        candidatos.append({
            "activo": ticker,
            "lado": "VENTA",
            "fecha_hora": ahora_str,
            "precio": round(precio, 4),
            "rsi": round(rsi, 2),
            "macd_hist": round(h_act, 5),
            "macd_prev": round(h_prev, 5),
            "tendencia_macd": tendencia_macd,
            "factor_activo": factor_act,
            "motivo_senal": f"RSI_ALTO_{umbral_venta:.1f}",
        })
    except Exception as exc:
      print(f"[Cerebro] Error evaluando {ticker}: {exc}")

  estado["ultima_evaluacion_radar"] = ahora_str
  with open(RUTA_ESTADO, "w", encoding="utf-8") as f:
    json.dump(estado, f, indent=2, ensure_ascii=False)

  handoff = {
      "fecha_hora": ahora_str,
      "motivo": motivo,
      "vix_ref": vix_val,
      "umbrales_rsi": {
          "compra": umbral_compra,
          "venta": umbral_venta,
      },
      "resumen_radar": (
          f"{len(candidatos)} candidato(s) de {evaluados} evaluados | VIX"
          f" {vix_val}"
      ),
      "candidatos": candidatos,
  }
  with open(RUTA_RADAR, "w", encoding="utf-8") as f:
    json.dump(handoff, f, indent=2, ensure_ascii=False)
  print(
      f"[Cerebro] Candidatos listos: {len(candidatos)}/{evaluados} | VIX:"
      f" {vix_val}"
  )
