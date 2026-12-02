"""Pinned Kronos weights and a per-sample forecaster for the K1 evaluation.

Research and paper only. ``eligible_for_live_trading`` is false.

The vendored ``KronosPredictor`` averages its samples before returning, so the
sample-level distribution that CRPS and interval calibration need is lost.
``sample_paths`` repeats the vendored normalise, sample and denormalise steps and
keeps every sample. A test checks that, with one sample and the same seed, it
reproduces ``KronosPredictor.predict_batch`` exactly.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

BACKEND = Path(__file__).resolve().parents[2] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# Revisions verified on the Hugging Face Hub on 2026-12-01. Models are MIT licensed.
TOKENIZER_REVISIONS = {
    "NeoQuasar/Kronos-Tokenizer-base": "0e0117387f39004a9016484a186a908917e22426",
    "NeoQuasar/Kronos-Tokenizer-2k": "26966d0035065a0cae0ebad7af8ece35bc1fb51c",
}


@dataclass(frozen=True)
class ModelSpec:
    name: str
    repo: str
    revision: str
    tokenizer_repo: str
    params_m: float
    native_context: int
    max_seqs: int  # default forward batch (names x samples) on a 16 GB card, fp32


MODEL_SPECS: dict[str, ModelSpec] = {
    # The model card pairs mini with the 2k tokenizer (group_size 5). ATOM production
    # loads mini with the base tokenizer (group_size 4). K1 uses the card pairing.
    "mini": ModelSpec("mini", "NeoQuasar/Kronos-mini", "f4e68697d9d5aed55cef5c96aabc3376bcad9f81",
                      "NeoQuasar/Kronos-Tokenizer-2k", 4.1, 2048, 1280),
    "small": ModelSpec("small", "NeoQuasar/Kronos-small", "901c26c1332695a2a8f243eb2f37243a37bea320",
                       "NeoQuasar/Kronos-Tokenizer-base", 24.7, 512, 640),
    "base": ModelSpec("base", "NeoQuasar/Kronos-base", "2b554741eca47781b64468546e77fef3e85130e6",
                      "NeoQuasar/Kronos-Tokenizer-base", 102.3, 512, 320),
}
MODEL_ORDER = ("mini", "small", "base")
FEATURES = ["open", "high", "low", "close", "volume", "amount"]
SAMPLING = {"T": 1.0, "top_k": 0, "top_p": 0.9}  # same T and top_p as ATOM's KronosAgent


def revisions_table() -> dict[str, str]:
    out = dict(TOKENIZER_REVISIONS)
    for spec in MODEL_SPECS.values():
        out[spec.repo] = spec.revision
    return out


def load_predictor(name: str, device: str = "cpu", max_context: int = 512):
    """Load a pinned model and its card tokenizer onto ``device``."""
    from app.models.kronos import Kronos, KronosPredictor, KronosTokenizer

    spec = MODEL_SPECS[name]
    tok = KronosTokenizer.from_pretrained(spec.tokenizer_repo, revision=TOKENIZER_REVISIONS[spec.tokenizer_repo])
    mdl = Kronos.from_pretrained(spec.repo, revision=spec.revision)
    tok.eval()
    mdl.eval()
    return KronosPredictor(mdl, tok, device=device, max_context=min(max_context, spec.native_context))


def calc_stamps(ts: pd.Series | pd.DatetimeIndex) -> np.ndarray:
    ts = pd.Series(ts)
    frame = pd.DataFrame({
        "minute": ts.dt.minute, "hour": ts.dt.hour, "weekday": ts.dt.weekday,
        "day": ts.dt.day, "month": ts.dt.month,
    })
    return frame.to_numpy(dtype=np.float32)


def future_sessions(last: pd.Timestamp, n: int) -> pd.DatetimeIndex:
    """Calendar-only future timestamps (business days). No price or holiday data from the future."""
    return pd.bdate_range(start=last + pd.Timedelta(days=1), periods=n)


def sample_paths(predictor, frames: list[pd.DataFrame], x_ts: list[pd.Series], pred_len: int,
                 n_samples: int, *, seed: int | None = None, T: float = 1.0, top_k: int = 0,
                 top_p: float = 0.9, amp: str | None = None) -> np.ndarray:
    """Per-sample forecasts, shape ``(B, n_samples, pred_len, 6)`` in price units.

    All frames must share one length. ``amp='bf16'`` runs the two transformer decode calls under
    bfloat16 autocast (tokenizer encode and decode stay fp32). It is off by default because it changes
    numerics; use it only after the calibration check in the K1 plan. Mirrors ``predict_batch`` (normalise by the
    context mean and std, clip, sample, de-normalise) but does not average samples.
    """
    import torch
    from app.models.kronos.kronos import sample_from_logits

    if seed is not None:
        torch.manual_seed(int(seed))
    lens = {len(f) for f in frames}
    if len(lens) != 1:
        raise ValueError(f"one context length per batch, got {sorted(lens)}")
    clip = predictor.clip
    xs, stamps, ystamps, means, stds = [], [], [], [], []
    for df, ts in zip(frames, x_ts, strict=True):
        x = df[FEATURES].to_numpy(dtype=np.float32)
        if not np.isfinite(x).all():
            raise ValueError("context contains NaN or inf")
        mean, std = x.mean(axis=0), x.std(axis=0)
        xs.append(np.clip((x - mean) / (std + 1e-5), -clip, clip))
        stamps.append(calc_stamps(ts))
        ystamps.append(calc_stamps(future_sessions(pd.Timestamp(ts.iloc[-1]), pred_len)))
        means.append(mean)
        stds.append(std)
    dev = predictor.device
    x = torch.from_numpy(np.stack(xs).astype(np.float32)).to(dev)
    xs_t = torch.from_numpy(np.stack(stamps).astype(np.float32)).to(dev)
    ys_t = torch.from_numpy(np.stack(ystamps).astype(np.float32)).to(dev)
    tokenizer, model, max_context = predictor.tokenizer, predictor.model, predictor.max_context
    amp_dev = "cuda" if str(dev).startswith("cuda") else "cpu"
    with torch.no_grad():
        x = torch.clip(x, -clip, clip)
        b = x.size(0)
        rep = lambda t: t.unsqueeze(1).repeat(1, n_samples, 1, 1).reshape(-1, t.size(1), t.size(2))  # noqa: E731
        x, xs_t, ys_t = rep(x), rep(xs_t), rep(ys_t)
        tok = tokenizer.encode(x, half=True)
        init = x.size(1)
        n = tok[0].size(0)
        full_stamp = torch.cat([xs_t, ys_t], dim=1)
        gen_pre = tok[0].new_empty(n, pred_len)
        gen_post = tok[1].new_empty(n, pred_len)
        pre_buf = tok[0].new_zeros(n, max_context)
        post_buf = tok[1].new_zeros(n, max_context)
        buf_len = min(init, max_context)
        start = max(0, init - max_context)
        pre_buf[:, :buf_len] = tok[0][:, start:start + buf_len]
        post_buf[:, :buf_len] = tok[1][:, start:start + buf_len]
        for i in range(pred_len):
            cur = init + i
            win = min(cur, max_context)
            inp = [pre_buf[:, :win], post_buf[:, :win]] if cur <= max_context else [pre_buf, post_buf]
            stamp = full_stamp[:, max(0, cur - max_context):cur, :].contiguous()
            with torch.autocast(device_type=amp_dev, dtype=torch.bfloat16, enabled=bool(amp)):
                s1, ctx = model.decode_s1(inp[0], inp[1], stamp)
                s1_last = s1[:, -1, :].float()
                s_pre = sample_from_logits(s1_last, temperature=T, top_k=top_k, top_p=top_p, sample_logits=True)
                s2 = model.decode_s2(ctx, s_pre)
                s2_last = s2[:, -1, :].float()
            s_post = sample_from_logits(s2_last, temperature=T, top_k=top_k, top_p=top_p, sample_logits=True)
            gen_pre[:, i] = s_pre.squeeze(-1)
            gen_post[:, i] = s_post.squeeze(-1)
            if cur < max_context:
                pre_buf[:, cur] = s_pre.squeeze(-1)
                post_buf[:, cur] = s_post.squeeze(-1)
            else:
                pre_buf.copy_(torch.roll(pre_buf, shifts=-1, dims=1))
                post_buf.copy_(torch.roll(post_buf, shifts=-1, dims=1))
                pre_buf[:, -1] = s_pre.squeeze(-1)
                post_buf[:, -1] = s_post.squeeze(-1)
        total = init + pred_len
        cs = max(0, total - max_context)
        full = [torch.cat([tok[0], gen_pre], 1)[:, cs:total].contiguous(),
                torch.cat([tok[1], gen_post], 1)[:, cs:total].contiguous()]
        z = tokenizer.decode(full, half=True)
        z = z.reshape(b, n_samples, z.size(1), z.size(2)).cpu().numpy()[:, :, -pred_len:, :]
    out = np.empty_like(z)
    for k in range(b):
        out[k] = z[k] * (stds[k] + 1e-5) + means[k]
    return out
