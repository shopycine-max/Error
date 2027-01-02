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
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like'
        ' Gecko) Chrome/122.0.0.0 Safari/537.36'
    )
})

# Detect if running in Headless (Background CLI) mode
IS_HEADLESS = '--headless' in sys.argv

if not IS_HEADLESS:
  import plotly.graph_objects as go
  import streamlit as st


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


def fetch_nifty_market_status():
  symbols = ['^NSEI', 'NIFTY_50.NS']

  for symbol in symbols:
    for attempt in range(2):
      try:
        nifty_ticker = yf.Ticker(symbol, session=session)
        nifty = nifty_ticker.history(period='6mo', interval='1d')

        if not nifty.empty and len(nifty) >= 20:
          nifty['EMA_20'] = nifty['Close'].ewm(span=20, adjust=False).mean()
          last_close = float(nifty['Close'].iloc[-1])
          last_ema20 = float(nifty['EMA_20'].iloc[-1])
          pct_diff = round(((last_close - last_ema20) / last_ema20) * 100, 2)

          prev_day = nifty.iloc[-2] if len(nifty) >= 2 else nifty.iloc[-1]
          pivot = (prev_day['High'] + prev_day['Low'] + prev_day['Close']) / 3.0
          s1 = round((2 * pivot) - prev_day['High'], 2)
          r1 = round((2 * pivot) - prev_day['Low'], 2)

          sup_20d = round(float(nifty['Low'].tail(20).min()), 2)
          res_20d = round(float(nifty['High'].tail(20).max()), 2)

          is_bullish = last_close > last_ema20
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
      except Exception:
        time.sleep(1)
        continue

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


def analyze_single_ticker(
    ticker,
    df,
    volume_multiplier=2.2,
    rsi_filter=58,
    turnover_limit=3,
    formula_version='Version 2',
):
  try:
    req_len = 200 if 'Version 3' in formula_version else 50
    if len(df) < req_len:
      return None

    df = df.copy()
    df = df.dropna(subset=['Open', 'High', 'Low', 'Close', 'Volume'])
    df = df[df['Volume'] > 0]
    if len(df) < req_len:
      return None

    df['Pct_Change'] = df['Close'].pct_change() * 100
    df['Vol_SMA20'] = df['Volume'].rolling(20).mean()
    df['Return_20d'] = df['Close'].pct_change(periods=20) * 100
    df['Return_6d'] = df['Close'].pct_change(periods=6) * 100
    df['Turnover'] = df['Close'] * df['Volume']

    df['Is_Green'] = df['Close'] > df['Open']
    df['Green_Vol'] = df['Volume'].where(df['Is_Green'], 0)
    df['Red_Vol'] = df['Volume'].where(~df['Is_Green'], 0)

    up_vol_10 = df['Green_Vol'].rolling(10).sum()
    down_vol_10 = df['Red_Vol'].rolling(10).sum()
    df['Accum_Ratio_10d'] = up_vol_10 / (down_vol_10 + 1e-10)

    df['High_20_Prev'] = df['High'].shift(1).rolling(20).max()
    df['EMA_20'] = df['Close'].ewm(span=20, adjust=False).mean()
    df['EMA_50'] = df['Close'].ewm(span=50, adjust=False).mean()
    df['EMA_200'] = df['Close'].ewm(span=200, adjust=False).mean()

    delta = df['Close'].diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(com=13, adjust=False).mean()
    avg_loss = loss.ewm(com=13, adjust=False).mean()
    rs = avg_gain / (avg_loss + 1e-10)
    df['RSI'] = 100 - (100 / (1 + rs))

    window_size = max(10, min(500, len(df) - 2))
    df['Max_500_High_1d_Ago'] = (
        df['High'].shift(1).rolling(window=window_size, min_periods=1).max()
    )
    df['Low_5d'] = df['Low'].rolling(window=5).min()

    candle_range = df['High'] - df['Low']
    real_body_top = df[['Open', 'Close']].max(axis=1)
    upper_wick = df['High'] - real_body_top
    df['Wick_Ratio'] = upper_wick / (candle_range + 1e-10)

    # --- VERSION 3 SPECIFIC LOGIC ---
    if 'Version 3' in formula_version:
      df_w = df[['High']].resample('W-FRI').max()
      w_max_8 = df_w['High'].rolling(8, min_periods=1).max()
      w_max_52 = df_w['High'].rolling(52, min_periods=1).max()
      cond_weekly = (
          (w_max_8 >= w_max_52)
          .shift(1)
          .reindex(df.index, method='ffill')
          .fillna(False)
      )
      cond_no_wick = df['Wick_Ratio'] <= 0.20
      cond_breakout = df['Close'] > df['High_20_Prev']
      cond1 = df['Close'] >= 20
      cond2 = (df['Pct_Change'] >= 2.0) & (df['Pct_Change'] <= 12.0)
      cond3 = df['Volume'] > (df['Vol_SMA20'] * volume_multiplier)
      cond4 = df['Return_20d'] >= 2.0
      cond5 = df['Turnover'] > (turnover_limit * 10000000)
      cond8 = (df['RSI'] >= rsi_filter) & (df['RSI'] <= 75)
      cond9 = (df['Close'] > df['EMA_20']) & (df['EMA_20'] > df['EMA_50'])
      cond_accum = df['Accum_Ratio_10d'] >= 1.8
      cond_ema200 = df['Close'] >= (df['EMA_200'] * 1.10)

      df['Signal'] = (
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
          & cond_weekly
          & cond_ema200
      )
    # --- VERSION 1 LOGIC ---
    elif 'Version 1' in formula_version or formula_version == 'v1':
      cond_no_wick = df['Wick_Ratio'] <= 0.25
      cond_breakout = df['Close'] > df['High_20_Prev']
      cond1 = df['Close'] >= 20
      cond2 = (df['Pct_Change'] >= 1.0) & (df['Pct_Change'] <= 12.0)
      cond3 = df['Volume'] > (df['Vol_SMA20'] * volume_multiplier)
      cond4 = df['Return_20d'] >= 2.0
      cond5 = df['Turnover'] > (turnover_limit * 10000000)
      cond7 = df['Close'] >= df['Max_500_High_1d_Ago']
      cond8 = (df['RSI'] >= rsi_filter) & (df['RSI'] <= 75)
      cond9 = df['Close'] > df['EMA_20']
      cond10 = df['EMA_50'] > df['EMA_200']
      cond12 = df['Close'] <= (df['EMA_20'] * 1.15)
      cond_accum = df['Accum_Ratio_10d'] >= 1.5

      df['Signal'] = (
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
    # --- VERSION 2 LOGIC (UPDATED: Max Upper Wick 0.15 & Min 6-Day Return 10.0%) ---
    else:
      cond_no_wick = df['Wick_Ratio'] <= 0.15
      cond_breakout = df['Close'] > df['High_20_Prev']
      cond1 = df['Close'] >= 20
      cond2 = (df['Pct_Change'] >= 1.0) & (df['Pct_Change'] <= 12.0)
      cond3 = df['Volume'] > (df['Vol_SMA20'] * volume_multiplier)
      cond4 = df['Return_6d'] >= 10.0
      cond5 = df['Turnover'] > (turnover_limit * 10000000)
      cond8 = (df['RSI'] >= rsi_filter) & (df['RSI'] <= 75)
      cond9 = df['Close'] > df['EMA_20']
      cond_accum = df['Accum_Ratio_10d'] >= 1.5

      df['Signal'] = (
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

    is_signal = (
        bool(df['Signal'].values[-1]) if not df['Signal'].empty else False
    )
    last_close_val = (
        df['Close'].values[-1] if not df['Signal'].empty else None
    )

    if is_signal and pd.notna(last_close_val):
      entry = float(last_close_val)
      sl = (
          float(df['Low_5d'].values[-1])
          if pd.notna(df['Low_5d'].values[-1])
          else entry * 0.95
      )
      if sl >= entry or (entry - sl) / entry < 0.005:
        sl = entry * 0.965
      risk = entry - sl
      target = entry + (2 * risk)

      curr_vol = float(df['Volume'].values[-1])
      avg_vol = float(df['Vol_SMA20'].values[-1])
      vol_spike = curr_vol / avg_vol if avg_vol > 0 else 0
      buying_surge_pct = ((curr_vol - avg_vol) / (avg_vol + 1e-10)) * 100
      accum_ratio = (
          float(df['Accum_Ratio_10d'].values[-1])
          if pd.notna(df['Accum_Ratio_10d'].values[-1])
          else 1.0
      )

      day_high = float(df['High'].values[-1])
      day_low = float(df['Low'].values[-1])
      day_range = day_high - day_low
      close_pos = (
          ((entry - day_low) / day_range * 100) if day_range > 0 else 50
      )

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
          float(df['RSI'].values[-1]) if pd.notna(df['RSI'].values[-1]) else 50.0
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
          'Execution Rank': exec_rank,
          'Entry Window': entry_window,
          'Execution Condition': exec_condition,
          'Alert': alert_type,
          'Entry Price (₹)': round(entry, 2),
          'Stop Loss (₹)': round(sl, 2),
          'Target Price (₹)': round(target, 2),
          'Day Change (%)': round(float(df['Pct_Change'].values[-1]), 2),
          'RSI': round(rsi_val, 2),
          'Vol Spike (x)': round(vol_spike, 1),
          'Accum Ratio (10d)': round(accum_ratio, 2),
          'Continuation Score (%)': round(close_pos, 1),
          'Massive Buying Surge (%)': round(buying_surge_pct, 1),
          'Score': total_score,
      }]
  except Exception:
    return None
  return None


def filter_ideal_breakout_stock(df, formula_version='Version 2'):
  if df.empty:
    return pd.DataFrame()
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
    cond_rsi = (df['RSI'] > 62) & (df['RSI'] <= 75)
  else:
    cond_cont = df['Continuation Score (%)'] > 80
    cond_surge = df['Massive Buying Surge (%)'] > 120
    cond_vol = df['Vol Spike (x)'] > 2.2
    cond_accum = df['Accum Ratio (10d)'] > 1.6
    cond_rsi = (df['RSI'] >= 58) & (df['RSI'] <= 72)

  ideal_df = df[
      cond_alert & cond_cont & cond_surge & cond_vol & cond_accum & cond_rsi
  ].copy()
  if not ideal_df.empty:
    return ideal_df.sort_values(by='Score', ascending=False).reset_index(
        drop=True
    )
  return pd.DataFrame()


# ==============================================================================
# 15m EMA 20 (+-0.50%) -> TRIGGER CHECK HELPER
# ==============================================================================
def _load_15m_with_ema20(symbol_ns, cache_15m, period='60d'):
  if symbol_ns not in cache_15m:
    try:
      df_15m = yf.download(
          symbol_ns,
          period=period,
          interval='15m',
          progress=False,
          session=session,
      )
      df_15m = flatten_yfinance_df(df_15m)
      if df_15m is None or df_15m.empty:
        cache_15m[symbol_ns] = pd.DataFrame()
      else:
        df_15m = df_15m.dropna(subset=['Open', 'High', 'Low', 'Close'])
        idx = pd.to_datetime(df_15m.index)
        if getattr(idx, 'tz', None) is not None:
          idx = idx.tz_convert('Asia/Kolkata').tz_localize(None)
        df_15m.index = idx
        df_15m['EMA20_15m'] = df_15m['Close'].ewm(span=20, adjust=False).mean()
        cache_15m[symbol_ns] = df_15m
    except Exception:
      cache_15m[symbol_ns] = pd.DataFrame()
  return cache_15m.get(symbol_ns, pd.DataFrame())


def _compute_ema20_touch_metrics(
    symbol_ns, cache_15m, period='60d', signal_date=None, close_price=None
):
  """
  Shared unified helper for both Live Scanner and Backtest History.
  Returns: (ema_str, band_str, touch_rate_pct, gap_pct, chance_pct, is_high_chance, has_data)
  """
  df_15m = _load_15m_with_ema20(symbol_ns, cache_15m, period=period)
  if df_15m.empty or len(df_15m) < 20:
    return 'N/A', 'N/A', 0.0, 999.0, 0.0, False, False

  days = sorted(list(set(df_15m.index.normalize())))
  if signal_date is not None:
    sig_day = pd.Timestamp(signal_date).normalize()
    sig_candles = df_15m[df_15m.index.normalize() == sig_day]
    if sig_candles.empty:
      return 'N/A', 'N/A', 0.0, 999.0, 0.0, False, False
    ema_val = float(sig_candles['EMA20_15m'].iloc[-1])
    ref_close = (
        float(close_price)
        if close_price is not None
        else float(sig_candles['Close'].iloc[-1])
    )
    eligible_days = [d for d in days if d <= sig_day]
  else:
    ema_val = float(df_15m['EMA20_15m'].iloc[-1])
    ref_close = (
        float(close_price)
        if close_price is not None
        else float(df_15m['Close'].iloc[-1])
    )
    eligible_days = days

  band_low = ema_val * 0.995
  band_high = ema_val * 1.005
  ema_str = f'₹{ema_val:.2f}'
  band_str = f'₹{band_low:.2f}–₹{band_high:.2f}'

  if band_low <= ref_close <= band_high:
    gap_pct = 0.0
  elif ref_close > band_high:
    gap_pct = ((ref_close - band_high) / ref_close) * 100.0
  else:
    gap_pct = ((band_low - ref_close) / ref_close) * 100.0

  touches = 0
  comparisons = 0
  up_day_touches = 0
  up_day_comparisons = 0
  daily_ranges = []

  for i in range(len(eligible_days) - 1):
    d_prev = df_15m[df_15m.index.normalize() == eligible_days[i]]
    d_next = df_15m[df_15m.index.normalize() == eligible_days[i + 1]]
    if d_prev.empty or d_next.empty:
      continue

    prev_ema = float(d_prev['EMA20_15m'].iloc[-1])
    p_low = prev_ema * 0.995
    p_high = prev_ema * 1.005

    touched = bool(
        ((d_next['Low'] <= p_high) & (d_next['High'] >= p_low)).any()
    )
    touches += int(touched)
    comparisons += 1

    prev_open = float(d_prev['Open'].iloc[0])
    prev_close = float(d_prev['Close'].iloc[-1])
    prev_ret_pct = (
        ((prev_close - prev_open) / prev_open) * 100.0 if prev_open > 0 else 0.0
    )
    if prev_ret_pct >= 1.5:
      up_day_touches += int(touched)
      up_day_comparisons += 1

    day_high = float(d_next['High'].max())
    day_low = float(d_next['Low'].min())
    day_close = float(d_next['Close'].iloc[-1])
    if day_close > 0:
      daily_ranges.append(((day_high - day_low) / day_close) * 100.0)

  if comparisons == 0:
    return ema_str, band_str, 0.0, gap_pct, 0.0, False, False

  touch_rate_pct = (touches / comparisons) * 100.0
  cond_touch_rate_pct = (
      (up_day_touches / up_day_comparisons) * 100.0
      if up_day_comparisons >= 3
      else touch_rate_pct
  )
  avg_range_pct = (
      sum(daily_ranges[-10:]) / len(daily_ranges[-10:])
      if daily_ranges
      else 2.0
  )

  # Blend overall and post-up-day touch rates, then penalize distance vs daily range
  base_rate = (touch_rate_pct * 0.4) + (cond_touch_rate_pct * 0.6)
  range_budget = max(avg_range_pct * 0.75, 0.35)
  gap_penalty = min(60.0, (gap_pct / range_budget) * 35.0)
  sample_factor = min(1.0, comparisons / 10.0)

  chance_pct = max(
      5.0,
      min(90.0, round((base_rate * sample_factor) - gap_penalty, 1)),
  )

  reachable_by_range = gap_pct <= (avg_range_pct * 0.55)
  is_high_chance = (
      comparisons >= 5
      and reachable_by_range
      and (cond_touch_rate_pct >= 60.0)
      and (chance_pct >= 70.0)
  )

  return (
      ema_str,
      band_str,
      cond_touch_rate_pct,
      gap_pct,
      chance_pct,
      is_high_chance,
      True,
  )


def estimate_next_day_touch_chance(symbol_ns, signal_date, close_price, cache_15m):
  """
  Backtest helper: returns unified High Chance / Low Chance label with %.
  """
  _, _, touch_rate_pct, _, chance_pct, is_high_chance, has_data = (
      _compute_ema20_touch_metrics(
          symbol_ns=symbol_ns,
          cache_15m=cache_15m,
          period='60d',
          signal_date=signal_date,
          close_price=close_price,
      )
  )
  if not has_data:
    return 'N/A (No 15m Data)'
  if is_high_chance:
    return f'🟢 High Chance ({chance_pct:.0f}% | Hist {touch_rate_pct:.0f}%)'
  return f'🔴 Low Chance ({chance_pct:.0f}% | Hist {touch_rate_pct:.0f}%)'


def check_next_day_15m_ema_then_trigger(
    symbol_ns, signal_date, next_date, trigger_price, cache_15m
):
  """
  Checks if on `next_date`, 15m price touches/crosses within +-0.50% of
  `signal_date`'s closing 15m EMA 20, and AFTER that touches/crosses `trigger_price`.
  Returns: (status, ema_str, band_str, touch_flag)
  """
  df_15m = _load_15m_with_ema20(symbol_ns, cache_15m, period='60d')
  if df_15m.empty:
    return 'N/A (No 15m Data)', 'N/A', 'N/A', 'N/A'

  sig_day = pd.Timestamp(signal_date).normalize()
  nxt_day = pd.Timestamp(next_date).normalize()

  sig_candles = df_15m[df_15m.index.normalize() == sig_day]
  nxt_candles = df_15m[df_15m.index.normalize() == nxt_day].sort_index()

  if sig_candles.empty or nxt_candles.empty:
    return 'N/A (No 15m Data)', 'N/A', 'N/A', 'N/A'

  ema_close = float(sig_candles['EMA20_15m'].iloc[-1])
  band_low = ema_close * 0.995
  band_high = ema_close * 1.005
  ema_str = f'₹{ema_close:.2f}'
  band_str = f'₹{band_low:.2f}–₹{band_high:.2f}'

  any_band_touch = bool(
      ((nxt_candles['Low'] <= band_high) & (nxt_candles['High'] >= band_low)).any()
  )
  touch_flag = '✅ Touched (±0.50%)' if any_band_touch else '❌ Not Touched'

  band_touched = False
  for _, row in nxt_candles.iterrows():
    c_low = float(row['Low'])
    c_high = float(row['High'])

    if not band_touched:
      if (c_low <= band_high) and (c_high >= band_low):
        band_touched = True
        if c_high >= float(trigger_price):
          return 'Matched', ema_str, band_str, touch_flag
    else:
      if c_high >= float(trigger_price):
        return 'Matched', ema_str, band_str, touch_flag

  return 'Not Matched', ema_str, band_str, touch_flag


def get_prev_15m_ema20_proximity(symbol_ns, cache_15m):
  """
  Post-close helper for Live Scanner using the same unified metrics as Backtest.
  """
  ema_str, band_str, touch_rate_pct, _, chance_pct, is_high_chance, has_data = (
      _compute_ema20_touch_metrics(
          symbol_ns=symbol_ns,
          cache_15m=cache_15m,
          period='60d',
          signal_date=None,
          close_price=None,
      )
  )
  if not has_data:
    return 'N/A', 'N/A', '🔴 Low Chance (NO - No Data)'

  if is_high_chance:
    flag = (
        f'🟢 High Chance (YES - {chance_pct:.0f}% | Hist'
        f' {touch_rate_pct:.0f}%)'
    )
  else:
    flag = (
        f'🔴 Low Chance (NO - {chance_pct:.0f}% | Hist {touch_rate_pct:.0f}%)'
    )

  return ema_str, band_str, flag


def attach_ema20_proximity_columns(df, max_stocks=40):
  if df.empty:
    return df
  out = df.copy()
  cache_15m = {}
  ema_vals, band_vals, flags = [], [], []
  for idx, row in out.iterrows():
    if idx >= max_stocks:
      ema_vals.append('—')
      band_vals.append('—')
      flags.append('—')
      continue
    sym_ns = f"{row['Symbol']}.NS"
    ema_s, band_s, flag_s = get_prev_15m_ema20_proximity(sym_ns, cache_15m)
    ema_vals.append(ema_s)
    band_vals.append(band_s)
    flags.append(flag_s)

  out['Prev 15m EMA20 (₹)'] = ema_vals
  out['EMA20 Band (±0.50%)'] = band_vals
  out['Next-Day Touch Likely'] = flags
  return out


# ==============================================================================
# BACKTESTING ENGINE: HISTORICAL SERIAL NO. 1 ROADMAP
# ==============================================================================
def run_3month_backtest(
    master_data, backtest_days=60, formula_version='Version 3'
):
  if not master_data:
    return pd.DataFrame()

  all_dates = set()
  for ticker, df in master_data.items():
    if len(df) >= 50:
      all_dates.update(df.index.tolist())

  sorted_dates = sorted(list(all_dates))
  if len(sorted_dates) < backtest_days:
    test_dates = sorted_dates[200:] if len(sorted_dates) > 200 else sorted_dates
  else:
    test_dates = sorted_dates[-backtest_days:]

  daily_candidates = {d: [] for d in test_dates}

  for ticker, df in master_data.items():
    min_req = 200 if 'Version 3' in formula_version else 50
    if len(df) < min_req:
      continue

    df_calc = df.copy().dropna(subset=['Open', 'High', 'Low', 'Close', 'Volume'])
    if len(df_calc) < min_req:
      continue

    df_calc['Pct_Change'] = df_calc['Close'].pct_change() * 100
    df_calc['Vol_SMA20'] = df_calc['Volume'].rolling(20).mean()
    df_calc['Return_20d'] = df_calc['Close'].pct_change(periods=20) * 100
    df_calc['Return_6d'] = df_calc['Close'].pct_change(periods=6) * 100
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

    candle_range = df_calc['High'] - df_calc['Low']
    real_body_top = df_calc[['Open', 'Close']].max(axis=1)
    upper_wick = df_calc['High'] - real_body_top

    df_calc['Wick_Ratio'] = upper_wick / (candle_range + 1e-10)

    if 'Version 3' in formula_version:
      df_w = df_calc[['High']].resample('W-FRI').max()
      w_max_8 = df_w['High'].rolling(8, min_periods=1).max()
      w_max_52 = df_w['High'].rolling(52, min_periods=1).max()
      cond_weekly = (
          (w_max_8 >= w_max_52)
          .shift(1)
          .reindex(df_calc.index, method='ffill')
          .fillna(False)
      )

      cond_no_wick = df_calc['Wick_Ratio'] <= 0.20
      cond_breakout = df_calc['Close'] > df_calc['High_20_Prev']
      cond1 = df_calc['Close'] >= 20
      cond2 = (df_calc['Pct_Change'] >= 2.0) & (df_calc['Pct_Change'] <= 12.0)
      cond3 = df_calc['Volume'] > (df_calc['Vol_SMA20'] * 3.0)
      cond4 = df_calc['Return_20d'] >= 2.0
      cond5 = df_calc['Turnover'] > (3 * 10000000)
      cond8 = (df_calc['RSI'] > 62) & (df_calc['RSI'] <= 75)
      cond9 = (df_calc['Close'] > df_calc['EMA_20']) & (
          df_calc['EMA_20'] > df_calc['EMA_50']
      )
      cond_accum = df_calc['Accum_Ratio_10d'] >= 1.8
      cond_ema200 = df_calc['Close'] >= (df_calc['EMA_200'] * 1.10)

      df_calc['Signal'] = (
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
          & cond_weekly
          & cond_ema200
      )
    elif 'Version 1' in formula_version or formula_version == 'v1':
      cond_no_wick = df_calc['Wick_Ratio'] <= 0.25
      cond_breakout = df_calc['Close'] > df_calc['High_20_Prev']
      cond1 = df_calc['Close'] >= 20
      cond2 = (df_calc['Pct_Change'] >= 1.0) & (df_calc['Pct_Change'] <= 12.0)
      cond3 = df_calc['Volume'] > (df_calc['Vol_SMA20'] * 2.2)
      cond4 = df_calc['Return_20d'] >= 2.0
      cond5 = df_calc['Turnover'] > (3 * 10000000)
      cond7 = df_calc['Close'] >= df_calc['Max_500_High_1d_Ago']
      cond8 = (df_calc['RSI'] >= 58) & (df_calc['RSI'] <= 75)
      cond9 = df_calc['Close'] > df_calc['EMA_20']
      cond10 = df_calc['EMA_50'] > df_calc['EMA_200']
      cond12 = df_calc['Close'] <= (df_calc['EMA_20'] * 1.15)
      cond_accum = df_calc['Accum_Ratio_10d'] >= 1.5

      df_calc['Signal'] = (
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
    else:
      cond_no_wick = df_calc['Wick_Ratio'] <= 0.15
      cond_breakout = df_calc['Close'] > df_calc['High_20_Prev']
      cond1 = df_calc['Close'] >= 20
      cond2 = (df_calc['Pct_Change'] >= 1.0) & (df_calc['Pct_Change'] <= 12.0)
      cond3 = df_calc['Volume'] > (df_calc['Vol_SMA20'] * 2.2)
      cond4 = df_calc['Return_6d'] >= 10.0
      cond5 = df_calc['Turnover'] > (3 * 10000000)
      cond8 = (df_calc['RSI'] >= 58) & (df_calc['RSI'] <= 75)
      cond9 = df_calc['Close'] > df_calc['EMA_20']
      cond_accum = df_calc['Accum_Ratio_10d'] >= 1.5

      df_calc['Signal'] = (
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

    signal_indices = df_calc[df_calc['Signal']].index

    for dt in signal_indices:
      if dt not in daily_candidates:
        continue

      idx = df_calc.index.get_loc(dt)
      row = df_calc.iloc[idx]

      entry = float(row['Close'])
      sl = (
          float(row['Low_5d']) if pd.notna(row['Low_5d']) else entry * 0.95
      )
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
          if pd.notna(df_calc['Accum_Ratio_10d'].iloc[idx])
          else 1.0
      )

      day_high = float(row['High'])
      day_low = float(row['Low'])
      day_range = day_high - day_low
      close_pos = (
          ((entry - day_low) / day_range * 100) if day_range > 0 else 50
      )

      if 'Version 3' in formula_version:
        ideal_match = (
            close_pos > 87
            and (150 < buying_surge_pct < 900)
            and (3.0 <= vol_spike < 9.5)
            and (1.8 < accum_ratio < 15.0)
            and (float(row['RSI']) > 62)
        )
        bonus_score = 30 if (close_pos >= 87.0 and vol_spike >= 3.0) else 0
      else:
        ideal_match = (
            close_pos > 80
            and buying_surge_pct > 120
            and vol_spike > 2.2
            and accum_ratio > 1.6
            and (58 <= float(row['RSI']) <= 72)
        )
        bonus_score = 30 if (close_pos >= 90.0 and vol_spike >= 2.5) else 0

      if ideal_match:
        rsi_val = float(row['RSI']) if pd.notna(row['RSI']) else 50.0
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

        is_win = next_pnl_pct > 0
        outcome = (
            '🟢 Next Day Profit (+)' if is_win else '🔴 Next Day Loss (-)'
        )

        daily_candidates[dt].append({
            'Date': dt.strftime('%Y-%m-%d'),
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

  date_to_next = {
      sorted_dates[i]: sorted_dates[i + 1]
      for i in range(len(sorted_dates) - 1)
  }
  cache_15m = {}

  rank_1_history = []
  for dt in test_dates:
    candidates = daily_candidates.get(dt, [])
    if candidates:
      sorted_cands = sorted(candidates, key=lambda x: x['Score'], reverse=True)
      top_pick = dict(sorted_cands[0])
      sym_ns = f"{top_pick['Serial #1 Symbol']}.NS"

      next_dt = date_to_next.get(dt)
      if next_dt is not None:
        ema_trigger_status, ema_str, band_str, touch_flag = (
            check_next_day_15m_ema_then_trigger(
                symbol_ns=sym_ns,
                signal_date=dt,
                next_date=next_dt,
                trigger_price=top_pick['Entry Price (₹)'],
                cache_15m=cache_15m,
            )
        )
      else:
        ema_trigger_status, ema_str, band_str, touch_flag = (
            'N/A (No 15m Data)',
            'N/A',
            'N/A',
            'N/A',
        )

      chance_label = estimate_next_day_touch_chance(
          symbol_ns=sym_ns,
          signal_date=dt,
          close_price=top_pick['Entry Price (₹)'],
          cache_15m=cache_15m,
      )

      top_pick['Prev 15m EMA20 (₹)'] = ema_str
      top_pick['EMA20 Band (±0.50%)'] = band_str
      top_pick['Next-Day Touch Chance'] = chance_label
      top_pick['Prev 15m EMA20 Touch'] = touch_flag
      top_pick['15m EMA20±0.5% → Trigger'] = ema_trigger_status
      rank_1_history.append(top_pick)

  return pd.DataFrame(rank_1_history)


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


def run_headless_scan():
  log_msg('🚀 Starting Background Headless Market Scanner...', 'info')

  is_active, reason = is_market_hours()
  if not is_active:
    log_msg(f'⏸️ Skipping Scan: {reason}', 'warning')
    return

  nifty = fetch_nifty_market_status()
  if not nifty['is_bullish']:
    log_msg(
        f"🔴 Nifty Status: {nifty['status']} | Support (S1): ₹{nifty['s1']} |"
        f" Resistance (R1): ₹{nifty['r1']}. Running full scan anyway...",
        'warning',
    )
  else:
    log_msg(
        f"🟢 Nifty Status: {nifty['status']} | Support (S1): ₹{nifty['s1']} |"
        f" Resistance (R1): ₹{nifty['r1']}.",
        'info',
    )

  tickers = fetch_mega_nse_universe()
  log_msg(f'Downloading market data for {len(tickers)} stocks...', 'info')

  cached_master = download_market_data_safe(
      tickers, period='1y', interval='1d', chunk_size=40, sleep_sec=0.5
  )

  if not cached_master:
    log_msg(
        '❌ No stock data downloaded. Yahoo Finance may be rate-limiting.',
        'error',
    )
    return

  results = []
  with ThreadPoolExecutor(max_workers=6) as executor:
    futures = {
        executor.submit(analyze_single_ticker, ticker, df): ticker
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

  log_msg(
      f'Found {len(alert_candidates)} Roadmap breakout candidate(s).', 'info'
  )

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
        log_msg(f'🎯 Instant Mail Sent for new breakout: {symbol}', 'success')
    else:
      log_msg(
          f'⏭️ Duplicate Alert Skipped (Already Sent Today): {symbol}', 'info'
      )

  log_msg('🏁 Headless Scan Completed Successfully.', 'success')


def run_streamlit_app():
  st.set_page_config(
      page_title='Error Dashboard Pro Max 🚀', page_icon='📈', layout='wide'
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

  st.markdown(
      """
        <style>
        .main { background-color: #0d1117; color: #c9d1d9; }
        .stButton>button { background-color: #238636; color: white; font-weight: bold; width: 100%; border-radius: 6px; }
        .stMetric { background-color: #161b22; padding: 15px; border-radius: 10px; border: 1px solid #30363d; }
        h1, h2, h3 { color: #58a6ff; }
        </style>
    """,
      unsafe_allow_html=True,
  )

  st.title('Error Dashboard Pro Max 🚀')
  st.caption(
      'Engine Upgraded ⚙️ (NIFTY 50 Trend Filter, Execution Rank & Version 3'
      ' Weekly High Win-Rate Option Integrated ⚡)'
  )

  nifty_info = cached_nifty_status()
  if nifty_info['is_bullish']:
    st.success(
        f"### 🟢 NIFTY 50 TREND STATUS: **{nifty_info['status']}**\n\n"
        f"**Nifty 50 Close:** ₹{nifty_info['nifty_close']} | **20 EMA:**"
        f" ₹{nifty_info['nifty_ema20']} | **Strength:** +{nifty_info['pct_diff']}%"
        ' above EMA. **(Take Fresh Long Trades)**\n\n'
        f"🛡️ **Immediate Support (S1):** ₹{nifty_info['s1']} | **20-Day"
        f" Support (Low):** ₹{nifty_info['sup_20d']}\n\n"
        f"🎯 **Immediate Resistance (R1):** ₹{nifty_info['r1']} | **20-Day"
        f" Resistance (High):** ₹{nifty_info['res_20d']}"
    )
  else:
    st.error(
        f"### 🔴 NIFTY 50 TREND STATUS: **{nifty_info['status']}**\n\n"
        f"**Nifty 50 Close:** ₹{nifty_info['nifty_close']} | **20 EMA:**"
        f" ₹{nifty_info['nifty_ema20']} | **Weakness:** {nifty_info['pct_diff']}%"
        ' below EMA. **(Avoid New Long Positions)**\n\n'
        f"🛡️ **Immediate Support (S1):** ₹{nifty_info['s1']} | **20-Day"
        f" Support (Low):** ₹{nifty_info['sup_20d']}\n\n"
        f"🎯 **Immediate Resistance (R1):** ₹{nifty_info['r1']} | **20-Day"
        f" Resistance (High):** ₹{nifty_info['res_20d']}"
    )

  st.sidebar.header('⚙️ Pro Scanner Controls')
  formula_version = st.sidebar.selectbox(
      '📊 Strategy Formula Version',
      [
          'Version 2 (Without 500-day High)',
          'Version 1 (With 500-day High & Strict Filters)',
          'Version 3 (Weekly Breakout & High Win-Rate Filters)',
      ],
  )
  default_rsi = 62 if 'Version 3' in formula_version else 58
  rsi_filter = st.sidebar.slider('Minimum RSI', 45, 80, default_rsi)

  default_vol = 3.0 if 'Version 3' in formula_version else 2.2
  volume_multiplier = st.sidebar.slider(
      'Volume Shock Multiplier', 1.0, 5.0, default_vol, step=0.1
  )
  min_turnover = st.sidebar.number_input(
      'Minimum Daily Turnover (₹ Crores)', min_value=1, max_value=50, value=3
  )

  st.sidebar.markdown('---')
  st.sidebar.header('🔄 Controls')

  if st.sidebar.button('🗑️ Clear Cache'):
    download_all_market_data.clear()
    cached_universe.clear()
    cached_nifty_status.clear()
    if 'master_market_data' in st.session_state:
      del st.session_state['master_market_data']
    st.session_state['sent_email_alerts'] = set()
    st.session_state['backtest_history'] = pd.DataFrame()
    st.toast('🧹 Cache cleared!', icon='🗑️')
    st.rerun()

  st.sidebar.markdown('---')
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
      st.sidebar.success('🏁 Fresh Data Loaded!')
      st.rerun()

  tab1, tab2 = st.tabs(
      ['⚡ Live Breakout Scanner', '📜 Backtest History (Rank #1)']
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
          raw_res = compute_analytics()
          if not raw_res.empty:
            raw_res = raw_res.sort_values(
                by='Score', ascending=False
            ).reset_index(drop=True)
            raw_res = attach_ema20_proximity_columns(raw_res, max_stocks=40)
          st.session_state['live_results'] = raw_res

      res_df = st.session_state.get('live_results', pd.DataFrame())

      if not res_df.empty:
        res_df = res_df.sort_values(by='Score', ascending=False)

        ideal_matches_df = filter_ideal_breakout_stock(res_df, formula_version)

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
                st.toast(f'📧 Email alert sent for {stock_symbol}!', icon='📩')

          st.success(
              f'🎉 **IDEAL MATCHES FOUND!** {len(ideal_matches_df)} stock(s)'
              ' met 100% criteria.'
          )

          box_html = (
              f'<div style="background-color: #161b22; border: 2px solid'
              ' #ffd700; border-radius: 12px; padding: 18px; margin-bottom:'
              ' 25px;"><h2 style="color: #ffd700; margin-top: 0;'
              ' margin-bottom: 15px;">👑 Breakout Execution Roadmap'
              f' ({len(ideal_matches_df)} Found)</h2>'
          )

          for idx, row in ideal_matches_df.iterrows():
            rank = idx + 1
            sym = row['Symbol']
            ex_rank = row['Execution Rank']
            win = row['Entry Window']
            cond = row['Execution Condition']
            sc = row['Score']
            cs = row['Continuation Score (%)']
            mbs = row['Massive Buying Surge (%)']
            rsi_v = row['RSI']
            p_entry = row['Entry Price (₹)']
            p_sl = row['Stop Loss (₹)']
            p_tgt = row['Target Price (₹)']

            box_html += f"""<div style="border-bottom: 1px dashed #30363d; padding-bottom: 12px; margin-bottom: 12px;">
<h3 style="color: #58a6ff; margin: 0;">#{rank} Stock: <u>{sym}</u> ({ex_rank})</h3>
<p style="color: #ffd700; font-weight: bold; margin-top: 4px; margin-bottom: 4px;">⏰ Entry Window: {win} | ⚡ Execution Rule: {cond}</p>
<p style="color: #c9d1d9; font-size: 14px; margin-top: 2px; margin-bottom: 6px;"><b>Score:</b> {sc} | <b>Continuation Score:</b> {cs}% | <b>Surge:</b> {mbs}% | <b>RSI:</b> {rsi_v}</p>
<p style="color: #00ff7f; font-weight: bold; margin: 0; font-size: 15px;">🎯 Trigger: ₹{p_entry} | SL: ₹{p_sl} | Target: ₹{p_tgt}</p>
</div>"""

          box_html += '</div>'
          st.markdown(box_html, unsafe_allow_html=True)

          top_stock_row = ideal_matches_df.iloc[0]
          top_stock = top_stock_row['Symbol']

          st.markdown(f'### 👑 Chart View: **{top_stock}**')
          chart_data = yf.download(
              f'{top_stock}.NS',
              period='3mo',
              interval='1d',
              progress=False,
              session=session,
          )
          chart_data = flatten_yfinance_df(chart_data)

          if not chart_data.empty:
            chart_data = chart_data.dropna(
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
              fig.add_trace(
                  go.Scatter(
                      x=chart_data.index,
                      y=chart_data['Close'].ewm(span=20).mean(),
                      line=dict(color='orange', width=1.5),
                      name='EMA 20',
                  )
              )

              live_sl = top_stock_row['Stop Loss (₹)']
              live_tgt = top_stock_row['Target Price (₹)']

              fig.add_hline(
                  y=live_sl,
                  line_dash='dash',
                  line_color='red',
                  line_width=2,
                  annotation_text=f'SL: ₹{live_sl}',
                  annotation_position='bottom left',
              )
              fig.add_hline(
                  y=live_tgt,
                  line_dash='dash',
                  line_color='green',
                  line_width=2,
                  annotation_text=f'Target: ₹{live_tgt}',
                  annotation_position='top left',
              )

              fig.update_layout(
                  template='plotly_dark',
                  title=f'{top_stock} Setup Chart',
                  xaxis_rangeslider_visible=False,
              )
              st.plotly_chart(fig)
        else:
          st.markdown(
              '<div style="background-color: #161b22; border: 2px solid'
              ' #ff4d4d; border-radius: 12px; padding: 18px; margin-bottom:'
              ' 25px;"><h2 style="color: #ff4d4d; margin: 0;">❌ No Ideal Match'
              ' Found Today</h2><p style="color: #c9d1d9; font-size: 15px;'
              ' margin-top: 8px; margin-bottom: 0px;">No stocks passed all'
              ' strict confirmation filters.</p></div>',
              unsafe_allow_html=True,
          )

        def highlight_buying(row):
          alert = str(row.get('Alert', ''))
          if '⭐' in alert or 'Ultimate' in alert:
            return [
                'background-color: #ffd700; color: #000000; font-weight: bold'
            ] * len(row)
          elif '🔥' in alert:
            return [
                'background-color: rgba(255, 69, 0, 0.35); color: #ffffff;'
                ' font-weight: bold'
            ] * len(row)
          elif '🧱' in alert:
            return [
                'background-color: rgba(0, 150, 255, 0.25); color: #ffffff;'
                ' font-weight: bold'
            ] * len(row)
          return [''] * len(row)

        styled_df = res_df.style.apply(highlight_buying, axis=1)
        if 'Next-Day Touch Likely' in res_df.columns:

          def highlight_touch_flag(col):
            styles = []
            for val in col:
              s = str(val)
              if 'High Chance' in s:
                styles.append(
                    'background-color: rgba(40, 167, 69, 0.35); color: #00ff7f;'
                    ' font-weight: bold'
                )
              elif 'Low Chance' in s:
                styles.append(
                    'background-color: rgba(220, 53, 69, 0.30); color: #ff6b6b;'
                    ' font-weight: bold'
                )
              else:
                styles.append('')
            return styles

          styled_df = styled_df.apply(
              highlight_touch_flag, subset=['Next-Day Touch Likely'], axis=0
          )

        st.subheader(f'📊 Active Signals Found: {len(res_df)}')
        st.dataframe(styled_df, hide_index=True)
      else:
        st.caption(
            "No breakout setups currently active. Click 'Run Scanner' above."
        )

  with tab2:
    st.subheader('📜 Backtested History (Rank #1 Roadmap Stocks)')
    st.caption(
        'Backtest Report of the Stock Ranked Serial No. 1 on the Roadmap at Market Close on Every Trading Day.'
        ' (Based on Next Day PnL% & Prev 15m EMA20 ±0.50% Touch).'
    )

    bt_col1, bt_col2 = st.columns(2)
    with bt_col1:
      bt_version = st.selectbox(
          '📊 Backtest Version',
          [
              'Version 3 (Weekly Breakout & High Win-Rate Filters)',
              'Version 2 (Without 500-day High)',
              'Version 1 (With 500-day High & Strict Filters)',
          ],
          key='bt_version_select',
      )
    with bt_col2:
      bt_days = st.number_input(
          '📅 Backtest Days Count',
          min_value=10,
          max_value=250,
          value=60,
          step=5,
          key='bt_days_input',
      )

    if 'master_market_data' not in st.session_state:
      st.info('👈 Sidebar se "Fetch / Refresh Data" par click kijiye pehle.')
    else:
      if st.button('🔄 Run Backtest Analysis', key='backtest_btn'):
        with st.spinner(
            f'Previous {bt_days} Days Evaluating Serial #1 trading day '
            'history...'
        ):
          bt_df = run_3month_backtest(
              st.session_state['master_market_data'],
              backtest_days=int(bt_days),
              formula_version=bt_version,
          )
          st.session_state['backtest_history'] = bt_df

      bt_history = st.session_state.get('backtest_history', pd.DataFrame())

      if not bt_history.empty:
        total_trades = len(bt_history)
        wins = len(
            bt_history[bt_history['Outcome'].str.contains('Profit', na=False)]
        )
        losses = len(
            bt_history[bt_history['Outcome'].str.contains('Loss', na=False)]
        )
        win_rate = (
            round((wins / total_trades) * 100, 1) if total_trades > 0 else 0.0
        )

        col1, col2, col3, col4 = st.columns(4)
        col1.metric('Total Serial #1 Days', f'{total_trades}')
        col2.metric('Next Day Profit (+)', f'{wins}')
        col3.metric('Next Day Loss (-)', f'{losses}')
        col4.metric('Win Rate (%)', f'{win_rate}%')

        st.markdown('---')

        def highlight_outcome(row):
          outcome = str(row.get('Outcome', ''))
          if 'Profit' in outcome:
            return [
                'background-color: rgba(40, 167, 69, 0.25); color: #28a745;'
                ' font-weight: bold'
            ] * len(row)
          elif 'Loss' in outcome:
            return [
                'background-color: rgba(220, 53, 69, 0.25); color: #dc3545;'
                ' font-weight: bold'
            ] * len(row)
          return [''] * len(row)

        chance_col = 'Next-Day Touch Chance'
        touch_col = 'Prev 15m EMA20 Touch'
        target_col = '15m EMA20±0.5% → Trigger'

        def highlight_bt_chance_col(col):
          styles = []
          for val in col:
            s = str(val)
            if 'High Chance' in s:
              styles.append(
                  'background-color: rgba(40, 167, 69, 0.35); color: #00ff7f;'
                  ' font-weight: bold'
              )
            elif 'Low Chance' in s:
              styles.append(
                  'background-color: rgba(220, 53, 69, 0.30); color: #ff6b6b;'
                  ' font-weight: bold'
              )
            else:
              styles.append('')
          return styles

        def highlight_bt_touch_col(col):
          styles = []
          for val in col:
            s = str(val)
            if 'Touched' in s and 'Not' not in s:
              styles.append(
                  'background-color: rgba(40, 167, 69, 0.35); color: #00ff7f;'
                  ' font-weight: bold'
              )
            elif 'Not Touched' in s:
              styles.append(
                  'background-color: rgba(220, 53, 69, 0.20); color: #ff6b6b;'
              )
            else:
              styles.append('')
          return styles

        def highlight_ema_trigger_col(col):
          styles = []
          for val in col:
            s = str(val)
            if s == 'Matched':
              styles.append(
                  'background-color: rgba(255, 215, 0, 0.35); color: #ffd700;'
                  ' font-weight: bold'
              )
            elif s == 'Not Matched':
              styles.append('background-color: rgba(139, 148, 158, 0.15);')
            else:
              styles.append('')
          return styles

        styled_bt = bt_history.style.apply(highlight_outcome, axis=1)
        if chance_col in bt_history.columns:
          styled_bt = styled_bt.apply(
              highlight_bt_chance_col, subset=[chance_col], axis=0
          )
        if touch_col in bt_history.columns:
          styled_bt = styled_bt.apply(
              highlight_bt_touch_col, subset=[touch_col], axis=0
          )
        if target_col in bt_history.columns:
          styled_bt = styled_bt.apply(
              highlight_ema_trigger_col, subset=[target_col], axis=0
          )

        st.dataframe(
            styled_bt,
            use_container_width=True,
            hide_index=True,
        )
      else:
        st.caption('Click the button above to run the backtest.')


if __name__ == '__main__':
  if IS_HEADLESS:
    run_headless_scan()
  else:
    run_streamlit_app()
