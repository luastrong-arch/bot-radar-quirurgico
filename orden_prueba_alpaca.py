import json
import os
import urllib.request

API_KEY = os.environ.get("ALPACA_API_KEY", "").strip()
API_SECRET = os.environ.get("ALPACA_API_SECRET", "").strip()
BASE_URL = "https://paper-api.alpaca.markets"

# Interruptor de seguridad: solo envia orden si ENVIAR_ORDEN_DEMO es exactamente "true"
ENVIAR_ORDEN = os.environ.get("ENVIAR_ORDEN_DEMO", "false").strip().lower() == "true"

# Orden de prueba pequena y controlada (cripto opera 24/7 en Alpaca Paper Trading)
SIMBOLO = "BTC/USD"
MONTO_USD = "10"
LADO = "buy"


def main():
  if not API_KEY or not API_SECRET:
    print("[OrdenDemo] ERROR: Faltan ALPACA_API_KEY o ALPACA_API_SECRET.")
    raise SystemExit(1)

  if not ENVIAR_ORDEN:
    print("[OrdenDemo] Modo seguro activo: ENVIAR_ORDEN_DEMO no es 'true'. No se envio ninguna orden.")
    return

  url = f"{BASE_URL}/v2/orders"
  payload = {
      "symbol": SIMBOLO,
      "notional": MONTO_USD,
      "side": LADO,
      "type": "market",
      "time_in_force": "gtc",
  }

  req = urllib.request.Request(
      url,
      data=json.dumps(payload).encode("utf-8"),
      method="POST",
      headers={
          "APCA-API-KEY-ID": API_KEY,
          "APCA-API-SECRET-KEY": API_SECRET,
          "Content-Type": "application/json",
      },
  )

  try:
    with urllib.request.urlopen(req, timeout=20) as resp:
      data = json.loads(resp.read().decode("utf-8"))
    print("[OrdenDemo] Orden enviada en PAPER TRADING.")
    print(f"[OrdenDemo] ID: {data.get('id')} | Simbolo: {data.get('symbol')} | Estado: {data.get('status')}")
  except Exception as e:
    print(f"[OrdenDemo] ERROR al enviar orden: {e}")
    raise SystemExit(1)


if __name__ == "__main__":
  main()
