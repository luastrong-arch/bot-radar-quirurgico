from datetime import datetime
import json
import os
import pandas as pd
import pytz
import yfinance as yf

ZONA_MX = pytz.timezone("America/Mexico_City")
CARPETA_DATOS = "./datos_bot"
os.makedirs(CARPETA_DATOS, exist_ok=True)

RUTA_ESTADO = os.path.join(CARPETA_DATOS, "estado_bot.json")
RUTA_DIARIO = os.path.join(CARPETA_DATOS, "diario_ia_trades.csv")
RUTA_RADAR = os.path.join(CARPETA_DATOS, "handoff_radar_ia.json")
RUTA_QUIRURGICO = os.path.join(CARPETA_DATOS, "plan_quirurgico_ia.json")

COLUMNAS = [
    "fecha_hora",
    "tipo",
    "activo",
    "carril",
    "regimen",
    "vix_ref",
    "lado",
    "duracion_min",
    "tamano_norm",
    "pnl_neto_mxn",
    "motivo_salida",
]

BASE_MXN = 1000.0
TAKE_PROFIT_MXN = 50.0
STOP_LOSS_MXN = -35.0
MAX_ABIERTAS = 3


def cargar_diario():
  if os.path.exists(RUTA_DIARIO):
    df = pd.read_csv(RUTA_DIARIO)
    for c in COLUMNAS:
      if c not in df.columns:
        df[c] = None
    return df[COLUMNAS]
  return pd.DataFrame(columns=COLUMNAS)


def cargar_estado():
  if os.path.exists(RUTA_ESTADO):
    with open(RUTA_ESTADO, "r", encoding="utf-8") as f:
      return json.load(f)
  return {"abiertas": [], "factores_activo": {}}


def precio_actual(ticker):
  try:
    df = yf.download(
        ticker, period="5d", interval="1h", progress=False, auto_adjust=True
    )
    cierre = df["Close"]
    if hasattr(cierre, "columns"):
      cierre = cierre.iloc[:, 0]
    cierre = cierre.dropna()
    if not cierre.empty:
      return float(cierre.iloc[-1])
  except Exception:
    pass
  return None


if __name__ == "__main__":
  ahora_str = datetime.now(ZONA_MX).strftime("%Y-%m-%d %H:%M:%S")
  estado = cargar_estado()
  df_diario = cargar_diario()

  radar = {"candidatos": [], "vix_ref": 18.0, "motivo": "DIRECTO"}
  if os.path.exists(RUTA_RADAR):
    with open(RUTA_RADAR, "r", encoding="utf-8") as f:
      radar = json.load(f)

  vix_ref = radar.get("vix_ref", 18.0)
  motivo = radar.get("motivo", "DIRECTO")

  # 1) Revisar SL y TP automáticos en posiciones abiertas
  restantes = []
  for pos in estado.get("abiertas", []):
    pos["duracion_min"] = pos.get("duracion_min", 0) + 10
    p_act = precio_actual(pos["activo"])
    if p_act is not None and pos.get("precio_entrada"):
      var_rel = (p_act - pos["precio_entrada"]) / pos["precio_entrada"]
      if pos["lado"] == "VENTA":
        var_rel = -var_rel
      pnl = round(BASE_MXN * pos.get("tamano_norm", 1.0) * var_rel, 2)
      pos["pnl_flotante"] = pnl

      if pnl >= TAKE_PROFIT_MXN or pnl <= STOP_LOSS_MXN:
        salida = (
            "TAKE_PROFIT_AUTO" if pnl >= TAKE_PROFIT_MXN else "STOP_LOSS_AUTO"
        )
        nueva = {
            "fecha_hora": ahora_str,
            "tipo": "SIMULADO",
            "activo": pos["activo"],
            "carril": pos["carril"],
            "regimen": "TENDENCIA",
            "vix_ref": vix_ref,
            "lado": pos["lado"],
            "duracion_min": pos["duracion_min"],
            "tamano_norm": pos.get("tamano_norm", 1.0),
            "pnl_neto_mxn": pnl,
            "motivo_salida": f"{salida}_{motivo}",
        }
        df_diario = pd.concat(
            [df_diario, pd.DataFrame([nueva])], ignore_index=True
        )
        continue
    restantes.append(pos)

  estado["abiertas"] = restantes

  # 2) Armar plan quirúrgico y abrir hasta MAX_ABIERTAS
  plan = []
  factores = estado.get("factores_activo", {})
  for c in radar.get("candidatos", []):
    act = c["activo"]
    carril = "RAPIDO" if (c["rsi"] <= 30 or c["rsi"] >= 70) else "ESTRUCTURAL"
    tam = round(1.0 * float(factores.get(act, 1.0)), 2)
    plan.append({
        "activo": act,
        "lado": c["lado"],
        "carril": carril,
        "tamano_norm": tam,
        "precio_ref": c["precio"],
        "luz_verde": True,
    })

    if len(estado["abiertas"]) < MAX_ABIERTAS and not any(
        p["activo"] == act for p in estado["abiertas"]
    ):
      estado["abiertas"].append({
          "activo": act,
          "lado": c["lado"],
          "carril": carril,
          "precio_entrada": c["precio"],
          "tamano_norm": tam,
          "duracion_min": 0,
          "pnl_flotante": 0.0,
      })

  with open(RUTA_QUIRURGICO, "w", encoding="utf-8") as f:
    json.dump(
        {"fecha_hora": ahora_str, "motivo": motivo, "plan": plan},
        f,
        indent=2,
        ensure_ascii=False,
    )

  df_diario.to_csv(RUTA_DIARIO, index=False)
  with open(RUTA_ESTADO, "w", encoding="utf-8") as f:
    json.dump(estado, f, indent=2, ensure_ascii=False)
  print(
      f"[Quirúrgico] Plan: {len(plan)} | Abiertas: {len(estado['abiertas'])} |"
      f" Filas en diario: {len(df_diario)}"
  )
