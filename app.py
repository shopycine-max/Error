from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import json
import os
import smtplib
import sys
import time

import pandas as pd
import requests
import yfinance as yf

# --- YFINANCE IP BLOCKING BYPASS SESSION ---
session = requests.Session()
session.headers.update({
    'User-Agent': (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML,'
        ' like Gecko) Chrome/122.0.0.0 Safari/537.36'
    )
})

# Detect if running in Headless (Background CLI) mode
IS_HEADLESS = '--headless' in sys.argv

if not IS_HEADLESS:
  import plotly.graph_objects as go
  import streamlit as st

FORMULA_VERSIONS = [
    'Version 2 (Without 500-day High)',
    'Version 1 (With 500-day High & Strict Filters)',
    'Version 3 (Weekly Breakout & High Win-Rate Filters)',
    'Version 4 (Chartink EXTRADAY Custom)',
]

DEFAULT_FORMULA_CONFIG = {
    'min_close': 20.0,
    'pct_min': 1.0,
    'pct_max': 11.0,
    'vol_mult': 1.0,
    'return_period_days': 20,
    'return_20d_min': 3.0,
    'turnover_inr': 500000000,  # 50 Cr
    'use_500d_high': True,
    'use_chartink_max_rule': True,
    'wick_ratio_max': 0.25,
    'rsi_min': 58.0,
    'rsi_max': 75.0,
    'accum_min': 1.5,
    # --- QUALITY & RISK FILTERS ---
    'use_trend_filter': True,
    'use_ema20_ext_cap': True,
    'max_ema20_ext_pct': 15.0,
    'use_atr_cap': True,
    'max_atr_pct': 8.0,
    'min_close_pos': 70.0,
    # --- NEW WIN-RATE & REALISM FILTERS ---
    'use_nifty_regime_gate': True,
    'use_gap_cap': True,
    'max_gap_pct': 4.0,
    'use_nr_contraction': False,
}


# --- LOGGING HELPER ---
def log_msg(msg, level='info'):
  if IS_HEADLESS:
    print(
        f"[{datetime.datetime.now().strftime('%H:%M:%S')}] [{level.upper()}]"
        f' {msg}'
    )
  else:
    if level == 'error':
      st.error(msg)
    elif level == 'warning':
      st.warning(msg)
    elif level == 'success':
      st.success(msg)
    else:
      st.info(msg)


# --- SECRETS & ENVIRONMENT HELPER ---
def safe_get_secret(key, default_val=''):
  if not IS_HEADLESS:
    try:
      val = st.secrets.get(key, None)
      if val is not None:
        return val
    except Exception:
      pass
  return os.getenv(key, default_val)


SENDER_EMAIL = safe_get_secret('SENDER_EMAIL', '')
SENDER_PASSWORD = safe_get_secret('SENDER_PASSWORD', '')
RECEIVER_EMAIL = safe_get_secret('RECEIVER_EMAIL', '')
SENT_LOG_FILE = 'sent_alerts.json'


def get_already_sent_stocks():
  today_str = datetime.date.today().strftime('%Y-%m-%d')
  if os.path.exists(SENT_LOG_FILE):
    try:
      with open(SENT_LOG_FILE, 'r') as f:
        data = json.load(f)
        if data.get('date') == today_str:
          return set(data.get('stocks', []))
    except Exception:
      pass
  return set()


def mark_stock_as_sent(symbol):
  today_str = datetime.date.today().strftime('%Y-%m-%d')
  sent_set = get_already_sent_stocks()
  sent_set.add(symbol)
  try:
    with open(SENT_LOG_FILE, 'w') as f:
      json.dump({'date': today_str, 'stocks': list(sent_set)}, f)
  except Exception as e:
    log_msg(f'Could not save sent log: {e}', 'warning')


def send_email_alert(symbol, entry, sl, target, score, rank, window, condition):
  if not SENDER_PASSWORD or not SENDER_EMAIL:
    log_msg(
        '⚠️ Email Credentials Missing (SENDER_EMAIL / SENDER_PASSWORD). Check'
        ' GitHub Secrets!',
        'warning',
    )
    return False

  try:
    subject = f'🚀 [{rank}] High Priority Breakout: {symbol}'
    body = f"""
        <html>
        <body style="font-family: Arial, sans-serif; background-color: #0d1117; color: #c9d1d9; padding: 20px;">
            <div style="max-width: 500px; background-color: #161b22; padding: 20px; border-radius: 10px; border: 2px solid #28a745; margin: 0 auto;">
                <h2 style="color: #28a745; margin-top: 0;">🚀 Breakout Alert Triggered!</h2>
                <p>Stock <b>{symbol}</b> has met breakout conditions.</p>
                <hr style="border: 0.5px solid #30363d;">
                <p><b>📊 Symbol:</b> <span style="color: #58a6ff;">{symbol}</span></p>
                <p><b>🏆 Execution Rank:</b> <span style="color: #ffd700;">{rank}</span></p>
                <p><b>⏰ Entry Window:</b> {window}</p>
                <p><b>⚡ Execution Rule:</b> {condition}</p>
                <p><b>⭐ Probability Score:</b> {score}</p>
                <p><b>🎯 Trigger / Entry:</b> ₹{entry}</p>
                <p><b>🛑 Stop Loss:</b> ₹{sl}</p>
                <p><b>🏁 Target Price:</b> ₹{target}</p>
                <hr style="border: 0.5px solid #30363d;">
                <p style="font-size: 12px; color: #8b949e;">Sent automatically from Aashiyana Engine 🚀</p>
            </div>
        </body>
        </html>
        """

    msg = MIMEMultipart()
    msg['From'] = SENDER_EMAIL
    msg['To'] = RECEIVER_EMAIL if RECEIVER_EMAIL else SENDER_EMAIL
    msg['Subject'] = subject
    msg.attach(MIMEText(body, 'html'))

    server = smtplib.SMTP('smtp.gmail.com', 587, timeout=15)
    server.starttls()
    server.login(SENDER_EMAIL.strip(), SENDER_PASSWORD.replace(' ', '').strip())
    server.send_message(msg)
    server.quit()
    log_msg(f'✅ Email Alert Sent Successfully for {symbol}', 'success')
    return True
  except Exception as e:
    log_msg(f'❌ Email Alert Failed for {symbol}: {e}', 'error')
    return False


def flatten_yfinance_df(df):
  if df.empty:
    return df
  if isinstance(df.columns, pd.MultiIndex):
    if 'Close' in df.columns.get_level_values(0):
      df.columns = df.columns.get_level_values(0)
    elif 'Close' in df.columns.get_level_values(1):
      df.columns = df.columns.get_level_values(1)
    else:
      df.columns = df.columns.get_level_values(0)
  return df


def _normalize_date_index(idx):
  dt_idx = pd.to_datetime(idx, errors='coerce')
  if isinstance(dt_idx, pd.DatetimeIndex) and dt_idx.tz is not None:
    dt_idx = dt_idx.tz_localize(None)
  return dt_idx.normalize()


def _normalize_bool_series(series, target_index):
  if series is None or not isinstance(series, pd.Series) or series.empty:
    return pd.Series(True, index=target_index, dtype=bool)
  s = series.copy()
  s.index = _normalize_date_index(s.index)
  s = s[~s.index.isna()]
  s = s[~s.index.duplicated(keep='last')].sort_index()
  s = s.astype(bool)

  t_idx = _normalize_date_index(target_index)
  aligned = s.reindex(t_idx, method='ffill')
  aligned = aligned.where(aligned.notna(), True).astype(bool)
  aligned.index = target_index
  return aligned


def fetch_nifty_history_series(period='1y'):
  symbols = ['^NSEI', 'NIFTY_50.NS']
  for symbol in symbols:
    for _ in range(2):
      try:
        nifty_ticker = yf.Ticker(symbol, session=session)
        nifty = nifty_ticker.history(period=period, interval='1d')
        nifty = flatten_yfinance_df(nifty)
        if not nifty.empty and len(nifty) >= 20:
          nifty = nifty.dropna(subset=['Open', 'High', 'Low', 'Close'])
          nifty.index = _normalize_date_index(nifty.index)
          nifty = nifty[~nifty.index.isna()]
          nifty = nifty[~nifty.index.duplicated(keep='last')].sort_index()
          nifty['EMA_20'] = nifty['Close'].ewm(span=20, adjust=False).mean()
          nifty['EMA_50'] = nifty['Close'].ewm(span=50, adjust=False).mean()
          nifty['Bull_20'] = (nifty['Close'] > nifty['EMA_20']).astype(bool)
          return nifty
      except Exception:
        time.sleep(1)
  return pd.DataFrame()


def fetch_nifty_market_status():
  nifty = fetch_nifty_history_series(period='6mo')
  if not nifty.empty and len(nifty) >= 20:
    last_close = float(nifty['Close'].iloc[-1])
    last_ema20 = float(nifty['EMA_20'].iloc[-1])
    pct_diff = round(((last_close - last_ema20) / last_ema20) * 100, 2)

    prev_day = nifty.iloc[-2] if len(nifty) >= 2 else nifty.iloc[-1]
    pivot = (prev_day['High'] + prev_day['Low'] + prev_day['Close']) / 3.0
    s1 = round((2 * pivot) - prev_day['High'], 2)
    r1 = round((2 * pivot) - prev_day['Low'], 2)

    sup_20d = round(float(nifty['Low'].tail(20).min()), 2)
    res_20d = round(float(nifty['High'].tail(20).max()), 2)

    is_bullish = bool(nifty['Bull_20'].iloc[-1])
    status_text = (
        '🟢 TRADE MODE ACTIVE (Bullish Trend)'
        if is_bullish
        else '🔴 AVOID / BEARISH TREND'
    )
    return {
        'status': status_text,
        'is_bullish': is_bullish,
        'nifty_close': round(last_close, 2),
        'nifty_ema20': round(last_ema20, 2),
        'pct_diff': pct_diff,
        's1': s1,
        'r1': r1,
        'sup_20d': sup_20d,
        'res_20d': res_20d,
    }

  return {
      'status': '⚠️ UNKNOWN (Bypassed Rate Limit)',
      'is_bullish': True,
      'nifty_close': 0.0,
      'nifty_ema20': 0.0,
      'pct_diff': 0.0,
      's1': 0.0,
      'r1': 0.0,
      'sup_20d': 0.0,
      'res_20d': 0.0,
  }


def fetch_mega_nse_universe():
  fallback = [
      'ADANIENT.NS',
      'ADANIPORTS.NS',
      'APOLLOHOSP.NS',
      'ASIANPAINT.NS',
      'AXISBANK.NS',
      'BAJAJ-AUTO.NS',
      'BAJFINANCE.NS',
      'BAJAJFINSV.NS',
      'BPCL.NS',
      'BHARTIARTL.NS',
      'BRITANNIA.NS',
      'CIPLA.NS',
      'COALINDIA.NS',
      'DIVISLAB.NS',
      'DRREDDY.NS',
      'EICHERMOT.NS',
      'GRASIM.NS',
      'HCLTECH.NS',
      'HDFCBANK.NS',
      'HDFCLIFE.NS',
      'HEROMOTOCO.NS',
      'HINDALCO.NS',
      'HINDUNILVR.NS',
      'ICICIBANK.NS',
      'ITC.NS',
      'INDUSINDBK.NS',
      'INFY.NS',
      'JSWSTEEL.NS',
      'KOTAKBANK.NS',
      'LTIM.NS',
      'LT.NS',
      'M&M.NS',
      'MARUTI.NS',
      'NTPC.NS',
      'NESTLEIND.NS',
      'ONGC.NS',
      'POWERGRID.NS',
      'RELIANCE.NS',
      'SBILIFE.NS',
      'SBIN.NS',
      'SUNPHARMA.NS',
      'TATACONSUM.NS',
      'TCS.NS',
      'TATAMOTORS.NS',
      'TATASTEEL.NS',
      'TECHM.NS',
      'TITAN.NS',
      'UPL.NS',
      'ULTRACEMCO.NS',
      'WIPRO.NS',
  ]
  try:
    if os.path.exists('EQUITY_L.csv'):
      df = pd.read_csv('EQUITY_L.csv')
      df.columns = df.columns.str.strip()
      tickers = [
          f"{str(row['SYMBOL']).strip()}.NS"
          for _, row in df.iterrows()
          if pd.notna(row['SYMBOL']) and str(row['SERIES']).strip() == 'EQ'
      ]
      if len(tickers) > 100:
        return sorted(list(set(tickers)))
  except Exception as e:
    log_msg(f'Error reading EQUITY_L.csv: {e}', 'warning')
  return fallback


def compute_indicator_dataframe(df, return_period_days=20):
  df_calc = df.copy().dropna(subset=['Open', 'High', 'Low', 'Close', 'Volume'])
  df_calc = df_calc[df_calc['Volume'] > 0]
  if df_calc.empty:
    return df_calc
  df_calc.index = _normalize_date_index(df_calc.index)
  df_calc = df_calc[~df_calc.index.isna()]
  df_calc = df_calc[~df_calc.index.duplicated(keep='last')].sort_index()

  df_calc['Pct_Change'] = df_calc['Close'].pct_change() * 100
  prev_close = df_calc['Close'].shift(1)
  df_calc['Gap_Pct'] = (
      (df_calc['Open'] - prev_close) / (prev_close + 1e-10)
  ) * 100

  df_calc['Vol_SMA20'] = df_calc['Volume'].rolling(20).mean()
  df_calc['Return_20d'] = (
      df_calc['Close'].pct_change(periods=int(max(1, return_period_days))) * 100
  )
  df_calc['Turnover'] = df_calc['Close'] * df_calc['Volume']

  df_calc['Is_Green'] = df_calc['Close'] > df_calc['Open']
  df_calc['Green_Vol'] = df_calc['Volume'].where(df_calc['Is_Green'], 0)
  df_calc['Red_Vol'] = df_calc['Volume'].where(~df_calc['Is_Green'], 0)

  up_vol_10 = df_calc['Green_Vol'].rolling(10).sum()
  down_vol_10 = df_calc['Red_Vol'].rolling(10).sum()
  df_calc['Accum_Ratio_10d'] = up_vol_10 / (down_vol_10 + 1e-10)

  df_calc['High_20_Prev'] = df_calc['High'].shift(1).rolling(20).max()
  df_calc['EMA_20'] = df_calc['Close'].ewm(span=20, adjust=False).mean()
  df_calc['EMA_50'] = df_calc['Close'].ewm(span=50, adjust=False).mean()
  df_calc['EMA_200'] = df_calc['Close'].ewm(span=200, adjust=False).mean()

  # ATR(14) % & Range Contraction (NR)
  tr1 = df_calc['High'] - df_calc['Low']
  tr2 = (df_calc['High'] - prev_close).abs()
  tr3 = (df_calc['Low'] - prev_close).abs()
  tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
  df_calc['ATR_14'] = tr.ewm(com=13, adjust=False).mean()
  df_calc['ATR_Pct'] = (df_calc['ATR_14'] / (df_calc['Close'] + 1e-10)) * 100

  candle_range = df_calc['High'] - df_calc['Low']
  df_calc['Close_Pos_Pct'] = (
      (df_calc['Close'] - df_calc['Low']) / (candle_range + 1e-10)
  ) * 100
  df_calc['NR_Contraction'] = candle_range.shift(1) < (
      candle_range.shift(1).rolling(5, min_periods=3).mean()
  )

  delta = df_calc['Close'].diff()
  gain = delta.clip(lower=0)
  loss = -delta.clip(upper=0)
  avg_gain = gain.ewm(com=13, adjust=False).mean()
  avg_loss = loss.ewm(com=13, adjust=False).mean()
  rs = avg_gain / (avg_loss + 1e-10)
  df_calc['RSI'] = 100 - (100 / (1 + rs))

  window_size = max(10, min(500, len(df_calc) - 2))
  df_calc['Max_500_High_1d_Ago'] = (
      df_calc['High'].shift(1).rolling(window=window_size, min_periods=1).max()
  )
  df_calc['Low_5d'] = df_calc['Low'].rolling(window=5).min()

  # Chartink EXTRADAY helpers:
  max_2_20d_ago = df_calc['High'].shift(20).rolling(2, min_periods=1).max()
  max_200_31d_ago = df_calc['High'].shift(31).rolling(200, min_periods=1).max()
  df_calc['Chartink_Max_Rule'] = max_2_20d_ago >= max_200_31d_ago

  real_body_top = df_calc[['Open', 'Close']].max(axis=1)
  upper_wick = df_calc['High'] - real_body_top
  df_calc['Wick_Ratio'] = upper_wick / (candle_range + 1e-10)

  df_w = df_calc[['High']].resample('W-FRI').max()
  w_max_8 = df_w['High'].rolling(8, min_periods=1).max()
  w_max_52 = df_w['High'].rolling(52, min_periods=1).max()
  df_calc['Weekly_Breakout'] = (
      (w_max_8 >= w_max_52)
      .shift(1)
      .reindex(df_calc.index, method='ffill')
      .fillna(False)
      .astype(bool)
  )

  return df_calc


def _apply_extra_quality_filters(signal, df_calc, cfg, nifty_bull_series=None):
  signal = signal.fillna(False).astype(bool)
  if cfg.get('use_trend_filter', False):
    signal = signal & (
        (df_calc['Close'] > df_calc['EMA_20'])
        & (df_calc['EMA_50'] > df_calc['EMA_200'])
    ).fillna(False)
  if cfg.get('use_ema20_ext_cap', False):
    max_ext = 1.0 + (float(cfg.get('max_ema20_ext_pct', 15.0)) / 100.0)
    signal = (
        signal & (df_calc['Close'] <= (df_calc['EMA_20'] * max_ext))
    ).fillna(False)
  if cfg.get('use_atr_cap', False):
    signal = (
        signal & (df_calc['ATR_Pct'] <= float(cfg.get('max_atr_pct', 8.0)))
    ).fillna(False)
  min_cp = float(cfg.get('min_close_pos', 0.0))
  if min_cp > 0:
    signal = signal & (df_calc['Close_Pos_Pct'] >= min_cp).fillna(False)
  if cfg.get('use_gap_cap', False):
    signal = (
        signal & (df_calc['Gap_Pct'] <= float(cfg.get('max_gap_pct', 4.0)))
    ).fillna(False)
  if cfg.get('use_nr_contraction', False):
    signal = signal & df_calc['NR_Contraction'].fillna(False).astype(bool)
  if cfg.get('use_nifty_regime_gate', False):
    aligned = _normalize_bool_series(nifty_bull_series, df_calc.index)
    signal = signal & aligned
  return signal.astype(bool)


def build_signal_series(
    df_calc,
    volume_multiplier=2.2,
    rsi_filter=58,
    turnover_limit=3,
    formula_version='Version 2',
    formula_config=None,
    apply_config_to_all_versions=True,
    nifty_bull_series=None,
):
  cfg = {**DEFAULT_FORMULA_CONFIG, **(formula_config or {})}
  turnover_floor = (
      float(cfg['turnover_inr'])
      if apply_config_to_all_versions
      else float(turnover_limit) * 10000000.0
  )
  min_close_val = (
      float(cfg['min_close']) if apply_config_to_all_versions else 20.0
  )
  pct_min_val = (
      float(cfg['pct_min'])
      if apply_config_to_all_versions
      else (2.0 if 'Version 3' in formula_version else 1.0)
  )
  pct_max_val = (
      float(cfg['pct_max']) if apply_config_to_all_versions else 12.0
  )
  ret_min_val = (
      float(cfg['return_20d_min']) if apply_config_to_all_versions else 2.0
  )
  wick_max_val = (
      float(cfg['wick_ratio_max'])
      if apply_config_to_all_versions
      else (0.20 if 'Version 3' in formula_version else 0.25)
  )
  rsi_max_val = float(cfg['rsi_max']) if apply_config_to_all_versions else 75.0
  accum_min_val = (
      float(cfg['accum_min'])
      if apply_config_to_all_versions
      else (1.8 if 'Version 3' in formula_version else 1.5)
  )

  if 'Version 3' in formula_version:
    cond_no_wick = df_calc['Wick_Ratio'] <= wick_max_val
    cond_breakout = df_calc['Close'] > df_calc['High_20_Prev']
    cond1 = df_calc['Close'] >= min_close_val
    cond2 = (df_calc['Pct_Change'] >= pct_min_val) & (
        df_calc['Pct_Change'] <= pct_max_val
    )
    cond3 = df_calc['Volume'] > (df_calc['Vol_SMA20'] * float(volume_multiplier))
    cond4 = df_calc['Return_20d'] >= ret_min_val
    cond5 = df_calc['Turnover'] > turnover_floor
    cond8 = (df_calc['RSI'] >= float(rsi_filter)) & (
        df_calc['RSI'] <= rsi_max_val
    )
    cond9 = (df_calc['Close'] > df_calc['EMA_20']) & (
        df_calc['EMA_20'] > df_calc['EMA_50']
    )
    cond_accum = df_calc['Accum_Ratio_10d'] >= accum_min_val
    cond_ema200 = df_calc['Close'] >= (df_calc['EMA_200'] * 1.10)
    signal = (
        cond1
        & cond2
        & cond3
        & cond4
        & cond5
        & cond8
        & cond9
        & cond_accum
        & cond_no_wick
        & cond_breakout
        & df_calc['Weekly_Breakout']
        & cond_ema200
    )
    if apply_config_to_all_versions and cfg.get('use_500d_high', False):
      signal = signal & (df_calc['Close'] >= df_calc['Max_500_High_1d_Ago'])
    if apply_config_to_all_versions and cfg.get('use_chartink_max_rule', False):
      signal = signal & df_calc['Chartink_Max_Rule']
    if apply_config_to_all_versions:
      signal = _apply_extra_quality_filters(
          signal, df_calc, cfg, nifty_bull_series=nifty_bull_series
      )
    return signal.fillna(False).astype(bool)

  if 'Version 1' in formula_version or formula_version == 'v1':
    cond_no_wick = df_calc['Wick_Ratio'] <= wick_max_val
    cond_breakout = df_calc['Close'] > df_calc['High_20_Prev']
    cond1 = df_calc['Close'] >= min_close_val
    cond2 = (df_calc['Pct_Change'] >= pct_min_val) & (
        df_calc['Pct_Change'] <= pct_max_val
    )
    cond3 = df_calc['Volume'] > (df_calc['Vol_SMA20'] * float(volume_multiplier))
    cond4 = df_calc['Return_20d'] >= ret_min_val
    cond5 = df_calc['Turnover'] > turnover_floor
    cond7 = (
        (df_calc['Close'] >= df_calc['Max_500_High_1d_Ago'])
        if cfg.get('use_500d_high', True)
        else True
    )
    cond8 = (df_calc['RSI'] >= float(rsi_filter)) & (
        df_calc['RSI'] <= rsi_max_val
    )
    cond9 = df_calc['Close'] > df_calc['EMA_20']
    cond10 = df_calc['EMA_50'] > df_calc['EMA_200']
    cond12 = df_calc['Close'] <= (df_calc['EMA_20'] * 1.15)
    cond_accum = df_calc['Accum_Ratio_10d'] >= accum_min_val
    signal = (
        cond1
        & cond2
        & cond3
        & cond4
        & cond5
        & cond7
        & cond8
        & cond9
        & cond10
        & cond12
        & cond_accum
        & cond_no_wick
        & cond_breakout
    )
    if apply_config_to_all_versions and cfg.get('use_chartink_max_rule', False):
      signal = signal & df_calc['Chartink_Max_Rule']
    if apply_config_to_all_versions:
      signal = _apply_extra_quality_filters(
          signal, df_calc, cfg, nifty_bull_series=nifty_bull_series
      )
    return signal.fillna(False).astype(bool)

  if 'Version 4' in formula_version or 'Chartink' in formula_version:
    cond_close = df_calc['Close'] >= float(cfg['min_close'])
    cond_pct = (df_calc['Pct_Change'] >= float(cfg['pct_min'])) & (
        df_calc['Pct_Change'] <= float(cfg['pct_max'])
    )
    cond_vol = df_calc['Volume'] > (df_calc['Vol_SMA20'] * float(cfg['vol_mult']))
    cond_ret20 = df_calc['Return_20d'] >= float(cfg['return_20d_min'])
    cond_turn = df_calc['Turnover'] > float(cfg['turnover_inr'])
    cond_wick = df_calc['Wick_Ratio'] <= float(cfg['wick_ratio_max'])
    cond_rsi = (df_calc['RSI'] >= float(cfg['rsi_min'])) & (
        df_calc['RSI'] <= float(cfg['rsi_max'])
    )
    cond_accum = df_calc['Accum_Ratio_10d'] >= float(cfg['accum_min'])

    signal = (
        cond_close
        & cond_pct
        & cond_vol
        & cond_ret20
        & cond_turn
        & cond_wick
        & cond_rsi
        & cond_accum
    )
    if cfg.get('use_500d_high', True):
      signal = signal & (df_calc['Close'] >= df_calc['Max_500_High_1d_Ago'])
    if cfg.get('use_chartink_max_rule', True):
      signal = signal & df_calc['Chartink_Max_Rule']
    signal = _apply_extra_quality_filters(
        signal, df_calc, cfg, nifty_bull_series=nifty_bull_series
    )
    return signal.fillna(False).astype(bool)

  # Default: Version 2
  cond_no_wick = df_calc['Wick_Ratio'] <= wick_max_val
  cond_breakout = df_calc['Close'] > df_calc['High_20_Prev']
  cond1 = df_calc['Close'] >= min_close_val
  cond2 = (df_calc['Pct_Change'] >= pct_min_val) & (
      df_calc['Pct_Change'] <= pct_max_val
  )
  cond3 = df_calc['Volume'] > (df_calc['Vol_SMA20'] * float(volume_multiplier))
  cond4 = df_calc['Return_20d'] >= ret_min_val
  cond5 = df_calc['Turnover'] > turnover_floor
  cond8 = (df_calc['RSI'] >= float(rsi_filter)) & (df_calc['RSI'] <= rsi_max_val)
  cond9 = df_calc['Close'] > df_calc['EMA_20']
  cond_accum = df_calc['Accum_Ratio_10d'] >= accum_min_val
  signal = (
      cond1
      & cond2
      & cond3
      & cond4
      & cond5
      & cond8
      & cond9
      & cond_accum
      & cond_no_wick
      & cond_breakout
  )
  if apply_config_to_all_versions and cfg.get('use_500d_high', False):
    signal = signal & (df_calc['Close'] >= df_calc['Max_500_High_1d_Ago'])
  if apply_config_to_all_versions and cfg.get('use_chartink_max_rule', False):
    signal = signal & df_calc['Chartink_Max_Rule']
  if apply_config_to_all_versions:
    signal = _apply_extra_quality_filters(
        signal, df_calc, cfg, nifty_bull_series=nifty_bull_series
    )
  return signal.fillna(False).astype(bool)


def analyze_single_ticker(
    ticker,
    df,
    volume_multiplier=2.2,
    rsi_filter=58,
    turnover_limit=3,
    formula_version='Version 2',
    formula_config=None,
    apply_config_to_all_versions=True,
    nifty_bull_series=None,
):
  try:
    req_len = 200 if 'Version 3' in formula_version else 50
    if len(df) < req_len:
      return None

    ret_days = (formula_config or {}).get('return_period_days', 20)
    df_calc = compute_indicator_dataframe(df, return_period_days=ret_days)
    if len(df_calc) < req_len:
      return None

    df_calc['Signal'] = build_signal_series(
        df_calc,
        volume_multiplier=volume_multiplier,
        rsi_filter=rsi_filter,
        turnover_limit=turnover_limit,
        formula_version=formula_version,
        formula_config=formula_config,
        apply_config_to_all_versions=apply_config_to_all_versions,
        nifty_bull_series=nifty_bull_series,
    )

    is_signal = (
        bool(df_calc['Signal'].values[-1])
        if not df_calc['Signal'].empty
        else False
    )
    last_close_val = (
        df_calc['Close'].values[-1] if not df_calc['Signal'].empty else None
    )

    if is_signal and pd.notna(last_close_val):
      entry = float(last_close_val)
      sl = (
          float(df_calc['Low_5d'].values[-1])
          if pd.notna(df_calc['Low_5d'].values[-1])
          else entry * 0.95
      )
      if sl >= entry or (entry - sl) / entry < 0.005:
        sl = entry * 0.965
      risk = entry - sl
      target = entry + (2 * risk)

      curr_vol = float(df_calc['Volume'].values[-1])
      avg_vol = float(df_calc['Vol_SMA20'].values[-1])
      vol_spike = curr_vol / avg_vol if avg_vol > 0 else 0
      buying_surge_pct = ((curr_vol - avg_vol) / (avg_vol + 1e-10)) * 100
      accum_ratio = (
          float(df_calc['Accum_Ratio_10d'].values[-1])
          if pd.notna(df_calc['Accum_Ratio_10d'].values[-1])
          else 1.0
      )
      atr_pct = (
          float(df_calc['ATR_Pct'].values[-1])
          if pd.notna(df_calc['ATR_Pct'].values[-1])
          else 0.0
      )

      day_high = float(df_calc['High'].values[-1])
      day_low = float(df_calc['Low'].values[-1])
      day_range = day_high - day_low
      close_pos = ((entry - day_low) / day_range * 100) if day_range > 0 else 50

      threshold_pos = 87.0 if 'Version 3' in formula_version else 90.0

      if close_pos >= threshold_pos and buying_surge_pct >= 200.0:
        exec_rank = '🥇 Rank 1 (Top Winner)'
        entry_window = '9:15 AM - 9:30 AM'
        exec_condition = f'Hold above ₹{round(entry, 2)}'
      elif close_pos >= (threshold_pos - 5) and buying_surge_pct >= 150.0:
        exec_rank = '🥈 Rank 2 (High Priority)'
        entry_window = '9:20 AM - 9:35 AM'
        exec_condition = f'Break & Hold above ₹{round(entry, 2)}'
      else:
        exec_rank = '🥉 Rank 3 (Wait & Watch)'
        entry_window = '9:30 AM - 9:45 AM'
        exec_condition = f'15-Min Candle Close above ₹{round(entry, 2)}'

      bonus_score = 0
      if close_pos >= threshold_pos and vol_spike >= 2.5:
        alert_type = '⭐ Ultimate Explosive Setup'
        bonus_score = 30
      elif accum_ratio >= 2.0 and vol_spike >= 2.0:
        alert_type = '🔥 Massive Heavy Buying'
      elif accum_ratio >= 1.8:
        alert_type = '🧱 Steady Accumulation'
      else:
        alert_type = '✅ Normal Signal'

      rsi_val = (
          float(df_calc['RSI'].values[-1])
          if pd.notna(df_calc['RSI'].values[-1])
          else 50.0
      )
      total_score = round(
          rsi_val
          + (vol_spike * 5)
          + (accum_ratio * 10)
          + (close_pos / 2)
          + bonus_score,
          2,
      )

      return [{
          'Symbol': ticker.replace('.NS', ''),
          'Version': formula_version,
          'Execution Rank': exec_rank,
          'Entry Window': entry_window,
          'Execution Condition': exec_condition,
          'Alert': alert_type,
          'Entry Price (₹)': round(entry, 2),
          'Stop Loss (₹)': round(sl, 2),
          'Target Price (₹)': round(target, 2),
          'Day Change (%)': round(float(df_calc['Pct_Change'].values[-1]), 2),
          'RSI': round(rsi_val, 2),
          'ATR (%)': round(atr_pct, 2),
          'Vol Spike (x)': round(vol_spike, 1),
          'Accum Ratio (10d)': round(accum_ratio, 2),
          'Continuation Score (%)': round(close_pos, 1),
          'Massive Buying Surge (%)': round(buying_surge_pct, 1),
          'Score': total_score,
      }]
  except Exception:
    return None
  return None


def filter_ideal_breakout_stock(
    df, formula_version='Version 2', formula_config=None
):
  if df.empty:
    return pd.DataFrame()
  cfg = {**DEFAULT_FORMULA_CONFIG, **(formula_config or {})}
  cond_alert = df['Alert'].str.contains('⭐|Ultimate', na=False, regex=True)

  if 'Version 3' in formula_version:
    cond_cont = df['Continuation Score (%)'] > 87
    cond_surge = (df['Massive Buying Surge (%)'] > 150) & (
        df['Massive Buying Surge (%)'] < 900
    )
    cond_vol = (df['Vol Spike (x)'] >= 3.0) & (df['Vol Spike (x)'] < 9.5)
    cond_accum = (df['Accum Ratio (10d)'] > 1.8) & (
        df['Accum Ratio (10d)'] < 15.0
    )
    cond_rsi = (df['RSI'] > 62) & (df['RSI'] <= float(cfg['rsi_max']))
  elif 'Version 4' in formula_version or 'Chartink' in formula_version:
    cond_cont = df['Continuation Score (%)'] >= max(
        75, float(cfg.get('min_close_pos', 70))
    )
    cond_surge = df['Massive Buying Surge (%)'] >= 0
    cond_vol = df['Vol Spike (x)'] >= float(cfg['vol_mult'])
    cond_accum = df['Accum Ratio (10d)'] >= max(1.4, float(cfg['accum_min']))
    cond_rsi = (df['RSI'] >= float(cfg['rsi_min'])) & (
        df['RSI'] <= float(cfg['rsi_max'])
    )
  else:
    cond_cont = df['Continuation Score (%)'] > 80
    cond_surge = df['Massive Buying Surge (%)'] > 120
    cond_vol = df['Vol Spike (x)'] > 2.2
    cond_accum = df['Accum Ratio (10d)'] > 1.6
    cond_rsi = (df['RSI'] >= 58) & (df['RSI'] <= min(72.0, float(cfg['rsi_max'])))

  ideal_df = df[
      cond_alert & cond_cont & cond_surge & cond_vol & cond_accum & cond_rsi
  ].copy()
  if not ideal_df.empty:
    return ideal_df.sort_values(by='Score', ascending=False).reset_index(
        drop=True
    )
  return pd.DataFrame()


def _passes_ideal_backtest(
    close_pos,
    buying_surge_pct,
    vol_spike,
    accum_ratio,
    rsi_val,
    formula_version,
    formula_config=None,
):
  cfg = {**DEFAULT_FORMULA_CONFIG, **(formula_config or {})}
  if 'Version 3' in formula_version:
    return (
        close_pos > 87
        and (150 < buying_surge_pct < 900)
        and (3.0 <= vol_spike < 9.5)
        and (1.8 < accum_ratio < 15.0)
        and (62 < rsi_val <= float(cfg['rsi_max']))
    )
  if 'Version 4' in formula_version or 'Chartink' in formula_version:
    return (
        close_pos >= max(75, float(cfg.get('min_close_pos', 70)))
        and buying_surge_pct >= 0
        and vol_spike >= float(cfg['vol_mult'])
        and accum_ratio >= max(1.4, float(cfg['accum_min']))
        and (float(cfg['rsi_min']) <= rsi_val <= float(cfg['rsi_max']))
    )
  return (
      close_pos > 80
      and buying_surge_pct > 120
      and vol_spike > 2.2
      and accum_ratio > 1.6
      and (58 <= rsi_val <= min(72.0, float(cfg['rsi_max'])))
  )


# ==============================================================================
# BACKTESTING ENGINE: VERSION-SELECTABLE HISTORICAL SERIAL NO. 1 ROADMAP
# ==============================================================================
def run_3month_backtest(
    master_data,
    backtest_days=60,
    formula_version='Version 3 (Weekly Breakout & High Win-Rate Filters)',
    formula_config=None,
    volume_multiplier=3.0,
    rsi_filter=62,
    turnover_limit=3,
    strict_ideal_only=True,
    apply_config_to_all_versions=True,
    nifty_bull_series=None,
    eval_mode='Next Day Close',
):
  if not master_data:
    return pd.DataFrame()

  all_dates = set()
  for ticker, df in master_data.items():
    if len(df) >= 200:
      norm_idx = _normalize_date_index(df.index)
      all_dates.update(norm_idx[~norm_idx.isna()].tolist())

  sorted_dates = sorted(list(all_dates))
  if len(sorted_dates) < backtest_days:
    test_dates = sorted_dates[200:] if len(sorted_dates) > 200 else sorted_dates
  else:
    test_dates = sorted_dates[-backtest_days:]

  daily_candidates = {d: [] for d in test_dates}
  ret_days = (formula_config or {}).get('return_period_days', 20)

  for ticker, df in master_data.items():
    if len(df) < 200:
      continue

    df_calc = compute_indicator_dataframe(df, return_period_days=ret_days)
    if len(df_calc) < 200:
      continue

    df_calc['Signal'] = build_signal_series(
        df_calc,
        volume_multiplier=volume_multiplier,
        rsi_filter=rsi_filter,
        turnover_limit=turnover_limit,
        formula_version=formula_version,
        formula_config=formula_config,
        apply_config_to_all_versions=apply_config_to_all_versions,
        nifty_bull_series=nifty_bull_series,
    )

    signal_indices = df_calc[df_calc['Signal']].index

    for dt in signal_indices:
      if dt not in daily_candidates:
        continue

      idx = df_calc.index.get_loc(dt)
      if isinstance(idx, slice):
        idx = idx.start
      row = df_calc.iloc[idx]

      entry = float(row['Close'])
      sl = float(row['Low_5d']) if pd.notna(row['Low_5d']) else entry * 0.95
      if sl >= entry or (entry - sl) / entry < 0.005:
        sl = entry * 0.965
      risk = entry - sl
      target = entry + (2 * risk)

      curr_vol = float(row['Volume'])
      avg_vol = float(row['Vol_SMA20'])
      vol_spike = curr_vol / avg_vol if avg_vol > 0 else 0
      buying_surge_pct = ((curr_vol - avg_vol) / (avg_vol + 1e-10)) * 100
      accum_ratio = (
          float(row['Accum_Ratio_10d'])
          if pd.notna(row['Accum_Ratio_10d'])
          else 1.0
      )

      day_high = float(row['High'])
      day_low = float(row['Low'])
      day_range = day_high - day_low
      close_pos = ((entry - day_low) / day_range * 100) if day_range > 0 else 50
      rsi_val = float(row['RSI']) if pd.notna(row['RSI']) else 50.0

      if strict_ideal_only and not _passes_ideal_backtest(
          close_pos=close_pos,
          buying_surge_pct=buying_surge_pct,
          vol_spike=vol_spike,
          accum_ratio=accum_ratio,
          rsi_val=rsi_val,
          formula_version=formula_version,
          formula_config=formula_config,
      ):
        continue

      threshold_pos = 87.0 if 'Version 3' in formula_version else 90.0
      bonus_score = (
          30 if (close_pos >= threshold_pos and vol_spike >= 2.5) else 0
      )
      total_score = round(
          rsi_val
          + (vol_spike * 5)
          + (accum_ratio * 10)
          + (close_pos / 2)
          + bonus_score,
          2,
      )

      future_df = df_calc.iloc[idx + 1 : idx + 3]
      max_future_high = (
          future_df['High'].max() if not future_df.empty else entry
      )
      max_gain_pct = round(((max_future_high - entry) / entry) * 100, 2)

      if idx + 1 < len(df_calc):
        next_day = df_calc.iloc[idx + 1]
        next_high = round(float(next_day['High']), 2)
        next_low = round(float(next_day['Low']), 2)
        next_pnl_pct = round(
            ((float(next_day['Close']) - entry) / entry) * 100, 2
        )
      else:
        next_high = round(entry, 2)
        next_low = round(entry, 2)
        next_pnl_pct = 0.0

      if eval_mode == 'SL / Target Hit (2R)':
        hit_sl = (not future_df.empty) and (float(future_df['Low'].min()) <= sl)
        hit_tgt = (not future_df.empty) and (
            float(future_df['High'].max()) >= target
        )
        if hit_tgt and not hit_sl:
          is_win = True
          outcome = '🟢 Target Hit (+2R)'
        elif hit_sl:
          is_win = False
          outcome = '🔴 SL Hit (-1R)'
        else:
          is_win = next_pnl_pct > 0
          outcome = '🟢 Open Profit (+)' if is_win else '🔴 Open Loss (-)'
      elif eval_mode == '2-Day Max High':
        is_win = max_gain_pct > 0
        outcome = '🟢 2D High (+)' if is_win else '🔴 Flat/Loss (-)'
      else:
        is_win = next_pnl_pct > 0
        outcome = '🟢 Next Day Profit (+)' if is_win else '🔴 Next Day Loss (-)'

      daily_candidates[dt].append({
          'Date': dt.strftime('%Y-%m-%d'),
          'Version': formula_version,
          'Serial #1 Symbol': ticker.replace('.NS', ''),
          'Score': total_score,
          'Entry Price (₹)': round(entry, 2),
          'Stop Loss (₹)': round(sl, 2),
          'Target Price (₹)': round(target, 2),
          'Next High (₹)': next_high,
          'Next Low (₹)': next_low,
          'Next Day PnL (%)': f'{next_pnl_pct:+}%',
          'RSI': round(rsi_val, 1),
          'Vol Spike': f'{round(vol_spike, 1)}x',
          'Accum Ratio (10d)': round(accum_ratio, 2),
          'Massive Buying Surge (%)': round(buying_surge_pct, 1),
          'Max Gain (Next 2 Days)': f'+{max_gain_pct}%',
          'Outcome': outcome,
      })

  rank_1_history = []
  for dt in test_dates:
    candidates = daily_candidates.get(dt, [])
    if candidates:
      sorted_cands = sorted(candidates, key=lambda x: x['Score'], reverse=True)
      rank_1_history.append(sorted_cands[0])

  return pd.DataFrame(rank_1_history)


# ==============================================================================
# OPTIMIZED ULTRA-FAST & ANTI-BLOCKING DOWNLOADER
# ==============================================================================
def download_market_data_safe(
    tickers,
    period='1y',
    interval='1d',
    chunk_size=40,
    sleep_sec=0.5,
    progress_bar=None,
    status_text=None,
):
  cached_master = {}
  total_tickers = len(tickers)
  if total_tickers == 0:
    return cached_master

  ticker_chunks = [
      tickers[i : i + chunk_size] for i in range(0, len(tickers), chunk_size)
  ]
  total_chunks = len(ticker_chunks)

  def process_chunk(chunk):
    local_data = {}
    for attempt in range(3):
      try:
        raw_data = yf.download(
            tickers=chunk,
            period=period,
            interval=interval,
            progress=False,
            group_by='ticker',
            threads=True,
            timeout=15,
            session=session,
        )
        if raw_data.empty:
          break

        for ticker in chunk:
          try:
            if isinstance(raw_data.columns, pd.MultiIndex):
              if ticker in raw_data.columns.get_level_values(0):
                t_data = raw_data.xs(
                    ticker, axis=1, level=0, drop_level=True
                ).copy()
              elif ticker in raw_data.columns.get_level_values(1):
                t_data = raw_data.xs(
                    ticker, axis=1, level=1, drop_level=True
                ).copy()
              else:
                continue
            else:
              t_data = raw_data.copy()

            t_data = t_data.dropna(
                subset=['Open', 'High', 'Low', 'Close', 'Volume']
            )
            t_data = t_data[t_data['Volume'] > 0]
            if not t_data.empty and len(t_data) >= 50:
              t_data.index = _normalize_date_index(t_data.index)
              t_data = t_data[~t_data.index.isna()]
              t_data = t_data[~t_data.index.duplicated(keep='last')].sort_index()
              local_data[ticker] = t_data
          except Exception:
            continue
        break
      except Exception as e:
        if 'Rate' in str(e) or '429' in str(e):
          time.sleep(3 * (attempt + 1))
        else:
          time.sleep(1)
    return local_data

  completed_chunks = 0
  completed_tickers = 0

  with ThreadPoolExecutor(max_workers=5) as executor:
    futures = {
        executor.submit(process_chunk, chunk): chunk for chunk in ticker_chunks
    }
    for future in as_completed(futures):
      chunk_tickers = futures[future]
      res = future.result()
      if res:
        cached_master.update(res)

      completed_chunks += 1
      completed_tickers += len(chunk_tickers)
      pct = min(100, int((completed_chunks / total_chunks) * 100))

      msg = (
          f'⏳ Downloading market data: {pct}%'
          f' ({min(completed_tickers, total_tickers)}/{total_tickers} stocks)'
      )
      if IS_HEADLESS:
        log_msg(msg, 'info')
      else:
        if status_text:
          status_text.text(msg)
        if progress_bar:
          progress_bar.progress(pct / 100.0)

      time.sleep(sleep_sec)

  return cached_master


# --- MARKET HOURS CHECK LOGIC (8:00 AM to 4:00 PM IST) ---
def is_market_hours():
  ist = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
  now = datetime.datetime.now(ist)

  if now.weekday() >= 5:
    return False, 'Weekend (Saturday/Sunday) - Market Closed'

  start_time = now.replace(hour=8, minute=0, second=0, microsecond=0)
  end_time = now.replace(hour=16, minute=0, second=0, microsecond=0)

  if start_time <= now <= end_time:
    return True, 'Market Hours Active'
  elif now < start_time:
    return (
        False,
        f"Market Hours not started yet (Current IST: {now.strftime('%H:%M:%S')})",
    )
  else:
    return False, f"Market Hours ended (Current IST: {now.strftime('%H:%M:%S')})"


# ==============================================================================
# MODE 1: HEADLESS / BACKGROUND SCANNER EXECUTION
# ==============================================================================
def run_headless_scan():
  log_msg('🚀 Starting Background Headless Market Scanner...', 'info')
  is_active, reason = is_market_hours()
  if not is_active:
    log_msg(f'⏸️ Skipping Scan: {reason}', 'warning')
    return

  nifty = fetch_nifty_market_status()
  nifty_hist = fetch_nifty_history_series(period='1y')
  nifty_bull = nifty_hist['Bull_20'] if not nifty_hist.empty else None
  log_msg(
      f"Nifty Status: {nifty['status']} | S1: ₹{nifty['s1']} | R1:"
      f" ₹{nifty['r1']}",
      'info',
  )

  tickers = fetch_mega_nse_universe()
  cached_master = download_market_data_safe(
      tickers, period='1y', interval='1d', chunk_size=40, sleep_sec=0.5
  )
  if not cached_master:
    log_msg('❌ No stock data downloaded.', 'error')
    return

  results = []
  with ThreadPoolExecutor(max_workers=6) as executor:
    futures = {
        executor.submit(
            analyze_single_ticker,
            ticker,
            df,
            2.2,
            58,
            3,
            'Version 2',
            DEFAULT_FORMULA_CONFIG,
            True,
            nifty_bull,
        ): ticker
        for ticker, df in cached_master.items()
    }
    for future in as_completed(futures):
      res = future.result()
      if res:
        results.extend(res)

  res_df = pd.DataFrame(results)
  if res_df.empty:
    log_msg('No breakout signals found in this pass.', 'info')
    return

  already_sent = get_already_sent_stocks()
  alert_candidates = filter_ideal_breakout_stock(res_df)

  for _, row in alert_candidates.iterrows():
    symbol = row['Symbol']
    if symbol not in already_sent:
      ok = send_email_alert(
          symbol=symbol,
          entry=row['Entry Price (₹)'],
          sl=row['Stop Loss (₹)'],
          target=row['Target Price (₹)'],
          score=row['Score'],
          rank=row['Execution Rank'],
          window=row['Entry Window'],
          condition=row['Execution Condition'],
      )
      if ok:
        mark_stock_as_sent(symbol)


# ==============================================================================
# MODE 2: STREAMLIT WEB APP EXECUTION
# ==============================================================================
def run_streamlit_app():
  st.set_page_config(
      page_title='Ashiyana Dashboard Pro Max 🚀', page_icon='📈', layout='wide'
  )

  if 'live_results' not in st.session_state:
    st.session_state['live_results'] = pd.DataFrame()
  if 'sent_email_alerts' not in st.session_state:
    st.session_state['sent_email_alerts'] = set()
  if 'backtest_history' not in st.session_state:
    st.session_state['backtest_history'] = pd.DataFrame()

  @st.cache_data(ttl=1800, show_spinner=False)
  def cached_nifty_status():
    return fetch_nifty_market_status()

  @st.cache_data(ttl=1800, show_spinner=False)
  def cached_nifty_series():
    df_n = fetch_nifty_history_series(period='1y')
    if df_n.empty or 'Bull_20' not in df_n.columns:
      return None
    return df_n['Bull_20'].astype(bool)

  @st.cache_data(persist='disk', show_spinner=False)
  def cached_universe():
    return fetch_mega_nse_universe()

  @st.cache_data(ttl=900, show_spinner=False)
  def download_all_market_data(tickers):
    status_text = st.empty()
    progress_bar = st.progress(0)
    cached_master = download_market_data_safe(
        tickers,
        period='1y',
        interval='1d',
        chunk_size=40,
        sleep_sec=0.5,
        progress_bar=progress_bar,
        status_text=status_text,
    )
    status_text.empty()
    progress_bar.empty()
    return cached_master

  st.title('Ashiyana Dashboard Pro Max 🚀')
  st.caption(
      'Engine Upgraded ⚙️ (NIFTY 50 Regime Gate, Gap & NR Filters,'
      ' Version-Selectable Backtest & Chartink EXTRADAY Support ⚡)'
  )

  nifty_info = cached_nifty_status()
  nifty_bull_series = cached_nifty_series()

  if nifty_info['is_bullish']:
    st.success(
        f"### 🟢 NIFTY 50 TREND STATUS: **{nifty_info['status']}**\n\n"
        f"**Nifty 50 Close:** ₹{nifty_info['nifty_close']} | **20 EMA:**"
        f" ₹{nifty_info['nifty_ema20']} | **Strength:** +{nifty_info['pct_diff']}%"
        ' above EMA.'
    )
  else:
    st.error(
        f"### 🔴 NIFTY 50 TREND STATUS: **{nifty_info['status']}**\n\n"
        f"**Nifty 50 Close:** ₹{nifty_info['nifty_close']} | **20 EMA:**"
        f" ₹{nifty_info['nifty_ema20']} | **Weakness:** {nifty_info['pct_diff']}%"
        ' below EMA.'
    )

  st.sidebar.header('⚙️ Pro Scanner Controls')
  formula_version = st.sidebar.selectbox(
      '📊 Strategy Formula Version', FORMULA_VERSIONS, index=3
  )
  default_rsi = 62 if 'Version 3' in formula_version else 58
  rsi_filter = st.sidebar.slider('Minimum RSI', 45, 80, default_rsi)

  default_vol = (
      3.0
      if 'Version 3' in formula_version
      else (1.0 if 'Version 4' in formula_version else 2.2)
  )
  volume_multiplier = st.sidebar.slider(
      'Volume Shock Multiplier', 0.5, 5.0, default_vol, step=0.1
  )
  min_turnover = st.sidebar.number_input(
      'Minimum Daily Turnover (₹ Crores)', min_value=1, max_value=100, value=50
  )

  with st.sidebar.expander('🧪 Modify Formula Rules (Chartink Style)', expanded=True):
    min_close = st.number_input('Min Close (₹)', min_value=1.0, value=20.0, step=5.0)
    pct_min = st.number_input('Min Daily % Change', min_value=-20.0, value=1.0, step=0.5)
    pct_max = st.number_input('Max Daily % Change', min_value=1.0, value=11.0, step=0.5)
    return_period_days = st.number_input(
        'Return Period (Days)',
        min_value=1,
        max_value=250,
        value=20,
        step=1,
    )
    return_20d_min = st.number_input(
        f'Min {int(return_period_days)}-Day Return (%)',
        min_value=-50.0,
        value=3.0,
        step=0.5,
    )
    turnover_inr = st.number_input(
        'Min Turnover (₹ exact, e.g. 50Cr)',
        min_value=1000000,
        value=500000000,
        step=10000000,
    )
    wick_ratio_max = st.number_input(
        'Max Upper Wick Ratio',
        min_value=0.00,
        max_value=1.00,
        value=0.25,
        step=0.01,
        format='%.2f',
    )
    rsi_max = st.slider('Maximum RSI', 65, 95, 75, step=1)
    accum_min = st.number_input(
        'Min 10d Accum Ratio', min_value=0.5, max_value=5.0, value=1.5, step=0.1
    )
    use_500d_high = st.checkbox('Close >= 1d ago Max(500, High)', value=True)
    use_chartink_max_rule = st.checkbox(
        'Max(2, 20d ago High) >= Max(200, 31d ago High)', value=True
    )

    st.markdown('**🛡️ Extra Quality & Risk Filters**')
    use_trend_filter = st.checkbox(
        'Trend Filter (Close > EMA20 & EMA50 > EMA200)', value=True
    )
    use_ema20_ext_cap = st.checkbox('Cap Distance from 20 EMA', value=True)
    max_ema20_ext_pct = st.slider(
        'Max Distance from 20 EMA (%)', 5.0, 35.0, 15.0, step=1.0
    )
    use_atr_cap = st.checkbox('Cap Volatility (ATR 14 %)', value=True)
    max_atr_pct = st.slider('Max ATR(14) %', 2.0, 15.0, 8.0, step=0.5)
    min_close_pos = st.slider(
        'Min Day Close Position (%)', 0.0, 95.0, 70.0, step=5.0
    )
    use_nifty_regime_gate = st.checkbox(
        'NIFTY Regime Gate (Nifty > 20 EMA)', value=True
    )
    use_gap_cap = st.checkbox('Cap Gap-Up Exhaustion', value=True)
    max_gap_pct = st.slider('Max Gap-Up (%)', 1.0, 10.0, 4.0, step=0.5)
    use_nr_contraction = st.checkbox(
        'Prior-Day Range Contraction (NR)', value=False
    )

  formula_config = {
      'min_close': min_close,
      'pct_min': pct_min,
      'pct_max': pct_max,
      'vol_mult': volume_multiplier,
      'return_period_days': int(return_period_days),
      'return_20d_min': return_20d_min,
      'turnover_inr': turnover_inr,
      'use_500d_high': use_500d_high,
      'use_chartink_max_rule': use_chartink_max_rule,
      'wick_ratio_max': float(wick_ratio_max),
      'rsi_min': float(rsi_filter),
      'rsi_max': float(rsi_max),
      'accum_min': float(accum_min),
      'use_trend_filter': use_trend_filter,
      'use_ema20_ext_cap': use_ema20_ext_cap,
      'max_ema20_ext_pct': float(max_ema20_ext_pct),
      'use_atr_cap': use_atr_cap,
      'max_atr_pct': float(max_atr_pct),
      'min_close_pos': float(min_close_pos),
      'use_nifty_regime_gate': use_nifty_regime_gate,
      'use_gap_cap': use_gap_cap,
      'max_gap_pct': float(max_gap_pct),
      'use_nr_contraction': use_nr_contraction,
  }

  st.sidebar.markdown('---')
  if st.sidebar.button('🗑️ Clear Cache'):
    download_all_market_data.clear()
    cached_universe.clear()
    cached_nifty_status.clear()
    cached_nifty_series.clear()
    st.session_state.pop('master_market_data', None)
    st.session_state['sent_email_alerts'] = set()
    st.session_state['backtest_history'] = pd.DataFrame()
    st.rerun()

  all_tickers = cached_universe()
  st.sidebar.write(f'Total Active Stocks: **{len(all_tickers)}**')

  if 'master_market_data' not in st.session_state:
    st.sidebar.warning('⚠️ Data not loaded.')
  else:
    st.sidebar.success(
        f"✅ Loaded ({len(st.session_state['master_market_data'])} stocks)"
    )

  if st.sidebar.button('📥 Fetch / Refresh Data'):
    with st.spinner(f'Downloading data for {len(all_tickers)} stocks...'):
      download_all_market_data.clear()
      st.session_state['master_market_data'] = download_all_market_data(
          all_tickers
      )
      st.session_state['live_results'] = pd.DataFrame()
      st.session_state['backtest_history'] = pd.DataFrame()
      st.rerun()

  tab1, tab2 = st.tabs(
      ['⚡ Live Breakout Scanner', '📜 3-Month Backtest History (Rank #1)']
  )

  def compute_analytics():
    results = []
    pool = st.session_state.get('master_market_data', {})
    if not pool:
      return pd.DataFrame()
    with ThreadPoolExecutor(max_workers=8) as executor:
      futures = {
          executor.submit(
              analyze_single_ticker,
              ticker,
              df,
              volume_multiplier,
              rsi_filter,
              min_turnover,
              formula_version,
              formula_config,
              True,
              nifty_bull_series,
          ): ticker
          for ticker, df in pool.items()
      }
      for future in as_completed(futures):
        res = future.result()
        if res:
          results.extend(res)
    return pd.DataFrame(results)

  with tab1:
    st.subheader('⚡ Live Data Collection & Priority Scan')
    if 'master_market_data' not in st.session_state:
      st.info("👈 Please click 'Fetch / Refresh Data' from the sidebar first.")
    else:
      if st.button('🚀 Run Scanner', key='live_btn'):
        with st.spinner('Searching for breakout setups...'):
          st.session_state['live_results'] = compute_analytics()

      res_df = st.session_state.get('live_results', pd.DataFrame())
      if not res_df.empty:
        res_df = res_df.sort_values(by='Score', ascending=False)
        ideal_matches_df = filter_ideal_breakout_stock(
            res_df, formula_version, formula_config=formula_config
        )

        if not ideal_matches_df.empty:
          for _, row in ideal_matches_df.iterrows():
            stock_symbol = row['Symbol']
            if stock_symbol not in st.session_state['sent_email_alerts']:
              sent_status = send_email_alert(
                  symbol=stock_symbol,
                  entry=row['Entry Price (₹)'],
                  sl=row['Stop Loss (₹)'],
                  target=row['Target Price (₹)'],
                  score=row['Score'],
                  rank=row['Execution Rank'],
                  window=row['Entry Window'],
                  condition=row['Execution Condition'],
              )
              if sent_status:
                st.session_state['sent_email_alerts'].add(stock_symbol)

          top_stock_row = ideal_matches_df.iloc[0]
          top_stock = top_stock_row['Symbol']
          chart_data = yf.download(
              f'{top_stock}.NS',
              period='3mo',
              interval='1d',
              progress=False,
              session=session,
          )
          chart_data = flatten_yfinance_df(chart_data).dropna(
              subset=['Open', 'High', 'Low', 'Close', 'Volume']
          )
          if not chart_data.empty:
            fig = go.Figure(
                data=[
                    go.Candlestick(
                        x=chart_data.index,
                        open=chart_data['Open'],
                        high=chart_data['High'],
                        low=chart_data['Low'],
                        close=chart_data['Close'],
                        name='Candlestick',
                    )
                ]
            )
            fig.add_hline(
                y=top_stock_row['Stop Loss (₹)'],
                line_dash='dash',
                line_color='red',
            )
            fig.add_hline(
                y=top_stock_row['Target Price (₹)'],
                line_dash='dash',
                line_color='green',
            )
            fig.update_layout(
                template='plotly_dark',
                title=f'{top_stock} Setup Chart',
                xaxis_rangeslider_visible=False,
            )
            st.plotly_chart(fig)

        st.subheader(f'📊 Active Signals Found: {len(res_df)}')
        st.dataframe(res_df, hide_index=True, use_container_width=True)
      else:
        st.caption(
            "No breakout setups currently active. Click 'Run Scanner' above."
        )

  with tab2:
    st.subheader('📜 3-Month Backtested History (Rank #1 Roadmap Stocks)')
    if 'master_market_data' not in st.session_state:
      st.info('👈 Sidebar se "Fetch / Refresh Data" par click kijiye pehle.')
    else:
      c1, c2, c3, c4, c5 = st.columns([2, 1, 1.2, 1, 1])
      with c1:
        bt_version = st.selectbox(
            '📌 Backtest Strategy Version',
            FORMULA_VERSIONS,
            index=FORMULA_VERSIONS.index(formula_version),
            key='bt_version_select',
        )
      with c2:
        bt_days = st.number_input(
            'Lookback Days',
            min_value=1,
            max_value=365,
            value=60,
            step=1,
            help='Kitne pichle trading days ka backtest run karna hai (1 se 365 tak)',
        )
      with c3:
        eval_mode = st.selectbox(
            'Win Metric',
            ['Next Day Close', 'SL / Target Hit (2R)', '2-Day Max High'],
            index=0,
        )
      with c4:
        strict_ideal = st.checkbox('Strict Ideal Filter', value=True)
      with c5:
        apply_sidebar_cfg = st.checkbox(
            'Apply Sidebar Filters',
            value=True,
            help='Sidebar formula modifier options ko backtest mein bhi apply karega',
        )

      st.caption(
          f'Active Filters → Version: **{bt_version}** | Metric:'
          f' **{eval_mode}** | Nifty Gate: **{use_nifty_regime_gate}** | Gap'
          f' Cap: **{max_gap_pct}%**'
      )

      if st.button('🔄 Run 3-Month Backtest Analysis', key='backtest_btn'):
        try:
          with st.spinner(
              f'{bt_version} ke liye backtest history evaluate ho raha hai...'
          ):
            bt_df = run_3month_backtest(
                st.session_state['master_market_data'],
                backtest_days=int(bt_days),
                formula_version=bt_version,
                formula_config=formula_config,
                volume_multiplier=volume_multiplier,
                rsi_filter=rsi_filter,
                turnover_limit=min_turnover,
                strict_ideal_only=strict_ideal,
                apply_config_to_all_versions=apply_sidebar_cfg,
                nifty_bull_series=nifty_bull_series,
                eval_mode=eval_mode,
            )
            st.session_state['backtest_history'] = bt_df
        except Exception as exc:
          st.error(f'Backtest error: {exc}')

      bt_history = st.session_state.get('backtest_history', pd.DataFrame())
      if not bt_history.empty:
        total_trades = len(bt_history)
        wins = len(
            bt_history[
                bt_history['Outcome'].str.contains(
                    'Profit|Target|2D High', na=False
                )
            ]
        )
        losses = total_trades - wins
        win_rate = (
            round((wins / total_trades) * 100, 1) if total_trades > 0 else 0.0
        )

        col1, col2, col3, col4 = st.columns(4)
        col1.metric('Total Serial #1 Days', f'{total_trades}')
        col2.metric('Winning Trades', f'{wins}')
        col3.metric('Losing / Non-Win', f'{losses}')
        col4.metric('Win Rate (%)', f'{win_rate}%')

        st.dataframe(bt_history, use_container_width=True, hide_index=True)
      else:
        st.caption(
            'Selected version ke saath backtest run karne ke liye upar button'
            ' click kijiye.'
        )


if __name__ == '__main__':
  if IS_HEADLESS:
    run_headless_scan()
  else:
    run_streamlit_app()
