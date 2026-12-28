from datetime import datetime, timedelta, timezone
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
DATA_BASE_URL = "https://data.alpaca.markets"
ORDERS_URL = f"{PAPER_BASE_URL}/v2/orders"
POSITIONS_URL = f"{PAPER_BASE_URL}/v2/positions"

WATCHLIST_DEFAULT = "BTC/USD,ETH/USD,SOL/USD,AVAX/USD,LINK/USD,DOGE/USD,SPY,QQQ,NVDA,AMD"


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


def _clave_simbolo(simbolo: str) -> str:
    return normalizar_simbolo_alpaca(simbolo).replace("/", "").upper()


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


def parsear_iso_utc(texto: str):
    if not texto:
        return None
    try:
        limpio = texto.replace("Z", "+00:00")
        dt = datetime.fromisoformat(limpio)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def simbolo_ya_abierto(simbolo_alpaca: str, abiertas: list) -> bool:
    objetivo = _clave_simbolo(simbolo_alpaca)
    for p in abiertas:
        if isinstance(p, dict) and _clave_simbolo(str(p.get("symbol", ""))) == objetivo:
            return True
    return False


def en_cooldown_cierre(simbolo_alpaca: str, estado_previo: dict, cooldown_min: int) -> bool:
    cierres = estado_previo.get("cierres_recientes")
    if not isinstance(cierres, dict):
        return False
    ts_txt = cierres.get(_clave_simbolo(simbolo_alpaca))
    dt = parsear_iso_utc(str(ts_txt or ""))
    if not dt:
        return False
    return (datetime.now(timezone.utc) - dt).total_seconds() < cooldown_min * 60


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


def obtener_posiciones_alpaca(api_key: str, api_secret: str):
    try:
        abiertas = peticion_alpaca("GET", POSITIONS_URL, api_key, api_secret)
        return abiertas if isinstance(abiertas, list) else []
    except Exception as e:
        print(f"[Alpaca] Error consultando posiciones: {e}")
        return []


def limpiar_ordenes_limit_vencidas(api_key: str, api_secret: str, operar_demo: bool, max_edad_min: int):
    """Cancela ordenes limit abiertas de dias UTC anteriores o que superen max_edad_min."""
    if not operar_demo:
        return
    try:
        ordenes = peticion_alpaca("GET", f"{ORDERS_URL}?status=open&limit=200", api_key, api_secret)
    except Exception as e:
        print(f"[LimpiezaLimit] Error consultando ordenes abiertas: {e}")
        return

    if not isinstance(ordenes, list) or not ordenes:
        return

    ahora_utc = datetime.now(timezone.utc)
    hoy_utc = ahora_utc.date()
    canceladas = 0

    for orden in ordenes:
        if not isinstance(orden, dict):
            continue
        tipo = str(orden.get("type", "")).lower()
        if tipo != "limit":
            continue

        order_id = str(orden.get("id", "")).strip()
        simbolo = str(orden.get("symbol", "")).strip()
        created_dt = parsear_iso_utc(str(orden.get("created_at", "")))

        motivo = None
        if created_dt is not None:
            edad_min = (ahora_utc - created_dt).total_seconds() / 60.0
            if created_dt.date() != hoy_utc:
                motivo = f"dia_anterior ({created_dt.date()} != {hoy_utc})"
            elif edad_min >= max_edad_min:
                motivo = f"edad_{int(edad_min)}m>={max_edad_min}m"

        if not motivo or not order_id:
            continue

        try:
            peticion_alpaca("DELETE", f"{ORDERS_URL}/{order_id}", api_key, api_secret)
            canceladas += 1
            print(f"[LimpiezaLimit] Cancelada {simbolo} ({order_id}) por {motivo}")
        except Exception as e:
            print(f"[LimpiezaLimit] Error cancelando {simbolo} ({order_id}): {e}")

    if canceladas:
        print(f"[LimpiezaLimit] Total canceladas al inicio de jornada/corrida: {canceladas}")


def revisar_y_cerrar_posiciones(api_key: str, api_secret: str, operar_demo: bool, abiertas: list):
    posiciones_meta = leer_json(POSICIONES_PATH, {})
    if not isinstance(posiciones_meta, dict) or not posiciones_meta:
        return
    mapa_abiertas = {_clave_simbolo(str(p.get("symbol", ""))): p for p in abiertas if isinstance(p, dict)}
    actualizado = False
    cierres_registrados = {}

    for simbolo_key, meta in list(posiciones_meta.items()):
        if not isinstance(meta, dict) or meta.get("estado") != "abierta":
            continue
        simbolo_alpaca = normalizar_simbolo_alpaca(str(meta.get("simbolo_alpaca") or simbolo_key))
        pos = mapa_abiertas.get(_clave_simbolo(simbolo_alpaca))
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
            cierres_registrados[_clave_simbolo(simbolo_alpaca)] = datetime.now(timezone.utc).isoformat()
            print(f"[SalidaAlpaca] Cerrada {simbolo_alpaca} por {motivo}")
        except Exception as e:
            print(f"[SalidaAlpaca] Error cerrando {simbolo_alpaca}: {e}")

    if actualizado:
        guardar_json(POSICIONES_PATH, posiciones_meta)

    if cierres_registrados:
        estado_envio = leer_json(ESTADO_ENVIO_PATH, {}) or {}
        if not isinstance(estado_envio, dict):
            estado_envio = {}
        cierres_prev = estado_envio.get("cierres_recientes")
        if not isinstance(cierres_prev, dict):
            cierres_prev = {}
        cierres_prev.update(cierres_registrados)
        estado_envio["cierres_recientes"] = cierres_prev
        guardar_json(ESTADO_ENVIO_PATH, estado_envio)


def escanear_watchlist_alpaca(api_key: str, api_secret: str, watchlist: list, max_senales: int):
    """Busca activos con variacion reciente en barras de 1h para proponer entradas en demo."""
    start_iso = (datetime.now(timezone.utc) - timedelta(hours=8)).strftime("%Y-%m-%dT%H:%M:%SZ")
    candidatos = []

    cripto_syms = [normalizar_simbolo_alpaca(s) for s in watchlist if es_simbolo_cripto(normalizar_simbolo_alpaca(s))]
    stock_syms = [] if es_fin_de_semana_utc() else [
        normalizar_simbolo_alpaca(s) for s in watchlist if not es_simbolo_cripto(normalizar_simbolo_alpaca(s))
    ]

    if cripto_syms:
        qs = urllib.parse.urlencode({"symbols": ",".join(cripto_syms), "timeframe": "1Hour", "start": start_iso, "limit": 200})
        try:
            data = peticion_alpaca("GET", f"{DATA_BASE_URL}/v1beta3/crypto/us/bars?{qs}", api_key, api_secret)
            bars_map = data.get("bars") if isinstance(data, dict) else {}
            for sym, bars in (bars_map or {}).items():
                if isinstance(bars, list) and len(bars) >= 2:
                    c0 = a_float(bars[0].get("c"))
                    c1 = a_float(bars[-1].get("c"))
                    if c0 and c1 and c0 > 0:
                        var_pct = ((c1 - c0) / c0) * 100.0
                        candidatos.append((abs(var_pct), sym, "buy", c1, {"volatilidad_pct": abs(var_pct), "precio": c1}))
        except Exception as e:
            print(f"[ScannerCripto] Aviso barras: {e}")

    if stock_syms:
        qs = urllib.parse.urlencode({"symbols": ",".join(stock_syms), "timeframe": "1Hour", "start": start_iso, "limit": 200})
        try:
            data = peticion_alpaca("GET", f"{DATA_BASE_URL}/v2/stocks/bars?{qs}", api_key, api_secret)
            bars_map = data.get("bars") if isinstance(data, dict) else {}
            for sym, bars in (bars_map or {}).items():
                if isinstance(bars, list) and len(bars) >= 2:
                    c0 = a_float(bars[0].get("c"))
                    c1 = a_float(bars[-1].get("c"))
                    if c0 and c1 and c0 > 0:
                        var_pct = ((c1 - c0) / c0) * 100.0
                        candidatos.append((abs(var_pct), sym, "buy", c1, {"volatilidad_pct": abs(var_pct), "precio": c1}))
        except Exception as e:
            print(f"[ScannerStocks] Aviso barras: {e}")

    candidatos.sort(key=lambda x: x[0], reverse=True)
    propuestas = []
    for _, sym, side, precio, ind in candidatos[:max_senales]:
        propuestas.append({"simbolo": sym, "side": side, "archivo": "scanner_watchlist", "indicadores": ind})
    return propuestas


def calcular_limit_price(side: str, precio_ref: float, descuento_pct: float) -> float:
    margen = clamp(descuento_pct, 0.1, 5.0) / 100.0
    if side == "buy":
        raw = precio_ref * (1.0 - margen)
    else:
        raw = precio_ref * (1.0 + margen)
    if raw >= 100:
        return round(raw, 2)
    if raw >= 1:
        return round(raw, 4)
    return round(raw, 6)


def formatear_qty(qty: float, es_cripto: bool) -> str:
    if es_cripto:
        return f"{max(qty, 0.0001):.4f}".rstrip("0").rstrip(".") or "0.0001"
    return f"{max(qty, 0.01):.2f}"


def enviar_orden_demo(
    api_key: str,
    api_secret: str,
    simbolo_alpaca: str,
    side: str,
    monto_usd: str,
    archivo_usado: str,
    fecha_hora: str,
    indicadores: dict,
    estado_previo: dict,
    ventana_min: int,
    modo_estres: bool,
    usar_limit: bool,
    descuento_limit_pct: float,
):
    ahora_utc = datetime.now(timezone.utc)
    clave_ventana = ahora_utc.strftime("%Y-%m-%d_%H") + f"_{ahora_utc.minute // max(1, ventana_min)}"
    firma = f"{simbolo_alpaca}:{side}:{clave_ventana}"
    historial_firmas = estado_previo.get("firmas_recientes")
    if not isinstance(historial_firmas, list):
        historial_firmas = []

    if not modo_estres and firma in historial_firmas:
        print(f"[SenalAlpaca] Omitida por ventana ({firma}).")
        return False

    es_cripto = es_simbolo_cripto(simbolo_alpaca)
    if not es_cripto and es_fin_de_semana_utc():
        print(f"[SenalAlpaca] Bloqueado en fin de semana para accion/ETF: {simbolo_alpaca}")
        return False

    monto_num = a_float(monto_usd) or 10.0
    precio_ref = a_float((indicadores or {}).get("precio"))
    tif = "gtc" if es_cripto else "day"

    if usar_limit and precio_ref and precio_ref > 0:
        limit_price = calcular_limit_price(side, precio_ref, descuento_limit_pct)
        qty_str = formatear_qty(monto_num / limit_price, es_cripto)
        payload = {
            "symbol": simbolo_alpaca,
            "qty": qty_str,
            "side": side,
            "type": "limit",
            "limit_price": str(limit_price),
            "time_in_force": tif,
        }
    else:
        payload = {
            "symbol": simbolo_alpaca,
            "notional": str(monto_num),
            "side": side,
            "type": "market",
            "time_in_force": tif,
        }

    try:
        cuerpo = peticion_alpaca("POST", ORDERS_URL, api_key, api_secret, payload)
        precio_entrada = a_float(cuerpo.get("filled_avg_price")) or a_float(payload.get("limit_price")) or precio_ref or 0.0
        tp_pct, sl_pct, tp_precio, sl_precio = calcular_tp_sl_dinamico(
            side, precio_entrada if precio_entrada > 0 else 1.0, indicadores
        )
        print(
            f"[SenalAlpaca] Orden {payload['type'].upper()} ({payload['time_in_force']}) enviada en PAPER TRADING "
            f"desde {archivo_usado}: {side.upper()} {simbolo_alpaca} | TP={tp_pct}% | SL={sl_pct}%"
        )

        historial_firmas = (historial_firmas + [firma])[-80:]
        estado_previo.update(
            {
                "ultima_fecha_hora": fecha_hora or clave_ventana,
                "simbolo": simbolo_alpaca,
                "side": side,
                "tp_pct": tp_pct,
                "sl_pct": sl_pct,
                "fuente": archivo_usado,
                "firmas_recientes": historial_firmas,
            }
        )
        guardar_json(ESTADO_ENVIO_PATH, estado_previo)

        posiciones_meta = leer_json(POSICIONES_PATH, {})
        if not isinstance(posiciones_meta, dict):
            posiciones_meta = {}
        if precio_entrada > 0 and str(cuerpo.get("status", "")).lower() == "filled":
            posiciones_meta[simbolo_alpaca] = {
                "simbolo_alpaca": simbolo_alpaca,
                "side": side,
                "estado": "abierta",
                "fecha_hora": fecha_hora or clave_ventana,
                "precio_entrada": precio_entrada,
                "tp_pct": tp_pct,
                "sl_pct": sl_pct,
                "tp_precio": tp_precio,
                "sl_precio": sl_precio,
                "indicadores": indicadores,
                "fuente": archivo_usado,
            }
            guardar_json(POSICIONES_PATH, posiciones_meta)
        return True
    except urllib.error.HTTPError as e:
        detalle = e.read().decode("utf-8", errors="replace")
        print(f"[SenalAlpaca] Error HTTP {e.code} en {simbolo_alpaca}: {detalle}")
        return False
    except Exception as e:
        print(f"[SenalAlpaca] Error de conexion en {simbolo_alpaca}: {e}")
        return False


def main():
    operar_demo = os.getenv("OPERAR_SENALES_DEMO", "false").strip().lower() == "true"
    modo_estres = os.getenv("MODO_ESTRES_DEMO", "false").strip().lower() == "true"
    usar_limit = os.getenv("USAR_ORDENES_LIMIT", "true").strip().lower() == "true"
    descuento_limit_pct = a_float(os.getenv("DESCUENTO_LIMIT_PCT", "0.6")) or 0.6
    max_edad_orden_min = int(a_float(os.getenv("MAX_EDAD_ORDEN_MIN", "720")) or 720)
    cooldown_cierre_min = int(a_float(os.getenv("COOLDOWN_CIERRE_MIN", "240")) or 240)
    monto_usd_env = os.getenv("MONTO_PRUEBA_USD", "10").strip()
    max_posiciones = int(a_float(os.getenv("MAX_POSICIONES_ABIERTAS", "8")) or 8)
    max_ordenes_corrida = int(a_float(os.getenv("MAX_ORDENES_POR_CORRIDA", "2")) or 2)
    ventana_min = int(a_float(os.getenv("VENTANA_MINUTOS", "30")) or 30)
    confianza_min = a_float(os.getenv("CONFIANZA_MIN_CUANTITATIVA", "0.55")) or 0.55
    watchlist_raw = os.getenv("WATCHLIST_ALPACA", WATCHLIST_DEFAULT)
    watchlist = [x.strip() for x in watchlist_raw.split(",") if x.strip()]

    api_key = os.getenv("ALPACA_API_KEY", "").strip()
    api_secret = os.getenv("ALPACA_API_SECRET", "").strip()

    if not api_key or not api_secret:
        print("[SenalAlpaca] Faltan ALPACA_API_KEY o ALPACA_API_SECRET.")
        raise SystemExit(1)

    limpiar_ordenes_limit_vencidas(api_key, api_secret, operar_demo, max_edad_orden_min)
    abiertas = obtener_posiciones_alpaca(api_key, api_secret)
    revisar_y_cerrar_posiciones(api_key, api_secret, operar_demo, abiertas)

    if not operar_demo:
        print("[SenalAlpaca] Modo seguro activo. Sin apertura.")
        return

    if len(abiertas) >= max_posiciones and not modo_estres:
        print(f"[SenalAlpaca] Tope de posiciones alcanzado ({len(abiertas)}/{max_posiciones}).")
        return

    estado_previo = leer_json(ESTADO_ENVIO_PATH, {}) or {}
    if not isinstance(estado_previo, dict):
        estado_previo = {}

    propuestas = []
    cuant = leer_json(SENAL_CUANT_PATH)
    if isinstance(cuant, dict) and bool(cuant.get("activar", False)):
        conf = a_float(cuant.get("confianza"))
        ext = extraer_senal(cuant)
        if ext and (conf is None or conf >= confianza_min):
            propuestas.append(
                {
                    "simbolo": ext[0],
                    "side": ext[1],
                    "archivo": SENAL_CUANT_PATH.name,
                    "indicadores": buscar_indicadores(cuant),
                    "fecha_hora": str(cuant.get("fecha_hora", "")).strip(),
                }
            )

    if not propuestas:
        disparo = leer_json(DISPARO_PATH)
        if isinstance(disparo, dict) and bool(disparo.get("activar", False)):
            for ruta in CANDIDATOS_SENAL[1:]:
                contenido = leer_json(ruta)
                ext = extraer_senal(contenido)
                if ext:
                    propuestas.append(
                        {
                            "simbolo": ext[0],
                            "side": ext[1],
                            "archivo": ruta.name,
                            "indicadores": buscar_indicadores(contenido),
                            "fecha_hora": str(disparo.get("fecha_hora", "")).strip(),
                        }
                    )
                    break

    if len(propuestas) < max_ordenes_corrida:
        faltan = max_ordenes_corrida - len(propuestas)
        propuestas.extend(escanear_watchlist_alpaca(api_key, api_secret, watchlist, faltan))

    enviadas = 0
    errores = 0
    for prop in propuestas:
        if enviadas >= max_ordenes_corrida:
            break
        simbolo_alpaca = normalizar_simbolo_alpaca(prop["simbolo"])
        if len(abiertas) + enviadas >= max_posiciones and not modo_estres:
            print(f"[SenalAlpaca] Tope alcanzado durante corrida ({len(abiertas) + enviadas}/{max_posiciones}).")
            break
        if not modo_estres and simbolo_ya_abierto(simbolo_alpaca, abiertas):
            print(f"[SenalAlpaca] Omitida {simbolo_alpaca}: ya esta abierta en Alpaca.")
            continue
        if not modo_estres and en_cooldown_cierre(simbolo_alpaca, estado_previo, cooldown_cierre_min):
            print(f"[SenalAlpaca] Omitida {simbolo_alpaca}: en cooldown tras cierre reciente.")
            continue
        ok = enviar_orden_demo(
            api_key=api_key,
            api_secret=api_secret,
            simbolo_alpaca=simbolo_alpaca,
            side=prop["side"],
            monto_usd=monto_usd_env,
            archivo_usado=prop["archivo"],
            fecha_hora=prop.get("fecha_hora", ""),
            indicadores=prop.get("indicadores") or {},
            estado_previo=estado_previo,
            ventana_min=ventana_min,
            modo_estres=modo_estres,
            usar_limit=usar_limit,
            descuento_limit_pct=descuento_limit_pct,
        )
        if ok:
            enviadas += 1
        else:
            errores += 1

    abiertas_final = obtener_posiciones_alpaca(api_key, api_secret) if operar_demo else abiertas
    print(f"[ResumenAlpaca] enviadas={enviadas} errores={errores} abiertas={len(abiertas_final)}")


if __name__ == "__main__":
    main()
