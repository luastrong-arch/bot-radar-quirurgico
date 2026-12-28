from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import urllib.parse
import urllib.request

BASE_DIR = Path(__file__).resolve().parent
DATOS_DIR = BASE_DIR / "datos_bot"
ESTADO_BOT_PATH = DATOS_DIR / "estado_bot.json"
POSICIONES_META_PATH = DATOS_DIR / "posiciones_alpaca.json"
REPORTE_TXT_PATH = DATOS_DIR / "reporte_alpaca_semanal.txt"
REPORTE_JSON_PATH = DATOS_DIR / "reporte_alpaca_semanal.json"

PAPER_BASE_URL = "https://paper-api.alpaca.markets"
ACCOUNT_URL = f"{PAPER_BASE_URL}/v2/account"
POSITIONS_URL = f"{PAPER_BASE_URL}/v2/positions"
ORDERS_URL = f"{PAPER_BASE_URL}/v2/orders"


def a_float(valor, defecto=0.0):
    if valor is None or isinstance(valor, bool):
        return defecto
    try:
        return float(str(valor).replace("%", "").strip())
    except Exception:
        return defecto


def parsear_iso_utc(texto: str):
    if not texto:
        return None
    try:
        limpio = str(texto).strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(limpio)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def leer_json(ruta: Path, defecto=None):
    if not ruta.exists():
        return defecto
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except Exception:
        return defecto


def peticion_alpaca(url: str, api_key: str, api_secret: str):
    req = urllib.request.Request(
        url,
        headers={
            "APCA-API-KEY-ID": api_key,
            "APCA-API-SECRET-KEY": api_secret,
            "Content-Type": "application/json",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read().decode("utf-8", errors="replace").strip()
        return json.loads(raw) if raw else {}


def clave_simbolo(simbolo: str) -> str:
    return str(simbolo or "").strip().upper().replace("/", "")


def construir_reporte_alpaca(dias: int = 7):
    api_key = os.getenv("ALPACA_API_KEY", "").strip()
    api_secret = os.getenv("ALPACA_API_SECRET", "").strip()
    if not api_key or not api_secret:
        raise RuntimeError("Faltan ALPACA_API_KEY o ALPACA_API_SECRET.")

    ahora_utc = datetime.now(timezone.utc)
    desde_utc = ahora_utc - timedelta(days=dias)

    cuenta = peticion_alpaca(ACCOUNT_URL, api_key, api_secret)
    posiciones = peticion_alpaca(POSITIONS_URL, api_key, api_secret)
    if not isinstance(posiciones, list):
        posiciones = []

    qs = urllib.parse.urlencode({
        "status": "all",
        "limit": 500,
        "after": desde_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "direction": "desc",
    })
    ordenes_raw = peticion_alpaca(f"{ORDERS_URL}?{qs}", api_key, api_secret)
    if not isinstance(ordenes_raw, list):
        ordenes_raw = []

    equity = a_float(cuenta.get("equity"))
    cash = a_float(cuenta.get("cash"))
    buying_power = a_float(cuenta.get("buying_power"))
    last_equity = a_float(cuenta.get("last_equity"))
    diff_dia_usd = equity - last_equity if last_equity else 0.0
    diff_dia_pct = (diff_dia_usd / last_equity * 100.0) if last_equity else 0.0

    pos_resumen = []
    unrealized_total = 0.0
    for p in posiciones:
        if not isinstance(p, dict):
            continue
        sym = str(p.get("symbol", "")).upper()
        qty = a_float(p.get("qty"))
        avg = a_float(p.get("avg_entry_price"))
        cur = a_float(p.get("current_price"))
        upl = a_float(p.get("unrealized_pl"))
        upl_pc = a_float(p.get("unrealized_plpc")) * 100.0
        side = str(p.get("side", "long")).lower()
        unrealized_total += upl
        pos_resumen.append({
            "symbol": sym,
            "side": side,
            "qty": qty,
            "avg_entry_price": avg,
            "current_price": cur,
            "unrealized_pl_usd": upl,
            "unrealized_pl_pct": upl_pc,
        })

    conteo_estados = {}
    por_simbolo = {}
    ordenes_recientes = []

    for o in ordenes_raw:
        if not isinstance(o, dict):
            continue
        estado = str(o.get("status", "unknown")).lower()
        sym = str(o.get("symbol", "")).upper()
        side = str(o.get("side", "")).lower()
        tipo = str(o.get("type", "")).lower()
        qty_filled = a_float(o.get("filled_qty"))
        fill_price = a_float(o.get("filled_avg_price"))
        created_at = str(o.get("created_at", ""))
        filled_at = str(o.get("filled_at", ""))

        conteo_estados[estado] = conteo_estados.get(estado, 0) + 1
        s_stats = por_simbolo.setdefault(sym, {"total": 0, "filled": 0, "canceled": 0, "expired": 0, "rejected": 0})
        s_stats["total"] += 1
        if estado in s_stats:
            s_stats[estado] += 1

        ordenes_recientes.append({
            "symbol": sym,
            "side": side,
            "type": tipo,
            "status": estado,
            "filled_qty": qty_filled,
            "filled_avg_price": fill_price,
            "created_at": created_at,
            "filled_at": filled_at,
        })

    estado_bot = leer_json(ESTADO_BOT_PATH, {}) or {}
    pos_meta = leer_json(POSICIONES_META_PATH, {}) or {}
    syms_alpaca = {clave_simbolo(p["symbol"]) for p in pos_resumen}
    syms_meta_abiertas = {
        clave_simbolo(k)
        for k, v in (pos_meta.items() if isinstance(pos_meta, dict) else [])
        if isinstance(v, dict) and v.get("estado") == "abierta"
    }
    solo_en_alpaca = sorted(syms_alpaca - syms_meta_abiertas)
    solo_en_meta = sorted(syms_meta_abiertas - syms_alpaca)

    estado_bot_abiertas = estado_bot.get("abiertas") or estado_bot.get("posiciones_abiertas") or []
    conteo_estado_bot = len(estado_bot_abiertas) if isinstance(estado_bot_abiertas, list) else 0

    lineas = [
        "=== REPORTE SEMANAL ALPACA PAPER TRADING (USD) ===",
        f"Generado (UTC): {ahora_utc.strftime('%Y-%m-%d %H:%M:%S')}",
        f"Ventana: ultimos {dias} dias (desde {desde_utc.strftime('%Y-%m-%d %H:%M:%S')} UTC)",
        "",
        "--- 1. CUENTA ---",
        f"Equity: {equity:.2f} USD | Cash: {cash:.2f} USD | Buying Power: {buying_power:.2f} USD",
        f"Cambio vs last_equity: {diff_dia_usd:+.2f} USD ({diff_dia_pct:+.2f}%)",
        f"Unrealized P/L abierto: {unrealized_total:+.2f} USD",
        "",
        f"--- 2. POSICIONES ABIERTAS ({len(pos_resumen)}) ---",
    ]
    if pos_resumen:
        for p in pos_resumen:
            lineas.append(
                f"  * {p['symbol']} ({p['side']}) | qty={p['qty']} | entry={p['avg_entry_price']:.4f} | "
                f"actual={p['current_price']:.4f} | PnL={p['unrealized_pl_usd']:+.2f} USD ({p['unrealized_pl_pct']:+.2f}%)"
            )
    else:
        lineas.append("  * Sin posiciones abiertas.")

    lineas.extend([
        "",
        f"--- 3. ORDENES ({dias}d, total={len(ordenes_recientes)}) ---",
        "Por estado: " + (", ".join(f"{k}={v}" for k, v in sorted(conteo_estados.items())) or "ninguna"),
    ])
    for sym, st in sorted(por_simbolo.items(), key=lambda x: x[1]["total"], reverse=True):
        lineas.append(
            f"  * {sym}: total={st['total']} | filled={st['filled']} | "
            f"canceled={st['canceled']} | expired={st['expired']} | rejected={st['rejected']}"
        )

    lineas.extend([
        "",
        "--- 4. CRUCE CON ./datos_bot/ ---",
        f"Abiertas Alpaca={len(pos_resumen)} | posiciones_alpaca.json(abierta)={len(syms_meta_abiertas)} | estado_bot.json={conteo_estado_bot}",
        f"Solo en Alpaca (sin meta abierta): {', '.join(solo_en_alpaca) or 'ninguno'}",
        f"Solo en posiciones_alpaca.json: {', '.join(solo_en_meta) or 'ninguno'}",
    ])

    reporte_json = {
        "generado_utc": ahora_utc.isoformat(),
        "ventana_dias": dias,
        "cuenta": {
            "equity_usd": equity,
            "cash_usd": cash,
            "buying_power_usd": buying_power,
            "diff_dia_usd": diff_dia_usd,
            "diff_dia_pct": diff_dia_pct,
            "unrealized_pl_usd": unrealized_total,
        },
        "posiciones_abiertas": pos_resumen,
        "ordenes_resumen": {
            "total": len(ordenes_recientes),
            "por_estado": conteo_estados,
            "por_simbolo": por_simbolo,
            "ultimas_25": ordenes_recientes[:25],
        },
        "cruce_datos_bot": {
            "abiertas_alpaca": len(pos_resumen),
            "meta_abiertas": len(syms_meta_abiertas),
            "estado_bot_abiertas": conteo_estado_bot,
            "solo_en_alpaca": solo_en_alpaca,
            "solo_en_meta": solo_en_meta,
        },
    }

    return "\n".join(lineas) + "\n", reporte_json


def main():
    dias = int(a_float(os.getenv("ALPACA_REPORTE_DIAS", "7"), 7.0))
    texto, payload = construir_reporte_alpaca(dias=max(1, dias))
    DATOS_DIR.mkdir(parents=True, exist_ok=True)
    REPORTE_TXT_PATH.write_text(texto, encoding="utf-8")
    REPORTE_JSON_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(texto)
    print(f"[ResumenAlpacaSemanal] Guardado en {REPORTE_TXT_PATH} y {REPORTE_JSON_PATH}")


if __name__ == "__main__":
    main()
