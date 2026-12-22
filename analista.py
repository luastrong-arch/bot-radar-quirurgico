from datetime import datetime
import json
import os
import numpy as np
import pandas as pd
import pytz

ZONA_MX = pytz.timezone("America/Mexico_City")
CARPETA_DATOS = "./datos_bot"
os.makedirs(CARPETA_DATOS, exist_ok=True)

RUTA_DIARIO = os.path.join(CARPETA_DATOS, "diario_ia_trades.csv")
RUTA_ESTADO = os.path.join(CARPETA_DATOS, "estado_bot.json")
RUTA_POSICIONES_ALPACA = os.path.join(CARPETA_DATOS, "posiciones_alpaca.json")
RUTA_REPORTE_JSON = os.path.join(CARPETA_DATOS, "reporte_analista.json")
RUTA_REPORTE_TXT = os.path.join(CARPETA_DATOS, "reporte_analista.txt")


def _a_float(valor, defecto=0.0):
  if valor is None or isinstance(valor, bool):
    return defecto
  try:
    return float(str(valor).replace("%", "").strip())
  except Exception:
    return defecto


def cargar_estado():
  estado = {"abiertas": [], "factores_activo": {}}
  if os.path.exists(RUTA_ESTADO):
    try:
      with open(RUTA_ESTADO, "r", encoding="utf-8") as f:
        data = json.load(f)
        if isinstance(data, dict):
          abiertas = data.get("abiertas")
          estado["abiertas"] = abiertas if isinstance(abiertas, list) else []
          factores = data.get("factores_activo")
          estado["factores_activo"] = factores if isinstance(factores, dict) else {}
    except Exception as exc:
      print(f"[Analista] Aviso leyendo estado_bot.json: {exc}")

  # Complementar conteo de posiciones abiertas desde Alpaca si existe
  if os.path.exists(RUTA_POSICIONES_ALPACA):
    try:
      with open(RUTA_POSICIONES_ALPACA, "r", encoding="utf-8") as f:
        pos_alp = json.load(f)
      if isinstance(pos_alp, dict):
        abiertas_alp = [
            {"simbolo": k, "pnl_flotante": _a_float(v.get("pnl_flotante"), 0.0)}
            for k, v in pos_alp.items()
            if isinstance(v, dict) and v.get("estado") == "abierta"
        ]
        if abiertas_alp and not estado["abiertas"]:
          estado["abiertas"] = abiertas_alp
    except Exception as exc:
      print(f"[Analista] Aviso leyendo posiciones_alpaca.json: {exc}")

  return estado


def cargar_diario():
  if not os.path.exists(RUTA_DIARIO):
    return pd.DataFrame()
  try:
    df = pd.read_csv(RUTA_DIARIO)
  except Exception as exc:
    print(f"[Analista] Aviso leyendo diario_ia_trades.csv: {exc}")
    return pd.DataFrame()

  if df.empty or "pnl_neto_mxn" not in df.columns:
    return pd.DataFrame()
  df["pnl_neto_mxn"] = pd.to_numeric(df["pnl_neto_mxn"], errors="coerce")
  df = df.dropna(subset=["pnl_neto_mxn"]).copy()
  if df.empty:
    return pd.DataFrame()

  if "fecha_hora" in df.columns:
    fechas = pd.to_datetime(df["fecha_hora"], errors="coerce")
    df["hora"] = fechas.dt.strftime("%H:00").fillna("SIN_HORA")
    df["mes"] = fechas.dt.strftime("%Y-%m").fillna("SIN_MES")
    dias = fechas.dt.day
    semanas = np.ceil(dias / 7.0).clip(1, 5).astype("Int64")
    df["semana"] = np.where(
        fechas.notna(),
        fechas.dt.strftime("%Y-%m") + "-S" + semanas.astype(str),
        "SIN_SEMANA",
    )
  else:
    df["hora"] = "SIN_HORA"
    df["mes"] = "SIN_MES"
    df["semana"] = "SIN_SEMANA"

  if "motivo_salida" not in df.columns:
    df["motivo_salida"] = "SIN_MOTIVO"
  else:
    df["motivo_salida"] = df["motivo_salida"].fillna("SIN_MOTIVO").astype(str)

  return df


def resumir_grupo(df, columna):
  if df.empty or columna not in df.columns:
    return {}
  resumen = {}
  for clave, grupo in df.groupby(columna):
    total = round(float(grupo["pnl_neto_mxn"].sum()), 2)
    prom = round(float(grupo["pnl_neto_mxn"].mean()), 2)
    n = int(len(grupo))
    ganadores = int((grupo["pnl_neto_mxn"] > 0).sum())
    win_rate = round((ganadores / n) * 100, 1) if n > 0 else 0.0
    resumen[str(clave)] = {
        "trades": n,
        "pnl_total_mxn": total,
        "pnl_promedio_mxn": prom,
        "win_rate_pct": win_rate,
    }
  return resumen


def mejor_y_peor(resumen_dict):
  if not resumen_dict:
    return None, None
  orden = sorted(
      resumen_dict.items(),
      key=lambda item: item[1]["pnl_total_mxn"],
  )
  peor = (orden[0][0], orden[0][1])
  mejor = (orden[-1][0], orden[-1][1])
  return mejor, peor


def generar_recomendaciones(
    df, estado, por_activo, por_carril, por_hora, por_motivo
):
  recomendaciones = []
  abiertas = estado.get("abiertas", [])

  if df.empty:
    recomendaciones.append({
        "area": "GENERAL",
        "accion": "MANTENER",
        "motivo": (
            "Aún no hay operaciones cerradas en diario_ia_trades.csv. Mantén"
            " los parámetros actuales y deja acumular cierres."
        ),
    })
    return recomendaciones

  pnl_total = float(df["pnl_neto_mxn"].sum())
  win_rate_global = float((df["pnl_neto_mxn"] > 0).mean() * 100)
  mejor_act, peor_act = mejor_y_peor(por_activo)
  mejor_car, _ = mejor_y_peor(por_carril)
  mejor_hr, _ = mejor_y_peor(por_hora)

  if len(df) < 10:
    recomendaciones.append({
        "area": "MUESTRA",
        "accion": "MANTENER",
        "motivo": (
            f"Hay {len(df)} cierre(s) registrados. Espera al menos 10-15 cierres"
            " antes de cambiar umbrales o topes; aplica solo 1 ajuste manual a"
            " la vez."
        ),
    })
  elif pnl_total < -150 and win_rate_global < 40:
    recomendaciones.append({
        "area": "RIESGO_SL_TP",
        "accion": "REVISAR",
        "motivo": (
            f"PnL acumulado en {pnl_total:.2f} MXN con win rate de"
            f" {win_rate_global:.1f}%. Revisa si STOP_LOSS_MXN (-35) es muy"
            " ajustado o si conviene exigir mayor confirmación."
        ),
    })
  else:
    recomendaciones.append({
        "area": "RIESGO_SL_TP",
        "accion": "MANTENER",
        "motivo": (
            f"PnL acumulado de {pnl_total:.2f} MXN y win rate de"
            f" {win_rate_global:.1f}%. Mantén los topes actuales y revisa"
            " cambios de uno en uno."
        ),
    })

  if mejor_act and mejor_act[1]["pnl_total_mxn"] > 0:
    extra_car = f" y carril {mejor_car[0]}" if mejor_car else ""
    extra_hr = f" en horario {mejor_hr[0]}" if mejor_hr else ""
    recomendaciones.append({
        "area": "SEGMENTO_FUERTE",
        "accion": "REFORZAR",
        "motivo": (
            f"Mejor rendimiento en {mejor_act[0]}"
            f" ({mejor_act[1]['pnl_total_mxn']:+.2f} MXN){extra_car}{extra_hr}."
            " Úsalo como referencia en tu revisión semanal/mensual."
        ),
    })

  for act, datos in por_activo.items():
    if datos["trades"] >= 3 and datos["pnl_promedio_mxn"] < -20:
      recomendaciones.append({
          "area": f"ACTIVO_{act}",
          "accion": "AJUSTAR",
          "motivo": (
              f"{act} promedia {datos['pnl_promedio_mxn']:.2f} MXN en"
              f" {datos['trades']} trades. Considera ajustar 1 parámetro o"
              " pausarlo en la siguiente revisión."
          ),
      })

  for carril, datos in por_carril.items():
    if datos["trades"] >= 3 and datos["pnl_promedio_mxn"] < -20:
      recomendaciones.append({
          "area": f"CARRIL_{carril}",
          "accion": "REVISAR",
          "motivo": (
              f"El carril {carril} promedia {datos['pnl_promedio_mxn']:.2f} MXN"
              f" en {datos['trades']} trades."
          ),
      })

  if peor_act and peor_act[1]["pnl_total_mxn"] < 0 and not any(
      r["area"] == f"ACTIVO_{peor_act[0]}" for r in recomendaciones
  ):
    recomendaciones.append({
        "area": f"OBSERVAR_{peor_act[0]}",
        "accion": "VIGILAR",
        "
