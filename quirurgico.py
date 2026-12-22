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
    "precio_entrada",
    "precio_salida",
    "pnl_neto_mxn",
    "motivo_salida",
    "resumen_cierre",
]

BASE_MXN = 1000.0
TAKE_PROFIT_MXN = 50.0
STOP_LOSS_MXN = -35.0
MAX_ABIERTAS = 3

# Candados de seguridad en SIMULADO
PERDIDA_MAX_DIARIA_MXN = -105.0
COOLDOWN_MIN_TRAS_PERDIDA = 120


def cargar_diario():
  if os.path.exists(RUTA_DIARIO):
    try:
      df = pd.read_csv(RUTA_DIARIO)
      for c in COLUMNAS:
        if c not in df.columns:
          df[c] = None
      return df[COLUMNAS]
    except Exception as exc:
      print(f"[Quirúrgico] Aviso leyendo diario_ia_trades.csv: {exc}")
  return pd.DataFrame(columns=COLUMNAS)


def cargar_estado():
  base = {
      "abiertas": [],
      "factores_activo": {},
      "cooldowns": {},
      "kill_switch": {"activo": False, "fecha": None, "motivo": None},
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
        if not isinstance(base.get("cooldowns"), dict):
          base["cooldowns"] = {}
        if not isinstance(base.get("kill_switch"), dict):
          base["kill_switch"] = {"activo": False, "fecha": None, "motivo": None}
    except Exception as exc:
      print(f"[Quirúrgico] Aviso leyendo estado_bot.json: {exc}")
  return base


def parsear_hora_mx(texto_fecha):
  if not texto_fecha:
    return None
  try:
    dt = datetime.strptime(str(texto_fecha), "%Y-%m-%d %H:%M:%S")
    if dt.tzinfo is None:
      return ZONA_MX.localize(dt)
    return dt.astimezone(ZONA_MX)
  except Exception:
    return None


def pnl_cerrado_hoy(df_diario, fecha_hoy_str):
  if df_diario.empty or "pnl_neto_mxn" not in df_diario.columns:
    return 0.0
  df_tmp = df_diario.copy()
  df_tmp["pnl_num"] = pd.to_numeric(df_tmp["pnl_neto_mxn"], errors="coerce")
  df_tmp = df_tmp.dropna(subset=["pnl_num"])
  if "fecha_hora" in df_tmp.columns:
    df_tmp = df_tmp[
        df_tmp["fecha_hora"].astype(str).str.startswith(fecha_hoy_str)
    ]
  return round(float(df_tmp["pnl_num"].sum()), 2)


def en_cooldown(cooldowns, activo, ahora_dt):
  exp_dt = parsear_hora_mx(cooldowns.get(activo))
  if not exp_dt:
    return False
  return ahora_dt < exp_dt


def precio_actual(ticker):
  try:
    df = yf.download(
        ticker, period="5d", interval="1h", progress=False, auto_adjust=True
    )
    if df is None or df.empty or "Close" not in df:
      return None
    cierre = df["Close"]
    if hasattr(cierre, "columns"):
      cierre = cierre.iloc[:, 0]
    cierre = cierre.dropna()
    if not cierre.empty:
      val = float(cierre.iloc[-1])
      return val if val > 0 else None
  except Exception as exc:
    print(f"[Quirúrgico] Aviso precio {ticker}: {exc}")
  return None


if __name__ == "__main__":
  ahora_dt = datetime.now(ZONA_MX)
  ahora_str = ahora_dt.strftime("%Y-%m-%d %H:%M:%S")
  hoy_str = ahora_dt.strftime("%Y-%m-%d")

  estado = cargar_estado()
  df_diario = cargar_diario()
  cooldowns = dict(estado.get("cooldowns", {}))

  # Limpiar cooldowns vencidos
  for act_cd, exp_str in list(cooldowns.items()):
    exp_dt = parsear_hora_mx(exp_str)
    if exp_dt is None or ahora_dt >= exp_dt:
      del cooldowns[act_cd]

  radar = {"candidatos": [], "vix_ref": 18.0, "motivo": "DIRECTO"}
  if os.path.exists(RUTA_RADAR):
    try:
      with open(RUTA_RADAR, "r", encoding="utf-8") as f:
        data_radar = json.load(f)
      if isinstance(data_radar, dict):
        radar.update(data_radar)
    except Exception as exc:
      print(f"[Quirúrgico] Aviso leyendo handoff_radar_ia.json: {exc}")

  vix_ref = radar.get("vix_ref", 18.0)
  motivo = radar.get("motivo", "DIRECTO")

  # 1) Revisar SL y TP automáticos en posiciones abiertas
  restantes = []
  nuevos_cierres = []
  for pos in estado.get("abiertas", []):
    if not isinstance(pos, dict) or not pos.get("activo"):
      continue
    p_act = precio_actual(pos["activo"])
    p_ent = pos.get("precio_entrada")
    tam_pos = float(pos.get("tamano_norm", 1.0) or 1.0)

    if p_act is not None and p_ent and float(p_ent) > 0:
      ref_prev = parsear_hora_mx(
          pos.get("actualizado_en") or pos.get("abierta_en")
      )
      delta_min = (
          max(0, int((ahora_dt - ref_prev).total_seconds() // 60))
          if ref_prev
          else 5
      )
      pos["duracion_min"] = int(pos.get("duracion_min", 0) or 0) + delta_min
      pos["precio_actual"] = round(float(p_act), 4)
      pos["vix_ref"] = vix_ref
      pos["actualizado_en"] = ahora_str

      var_rel = (float(p_act) - float(p_ent)) / float(p_ent)
      if str(pos.get("lado", "")).upper() == "VENTA":
        var_rel = -var_rel
      pnl = round(BASE_MXN * tam_pos * var_rel, 2)
      pos["pnl_flotante"] = pnl

      if pnl >= TAKE_PROFIT_MXN or pnl <= STOP_LOSS_MXN:
        salida = (
            "TAKE_PROFIT_AUTO" if pnl >= TAKE_PROFIT_MXN else "STOP_LOSS_AUTO"
        )
        if pnl < 0:
          fin_cd = ahora_dt + pd.Timedelta(minutes=COOLDOWN_MIN_TRAS_PERDIDA)
          cooldowns[pos["activo"]] = fin_cd.strftime("%Y-%m-%d %H:%M:%S")

        resumen = (
            f"{pos['activo']} {pos.get('lado', '')} ({pos.get('carril', '')}): "
            f"entrada {p_ent} -> salida {round(float(p_act), 4)} | "
            f"PnL {pnl:+.2f} MXN | disparo {motivo}"
        )
        nuevos_cierres.append({
            "fecha_hora": ahora_str,
            "tipo": "SIMULADO",
            "activo": pos["activo"],
            "carril": pos.get("carril", "ESTRUCTURAL"),
            "regimen": pos.get("regimen", "TENDENCIA"),
            "vix_ref": vix_ref,
            "lado": pos.get("lado", ""),
            "duracion_min": pos["duracion_min"],
            "tamano_norm": tam_pos,
            "precio_entrada": p_ent,
            "precio_salida": round(float(p_act), 4),
            "pnl_neto_mxn": pnl,
            "motivo_salida": f"{salida}_{motivo}",
            "resumen_cierre": resumen,
        })
        continue

    restantes.append(pos)

  if nuevos_cierres:
    df_diario = pd.concat(
        [df_diario, pd.DataFrame(nuevos_cierres, columns=COLUMNAS)],
        ignore_index=True,
    )

  estado["abiertas"] = restantes
  estado["cooldowns"] = cooldowns
  estado["ultima_actualizacion"] = ahora_str
  estado["vix_ref"] = vix_ref

  # 2) Evaluar Kill Switch por pérdida diaria acumulada
  pnl_hoy = pnl_cerrado_hoy(df_diario, hoy_str)
  kill_activo = pnl_hoy <= PERDIDA_MAX_DIARIA_MXN
  estado["kill_switch"] = {
      "activo": kill_activo,
      "fecha": hoy_str,
      "pnl_hoy_mxn": pnl_hoy,
      "limite_diario_mxn": PERDIDA_MAX_DIARIA_MXN,
      "motivo": (
          f"Pérdida diaria {pnl_hoy:+.2f} MXN alcanzó el tope"
          f" {PERDIDA_MAX_DIARIA_MXN:.2f} MXN"
          if kill_activo
          else None
      ),
  }

  # 3) Armar plan quirúrgico y abrir hasta MAX_ABIERTAS (respetando cooldown y kill switch)
  plan = []
  factores = estado.get("factores_activo", {})
  candidatos = radar.get("candidatos", [])
  if not isinstance(candidatos, list):
    candidatos = []

  for c in candidatos:
    if not isinstance(c, dict):
      continue
    act = str(c.get("activo", "")).strip()
    lado = str(c.get("lado", "")).strip()
    if not act or not lado:
      continue
    precio_ref = c.get("precio")
    rsi_val = float(c.get("rsi", 50.0) or 50.0)
    carril = "RAPIDO" if (rsi_val <= 30 or rsi_val >= 70) else "ESTRUCTURAL"
    tam = round(1.0 * float(factores.get(act, 1.0) or 1.0), 2)

    bloqueado_cd = en_cooldown(cooldowns, act, ahora_dt)
    try:
      precio_num = float(precio_ref) if precio_ref is not None else None
    except Exception:
      precio_num = None
    precio_valido = precio_num is not None and precio_num > 0
    luz_verde = (not kill_activo) and (not bloqueado_cd) and precio_valido
    motivo_bloqueo = (
        "KILL_SWITCH_DIARIO"
        if kill_activo
        else (
            "COOLDOWN_PERDIDA"
            if bloqueado_cd
            else ("PRECIO_INVALIDO" if not precio_valido else None)
        )
    )

    plan.append({
        "activo": act,
        "lado": lado,
        "carril": carril,
        "tamano_norm": tam,
        "precio_ref": precio_num,
        "luz_verde": luz_verde,
        "bloqueo": motivo_bloqueo,
    })

    if (
        luz_verde
        and len(estado["abiertas"]) < MAX_ABIERTAS
        and not any(p.get("activo") == act for p in estado["abiertas"])
    ):
      estado["abiertas"].append({
          "activo": act,
          "lado": lado,
          "carril": carril,
          "precio_entrada": precio_num,
          "precio_actual": precio_num,
          "tamano_norm": tam,
          "duracion_min": 0,
          "pnl_flotante": 0.0,
          "vix_ref": vix_ref,
          "abierta_en": ahora_str,
          "actualizado_en": ahora_str,
      })

  with open(RUTA_QUIRURGICO, "w", encoding="utf-8") as f:
    json.dump(
        {
            "fecha_hora": ahora_str,
            "motivo": motivo,
            "kill_switch": estado["kill_switch"],
            "plan": plan,
        },
        f,
        indent=2,
        ensure_ascii=False,
    )

  df_diario.to_csv(RUTA_DIARIO, index=False)
  with open(RUTA_ESTADO, "w", encoding="utf-8") as f:
    json.dump(estado, f, indent=2, ensure_ascii=False)
  print(
      f"[Quirúrgico] Plan: {len(plan)} | Abiertas: {len(estado['abiertas'])} |"
      f" KillSwitch: {kill_activo} | Filas en diario: {len(df_diario)}"
  )
