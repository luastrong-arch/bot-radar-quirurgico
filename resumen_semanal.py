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
RUTA_POSICIONES_ALPACA = os.path.join(CARPETA_DATOS, "posiciones_alpaca.json")
RUTA_REPORTE = os.path.join(CARPETA_DATOS, "reporte_semanal.txt")


def cargar_json(ruta):
  if not os.path.exists(ruta):
    return {}
  try:
    with open(ruta, "r", encoding="utf-8") as f:
      data = json.load(f)
    return data if isinstance(data, dict) else {}
  except Exception as exc:
    print(f"[ResumenSemanal] Aviso leyendo {os.path.basename(ruta)}: {exc}")
    return {}


def cargar_trades():
  if not os.path.exists(RUTA_DIARIO):
    return pd.DataFrame()
  try:
    df = pd.read_csv(RUTA_DIARIO)
    if df.empty:
      return pd.DataFrame()
    return df
  except Exception as exc:
    print(f"[ResumenSemanal] Aviso leyendo diario_ia_trades.csv: {exc}")
    return pd.DataFrame()


def a_float(val):
  try:
    if val is None or val == "":
      return None
    return float(str(val).replace("%", "").strip())
  except Exception:
    return None


def detectar_estado_bot(estado, handoff):
  for clave in ["estado", "estado_actual", "status", "fase"]:
    valor = estado.get(clave)
    if valor not in (None, ""):
      return str(valor)
  if handoff.get("motivo"):
    return f"ACTIVO ({handoff.get('motivo')})"
  return "N/D"


def mapa_precios_radar(handoff):
  precios = {}
  candidatos = handoff.get("candidatos") or handoff.get("senales") or []
  if isinstance(candidatos, list):
    for c in candidatos:
      if isinstance(c, dict):
        act = (
            str(
                c.get("activo") or c.get("symbol") or c.get("ticker") or ""
            )
            .strip()
            .upper()
        )
        p = a_float(
            c.get("precio") or c.get("precio_actual") or c.get("ultimo_precio")
        )
        if act and p is not None:
          precios[act] = p
  return precios


def es_prueba_manual(texto_motivo, modo_bot):
  m = str(texto_motivo or "").upper()
  b = str(modo_bot or "").upper()
  return "PRUEBA_MANUAL" in m or "MANUAL" in m or "PRUEBA_MANUAL" in b


def obtener_abiertas(estado):
  abiertas = estado.get("abiertas") or estado.get("posiciones_abiertas") or []
  if isinstance(abiertas, list) and abiertas:
    return abiertas

  pos_alp = cargar_json(RUTA_POSICIONES_ALPACA)
  if pos_alp:
    derivadas = []
    for k, v in pos_alp.items():
      if isinstance(v, dict) and v.get("estado") == "abierta":
        derivadas.append({
            "activo": v.get("simbolo_alpaca") or k,
            "lado": str(v.get("side", "")).upper() or "N/A",
            "carril": "ALPACA",
            "precio_entrada": v.get("precio_entrada"),
            "precio_actual": v.get("precio_actual"),
            "pnl_flotante": v.get("pnl_flotante", 0.0),
        })
    return derivadas
  return []


def construir_reporte():
  ahora = datetime.now(ZONA_MX)
  hace_7_dias = ahora - timedelta(days=7)
  ahora_str = ahora.strftime("%Y-%m-%d %H:%M:%S")

  estado = cargar_json(RUTA_ESTADO)
  handoff = cargar_json(RUTA_RADAR)
  df = cargar_trades()

  modo_bot = estado.get("modo") or handoff.get("modo") or "SIMULADO"
  estado_str = detectar_estado_bot(estado, handoff)
  motivo_radar = handoff.get("motivo") or estado.get("motivo") or "N/D"
  es_radar_prueba = es_prueba_manual(motivo_radar, modo_bot)
  precios_radar = mapa_precios_radar(handoff)

  lineas = []
  lineas.append(f"=== REPORTE SEMANAL DEL BOT ({str(modo_bot).upper()}) ===")
  lineas.append(f"Generado (MX): {ahora_str}")
  lineas.append(
      f"Ventana analizada: desde {hace_7_dias.strftime('%Y-%m-%d %H:%M:%S')}"
  )
  lineas.append("")

  lineas.append("--- 1. RADAR Y SEÑALES ---")
  etiqueta_radar = " [PRUEBA_MANUAL]" if es_radar_prueba else " [CORRIDA_NORMAL]"
  lineas.append(f"Estado bot: {estado_str} | Modo: {modo_bot}{etiqueta_radar}")
  lineas.append(
      "Ultima evaluacion radar:"
      f" {estado.get('ultima_evaluacion_radar', handoff.get('fecha_hora', 'N/D'))}"
  )
  lineas.append(
      f"VIX ref: {handoff.get('vix_ref', estado.get('vix_ref', 'N/D'))} |"
      f" Motivo: {motivo_radar}"
  )
  if handoff.get("resumen_radar"):
    lineas.append(f"Resumen: {handoff.get('resumen_radar')}")

  candidatos = handoff.get("candidatos") or handoff.get("senales") or []
  if candidatos:
    for c in candidatos:
      if not isinstance(c, dict):
        continue
      act = c.get("activo", "N/A")
      lado = c.get("lado", "N/A")
      precio = c.get("precio", "N/A")
      rsi = c.get("rsi", "N/A")
      macd = c.get("macd_hist", "N/A")
      fh = c.get("fecha_hora", handoff.get("fecha_hora", "N/D"))
      lineas.append(
          f"  * {act} | {lado} | Precio: {precio} | RSI: {rsi} | MACD:"
          f" {macd} | Hora: {fh}"
      )
  else:
    lineas.append("  * Sin senales registradas en handoff_radar_ia.json.")
  lineas.append("")

  lineas.append("--- 2. POSICIONES ABIERTAS (ENTRADA VS RADAR/ACTUAL) ---")
  abiertas = obtener_abiertas(estado)
  if abiertas:
    flot_total = 0.0
    for p in abiertas:
      if not isinstance(p, dict):
        continue
      act = str(p.get("activo", "N/A"))
      lado = str(p.get("lado", "N/A"))
      carril = str(p.get("carril", "N/A"))
      entrada_num = a_float(
          p.get("precio_entrada")
          if p.get("precio_entrada") is not None
          else p.get("entrada")
      )
      entrada_txt = (
          f"{entrada_num:.4f}"
          if entrada_num is not None
          else str(p.get("precio_entrada", p.get("entrada", "N/A")))
      )

      actual_num = a_float(
          p.get("precio_actual")
          or p.get("ultimo_precio")
          or precios_radar.get(act.upper())
      )
      if actual_num is not None and entrada_num is not None and entrada_num != 0:
        diff_pct = ((actual_num - entrada_num) / entrada_num) * 100.0
        comp_txt = f"Radar/Act: {actual_num:.4f} ({diff_pct:+.2f}%)"
      elif actual_num is not None:
        comp_txt = f"Radar/Act: {actual_num:.4f}"
      else:
        comp_txt = "Radar/Act: N/D"

      flot = float(
          a_float(
              p.get("pnl_flotante")
              if p.get("pnl_flotante") is not None
              else (
                  p.get("flotante_mxn")
                  if p.get("flotante_mxn") is not None
                  else p.get("flotante")
              )
          )
          or 0.0
      )
      flot_total += flot
      lineas.append(
          f"  * {act} ({lado} / {carril}) | Entrada: {entrada_txt} |"
          f" {comp_txt} | Flotante: {flot:+.2f} MXN"
      )
    lineas.append(f"  Total flotante abierto: {flot_total:+.2f} MXN")
  else:
    lineas.append(
        "  * Sin posiciones abiertas en estado_bot.json ni posiciones_alpaca.json."
    )
  lineas.append("")

  lineas.append("--- 3. TRADES CERRADOS (ULTIMOS 7 DIAS Y GENERAL) ---")
  if not df.empty:
    col_pnl = next(
        (c for c in ["pnl_neto_mxn", "pnl_mxn", "pnl"] if c in df.columns), None
    )
    col_fecha = next(
        (
            c
            for c in ["fecha_hora", "fecha_cierre", "fecha"]
            if c in df.columns
        ),
        None,
    )
    col_act = next(
        (c for c in ["activo", "symbol", "ticker"] if c in df.columns), None
    )
    col_mot = next(
        (c for c in ["motivo_salida", "motivo"] if c in df.columns), None
    )
    col_lado = next(
        (c for c in ["lado", "direccion", "side"] if c in df.columns), None
    )

    if col_pnl:
      df = df.copy()
      df[col_pnl] = pd.to_numeric(df[col_pnl], errors="coerce").fillna(0.0)
      motivos_serie = (
          df[col_mot].fillna("")
          if col_mot
          else pd.Series([""] * len(df), index=df.index)
      )
      df["_es_prueba"] = motivos_serie.apply(
          lambda x: es_prueba_manual(x, modo_bot)
      )

      def resumir_bloque(sub_df, titulo):
        n_b = int(len(sub_df))
        if n_b == 0:
          lineas.append(f"{titulo}: 0 cierres")
          return
        tot_b = float(sub_df[col_pnl].sum())
        wins_b = int((sub_df[col_pnl] > 0).sum())
        wr_b = wins_b / n_b * 100.0
        peor_b = float(sub_df[col_pnl].min())
        lineas.append(
            f"{titulo}: {n_b} cierres | PnL: {tot_b:+.2f} MXN | Win Rate:"
            f" {wr_b:.1f}% | Peor: {peor_b:+.2f} MXN"
        )

      resumir_bloque(df, "Historico total (todo)")
      resumir_bloque(
          df[~df["_es_prueba"]], "Historico real/auto (sin PRUEBA_MANUAL)"
      )
      resumir_bloque(df[df["_es_prueba"]], "Historico PRUEBA_MANUAL")

      df_sem = df.copy()
      if col_fecha:
        fechas_dt = pd.to_datetime(df_sem[col_fecha], errors="coerce", utc=True)
        if fechas_dt.notna().any():
          fechas_mx = fechas_dt.dt.tz_convert(ZONA_MX).dt.tz_localize(None)
          limite_naive = hace_7_dias.replace(tzinfo=None)
          df_sem = df_sem[fechas_mx >= limite_naive]

      resumir_bloque(df_sem, "Ultimos 7 dias (todo)")
      resumir_bloque(
          df_sem[~df_sem["_es_prueba"]],
          "Ultimos 7 dias real/auto (sin PRUEBA_MANUAL)",
      )
      resumir_bloque(df_sem[df_sem["_es_prueba"]], "Ultimos 7 dias PRUEBA_MANUAL")

      if col_lado and not df_sem.empty:
        por_lado = df_sem.groupby(col_lado)[col_pnl].agg(["count", "sum"])
        for lado_nombre, fila in por_lado.iterrows():
          lineas.append(
              f"  * Lado {lado_nombre} (7d): {int(fila['count'])} cierre(s) |"
              f" {float(fila['sum']):+.2f} MXN"
          )

      if col_act and not df_sem.empty:
        por_act = df_sem.groupby(col_act)[col_pnl].agg(["count", "sum"])
        for act_nombre, fila in por_act.iterrows():
          lineas.append(
              f"  * {act_nombre} (7d): {int(fila['count'])} cierre(s) |"
              f" {float(fila['sum']):+.2f} MXN"
          )

      lineas.append("Ultimos 10 cierres registrados:")
      for _, row in df.tail(10).iterrows():
        f_txt = row.get(col_fecha, "N/D") if col_fecha else "N/D"
        a_txt = row.get(col_act, "N/A") if col_act else "N/A"
        p_val = float(row.get(col_pnl, 0.0))
        mot_txt = row.get(col_mot, "") if col_mot else ""
        etq_p = " [PRUEBA_MANUAL]" if bool(row["_es_prueba"]) else ""
        lineas.append(
            f"  - {f_txt} | {a_txt} | {p_val:+.2f} MXN | {mot_txt}{etq_p}"
        )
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
