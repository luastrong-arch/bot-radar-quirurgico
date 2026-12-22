from datetime import datetime, timezone
import json
import os
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request

BASE_DIR = Path(__file__).resolve().parent
DATOS_DIR = BASE_DIR / "datos_bot"
DISPARO_PATH = DATOS_DIR / "disparo_actual.json"
SENAL_CUANT_PATH = DATOS_DIR / "senal_cuantitativa.json"
ESTADO_ENVIO_PATH = DATOS_DIR / "ultimo_disparo_alpaca.json"
POSICIONES_PATH = DATOS_DIR / "posiciones_alpaca.json"

CANDIDATOS_SENAL = [
    SENAL_CUANT_PATH,
    DATOS_DIR / "plan_quirurgico_ia.json",
    DATOS_DIR / "handoff_radar_ia.json",
    DATOS_DIR / "reporte_analista.json",
]

PAPER_BASE_URL = "https://paper-api.alpaca.markets"
ORDERS_URL = f"{PAPER_BASE_URL}/v2/orders"
POSITIONS_URL = f"{PAPER_BASE_URL}/v2/positions"


def leer_json(ruta: Path, defecto=None):
    if not ruta.exists():
        return defecto
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except Exception:
        return defecto


def guardar_json(ruta: Path, data):
    DATOS_DIR.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def peticion_alpaca(method: str, url: str, api_key: str, api_secret: str, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "APCA-API-KEY-ID": api_key,
            "APCA-API-SECRET-KEY": api_secret,
            "Content-Type": "application/json",
        },
        method=method,
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read().decode("utf-8", errors="replace").strip()
        return json.loads(raw) if raw else {}


def normalizar_simbolo_alpaca(simbolo: str) -> str:
    limpio = simbolo.strip().upper()
    if "-" in limpio and "/" not in limpio:
        base, quote = limpio.split("-", 1)
        if quote in ("USD", "USDT", "USDC", "EUR", "BTC"):
            return f"{base}/{quote}"
    return limpio


def es_simbolo_cripto(simbolo_alpaca: str) -> bool:
    s = simbolo_alpaca.upper()
    return "/" in s or (s.endswith(("USD", "USDT", "USDC")) and len(s) > 5)


def es_fin_de_semana_utc() -> bool:
    return datetime.now(timezone.utc).weekday() >= 5


def a_float(valor):
    if valor is None or isinstance(valor, bool):
        return None
    try:
        if isinstance(valor, str):
            return float(valor.replace("%", "").strip())
        return float(valor)
    except Exception:
        return None


def extraer_senal(data):
    if isinstance(data, dict):
        simbolo = data.get("simbolo") or data.get("symbol") or data.get("activo") or data.get("par")
        lado = data.get("lado") or data.get("side") or data.get("accion") or data.get("direccion")
        if simbolo and lado:
            lado_limpio = str(lado).strip().lower()
            if lado_limpio in ("buy", "compra", "long"):
                return str(simbolo).strip(), "buy"
            if lado_limpio in ("sell", "venta", "short"):
                return str(simbolo).strip(), "sell"
        for valor in data.values():
            res = extraer_senal(valor)
            if res:
                return res
    elif isinstance(data, list):
        for item in data:
            res = extraer_senal(item)
            if res:
                return res
    return None


def cargar_senal_cuantitativa(confianza_min: float, ultima_fecha_hora: str):
    data = leer_json(SENAL_CUANT_PATH)
    if not isinstance(data, dict):
        return None, None
    if not bool(data.get("activar", False)):
        return None, "senal_cuantitativa.json inactiva"

    fecha_hora = str(data.get("fecha_hora", "")).strip()
    if fecha_hora and fecha_hora == ultima_fecha_hora:
        return None, f"senal_cuantitativa.json duplicada ({fecha_hora})"

    confianza = a_float(data.get("confianza"))
    if confianza is not None and confianza < confianza_min:
        return None, f"confianza {confianza} < umbral {confianza_min}"

    extraida = extraer_senal(data)
    if not extraida:
        return None, "senal_cuantitativa.json sin simbolo/lado valido"

    simbolo, side = extraida
    simbolo_alpaca = normalizar_simbolo_alpaca(simbolo)
    mercado = str(data.get("mercado", "")).strip().lower()
    if mercado != "crypto" and not es_simbolo_cripto(simbolo_alpaca) and es_fin_de_semana_utc():
        return None, f"bloqueo fin de semana para {simbolo_alpaca}"

    riesgo = data.get("riesgo_sugerido") if isinstance(data.get("riesgo_sugerido"), dict) else {}
    indicadores = buscar_indicadores(data)
    for clave_origen, clave_dest in (("tp_pct", "tp_pct_sugerido"), ("sl_pct", "sl_pct_sugerido")):
        val = a_float(riesgo.get(clave_origen))
        if val is not None:
            indicadores[clave_dest] = val

    monto_sugerido = a_float(riesgo.get("monto_usd_max"))
    return {
        "simbolo": simbolo,
        "side": side,
        "fecha_hora": fecha_hora,
        "archivo": SENAL_CUANT_PATH.name,
        "indicadores": indicadores,
        "monto_sugerido": monto_sugerido,
    }, None


def buscar_indicadores(data, hallazgos=None):
    if hallazgos is None:
        hallazgos = {}
    claves = {
        "rsi": ("rsi", "rsi_14", "rsi14", "indicador_rsi"),
        "macd": ("macd", "macd_hist", "macd_histograma", "histograma_macd", "senal_macd"),
        "vol": ("volatilidad", "volatilidad_pct", "atr", "atr_pct", "atr_14"),
        "fibo": ("fib_ext", "extension_fibo", "fibo_ext", "fibonacci", "fibo_objetivo", "fibo_target"),
        "precio": ("precio", "precio_entrada", "entrada", "entry", "price", "last_price"),
    }
    if isinstance(data, dict):
        for k, v in data.items():
            k_low = str(k).strip().lower()
            num = a_float(v)
            if num is not None:
                for destino, alias in claves.items():
                    if k_low in alias and destino not in hallazgos:
                        hallazgos[destino] = num
            if isinstance(v, (dict, list)):
                buscar_indicadores(v, hallazgos)
    elif isinstance(data, list):
        for item in data:
            buscar_indicadores(item, hallazgos)
    return hallazgos


def clamp(val: float, minimo: float, maximo: float) -> float:
    return max(minimo, min(maximo, val))


def calcular_tp_sl_dinamico(side: str, precio_ref: float, indicadores: dict):
    rsi = indicadores.get("rsi")
    macd = indicadores.get("macd")
    vol = indicadores.get("vol")
    fibo = indicadores.get("fibo")

    tp_base = 6.0
    tp_min, tp_max = 2.0, 20.0
    sl_base = 3.0
    sl_min, sl_max = 2.0, 8.0
    ratio_minimo_rr = 1.5

    vol_pct = None
    if vol is not None:
        vol_pct = vol * 100.0 if 0 < vol < 1.0 else vol

    sl_pct = sl_base
    if vol_pct is not None:
        sl_pct = vol_pct * 1.35
    sl_pct = round(clamp(sl_pct, sl_min, sl_max), 2)

    tp_pct = tp_base
    if vol_pct is not None:
        tp_pct += clamp((vol_pct - 2.0) * 0.8, -2.0, 5.0)
    if macd is not None:
        tp_pct += 2.0 if (side == "buy" and macd > 0) or (side == "sell" and macd < 0) else -1.5
    if rsi is not None:
        if side == "buy":
            tp_pct += 3.0 if rsi < 35 else (-2.5 if rsi > 70 else 0.0)
        else:
            tp_pct += 3.0 if rsi > 65 else (-2.5 if rsi < 30 else 0.0)
    if fibo is not None:
        if fibo >= 2.0:
            tp_pct += 3.0
        elif fibo >= 1.618:
            tp_pct += 2.0
        elif 2.0 <= fibo <= 20.0:
            tp_pct = (tp_pct + fibo) / 2.0

    tp_pct = max(tp_pct, round(sl_pct * ratio_minimo_rr, 2))
    tp_pct = round(clamp(tp_pct, tp_min, tp_max), 2)

    if side == "buy":
        tp_precio = round(precio_ref * (1.0 + tp_pct / 100.0), 6)
        sl_precio = round(precio_ref * (1.0 - sl_pct / 100.0), 6)
    else:
        tp_precio = round(precio_ref * (1.0 - tp_pct / 100.0), 6)
        sl_precio = round(precio_ref * (1.0 + sl_pct / 100.0), 6)

    return tp_pct, sl_pct, tp_precio, sl_precio


def revisar_y_cerrar_posiciones(api_key: str, api_secret: str, operar_demo: bool):
    posiciones_meta = leer_json(POSICIONES_PATH, {})
    if not isinstance(posiciones_meta, dict) or not posiciones_meta:
        return
    try:
        abiertas = peticion_alpaca("GET", POSITIONS_URL, api_key, api_secret)
    except Exception as e:
        print(f"[SalidaAlpaca] Error al consultar posiciones: {e}")
        return
    if not isinstance(abiertas, list):
        return

    mapa_abiertas = {str(p.get("symbol", "")).upper(): p for p in abiertas if isinstance(p, dict)}
    actualizado = False

    for simbolo_key, meta in list(posiciones_meta.items()):
        if not isinstance(meta, dict) or meta.get("estado") != "abierta":
            continue
        simbolo_alpaca = str(meta.get("simbolo_alpaca") or simbolo_key).upper()
        pos = mapa_abiertas.get(simbolo_alpaca) or mapa_abiertas.get(simbolo_alpaca.replace("/", ""))
        if not pos:
            meta["estado"] = "cerrada_externa"
            actualizado = True
            continue

        precio_actual = a_float(pos.get("current_price"))
        if precio_actual is None or precio_actual <= 0:
            continue

        lado = str(meta.get("side", "buy")).lower()
        tp_precio = a_float(meta.get("tp_precio"))
        sl_precio = a_float(meta.get("sl_precio"))

        motivo = None
        if lado == "buy":
            if tp_precio is not None and precio_actual >= tp_precio:
                motivo = f"TP_ALCANZADO ({precio_actual} >= {tp_precio})"
            elif sl_precio is not None and precio_actual <= sl_precio:
                motivo = f"SL_ALCANZADO ({precio_actual} <= {sl_precio})"
        else:
            if tp_precio is not None and precio_actual <= tp_precio:
                motivo = f"TP_ALCANZADO ({precio_actual} <= {tp_precio})"
            elif sl_precio is not None and precio_actual >= sl_precio:
                motivo = f"SL_ALCANZADO ({precio_actual} >= {sl_precio})"

        if not motivo or not operar_demo:
            continue

        simbolo_url = urllib.parse.quote(simbolo_alpaca, safe="")
        try:
            peticion_alpaca("DELETE", f"{POSITIONS_URL}/{simbolo_url}", api_key, api_secret)
            meta["estado"] = "cerrada"
            meta["motivo_cierre"] = motivo
            meta["precio_cierre"] = precio_actual
            actualizado = True
            print(f"[SalidaAlpaca] Cerrada {simbolo_alpaca} por {motivo}")
        except Exception as e:
            print(f"[SalidaAlpaca] Error cerrando {simbolo_alpaca}: {e}")

    if actualizado:
        guardar_json(POSICIONES_PATH, posiciones_meta)


def main():
    operar_demo = os.getenv("OPERAR_SENALES_DEMO", "false").strip().lower() == "true"
    monto_usd_env = os.getenv("MONTO_PRUEBA_USD", "10").strip()
    confianza_min = a_float(os.getenv("CONFIANZA_MIN_CUANTITATIVA", "0.55")) or 0.55
    api_key = os.getenv("ALPACA_API_KEY", "").strip()
    api_secret = os.getenv("ALPACA_API_SECRET", "").strip()

    if not api_key or not api_secret:
        print("[SenalAlpaca] Faltan ALPACA_API_KEY o ALPACA_API_SECRET.")
        raise SystemExit(1)

    revisar_y_cerrar_posiciones(api_key, api_secret, operar_demo)

    if not operar_demo:
        print("[SenalAlpaca] Modo seguro activo. Sin apertura.")
        return

    estado_previo = leer_json(ESTADO_ENVIO_PATH, {}) or {}
    ultima_fecha_hora = str(estado_previo.get("ultima_fecha_hora", "")).strip()

    senal_cuant, motivo_cuant = cargar_senal_cuantitativa(confianza_min, ultima_fecha_hora)
    if motivo_cuant:
        print(f"[SenalCuant] Omitida: {motivo_cuant}")

    fecha_hora = ""
    senal = None
    archivo_usado = None
    indicadores = {}
    monto_usd = monto_usd_env

    if senal_cuant:
        fecha_hora = senal_cuant["fecha_hora"]
        senal = (senal_cuant["simbolo"], senal_cuant["side"])
        archivo_usado = senal_cuant["archivo"]
        indicadores = senal_cuant["indicadores"]
        if senal_cuant["monto_sugerido"] is not None:
            monto_usd = str(min(a_float(monto_usd_env) or 10.0, senal_cuant["monto_sugerido"]))
    else:
        disparo = leer_json(DISPARO_PATH)
        if not isinstance(disparo, dict) or not bool(disparo.get("activar", False)):
            print("[SenalAlpaca] Sin disparo activo. Sin apertura.")
            return

        fecha_hora = str(disparo.get("fecha_hora", "")).strip()
        if fecha_hora and fecha_hora == ultima_fecha_hora:
            print(f"[SenalAlpaca] Disparo {fecha_hora} ya procesado.")
            return

        for ruta in CANDIDATOS_SENAL[1:]:
            contenido = leer_json(ruta)
            if contenido is None:
                continue
            encontrada = extraer_senal(contenido)
            if encontrada:
                senal = encontrada
                archivo_usado = ruta.name
                indicadores = buscar_indicadores(contenido)
                break

    if not senal:
        print("[SenalAlpaca] Disparo activo, pero no se encontro simbolo/direccion en los JSON de senal.")
        return

    simbolo, side = senal
    simbolo_alpaca = normalizar_simbolo_alpaca(simbolo)
    es_cripto = es_simbolo_cripto(simbolo_alpaca)
    if not es_cripto and es_fin_de_semana_utc():
        print(f"[SenalAlpaca] Bloqueado en fin de semana para accion/ETF: {simbolo_alpaca}")
        return

    payload = {
        "symbol": simbolo_alpaca,
        "notional": monto_usd,
        "side": side,
        "type": "market",
        "time_in_force": "gtc" if es_cripto else "day",
    }

    try:
        cuerpo = peticion_alpaca("POST", ORDERS_URL, api_key, api_secret, payload)
        precio_entrada = a_float(cuerpo.get("filled_avg_price")) or indicadores.get("precio") or 0.0
        tp_pct, sl_pct, tp_precio, sl_precio = calcular_tp_sl_dinamico(
            side, precio_entrada if precio_entrada > 0 else 1.0, indicadores
        )
        print(
            f"[SenalAlpaca] Orden enviada en PAPER TRADING desde {archivo_usado}: "
            f"{side.upper()} ${monto_usd} en {simbolo_alpaca} | TP={tp_pct}% | SL={sl_pct}%"
        )
        guardar_json(
            ESTADO_ENVIO_PATH,
            {
                "ultima_fecha_hora": fecha_hora or ultima_fecha_hora,
                "simbolo": simbolo_alpaca,
                "side": side,
                "tp_pct": tp_pct,
                "sl_pct": sl_pct,
                "fuente": archivo_usado,
            },
        )
        posiciones_meta = leer_json(POSICIONES_PATH, {})
        if not isinstance(posiciones_meta, dict):
            posiciones_meta = {}
        if precio_entrada > 0:
            posiciones_meta[simbolo_alpaca] = {
                "simbolo_alpaca": simbolo_alpaca,
                "side": side,
                "estado": "abierta",
                "fecha_hora": fecha_hora,
                "precio_entrada": precio_entrada,
                "tp_pct": tp_pct,
                "sl_pct": sl_pct,
                "tp_precio": tp_precio,
                "sl_precio": sl_precio,
                "indicadores": indicadores,
                "fuente": archivo_usado,
            }
            guardar_json(POSICIONES_PATH, posiciones_meta)
    except urllib.error.HTTPError as e:
        print(f"[SenalAlpaca] Error HTTP {e.code}: {e.read().decode('utf-8', errors='replace')}")
        raise SystemExit(1)
    except Exception as e:
        print(f"[SenalAlpaca] Error de conexion: {e}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
