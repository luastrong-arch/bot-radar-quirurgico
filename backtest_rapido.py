from datetime import datetime
import json
import os
import numpy as np
import pandas as pd
import pytz
import yfinance as yf

ZONA_MX = pytz.timezone("America/Mexico_City")
CARPETA_BT = "./datos_backtest"
os.makedirs(CARPETA_BT, exist_ok=True)

RUTA_BT_CSV = os.path.join(CARPETA_BT, "trades_backtest.csv")
RUTA_BT_RESUMEN = os.path.join(CARPETA_BT, "resumen_backtest.json")

ACTIVOS = ["SOL-USD", "BTC-USD", "ETH-USD", "IONQ", "UNG", "SMH"]
PERIODO_BT = "3mo"
INTERVALO_BT = "1h"

BASE_MXN = 1000.0
TAKE_PROFIT_MXN = 50.0
STOP_LOSS_MXN = -35.0
MAX_ABIERTAS = 3
UMBRAL_RSI_COMPRA = 38.0
UMBRAL_RSI_VENTA = 62.0

PERDIDA_MAX_DIARIA_MXN = -105.0
COOLDOWN_MIN_TRAS_PERDIDA = 120
COMISION_PCT = 0.10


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


def descargar_series():
  series = {}
  for act in ACTIVOS:
    try:
      df = yf.download(
          act,
          period=PERIODO_BT,
          interval=INTERVALO_BT,
          progress=False,
          auto_adjust=True,
      )
      if df is None or df.empty or "Close" not in df:
        print(f"[Backtest] Sin datos para {act}")
        continue
      cierre = df["Close"]
      if hasattr(cierre, "columns"):
        cierre = cierre.iloc[:, 0]
      cierre = cierre.dropna()
      if len(cierre) < 40:
        print(f"[Backtest] Serie corta para {act} ({len(cierre)} velas)")
        continue

      idx = pd.to_datetime(cierre.index)
      if getattr(idx, "tzinfo", None) is None:
        idx = idx.tz_localize("UTC").tz_convert(ZONA_MX)
      else:
        idx = idx.tz_convert(ZONA_MX)

      rsi_s = calcular_rsi(cierre, 14)
      macd_s = calcular_macd(cierre)

      df_act = pd.DataFrame({
          "fecha_mx": idx,
          "precio": cierre.astype(float).values,
          "rsi": rsi_s.astype(float).values,
          "macd_hist": macd_s.astype(float).values,
      })
      df_act = df_act.drop_duplicates(subset=["fecha_mx"], keep="last").reset_index(
          drop=True
      )
      series[act] = df_act
    except Exception as exc:
      print(f"[Backtest] Error descargando {act}: {exc}")
  return series


def ejecutar_backtest():
  series = descargar_series()
  if not series:
    print("[Backtest] No se pudieron descargar series históricas.")
    return

  todos_ts = sorted({
      ts for df_act in series.values() for ts in df_act["fecha_mx"].tolist()
  })

  mapas = {}
  for act, df_act in series.items():
    df_tmp = df_act.copy()
    df_tmp["ts_key"] = df_tmp["fecha_mx"]
    mapas[act] = df_tmp.set_index("ts_key")

  abiertas = []
  cooldowns = {}
  pnl_por_dia = {}
  cierres = []

  for idx_t, ts in enumerate(todos_ts):
    if idx_t < 35:
      continue
    dia_str = ts.strftime("%Y-%m-%d")
    fecha_str = ts.strftime("%Y-%m-%d %H:%M:%S")
    pnl_hoy = float(pnl_por_dia.get(dia_str, 0.0))

    # 1) Revisar posiciones abiertas en esta vela
    restantes = []
    for pos in abiertas:
      act = pos["activo"]
      df_act = mapas.get(act)
      if df_act is None or ts not in df_act.index:
        restantes.append(pos)
        continue

      fila = df_act.loc[ts]
      if isinstance(fila, pd.DataFrame):
        fila = fila.iloc[-1]
      p_act = float(fila["precio"])
      p_ent = float(pos["precio_entrada"])
      if p_ent <= 0 or np.isnan(p_act):
        restantes.append(pos)
        continue

      pos["velas"] = int(pos.get("velas", 0)) + 1
      var_rel = (p_act - p_ent) / p_ent
      if pos["lado"] == "VENTA":
        var_rel = -var_rel

      pnl_bruto = BASE_MXN * float(pos["tamano_norm"]) * var_rel
      # Ida y vuelta aproximada
      costo_mxn = (
          BASE_MXN * float(pos["tamano_norm"]) * ((2.0 * COMISION_PCT) / 100.0)
      )
      pnl_neto = round(pnl_bruto - costo_mxn, 2)

      if pnl_neto >= TAKE_PROFIT_MXN or pnl_neto <= STOP_LOSS_MXN:
        motivo = (
            "TAKE_PROFIT_AUTO"
            if pnl_neto >= TAKE_PROFIT_MXN
            else "STOP_LOSS_AUTO"
        )
        if pnl_neto < 0:
          cooldowns[act] = ts + pd.Timedelta(minutes=COOLDOWN_MIN_TRAS_PERDIDA)

        pnl_hoy = round(pnl_hoy + pnl_neto, 2)
        pnl_por_dia[dia_str] = pnl_hoy

        cierres.append({
            "fecha_hora": fecha_str,
            "activo": act,
            "carril": pos["carril"],
            "lado": pos["lado"],
            "velas_abierta": pos["velas"],
            "precio_entrada": round(p_ent, 4),
            "precio_salida": round(p_act, 4),
            "pnl_neto_mxn": pnl_neto,
            "motivo_salida": motivo,
        })
      else:
        restantes.append(pos)

    abiertas = restantes
    kill_activo = pnl_hoy <= PERDIDA_MAX_DIARIA_MXN

    # 2) Buscar nuevas señales si no está activo el kill switch y hay cupo
    if kill_activo or len(abiertas) >= MAX_ABIERTAS:
      continue

    for act in ACTIVOS:
      if len(abiertas) >= MAX_ABIERTAS:
        break
      if any(p["activo"] == act for p in abiertas):
        continue

      fin_cd = cooldowns.get(act)
      if fin_cd is not None and ts < fin_cd:
        continue

      df_act = mapas.get(act)
      if df_act is None or ts not in df_act.index:
        continue

      fila = df_act.loc[ts]
      if isinstance(fila, pd.DataFrame):
        fila = fila.iloc[-1]
      rsi_val = float(fila["rsi"])
      precio_val = float(fila["precio"])
      if np.isnan(rsi_val) or np.isnan(precio_val) or precio_val <= 0:
        continue

      lado = None
      if rsi_val <= UMBRAL_RSI_COMPRA:
        lado = "COMPRA"
      elif rsi_val >= UMBRAL_RSI_VENTA:
        lado = "VENTA"

      if lado:
        carril = (
            "RAPIDO"
            if (rsi_val <= 30.0 or rsi_val >= 70.0)
            else "ESTRUCTURAL"
        )
        abiertas.append({
            "activo": act,
            "lado": lado,
            "carril": carril,
            "precio_entrada": precio_val,
            "tamano_norm": 1.0,
            "velas": 0,
            "abierta_en": fecha_str,
        })

  df_res = pd.DataFrame(cierres)
  if not df_res.empty:
    df_res.to_csv(RUTA_BT_CSV, index=False)
    total_pnl = round(float(df_res["pnl_neto_mxn"].sum()), 2)
    n_trades = int(len(df_res))
    ganadores = int((df_res["pnl_neto_mxn"] > 0).sum())
    win_rate = round((ganadores / n_trades) * 100.0, 1)
    prom = round(float(df_res["pnl_neto_mxn"].mean()), 2)
    curva = df_res["pnl_neto_mxn"].cumsum()
    pico = curva.cummax()
    drawdown = curva - pico
    max_dd = round(float(drawdown.min()), 2)
  else:
    total_pnl = 0.0
    n_trades = 0
    win_rate = 0.0
    prom = 0.0
    max_dd = 0.0

  resumen = {
      "generado_en": datetime.now(ZONA_MX).strftime("%Y-%m-%d %H:%M:%S"),
      "modo": "BACKTEST_SIMULADO",
      "periodo": PERIODO_BT,
      "intervalo": INTERVALO_BT,
      "trades_cerrados": n_trades,
      "win_rate_pct": win_rate,
      "pnl_total_mxn": total_pnl,
      "pnl_promedio_mxn": prom,
      "max_drawdown_mxn": max_dd,
  }
  with open(RUTA_BT_RESUMEN, "w", encoding="utf-8") as f:
    json.dump(resumen, f, indent=2, ensure_ascii=False)

  print(
      f"[Backtest] Trades: {n_trades} | WinRate: {win_rate}% | "
      f"PnL: {total_pnl:+.2f} MXN | Prom: {prom:+.2f} MXN | MaxDD: {max_dd:+.2f} MXN"
  )


if __name__ == "__main__":
  ejecutar_backtest()
