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
RUTA_REPORTE_JSON = os.path.join(CARPETA_DATOS, "reporte_analista.json")
RUTA_REPORTE_TXT = os.path.join(CARPETA_DATOS, "reporte_analista.txt")


def cargar_estado():
  if os.path.exists(RUTA_ESTADO):
    with open(RUTA_ESTADO, "r", encoding="utf-8") as f:
      return json.load(f)
  return {"abiertas": [], "factores_activo": {}}


def cargar_diario():
  if not os.path.exists(RUTA_DIARIO):
    return pd.DataFrame()
  df = pd.read_csv(RUTA_DIARIO)
  if df.empty or "pnl_neto_mxn" not in df.columns:
    return pd.DataFrame()
  df["pnl_neto_mxn"] = pd.to_numeric(df["pnl_neto_mxn"], errors="coerce")
  df = df.dropna(subset=["pnl_neto_mxn"]).copy()
  if "fecha_hora" in df.columns:
    horas = pd.to_datetime(df["fecha_hora"], errors="coerce")
    df["hora"] = horas.dt.strftime("%H:00").fillna("SIN_HORA")
  else:
    df["hora"] = "SIN_HORA"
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


def generar_recomendaciones(df, estado, por_activo, por_carril):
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

  if len(df) < 10:
    recomendaciones.append({
        "area": "MUESTRA",
        "accion": "MANTENER",
        "motivo": (
            f"Solo hay {len(df)} cierre(s) registrados. Espera al menos 10-15"
            " cierres antes de mover umbrales de RSI o topes de SL/TP."
        ),
    })
  elif pnl_total < -150 and win_rate_global < 40:
    recomendaciones.append({
        "area": "RIESGO_SL_TP",
        "accion": "REVISAR",
        "motivo": (
            f"PnL acumulado en {pnl_total:.2f} MXN con win rate de"
            f" {win_rate_global:.1f}%. Revisa si STOP_LOSS_MXN (-35) es muy"
            " ajustado o si conviene exigir RSI más extremo."
        ),
    })
  else:
    recomendaciones.append({
        "area": "RIESGO_SL_TP",
        "accion": "MANTENER",
        "motivo": (
            f"PnL acumulado de {pnl_total:.2f} MXN y win rate de"
            f" {win_rate_global:.1f}%. Mantén los topes actuales de SL/TP"
            " mientras sigue la simulación."
        ),
    })

  for act, datos in por_activo.items():
    if datos["trades"] >= 3 and datos["pnl_promedio_mxn"] < -20:
      recomendaciones.append({
          "area": f"ACTIVO_{act}",
          "accion": "AJUSTAR",
          "motivo": (
              f"{act} promedia {datos['pnl_promedio_mxn']:.2f} MXN en"
              f" {datos['trades']} trades. Considera reducir su peso o esperar"
              " confirmación extra."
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

  if abiertas:
    flotante_total = round(
        sum(float(p.get("pnl_flotante", 0.0)) for p in abiertas), 2
    )
    recomendaciones.append({
        "area": "POSICIONES_ABIERTAS",
        "accion": "MONITOREAR",
        "motivo": (
            f"Hay {len(abiertas)} posición(es) abierta(s) con PnL flotante"
            f" combinado de {flotante_total:.2f} MXN."
        ),
    })

  return recomendaciones


def construir_texto(reporte):
  g = reporte["resumen_global"]
  lineas = [
      "=== REPORTE ANALISTA DE RESULTADOS (SIMULADO) ===",
      f"Fecha/Hora MX: {reporte['fecha_hora']}",
      f"Trades cerrados: {g['trades_cerrados']} | Win rate: {g['win_rate_pct']}%",
      f"PnL neto total: {g['pnl_total_mxn']} MXN | Promedio: {g['pnl_promedio_mxn']} MXN",
      f"Posiciones abiertas: {g['posiciones_abiertas']} | Flotante total: {g['pnl_flotante_abiertas_mxn']} MXN",
      "",
      "--- Por activo ---",
  ]
  if reporte["por_activo"]:
    for k, v in reporte["por_activo"].items():
      lineas.append(
          f"- {k}: {v['trades']} trades | Total {v['pnl_total_mxn']} MXN | Prom {v['pnl_promedio_mxn']} MXN | WR {v['win_rate_pct']}%"
      )
  else:
    lineas.append("- Sin cierres aún.")

  lineas.append("")
  lineas.append("--- Recomendaciones ---")
  for r in reporte["recomendaciones"]:
    lineas.append(f"[{r['accion']}] {r['area']}: {r['motivo']}")

  return "\n".join(lineas)


if __name__ == "__main__":
  ahora_str = datetime.now(ZONA_MX).strftime("%Y-%m-%d %H:%M:%S")
  estado = cargar_estado()
  df = cargar_diario()

  abiertas = estado.get("abiertas", [])
  flotante_abiertas = round(
      sum(float(p.get("pnl_flotante", 0.0)) for p in abiertas), 2
  )

  if df.empty:
    resumen_global = {
        "trades_cerrados": 0,
        "ganadores": 0,
        "perdedores": 0,
        "win_rate_pct": 0.0,
        "pnl_total_mxn": 0.0,
        "pnl_promedio_mxn": 0.0,
        "mejor_trade_mxn": 0.0,
        "peor_trade_mxn": 0.0,
        "posiciones_abiertas": len(abiertas),
        "pnl_flotante_abiertas_mxn": flotante_abiertas,
    }
    por_activo = {}
    por_carril = {}
    por_hora = {}
  else:
    ganadores = int((df["pnl_neto_mxn"] > 0).sum())
    perdedores = int((df["pnl_neto_mxn"] <= 0).sum())
    n = int(len(df))
    resumen_global = {
        "trades_cerrados": n,
        "ganadores": ganadores,
        "perdedores": perdedores,
        "win_rate_pct": round((ganadores / n) * 100, 1),
        "pnl_total_mxn": round(float(df["pnl_neto_mxn"].sum()), 2),
        "pnl_promedio_mxn": round(float(df["pnl_neto_mxn"].mean()), 2),
        "mejor_trade_mxn": round(float(df["pnl_neto_mxn"].max()), 2),
        "peor_trade_mxn": round(float(df["pnl_neto_mxn"].min()), 2),
        "posiciones_abiertas": len(abiertas),
        "pnl_flotante_abiertas_mxn": flotante_abiertas,
    }
    por_activo = resumir_grupo(df, "activo")
    por_carril = resumir_grupo(df, "carril")
    por_hora = resumir_grupo(df, "hora")

  recomendaciones = generar_recomendaciones(df, estado, por_activo, por_carril)

  reporte = {
      "fecha_hora": ahora_str,
      "modo": "SIMULADO",
      "resumen_global": resumen_global,
      "por_activo": por_activo,
      "por_carril": por_carril,
      "por_hora": por_hora,
      "recomendaciones": recomendaciones,
  }

  with open(RUTA_REPORTE_JSON, "w", encoding="utf-8") as f:
    json.dump(reporte, f, indent=2, ensure_ascii=False)

  texto_reporte = construir_texto(reporte)
  with open(RUTA_REPORTE_TXT, "w", encoding="utf-8") as f:
    f.write(texto_reporte + "\n")

  print(texto_reporte)
