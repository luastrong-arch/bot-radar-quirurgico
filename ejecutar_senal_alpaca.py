import json
import os
from pathlib import Path
import urllib.error
import urllib.request

BASE_DIR = Path(__file__).resolve().parent
DATOS_DIR = BASE_DIR / "datos_bot"
DISPARO_PATH = DATOS_DIR / "disparo_actual.json"
ESTADO_ENVIO_PATH = DATOS_DIR / "ultimo_disparo_alpaca.json"

CANDIDATOS_SENAL = [
    DATOS_DIR / "plan_quirurgico_ia.json",
    DATOS_DIR / "handoff_radar_ia.json",
    DATOS_DIR / "reporte_analista.json",
]

PAPER_URL = "https://paper-api.alpaca.markets/v2/orders"


def leer_json(ruta: Path):
    if not ruta.exists():
        return None
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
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


def normalizar_simbolo_alpaca(simbolo: str) -> str:
    limpio = simbolo.strip().upper()
    if "-" in limpio and "/" not in limpio:
        base, quote = limpio.split("-", 1)
        if quote in ("USD", "USDT", "USDC", "EUR", "BTC"):
            return f"{base}/{quote}"
    return limpio


def main():
    operar_demo = os.getenv("OPERAR_SENALES_DEMO", "false").strip().lower() == "true"
    monto_usd = os.getenv("MONTO_PRUEBA_USD", "10").strip()
    api_key = os.getenv("ALPACA_API_KEY", "").strip()
    api_secret = os.getenv("ALPACA_API_SECRET", "").strip()

    disparo = leer_json(DISPARO_PATH)
    if not isinstance(disparo, dict):
        print("[SenalAlpaca] No se encontro disparo_actual.json valido. Sin orden.")
        return

    activar = bool(disparo.get("activar", False))
    fecha_hora = str(disparo.get("fecha_hora", "")).strip()

    if not activar:
        print("[SenalAlpaca] disparo_actual.json tiene activar=false. Sin orden.")
        return

    if not operar_demo:
        print("[SenalAlpaca] Modo seguro activo (OPERAR_SENALES_DEMO no es 'true'). Sin orden.")
        return

    estado_previo = leer_json(ESTADO_ENVIO_PATH) or {}
    if fecha_hora and estado_previo.get("ultima_fecha_hora") == fecha_hora:
        print(f"[SenalAlpaca] Disparo {fecha_hora} ya fue procesado antes. Sin orden repetida.")
        return

    senal = None
    archivo_usado = None
    for ruta in CANDIDATOS_SENAL:
        contenido = leer_json(ruta)
        encontrada = extraer_senal(contenido)
        if encontrada:
            senal = encontrada
            archivo_usado = ruta.name
            break

    if not senal:
        print("[SenalAlpaca] Disparo activo, pero no se encontro simbolo/direccion en los JSON de senal. Sin orden.")
        return

    simbolo, side = senal
    if not api_key or not api_secret:
        print("[SenalAlpaca] Faltan ALPACA_API_KEY o ALPACA_API_SECRET.")
        raise SystemExit(1)

    simbolo_alpaca = normalizar_simbolo_alpaca(simbolo)

    payload = {
        "symbol": simbolo_alpaca,
        "notional": monto_usd,
        "side": side,
        "type": "market",
        "time_in_force": "gtc",
    }

    req = urllib.request.Request(
        PAPER_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "APCA-API-KEY-ID": api_key,
            "APCA-API-SECRET-KEY": api_secret,
            "Content-Type": "application/json",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            cuerpo = json.loads(resp.read().decode("utf-8"))
            print(f"[SenalAlpaca] Orden enviada en PAPER TRADING desde {archivo_usado}: {side.upper()} ${monto_usd} en {simbolo_alpaca}")
            print(f"[SenalAlpaca] ID de orden: {cuerpo.get('id')} | Estado: {cuerpo.get('status')}")
            ESTADO_ENVIO_PATH.write_text(
                json.dumps({"ultima_fecha_hora": fecha_hora, "simbolo": simbolo_alpaca, "side": side}, indent=2),
                encoding="utf-8",
            )
    except urllib.error.HTTPError as e:
        detalle = e.read().decode("utf-8", errors="replace")
        print(f"[SenalAlpaca] Error HTTP {e.code} al enviar orden: {detalle}")
        raise SystemExit(1)
    except Exception as e:
        print(f"[SenalAlpaca] Error de conexion: {e}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
