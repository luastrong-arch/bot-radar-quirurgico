from datetime import datetime, timedelta
import importlib.util
import json
import os
import numpy as np
import pandas as pd
import pytz
import yfinance as yf

ZONA_MX = pytz.timezone("America/Mexico_City")
CARPETA_LAB = "./datos_backtest"
os.makedirs(CARPETA_LAB, exist_ok=True)

RUTA_SALIDA = os.path.join(CARPETA_LAB, "senal_cuantitativa_lab.json")
RUTA_RESUMEN_LAB = os.path.join(CARPETA_LAB, "resumen_lab_cuantitativo.json")

UNIVERSO = ["SOL-USD", "BTC-USD", "ETH-USD", "IONQ", "UNG", "SMH"]
PERIODO = "6mo"
INTERVALO = "1h"
HORIZONTE_VELAS = 4
UMBRAL_RET_OBJ = 0.008
CONFIANZA_MIN = 0.55
VAL_ACC_MIN = 55.0
VIGENCIA_HORAS = 6
COMISION_PCT = 0.10


def _tiene_modulo(nombre):
    return importlib.util.find_spec(nombre) is not None


def calcular_rsi(serie, periodo=14):
    delta = serie.diff()
    ganancia = delta.clip(lower=0).rolling(periodo).mean()
    perdida = (-delta.clip(upper=0)).rolling(periodo).mean()
    rs = ganancia / perdida.replace(0, np.nan)
    return 100.0 - (100.0 / (1.0 + rs))


def calcular_macd(serie, rapida=12, lenta=26, senal=9):
    ema_rapida = serie.ewm(span=rapida, adjust=False).mean()
    ema_lenta = serie.ewm(span=lenta, adjust=False).mean()
    macd = ema_rapida - ema_lenta
    linea_senal = macd.ewm(span=senal, adjust=False).mean()
    return macd - linea_senal


def _formatear_fecha_mx(idx_val):
    ts = pd.Timestamp(idx_val)
    if ts.tzinfo is None:
        ts_mx = pytz.UTC.localize(ts).astimezone(ZONA_MX)
    else:
        ts_mx = ts.tz_convert(ZONA_MX)
    return ts_mx.strftime("%Y-%m-%d %H:%M:%S")


def _clasificar_rsi(rsi_val):
    if rsi_val <= 30.0:
        return "SOBREVENTA"
    if rsi_val >= 70.0:
        return "SOBRECOMPRA"
    return "NEUTRAL"


def construir_features(ticker):
    df = yf.download(
        ticker,
        period=PERIODO,
        interval=INTERVALO,
        progress=False,
        auto_adjust=True,
    )
    if df is None or df.empty or "Close" not in df:
        return None

    cierre = df["Close"]
    if hasattr(cierre, "columns"):
        cierre = cierre.iloc[:, 0]
    cierre = pd.to_numeric(cierre, errors="coerce").dropna()
    if len(cierre) < 80:
        return None

    ret_1 = cierre.pct_change(1)
    ret_3 = cierre.pct_change(3)
    ret_6 = cierre.pct_change(6)
    vol_12 = ret_1.rolling(12).std()
    rsi_14 = calcular_rsi(cierre, 14)
    macd_hist = calcular_macd(cierre)
    ema_20 = cierre.ewm(span=20, adjust=False).mean()
    dist_ema20 = (cierre - ema_20) / ema_20.replace(0, np.nan)

    # Etiqueta futura solo para entrenamiento offline (sin fuga en inferencia)
    futuro_ret = cierre.shift(-HORIZONTE_VELAS) / cierre - 1.0
    target = (futuro_ret >= UMBRAL_RET_OBJ).astype(int)

    feat = pd.DataFrame({
        "precio": cierre,
        "ret_1": ret_1,
        "ret_3": ret_3,
        "ret_6": ret_6,
        "vol_12": vol_12,
        "rsi_14": rsi_14,
        "macd_hist": macd_hist,
        "dist_ema20": dist_ema20,
        "target": target,
    }).dropna()

    if len(feat) < 60:
        return None
    return feat


def entrenar_y_predecir_lgbm(feat):
    cols_x = [
        "ret_1",
        "ret_3",
        "ret_6",
        "vol_12",
        "rsi_14",
        "macd_hist",
        "dist_ema20",
    ]
    # Split temporal estricto: 80% train, 20% validacion
    corte = int(len(feat) * 0.8)
    train = feat.iloc[:corte]
    val = feat.iloc[corte:]
    ultima_fila = feat[cols_x].iloc[[-1]]

    if _tiene_modulo("lightgbm"):
        import lightgbm as lgb

        modelo = lgb.LGBMClassifier(
            n_estimators=120,
            learning_rate=0.04,
            num_leaves=15,
            subsample_for_bin=2000,
            min_child_samples=15,
            random_state=42,
            verbose=-1,
        )
        modelo.fit(train[cols_x], train["target"])
        prob_val = modelo.predict_proba(val[cols_x])[:, 1]
        prob_actual = float(modelo.predict_proba(ultima_fila)[:, 1][0])
        motor = "LIGHTGBM"
    else:
        from sklearn.ensemble import HistGradientBoostingClassifier

        modelo = HistGradientBoostingClassifier(
            max_iter=120,
            learning_rate=0.04,
            max_leaf_nodes=15,
            random_state=42,
        )
        modelo.fit(train[cols_x], train["target"])
        prob_val = modelo.predict_proba(val[cols_x])[:, 1]
        prob_actual = float(modelo.predict_proba(ultima_fila)[:, 1][0])
        motor = "HIST_GB_FALLBACK"

    acc_val = float(((prob_val >= 0.5).astype(int) == val["target"].values).mean())
    return prob_actual, round(acc_val * 100.0, 2), motor


def auditar_pybroker_disponible():
    disponible = _tiene_modulo("pybroker")
    return {
        "pybroker_instalado": disponible,
        "nota": (
            "Listo para conectar Strategy/walk-forward en siguiente iteración."
            if disponible
            else "Instala pybroker en el entorno offline para validación walk-forward."
        ),
    }


def ejecutar_laboratorio():
    ahora = datetime.now(ZONA_MX)
    ahora_str = ahora.strftime("%Y-%m-%d %H:%M:%S")
    vigencia_str = (ahora + timedelta(hours=VIGENCIA_HORAS)).strftime(
        "%Y-%m
