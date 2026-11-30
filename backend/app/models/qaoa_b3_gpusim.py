"""Diagonal-cost QAOA statevector simulator for the QAOA B3 portfolio instances.

Research only. Paper only. Nothing here places or routes orders.

The cost Hamiltonian of the B3 portfolio problem is diagonal in the
computational basis, so the whole QAOA state can be evolved with two kinds of
memory-bound passes:

* phase: ``psi[x] *= exp(-i * gamma * C[x])`` with ``C`` the normalized cost
  (``CostModel.energy / CostModel.scale``) precomputed once as float32;
* mixer: ``RX(2 beta)`` on every qubit, applied in tiles of several qubits held
  in shared memory, so a 32-qubit layer costs four read/write passes instead of
  32.

Conventions match ``app.models.qaoa_b3_quantum._evolve``: start in ``|+>^n``,
then per layer ``exp(-i gamma H_norm)`` followed by ``RX(2 beta)`` on every
qubit; qubit ``i`` is bit ``i`` of the basis index (Qiskit little-endian) and
``|1>`` means the name is selected.

State is complex64, the cost vector float32, every reduction (energy,
feasible mass) is accumulated in float64. With CuPy available the kernels run
on the GPU; otherwise a NumPy reference path with the same semantics runs on
the CPU (used by the tests and for small instances).

This module imports neither Qiskit nor the rest of the app, so it can run on a
bare GPU box with only numpy (+ scipy for the optimizer, + cupy for the GPU).
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

import numpy as np

try:  # pragma: no cover - exercised only where a CUDA device exists
    import cupy as _cp

    _cp.cuda.runtime.getDeviceCount()
    HAVE_CUPY = True
except Exception:  # noqa: BLE001 - any import/driver failure means CPU fallback
    _cp = None
    HAVE_CUPY = False

ELIGIBLE_FOR_LIVE_TRADING = False
LOW_CHUNK = 11  # qubits [0, 11) mixed in one 2048-amplitude tile
HIGH_CHUNK = 7  # higher qubits mixed 7 at a time ...
HIGH_CONTIG = 5  # ... with 32 contiguous low amplitudes per tile row (coalesced)
REDUCE_SHIFT = 16  # one reduction block per 2^16 amplitudes
THREADS = 256

_CUDA_SRC = r"""
typedef unsigned long long u64;

extern "C" __global__ void cost_kernel(float* __restrict__ C, const double* __restrict__ lin,
                                       const double* __restrict__ quad, const double constant,
                                       const double inv_scale, const int n, const u64 N) {
    __shared__ double s_lin[64];
    __shared__ double s_quad[64 * 64];
    for (int t = threadIdx.x; t < n; t += blockDim.x) s_lin[t] = lin[t];
    for (int t = threadIdx.x; t < n * n; t += blockDim.x) s_quad[t] = quad[t];
    __syncthreads();
    u64 idx = (u64)blockIdx.x * blockDim.x + threadIdx.x;
    if (idx >= N) return;
    double e = constant;
    u64 rest = idx;
    while (rest) {
        int i = __ffsll((long long)rest) - 1;
        rest &= rest - 1;
        e += s_lin[i];
        u64 hi = rest;
        while (hi) {
            int j = __ffsll((long long)hi) - 1;
            hi &= hi - 1;
            e += s_quad[i * n + j];
        }
    }
    C[idx] = (float)(e * inv_scale);
}

// One tile = 2^m contiguous low amplitudes x 2^k values of qubits [q0, q0+k).
// If do_phase, multiply by exp(-i gamma C) on load (phase precedes the mixer).
// If init, the state is |+>^n and is generated instead of read.
extern "C" __global__ void mix_chunk(float2* __restrict__ psi, const float* __restrict__ C,
                                     const double gamma, const float cb, const float sb,
                                     const int q0, const int k, const int m,
                                     const int do_phase, const int init, const float amp0) {
    extern __shared__ float2 s[];
    const int T = 1 << (k + m);
    const u64 bid = blockIdx.x;
    const int lowbits = q0 - m;
    const u64 lowmask = (lowbits > 0) ? ((1ull << lowbits) - 1ull) : 0ull;
    const u64 base = ((bid & lowmask) << m) | ((bid >> lowbits) << (q0 + k));
    const int mmask = (1 << m) - 1;
    for (int e = threadIdx.x; e < T; e += blockDim.x) {
        const u64 idx = base + (u64)(e & mmask) + ((u64)(e >> m) << q0);
        float2 v;
        if (init) { v.x = amp0; v.y = 0.0f; } else { v = psi[idx]; }
        if (do_phase) {
            double sn, cs;
            sincos(-gamma * (double)C[idx], &sn, &cs);
            const float c = (float)cs, si = (float)sn;
            const float re = v.x * c - v.y * si;
            const float im = v.x * si + v.y * c;
            v.x = re; v.y = im;
        }
        s[e] = v;
    }
    __syncthreads();
    const int half = T >> 1;
    for (int j = 0; j < k; ++j) {
        const int pos = m + j;
        const int stride = 1 << pos;
        for (int t = threadIdx.x; t < half; t += blockDim.x) {
            const int e0 = ((t >> pos) << (pos + 1)) | (t & (stride - 1));
            const int e1 = e0 | stride;
            const float2 a = s[e0];
            const float2 b = s[e1];
            // [c, -i s; -i s, c]
            float2 na, nb;
            na.x = cb * a.x + sb * b.y; na.y = cb * a.y - sb * b.x;
            nb.x = sb * a.y + cb * b.x; nb.y = -sb * a.x + cb * b.y;
            s[e0] = na; s[e1] = nb;
        }
        __syncthreads();
    }
    for (int e = threadIdx.x; e < T; e += blockDim.x) {
        const u64 idx = base + (u64)(e & mmask) + ((u64)(e >> m) << q0);
        psi[idx] = s[e];
    }
}

// Per-block float64 partial sums over 2^shift amplitudes:
// out[4*b+0] = sum p*C, +1 = sum p, +2 = sum_{popcount==K} p, +3 = sum_{popcount==K} p*C
extern "C" __global__ void reduce_kernel(const float2* __restrict__ psi, const float* __restrict__ C,
                                         double* __restrict__ out, const int shift, const int K) {
    __shared__ double sh[4][256];
    const u64 start = (u64)blockIdx.x << shift;
    const u64 len = 1ull << shift;
    double a0 = 0.0, a1 = 0.0, a2 = 0.0, a3 = 0.0;
    for (u64 t = threadIdx.x; t < len; t += blockDim.x) {
        const u64 idx = start + t;
        const float2 v = psi[idx];
        const double p = (double)v.x * (double)v.x + (double)v.y * (double)v.y;
        const double c = (double)C[idx];
        a0 += p * c; a1 += p;
        if (__popcll(idx) == K) { a2 += p; a3 += p * c; }
    }
    sh[0][threadIdx.x] = a0; sh[1][threadIdx.x] = a1; sh[2][threadIdx.x] = a2; sh[3][threadIdx.x] = a3;
    __syncthreads();
    for (int w = blockDim.x / 2; w > 0; w >>= 1) {
        if (threadIdx.x < w) {
            for (int r = 0; r < 4; ++r) sh[r][threadIdx.x] += sh[r][threadIdx.x + w];
        }
        __syncthreads();
    }
    if (threadIdx.x < 4) out[4 * blockIdx.x + threadIdx.x] = sh[threadIdx.x][0];
}
"""

_MODULE = None


def _module():  # pragma: no cover - GPU only
    global _MODULE
    if _MODULE is None:
        _MODULE = _cp.RawModule(code=_CUDA_SRC, options=("-std=c++14",))
    return _MODULE


# ----------------------------------------------------------------------------
# Cost polynomial helpers (no Qiskit)
# ----------------------------------------------------------------------------


def pauli_scale(linear: np.ndarray, quad: np.ndarray) -> float:
    """Largest |coefficient| of a non-identity Pauli term, as in ``_pauli_operator``."""
    lin = np.asarray(linear, dtype=np.float64)
    q = np.triu(np.asarray(quad, dtype=np.float64), 1)
    z = -lin / 2.0 - (q.sum(axis=1) + q.sum(axis=0)) / 4.0
    zz = q / 4.0
    vals = np.concatenate([np.abs(z), np.abs(zz[np.triu_indices(len(lin), 1)])])
    vals = vals[vals > 1e-15]
    return float(vals.max()) if vals.size else 1.0


def energy_of(chosen: Sequence[int], linear: np.ndarray, quad: np.ndarray, constant: float) -> float:
    idx = sorted(int(i) for i in chosen)
    e = float(constant) + float(np.sum(np.asarray(linear)[idx])) if idx else float(constant)
    for a in range(len(idx)):
        for b in range(a + 1, len(idx)):
            e += float(quad[idx[a], idx[b]])
    return e


def cost_vector_numpy(linear: np.ndarray, quad: np.ndarray, constant: float, scale: float) -> np.ndarray:
    """float64 doubling construction, returned as float32 ``energy/scale``."""
    n = int(len(linear))
    e = np.array([float(constant)], dtype=np.float64)
    for i in range(n):
        idx = np.arange(e.shape[0], dtype=np.int64)
        s = np.zeros(e.shape[0], dtype=np.float64)
        for j in range(i):
            if quad[j, i] != 0.0:
                s += float(quad[j, i]) * ((idx >> j) & 1)
        e = np.concatenate([e, e + float(linear[i]) + s])
    return (e / float(scale)).astype(np.float32)


def popcount_array(n: int) -> np.ndarray:
    pc = np.zeros(1, dtype=np.int8)
    for _ in range(n):
        pc = np.concatenate([pc, pc + 1])
    return pc


def _chunks(n: int) -> list[tuple[int, int, int]]:
    """(q0, k, m) tiles covering qubits [0, n)."""
    out = [(0, min(LOW_CHUNK, n), 0)]
    q = out[0][1]
    while q < n:
        k = min(HIGH_CHUNK, n - q)
        out.append((q, k, HIGH_CONTIG))
        q += k
    return out


def mix_tiled_numpy(psi: np.ndarray, n: int, beta: float) -> np.ndarray:
    """NumPy emulation of the GPU ``mix_chunk`` tiling (same index arithmetic).

    Used by the tests to check the tile/base decomposition without a GPU.
    """
    c, s = math.cos(beta), math.sin(beta)
    out = np.array(psi, copy=True)
    for q0, k, m in _chunks(n):
        tile = 1 << (k + m)
        e = np.arange(tile, dtype=np.int64)
        offs = (e & ((1 << m) - 1)) + ((e >> m) << q0)
        lowbits = q0 - m
        lowmask = (1 << lowbits) - 1 if lowbits > 0 else 0
        for bid in range(out.shape[0] // tile):
            base = ((bid & lowmask) << m) | ((bid >> lowbits) << (q0 + k))
            idx = base + offs
            v = out[idx].copy()
            for j in range(k):
                stride = 1 << (m + j)
                e0 = e[(e & stride) == 0]
                e1 = e0 | stride
                a, b = v[e0].copy(), v[e1].copy()
                v[e0] = c * a - 1j * s * b
                v[e1] = -1j * s * a + c * b
            out[idx] = v
    return out


# ----------------------------------------------------------------------------
# Simulator
# ----------------------------------------------------------------------------


@dataclass
class Moments:
    energy: float  # <C> (normalized units)
    norm: float
    feasible_mass: float  # P(popcount == K)
    feasible_energy: float  # sum_{feasible} p*C  (normalized units)


@dataclass
class DiagQaoa:
    linear: np.ndarray
    quad: np.ndarray
    constant: float
    scale: float
    k: int
    use_gpu: bool | None = None
    evals: int = 0
    seconds: float = 0.0
    _C: Any = field(default=None, repr=False)
    _psi: Any = field(default=None, repr=False)
    _pc: Any = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self.linear = np.asarray(self.linear, dtype=np.float64)
        self.quad = np.asarray(self.quad, dtype=np.float64)
        self.n = int(self.linear.shape[0])
        self.N = 1 << self.n
        if self.use_gpu is None:
            self.use_gpu = HAVE_CUPY and self.n >= 12
        if self.use_gpu and not HAVE_CUPY:
            raise RuntimeError("use_gpu requested but CuPy/CUDA is unavailable")
        if self.n > 34:
            raise ValueError("more than 34 qubits does not fit")
        q = np.triu(self.quad, 1)
        if self.use_gpu:  # pragma: no cover - GPU only
            cp = _cp
            self._C = cp.empty(self.N, dtype=cp.float32)
            lin = cp.asarray(self.linear)
            quad = cp.asarray(q.ravel())
            grid = (self.N + THREADS - 1) // THREADS
            _module().get_function("cost_kernel")(
                (grid,), (THREADS,),
                (self._C, lin, quad, np.float64(self.constant), np.float64(1.0 / self.scale),
                 np.int32(self.n), np.uint64(self.N)),
            )
            self._psi = cp.empty(self.N, dtype=cp.complex64)
            cp.cuda.Device().synchronize()
        else:
            self._C = cost_vector_numpy(self.linear, q, self.constant, self.scale)
            self._pc = popcount_array(self.n)

    # -- state evolution --------------------------------------------------
    def evolve(self, betas: Sequence[float], gammas: Sequence[float]) -> None:
        betas = [float(b) for b in betas]
        gammas = [float(g) for g in gammas]
        if len(betas) != len(gammas) or not betas:
            raise ValueError("need p >= 1 betas and gammas")
        amp0 = 1.0 / math.sqrt(self.N)
        if self.use_gpu:  # pragma: no cover - GPU only
            fn = _module().get_function("mix_chunk")
            for layer, (b, g) in enumerate(zip(betas, gammas)):
                cb, sb = np.float32(math.cos(b)), np.float32(math.sin(b))
                for ci, (q0, k, m) in enumerate(_chunks(self.n)):
                    tile = 1 << (k + m)
                    grid = self.N // tile
                    fn((grid,), (THREADS,),
                       (self._psi, self._C, np.float64(g), cb, sb, np.int32(q0), np.int32(k), np.int32(m),
                        np.int32(1 if ci == 0 else 0), np.int32(1 if (layer == 0 and ci == 0) else 0),
                        np.float32(amp0)),
                       shared_mem=tile * 8)
        else:
            psi = np.full(self.N, amp0, dtype=np.complex64)
            C64 = self._C.astype(np.float64)
            for b, g in zip(betas, gammas):
                psi *= np.exp(-1j * g * C64).astype(np.complex64)
                c = np.float32(math.cos(b))
                s = np.float32(math.sin(b))
                for qb in range(self.n):
                    v = psi.reshape(-1, 2, 1 << qb)
                    a = v[:, 0, :].copy()
                    bb = v[:, 1, :].copy()
                    v[:, 0, :] = c * a - 1j * s * bb
                    v[:, 1, :] = -1j * s * a + c * bb
            self._psi = psi

    def moments(self) -> Moments:
        if self.use_gpu:  # pragma: no cover - GPU only
            cp = _cp
            shift = min(REDUCE_SHIFT, self.n)
            nb = self.N >> shift
            out = cp.zeros(4 * nb, dtype=cp.float64)
            _module().get_function("reduce_kernel")((nb,), (THREADS,), (self._psi, self._C, out, np.int32(shift), np.int32(self.k)))
            tot = out.reshape(nb, 4).sum(axis=0).get()
            return Moments(float(tot[0]), float(tot[1]), float(tot[2]), float(tot[3]))
        p = np.abs(self._psi.astype(np.complex128)) ** 2
        C64 = self._C.astype(np.float64)
        feas = self._pc == self.k
        return Moments(float(p @ C64), float(p.sum()), float(p[feas].sum()), float(p[feas] @ C64[feas]))

    def expectation(self, betas: Sequence[float], gammas: Sequence[float]) -> float:
        t0 = time.perf_counter()
        self.evolve(betas, gammas)
        e = self.moments().energy
        self.evals += 1
        self.seconds += time.perf_counter() - t0
        return e

    def probability(self, index: int) -> float:
        v = complex(self._psi[int(index)].item()) if self.use_gpu else complex(self._psi[int(index)])
        return float(abs(v) ** 2)

    def state_numpy(self) -> np.ndarray:
        return self._psi.get() if self.use_gpu else np.array(self._psi)

    def sample(self, shots: int, seed: int) -> np.ndarray:
        """Exact sampling from |psi|^2 by two-level inverse CDF (blocks, then within a block)."""
        rng = np.random.default_rng(int(seed))
        u = np.sort(rng.random(int(shots)))
        shift = min(REDUCE_SHIFT, self.n)
        nb = self.N >> shift
        if self.use_gpu:  # pragma: no cover - GPU only
            cp = _cp
            out = cp.zeros(4 * nb, dtype=cp.float64)
            _module().get_function("reduce_kernel")((nb,), (THREADS,), (self._psi, self._C, out, np.int32(shift), np.int32(self.k)))
            bp = out.reshape(nb, 4)[:, 1].get()
        else:
            p = np.abs(self._psi.astype(np.complex128)) ** 2
            bp = p.reshape(nb, -1).sum(axis=1)
        total = bp.sum()
        cdf = np.cumsum(bp) / total
        blocks = np.minimum(np.searchsorted(cdf, u, side="right"), nb - 1)
        res = np.empty(len(u), dtype=np.int64)
        for b in np.unique(blocks):
            sel = np.nonzero(blocks == b)[0]
            lo = 0.0 if b == 0 else cdf[b - 1]
            seg = self._psi[int(b) << shift:(int(b) + 1) << shift]
            if self.use_gpu:  # pragma: no cover
                seg = seg.get()
            sp = np.abs(seg.astype(np.complex128)) ** 2
            local = np.cumsum(sp) / total + lo
            pos = np.minimum(np.searchsorted(local, u[sel], side="right"), len(sp) - 1)
            res[sel] = (int(b) << shift) + pos
        return res

    def free(self) -> None:
        self._psi = None
        self._C = None
        if self.use_gpu:  # pragma: no cover
            _cp.get_default_memory_pool().free_all_blocks()


# ----------------------------------------------------------------------------
# Angle optimization: p = 1 grid + COBYLA, then layerwise INTERP warm start
# ----------------------------------------------------------------------------

BUDGETS = {
    "full": {1: 200, 2: 750, 3: 1000, 4: 1000, 5: 1000},
    "econ": {1: 150, 2: 300, 3: 300, 4: 300, 5: 300},
}


def interp(prev: np.ndarray) -> np.ndarray:
    """INTERP warm start (Zhou et al., PRX 10, 021067, 2020): p-1 -> p angles."""
    q = len(prev)
    v = np.concatenate([[0.0], np.asarray(prev, dtype=np.float64), [0.0]])
    p = q + 1
    return np.array([((i - 1) / q) * v[i - 1] + ((q - i + 1) / q) * v[i] for i in range(1, p + 1)])


def p1_grid(n_beta: int = 8, n_gamma: int = 12) -> list[tuple[float, float]]:
    betas = np.linspace(math.pi / 16, math.pi / 2 - math.pi / 16, n_beta)
    gammas = np.linspace(0.05, 1.5, n_gamma)
    return [(float(b), float(g)) for g in gammas for b in betas]


def optimize_path(
    sim: DiagQaoa,
    p_max: int,
    budget: dict[int, int],
    on_stage: Callable[[dict[str, Any]], None] | None = None,
    deadline: float | None = None,
) -> list[dict[str, Any]]:
    """p = 1: 8x12 grid then COBYLA; p >= 2: COBYLA from the INTERP of p - 1.

    ``budget[p]`` caps the energy evaluations of stage p. If ``deadline``
    (epoch seconds) passes, the current stage keeps its best point so far and
    the path stops there.
    """
    from scipy.optimize import minimize

    stages: list[dict[str, Any]] = []
    prev_b: np.ndarray | None = None
    prev_g: np.ndarray | None = None
    for p in range(1, p_max + 1):
        t0 = time.perf_counter()
        e0 = sim.evals
        best = {"val": math.inf, "x": None}

        def f(x: np.ndarray, p: int = p) -> float:
            if deadline is not None and time.time() > deadline:
                raise TimeoutError("deadline reached")
            val = sim.expectation(x[:p], x[p:])
            if val < best["val"]:
                best["val"], best["x"] = val, np.array(x, dtype=np.float64)
            return val

        truncated = False
        nfev, success, message = 0, False, ""
        try:
            if p == 1:
                grid = p1_grid()
                vals = [f(np.array([b, g])) for b, g in grid]
                x0 = np.array(grid[int(np.argmin(vals))])
                start_kind = f"grid{len(grid)}+cobyla"
                maxiter = max(10, budget[1] - len(grid))
            else:
                x0 = np.concatenate([interp(prev_b), interp(prev_g)])
                start_kind = "interp"
                maxiter = budget[p]
            start_val = f(x0)
            r = minimize(f, x0, method="COBYLA", options={"maxiter": int(maxiter), "rhobeg": 0.1, "tol": 1e-7})
            nfev, success, message = int(r.nfev), bool(r.success), str(r.message)
        except TimeoutError:
            truncated = True
            start_val = math.nan if "start_val" not in locals() else start_val
            maxiter = locals().get("maxiter", 0)
            start_kind = locals().get("start_kind", "")
        if best["x"] is None:
            break
        x = best["x"]
        prev_b, prev_g = x[:p].copy(), x[p:].copy()
        stage = {
            "p": p,
            "betas": [float(v) for v in prev_b],
            "gammas": [float(v) for v in prev_g],
            "energy_norm": float(best["val"]),
            "start": start_kind,
            "start_energy_norm": float(start_val),
            "evals": int(sim.evals - e0),
            "budget": int(budget[p]),
            "cobyla_nfev": nfev,
            "cobyla_success": success,
            "cobyla_message": message,
            "hit_maxiter": bool(nfev >= int(maxiter)) if not truncated else None,
            "truncated_by_deadline": truncated,
            "seconds": time.perf_counter() - t0,
        }
        stages.append(stage)
        if on_stage is not None:
            on_stage(stage)
        if truncated:
            break
    return stages
