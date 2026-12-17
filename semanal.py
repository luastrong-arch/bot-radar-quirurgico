from datetime import datetime, timedelta
import json
import os
import pandas as pd
import pytz

ZONA_MX = pytz.timezone("America/Mexico_City")
CARPETA_DATOS = "./datos_bot"
os.makedirs(CARPETA_DATOS, exist_ok=True)

RUTA_DIARIO = os.path.join(CARPETA_DATOS, "diario_ia_trades.csv")
RUTA_ESTADO = os.path.join(CARPETA_DATOS, "estado_bot.json")
RUTA_RADAR = os.path.join(CARPETA_DATOS, "handoff_radar_ia.json")
RUTA_REPORTE = os.path.join(CARPETA_DATOS, "reporte_semanal.txt")


def cargar_json(ruta):
  if not os.path.exists(ruta):
    return {}
  try:
    with open(ruta, "r", encoding="utf-8") as f:
      data = json.load(f)
    return data if isinstance(data, dict) else {}
  except Exception:
    return {}


def cargar_trades():
  if not os.path.exists(RUTA_DIARIO):
    return pd.DataFrame()
  try:
    df = pd.read_csv(RUTA_DIARIO)
    if df.empty:
      return pd.DataFrame()
    return df
  except Exception:
    return pd.DataFrame()


def construir_reporte():
  ahora = datetime.now(ZONA_MX)
  hace_7_dias = ahora - timedelta(days=7)
  ahora_str = ahora.strftime("%Y-%m-%d %H:%M:%S")

  estado = cargar_json(RUTA_ESTADO)
  handoff = cargar_json(RUTA_RADAR)
  df = cargar_trades()

  lineas = []
  lineas.append("=== REPORTE SEMANAL DEL BOT (SIMULADO) ===")
  lineas.append(f"Generado (MX): {ahora_str}")
  lineas.append(f"Ventana analizada: desde {hace_7_dias.strftime('%Y-%m-%d %H:%M:%S')}")
  lineas.append("")

  lineas.append("--- 1. RADAR Y SEÑALES ---")
  lineas.append(f"Estado bot: {estado.get('estado', 'N/D')} | Modo: {estado.get('modo', 'SIMULADO')}")
  lineas.append(f"Ultima evaluacion radar: {estado.get('ultima_evaluacion_radar', handoff.get('fecha_hora', 'N/D'))}")
  lineas.append(f"VIX ref: {handoff.get('vix_ref', estado.get('vix_ref', 'N/D'))} | Motivo: {handoff.get('motivo', 'N/D')}")
  if handoff.get("resumen_radar"):
    lineas.append(f"Resumen: {handoff.get('resumen_radar')}")

  candidatos = handoff.get("candidatos") or handoff.get("senales") or []
  if candidatos:
    for c in candidatos:
      act = c.get("activo", "N/A")
      lado = c.get("lado", "N/A")
      precio = c.get("precio", "N/A")
      rsi = c.get("rsi", "N/A")
      macd = c.get("macd_hist", "N/A")
      fh = c.get("fecha_hora", handoff.get("fecha_hora", "N/D"))
      lineas.append(f"  * {act} | {lado} | Precio: {precio} | RSI: {rsi} | MACD: {macd} | Hora: {fh}")
  else:
    lineas.append("  * Sin senales registradas en handoff_radar_ia.json.")
  lineas.append("")

  lineas.append("--- 2. POSICIONES ABIERTAS ---")
  abiertas = estado.get("abiertas") or estado.get("posiciones_abiertas") or []
  if abiertas:
    flot_total = 0.0
    for p in abiertas:
      act = p.get("activo", "N/A")
      lado = p.get("lado", "N/A")
      carril = p.get("carril", "N/A")
      entrada = p.get("precio_entrada", p.get("entrada", "N/A"))
      flot = float(p.get("pnl_flotante", p.get("flotante_mxn", p.get("flotante", 0.0))) or 0.0)
      flot_total += flot
      lineas.append(f"  * {act} ({lado} / {carril}) | Entrada: {entrada} | Flotante: {flot:+.2f} MXN")
    lineas.append(f"  Total flotante abierto: {flot_total:+.2f} MXN")
  else:
    lineas.append("  * Sin posiciones abiertas en estado_bot.json.")
  lineas.append("")

  lineas.append("--- 3. TRADES CERRADOS (ULTIMOS 7 DIAS Y GENERAL) ---")
  if not df.empty:
    col_pnl = next((c for c in ["pnl_neto_mxn", "pnl_mxn", "pnl"] if c in df.columns), None)
    col_fecha = next((c for c in ["fecha_hora", "fecha_cierre", "fecha"] if c in df.columns), None)
    col_act = next((c for c in ["activo", "symbol", "ticker"] if c in df.columns), None)

    if col_pnl:
      df[col_pnl] = pd.to_numeric(df[col_pnl], errors="coerce").fillna(0.0)
      total_hist = float(df[col_pnl].sum())
      n_hist = int(len(df))
      wins_hist = int((df[col_pnl] > 0).sum())
      wr_hist = (wins_hist / n_hist * 100.0) if n_hist else 0.0
      lineas.append(f"Historico total: {n_hist} cierres | PnL: {total_hist:+.2f} MXN | Win Rate: {wr_hist:.1f}%")

      df_sem = df.copy()
      if col_fecha:
        fechas_dt = pd.to_datetime(df_sem[col_fecha], errors="coerce")
        if fechas_dt.notna().any():
          limite_naive = hace_7_dias.replace(tzinfo=None)
          df_sem = df_sem[fechas_dt >= limite_naive]

      total_sem = float(df_sem[col_pnl].sum()) if not df_sem.empty else 0.0
      n_sem = int(len(df_sem))
      wins_sem = int((df_sem[col_pnl] > 0).sum()) if not df_sem.empty else 0
      wr_sem = (wins_sem / n_sem * 100.0) if n_sem else 0.0
      lineas.append(f"Ultimos 7 dias: {n_sem} cierres | PnL: {total_sem:+.2f} MXN | Win Rate: {wr_sem:.1f}%")

      if col_act and not df_sem.empty:
        por_act = df_sem.groupby(col_act)[col_pnl].agg(["count", "sum"])
        for act_nombre, fila in por_act.iterrows():
          lineas.append(f"  * {act_nombre}: {int(fila['count'])} cierre(s) | {float(fila['sum']):+.2f} MXN")

      lineas.append("Ultimos 10 cierres registrados:")
      for _, row in df.tail(10).iterrows():
        f_txt = row.get(col_fecha, "N/D") if col_fecha else "N/D"
        a_txt = row.get(col_act, "N/A") if col_act else "N/A"
        p_val = float(row.get(col_pnl, 0.0))
        mot_txt = row.get("motivo_salida", row.get("motivo", ""))
        lineas.append(f"  - {f_txt} | {a_txt} | {p_val:+.2f} MXN | {mot_txt}")
    else:
      lineas.append("  * CSV encontrado pero sin columna de PnL reconocida.")
  else:
    lineas.append("  * Sin trades cerrados en diario_ia_trades.csv.")

  return "\n".join(lineas) + "\n"


if __name__ == "__main__":
  texto = construir_reporte()
  with open(RUTA_REPORTE, "w", encoding="utf-8") as f:
    f.write(texto)
  print(f"[ResumenSemanal] Guardado en {RUTA_REPORTE}")
