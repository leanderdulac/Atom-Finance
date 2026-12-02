import logging
from datetime import timedelta

import pandas as pd

from app.services.data_fetcher import DataFetcher

logger = logging.getLogger(__name__)

# Card pairing for Kronos-mini, with Hub revisions pinned on 2026-12-01.
# Mini must use Tokenizer-2k (group_size 5). Tokenizer-base (group_size 4)
# shares 0% token ids with Tokenizer-2k, so the previous pairing produced
# forecasts from the wrong vocabulary.
KRONOS_MINI_REPO = "NeoQuasar/Kronos-mini"
KRONOS_MINI_REVISION = "f4e68697d9d5aed55cef5c96aabc3376bcad9f81"
KRONOS_MINI_TOKENIZER_REPO = "NeoQuasar/Kronos-Tokenizer-2k"
KRONOS_MINI_TOKENIZER_REVISION = "26966d0035065a0cae0ebad7af8ece35bc1fb51c"
# Mini's card allows 2048 context tokens. Production keeps 512 because the
# one-year daily fetch is ~252 bars, already under 512, so raising the
# window would not add data and would change behaviour beyond this fix.
KRONOS_MINI_MAX_CONTEXT = 512


class KronosAgent:
    _instance = None
    _predictor = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    @classmethod
    def get_predictor(cls):
        if cls._predictor is None:
            logger.info("Initializing Kronos models from HuggingFace...")
            try:
                from app.models.kronos import Kronos, KronosPredictor, KronosTokenizer
                tokenizer = KronosTokenizer.from_pretrained(
                    KRONOS_MINI_TOKENIZER_REPO,
                    revision=KRONOS_MINI_TOKENIZER_REVISION,
                )
                model = Kronos.from_pretrained(
                    KRONOS_MINI_REPO,
                    revision=KRONOS_MINI_REVISION,
                )
                cls._predictor = KronosPredictor(model, tokenizer, max_context=KRONOS_MINI_MAX_CONTEXT)
                logger.info("Kronos models loaded successfully.")
            except Exception as e:
                logger.error(f"Error loading Kronos models: {e}")
                return None
        return cls._predictor

    @classmethod
    def predict(cls, symbol: str, pred_len: int = 30) -> dict | None:
        """
        Uses Kronos to predict the next `pred_len` days of price action for `symbol`.
        Retrieves the last year of data to feed up to 512 context tokens.
        """
        predictor = cls.get_predictor()
        if not predictor:
            return None

        # 1. Fetch historical data
        hist_df = DataFetcher.get_historical_data(symbol, period="1y", interval="1d")
        if hist_df is None or hist_df.empty:
            # DataFetcher already warns once per ticker for empty/missing history.
            return None

        hist_df.reset_index(inplace=True)
        # Handle timezone timezone-aware datetimes
        if hist_df['Date'].dt.tz is not None:
             hist_df['Date'] = hist_df['Date'].dt.tz_localize(None)

        # 2. Map columns to what Kronos expects
        # Kronos expects lowercase cols: 'open', 'high', 'low', 'close', 'volume'
        # 'amount' is optional
        x_df = pd.DataFrame()
        x_df['timestamps'] = hist_df['Date']
        x_df['open'] = hist_df['Open']
        x_df['high'] = hist_df['High']
        x_df['low'] = hist_df['Low']
        x_df['close'] = hist_df['Close']
        x_df['volume'] = hist_df['Volume']

        # 3. Trim to max context
        lookback = len(x_df)
        if lookback > KRONOS_MINI_MAX_CONTEXT:
            x_df = x_df.tail(KRONOS_MINI_MAX_CONTEXT).reset_index(drop=True)
            lookback = KRONOS_MINI_MAX_CONTEXT

        x_timestamp = x_df['timestamps']
        
        # 4. Generate future timestamps for prediction (assuming business days roughly)
        last_date = x_timestamp.iloc[-1]
        future_dates = pd.date_range(start=last_date + timedelta(days=1), periods=pred_len, freq='B')
        y_timestamp = pd.Series(future_dates)

        # 5. Predict
        try:
            pred_df = predictor.predict(
                df=x_df[['open', 'high', 'low', 'close', 'volume']],
                x_timestamp=x_timestamp,
                y_timestamp=y_timestamp,
                pred_len=pred_len,
                T=1.0,
                top_p=0.9,
                sample_count=1
            )
            
            # 6. Analyze prediction
            start_price = x_df['close'].iloc[-1]
            end_price = pred_df['close'].iloc[-1]
            predicted_return_pct = ((end_price / start_price) - 1.0) * 100

            trend = "BULLISH" if predicted_return_pct > 0 else "BEARISH"

            return {
                "symbol": symbol,
                "current_price": float(start_price),
                "predicted_price": float(end_price),
                "predicted_return_pct": float(predicted_return_pct),
                "trend": trend,
                "prediction_df": pred_df,
                "lookback_days": lookback,
                "pred_len_days": pred_len
            }

        except Exception as e:
            logger.error(f"Error during Kronos prediction for {symbol}: {e}")
            return None
