import json
import os
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request

BASE_DIR = Path(__file__).resolve().parent
DATOS_DIR = BASE_DIR / "datos_bot"
DISPARO_PATH = DATOS_DIR / "disparo_actual.json"
ESTADO_ENVIO_PATH = DATOS_DIR / "ultimo_disparo_alpaca.json"
POSICIONES_PATH = DATOS_DIR / "posiciones_alpaca.json"

CANDIDATOS_SENAL = [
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


def a_float(valor):
    if valor is None or isinstance(valor, bool):
        return None
    try:
        if isinstance(valor, str):
            limpio = valor.replace("%", "").strip()
            return float(limpio)
        return float(valor)
    except Exception:
        return None


def extraer_senal(data):
    """Busca de forma flexible un simbolo y una direccion (buy/sell) en el JSON."""
    if isinstance(data, dict):
        simbolo = (
            data.get("simbolo")
            or data.get("symbol")
            or data.get("activo")
            or data.get("par")
        )
        lado = (
            data.get("lado")
            or data.get("side")
            or data.get("accion")
            or data.get("direccion")
        )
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


def buscar_indicadores(data, hallazgos=None):
    """Recolecta indicadores utiles (RSI, MACD, volatilidad/ATR, Fibonacci) si existen."""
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
    """Calcula TP (2% a 20%) y SL dinamico con volatilidad, MACD, RSI y Fibonacci."""
    rsi = indicadores.get("rsi")
    macd = indicadores.get("macd")
    vol = indicadores.get("vol")
    fibo = indicadores.get("fibo")

    # Base moderada y ajustes acotados
    tp_pct = 6.0

    # 1. Volatilidad / ATR (si viene en % o escala pequena)
    if vol is not None:
        vol_pct = vol * 100.0 if 0 < vol < 1.0 else vol
        tp_pct += clamp((vol_pct - 2.0) * 0.8, -2.0, 5.0)

    # 2. MACD (momentum a favor de la direccion)
    if macd is not None:
        if side == "buy":
            tp_pct += 2.0 if macd > 0 else -1.5
        else:
            tp_pct += 2.0 if macd < 0 else -1.5

    # 3. RSI (espacio para recorrer antes de extremos)
    if rsi is not None:
        if side == "buy":
            if rsi < 35:
                tp_pct += 3.0
            elif rsi > 70:
                tp_pct -= 2.5
        else:
            if rsi > 65:
                tp_pct += 3.0
            elif rsi < 30:
                tp_pct -= 2.5

    # 4. Extension Fibonacci (si viene como porcentaje o ratio > 1)
    if fibo is not None:
        if fibo >= 2.0:
            tp_pct += 3.0
        elif fibo >= 1.618:
            tp_pct += 2.0
        elif 2.0 <= fibo <= 20.0:
            tp_pct = (tp_pct + fibo) / 2.0

    tp_pct = round(clamp(tp_pct, 2.0, 20.0), 2)

    # Stop Loss dinamico (entre 1.5% y 8.0%)
    sl_pct = 3.0
    if vol is not None:
        vol_pct = vol * 100.0 if 0 < vol < 1.0 else vol
        sl_pct = clamp(vol_pct * 1.2, 1.5, 8.0)
    sl_pct = round(sl_pct, 2)

    if side == "buy":
        tp_precio = round(precio_ref * (1.0 + tp_pct / 100.0), 6)
        sl_precio = round(precio_ref * (1.0 - sl_pct / 100.0), 6)
    else:
        tp_precio = round(precio_ref * (1.0 - tp_pct / 100.0), 6)
        sl_precio = round(precio_ref * (1.0 + sl_pct / 100.0), 6)

    return tp_pct, sl_pct, tp_precio, sl_precio


def revisar_y_cerrar_posiciones(api_key: str, api_secret: str, operar_demo: bool):
    """Revisa posiciones abiertas en Alpaca y cierra si tocan TP o SL guardados."""
    posiciones_meta = leer_json(POSICIONES_PATH, {})
    if not isinstance(posiciones_meta, dict) or not posiciones_meta:
        return

    try:
        abiertas = peticion_alpaca("GET", POSITIONS_URL, api_key, api_secret)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return
        print(f"[SalidaAlpaca] Error HTTP {e.code} al leer posiciones: {e.read().decode('utf-8', errors='replace')}")
        return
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
        # Alpaca suele devolver BTCUSD sin barra en /v2/positions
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

        motivo_cierre = None
        if lado == "buy":
            if tp_precio is not None and precio_actual >= tp_precio:
                motivo_cierre = f"TP_ALCANZADO ({precio_actual} >= {tp_precio})"
            elif sl_precio is not None and precio_actual <= sl_precio:
                motivo_cierre = f"SL_ALCANZADO ({precio_actual} <= {sl_precio})"
        else:
            if tp_precio is not None and precio_actual <= tp_precio:
                motivo_cierre = f"TP_ALCANZADO ({precio_actual} <= {tp_precio})"
            elif sl_precio is not None and precio_actual >= sl_precio:
                motivo_cierre = f"SL_ALCANZADO ({precio_actual} >= {sl_precio})"

        if not motivo_cierre:
            continue

        if not operar_demo:
            print(f"[SalidaAlpaca] {motivo_cierre} en {simbolo_alpaca}, pero OPERAR_SENALES_DEMO no es 'true'.")
            continue

        simbolo_url = urllib.parse.quote(simbolo_alpaca, safe="")
        try:
            peticion_alpaca("DELETE", f"{POSITIONS_URL}/{simbolo_url}", api_key, api_secret)
            meta["estado"] = "cerrada"
            meta["motivo_cierre"] = motivo_cierre
            meta["precio_cierre"] = precio_actual
            actualizado = True
            print(f"[SalidaAlpaca] Cerrada {simbolo_alpaca} por {motivo_cierre}")
        except urllib.error.HTTPError as e:
            detalle = e.read().decode("utf-8", errors="replace")
            print(f"[SalidaAlpaca] Error HTTP {e.code} cerrando {simbolo_alpaca}: {detalle}")
        except Exception as e:
            print(f"[SalidaAlpaca] Error de conexion cerrando {simbolo_alpaca}: {e}")

    if actualizado:
        guardar_json(POSICIONES_PATH, posiciones_meta)


def main():
    operar_demo = os.getenv("OPERAR_SENALES_DEMO", "false").strip().lower() == "true"
    monto_usd = os.getenv("MONTO_PRUEBA_USD", "10").strip()
    api_key = os.getenv("ALPACA_API_KEY", "").strip()
    api_secret = os.getenv("ALPACA_API_SECRET", "").strip()

    if not api_key or not api_secret:
        print("[SenalAlpaca] Faltan ALPACA_API_KEY o ALPACA_API_SECRET.")
        raise SystemExit(1)

    # 1. Siempre revisar primero si alguna posicion abierta llego a TP o SL
    revisar_y_cerrar_posiciones(api_key, api_secret, operar_demo)

    # 2. Leer disparo y senal para posibles aperturas
    disparo = leer_json(DISPARO_PATH)
    if not isinstance(disparo, dict):
        print("[SenalAlpaca] No se encontro disparo_actual.json valido. Sin apertura.")
        return

    activar = bool(disparo.get("activar", False))
    fecha_hora = str(disparo.get("fecha_hora", "")).strip()

    if not activar:
        print("[SenalAlpaca] disparo_actual.json tiene activar=false. Sin apertura.")
        return

    if not operar_demo:
        print("[SenalAlpaca] Modo seguro activo (OPERAR_SENALES_DEMO no es 'true'). Sin apertura.")
        return

    estado_previo = leer_json(ESTADO_ENVIO_PATH, {}) or {}
    if fecha_hora and estado_previo.get("ultima_fecha_hora") == fecha_hora:
        print(f"[SenalAlpaca] Disparo {fecha_hora} ya fue procesado antes. Sin orden repetida.")
        return

    senal = None
    archivo_usado = None
    indicadores = {}
    for ruta in CANDIDATOS_SENAL:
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
        print("[SenalAlpaca] Disparo activo, pero no se encontro simbolo/direccion en
