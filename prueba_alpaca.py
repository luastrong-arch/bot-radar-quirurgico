import json
import os
import urllib.request

API_KEY = os.environ.get("ALPACA_API_KEY", "").strip()
API_SECRET = os.environ.get("ALPACA_API_SECRET", "").strip()
BASE_URL = "https://paper-api.alpaca.markets"


def main():
  if not API_KEY or not API_SECRET:
    print("[Alpaca] ERROR: Faltan ALPACA_API_KEY o ALPACA_API_SECRET en variables de entorno.")
    raise SystemExit(1)

  url = f"{BASE_URL}/v2/account"
  req = urllib.request.Request(
      url,
      headers={
          "APCA-API-KEY-ID": API_KEY,
          "APCA-API-SECRET-KEY": API_SECRET,
      },
  )

  try:
    with urllib.request.urlopen(req, timeout=20) as resp:
      data = json.loads(resp.read().decode("utf-8"))
    print("[Alpaca] Conexion exitosa en PAPER TRADING.")
    print(f"[Alpaca] Estado cuenta: {data.get('status')} | Efectivo (cash): ${data.get('cash')} | Equity: ${data.get('equity')}")
  except Exception as e:
    print(f"[Alpaca] ERROR al conectar: {e}")
    raise SystemExit(1)


if __name__ == "__main__":
  main()
