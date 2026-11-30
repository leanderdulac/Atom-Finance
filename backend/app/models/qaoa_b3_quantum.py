"""QAOA subset selection on a local Aer simulator and on IBM Quantum hardware.

Paper research only. Nothing in this module sends a broker order.
``eligible_for_live_trading`` stays false.

``qaoa_aer`` draws the published sample from Qiskit Aer (statevector) for
instances of at most 28 qubits. Angle search uses an exact statevector
expectation of the same cost operator, on the full instance when it is small
and on a deterministic proxy otherwise.

``qaoa_ibm`` does not run a variational loop on the QPU. Angles come from that
classical search, or from a fixed schedule, and the hardware sees one SamplerV2
job (a Batch). Extra hardware evaluations are opt-in and run inside a Session,
still under the same QPU-second budget. The default budget is 300 seconds.
A real run refuses to call ``SamplerV2.run`` when the pre-submit estimate is
above the budget.

Pre-submit QPU seconds, per circuit:

    t_shot = t_circuit + t_rep
    t_circuit = QuantumCircuit.estimate_duration(backend.target)
                (critical path of the backend instruction durations)
    t_rep = backend configuration default_rep_delay, in seconds,
            or 250 microseconds when the backend does not publish one
            (the documented Heron default)
    executed shots = the ``shots`` argument of SamplerV2.run
    qpu_seconds = executed_shots * t_shot

Twirling partitions those shots; it does not multiply them, because the shot
count passed to ``run`` is the primitive's execution interface. Dynamical
decoupling (XY4) fills idle time already inside ``t_circuit`` and is not added
again. One Batch job holds every requested date and every requested p.
``qpu_seconds_per_job`` is the sum of those circuits. ``qpu_seconds_total``
multiplies by ``max_hardware_evals`` (default 1).

``SamplerV2.run(dry_run=True)`` still creates a server job so Runtime can fill
``usage_estimation["quantum_seconds"]``. This module does not call that. The
budget uses the local critical-path estimate above.

The token is read from ``IBM_QUANTUM_TOKEN`` or ``IBM_QUANTUM_TOKEN_FILE``.
The instance is ``IBM_QUANTUM_INSTANCE``. Neither value is written into a
report. Channel is ``ibm_quantum_platform``.
"""

from __future__ import annotations

import json
import logging
import math
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from qiskit import QuantumCircuit
from qiskit.circuit.library import PauliEvolutionGate
from qiskit.quantum_info import SparsePauliOp
from qiskit.transpiler.preset_passmanagers import generate_preset_pass_manager
from scipy.optimize import minimize

from app.models.qaoa_b3 import (
    ELIGIBLE_FOR_LIVE_TRADING,
    FAMILY_ID,
    HOLDING_SESSIONS,
    K_GRID,
    LAMBDA_GRID,
    SA_SEED,
    Snapshot,
    canon_float,
    judge,
    objective_score,
    prior_ledger,
    solve_milp,
    solve_sa,
)
from app.models.qaoa_b3 import (
    _cost_vector as cost_vector,
)
from app.models.qaoa_b3 import (
    _estimable_panel as estimable_panel,
)
from app.models.qaoa_b3_io import read_table

AER_QUBIT_LIMIT = 28
DEFAULT_BUDGET_SECONDS = 300.0
DEFAULT_SHOTS = 4096
DEFAULT_BACKEND_NAME = "ibm_fez"
HERON_BACKENDS = ("ibm_fez", "ibm_kingston")
CHANNEL = "ibm_quantum_platform"
HERON_DEFAULT_REP_DELAY_S = 250e-6
DEFAULT_FULL_OPTIMIZE_QUBITS = 12
DEFAULT_PROXY_QUBITS = 12
TWO_Q_GATES = frozenset(
    {"cx", "cz", "ecr", "rzz", "rzx", "cp", "swap", "iswap", "dcx", "crx", "cry", "crz", "rxx", "ryy"}
)
FIXED_BETA = {1: (0.4,), 2: (0.6, 0.3)}
FIXED_GAMMA = {1: (0.8,), 2: (0.4, 0.8)}
ESTIMATE_FORMULA = (
    "qpu_seconds = shots * (estimate_duration(target) + rep_delay) summed over circuits in the job, "
    "times max_hardware_evals. shots passed to SamplerV2.run are the executed shots; "
    "twirling partitions them. XY4 dynamical decoupling is not added on top of the critical path. "
    "Server-side usage_estimation is not requested, because SamplerV2.run(dry_run=True) still submits a job."
)

SamplerFactory = Callable[..., Any]


class MissingIbmCredentials(RuntimeError):
    """Token or instance is absent, or the service rejected the connection."""


class QaoaInstanceTooLarge(RuntimeError):
    """The local Aer sampler refuses instances above ``AER_QUBIT_LIMIT`` qubits."""


class QpuBudgetExceeded(RuntimeError):
    """The pre-submit estimate is above the budget. Nothing was submitted."""

    def __init__(self, estimate: QpuEstimate):
        self.estimate = estimate
        super().__init__(
            f"QPU estimate {estimate.qpu_seconds_total:.6f}s exceeds budget "
            f"{estimate.budget_seconds:.6f}s. Nothing was submitted."
        )


class QpuEstimateUnavailable(RuntimeError):
    """The transpiled circuit could not be priced, so a job must not be sent."""


@dataclass
class CostModel:
    operator: SparsePauliOp
    scale: float
    penalty: float
    linear: np.ndarray
    quad: np.ndarray
    constant: float
    n: int
    k: int

    def energy(self, chosen: Sequence[int]) -> float:
        x = np.zeros(self.n, dtype=np.float64)
        if chosen:
            x[list(chosen)] = 1.0
        pair = 0.0
        for i in range(self.n):
            if x[i] == 0.0:
                continue
            for j in range(i + 1, self.n):
                if x[j] != 0.0:
                    pair += float(self.quad[i, j])
        return float(self.linear @ x) + pair + self.constant


@dataclass
class AngleChoice:
    betas: np.ndarray
    gammas: np.ndarray
    source: str
    optimized_qubits: int
    strategy: str


@dataclass
class PreparedInstance:
    rebalance: str
    p: int
    k: int
    lam: float
    tickers: list[str]
    model: CostModel
    angles: AngleChoice
    logical: QuantumCircuit
    mu: np.ndarray
    sigma: np.ndarray
    cost: np.ndarray


@dataclass
class QpuEstimate:
    backend_name: str
    backend_qubits: int | None
    shots: int
    n_circuits: int
    n_jobs: int
    depth: list[int]
    twoq_gates: list[int]
    twoq_depth: list[int | None]
    circuit_duration_s: list[float]
    duration_source: list[str]
    rep_delay_s: float
    rep_delay_source: str
    qpu_seconds_per_circuit: list[float]
    qpu_seconds_per_job: float
    qpu_seconds_total: float
    budget_seconds: float
    within_budget: bool
    max_hardware_evals: int
    dynamical_decoupling: bool
    twirling: bool
    formula: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend_name": self.backend_name,
            "backend_qubits": self.backend_qubits,
            "shots": self.shots,
            "n_circuits": self.n_circuits,
            "n_jobs": self.n_jobs,
            "depth": self.depth,
            "twoq_gates": self.twoq_gates,
            "twoq_depth": self.twoq_depth,
            "circuit_duration_s": self.circuit_duration_s,
            "duration_source": self.duration_source,
            "rep_delay_s": self.rep_delay_s,
            "rep_delay_source": self.rep_delay_source,
            "qpu_seconds_per_circuit": self.qpu_seconds_per_circuit,
            "qpu_seconds_per_job": self.qpu_seconds_per_job,
            "qpu_seconds_total": self.qpu_seconds_total,
            "budget_seconds": self.budget_seconds,
            "within_budget": self.within_budget,
            "max_hardware_evals": self.max_hardware_evals,
            "dynamical_decoupling": self.dynamical_decoupling,
            "twirling": self.twirling,
            "formula": self.formula,
            "eligible_for_live_trading": ELIGIBLE_FOR_LIVE_TRADING,
            "submitted": False,
        }


def redact(text: str, secret: str | None) -> str:
    if not secret:
        return text
    return text.replace(secret, "[redacted]")


def load_token() -> str:
    env = os.environ.get("IBM_QUANTUM_TOKEN", "").strip()
    if env:
        return env
    raw_path = os.environ.get("IBM_QUANTUM_TOKEN_FILE", "").strip()
    if not raw_path:
        raise MissingIbmCredentials(
            "Set IBM_QUANTUM_TOKEN or IBM_QUANTUM_TOKEN_FILE. No quantum job was submitted."
        )
    path = Path(raw_path)
    if not path.is_file():
        raise MissingIbmCredentials(
            "IBM_QUANTUM_TOKEN_FILE does not point at a file. No quantum job was submitted."
        )
    token = path.read_text(encoding="utf-8").strip()
    if not token:
        raise MissingIbmCredentials("IBM_QUANTUM_TOKEN_FILE is empty. No quantum job was submitted.")
    return token


def load_instance() -> str:
    instance = os.environ.get("IBM_QUANTUM_INSTANCE", "").strip()
    if not instance:
        raise MissingIbmCredentials(
            "Set IBM_QUANTUM_INSTANCE to the IBM Quantum instance (CRN or hub/group/project). "
            "No quantum job was submitted."
        )
    return instance


def _install_redacting_filter(token: str) -> None:
    class _Redact(logging.Filter):
        def filter(self, record: logging.LogRecord) -> bool:
            message = record.getMessage()
            if token and token in message:
                record.msg = message.replace(token, "[redacted]")
                record.args = ()
            return True

    logger = logging.getLogger("qiskit_ibm_runtime")
    if not any(isinstance(item, _Redact) for item in logger.filters):
        logger.addFilter(_Redact())


def connect_ibm(token: str, instance: str, backend_name: str) -> tuple[Any, Any]:
    """Open the runtime service. The token is scrubbed from any raised message."""
    _install_redacting_filter(token)
    try:
        from qiskit_ibm_runtime import QiskitRuntimeService

        service = QiskitRuntimeService(channel=CHANNEL, token=token, instance=instance)
        backend = service.backend(backend_name)
    except Exception as exc:
        cleaned = redact(str(exc), token)
        raise MissingIbmCredentials(cleaned or "IBM Quantum connection failed. No quantum job was submitted.") from None
    return service, backend


def check_grid(k: int, lam: float, layers: Sequence[int]) -> None:
    if int(k) not in K_GRID:
        raise ValueError(f"K must be one of {list(K_GRID)}")
    if canon_float(float(lam)) not in LAMBDA_GRID:
        raise ValueError(f"lambda must be one of {list(LAMBDA_GRID)}")
    for layer in layers:
        if int(layer) not in (1, 2):
            raise ValueError("p must be 1 or 2")


def portfolio_cost(mu: np.ndarray, sigma: np.ndarray, cost: np.ndarray, k: int, lam: float) -> CostModel:
    """Ising cost of ``-score + penalty (sum x - K)^2``, normalized for the ansatz.

    ``x_i = 1`` is the selected name and is the computational ``|1>`` state.
    The penalty is larger than the unconstrained polynomial's range, so every
    infeasible string is worse than every feasible string. Samples can still
    miss that optimum at small p; the decoder then repairs to K.
    """
    mu_v = np.asarray(mu, dtype=np.float64)
    sigma_m = np.asarray(sigma, dtype=np.float64)
    sigma_m = 0.5 * (sigma_m + sigma_m.T)
    cost_v = np.asarray(cost, dtype=np.float64)
    n = int(mu_v.shape[0])
    if sigma_m.shape != (n, n) or cost_v.shape != (n,):
        raise ValueError("mu, Sigma and cost must share one width")
    if k < 1 or k > n:
        raise ValueError("K must be between 1 and the number of estimable names")
    width = float(k)
    linear_scale = HOLDING_SESSIONS / width
    quad_scale = float(lam) * HOLDING_SESSIONS / (width * width)
    cash_scale = 1.0 / width
    linear = -linear_scale * mu_v + quad_scale * np.diag(sigma_m) + cash_scale * cost_v
    quad = 2.0 * quad_scale * sigma_m.copy()
    np.fill_diagonal(quad, 0.0)
    variation = float(np.abs(linear).sum() + 0.5 * np.abs(quad).sum())
    penalty = variation + 1.0
    linear = linear + penalty * (1.0 - 2.0 * width)
    quad = quad + penalty * 2.0
    np.fill_diagonal(quad, 0.0)
    constant = penalty * width * width
    operator, scale = _pauli_operator(linear, quad, constant)
    return CostModel(
        operator=operator,
        scale=scale,
        penalty=penalty,
        linear=linear,
        quad=quad,
        constant=constant,
        n=n,
        k=int(k),
    )


def _pauli_label(n: int, qubits: Sequence[int]) -> str:
    chars = ["I"] * n
    for qubit in qubits:
        chars[n - 1 - int(qubit)] = "Z"
    return "".join(chars)


def _pauli_operator(linear: np.ndarray, quad: np.ndarray, constant: float) -> tuple[SparsePauliOp, float]:
    """Map the binary polynomial onto Z / ZZ. ``|1>`` means selected."""
    n = int(linear.shape[0])
    coeffs: dict[str, float] = {_pauli_label(n, ()): float(constant)}
    for i in range(n):
        # x_i = (I - Z_i) / 2
        weight = float(linear[i])
        coeffs[_pauli_label(n, ())] = coeffs[_pauli_label(n, ())] + weight / 2.0
        label = _pauli_label(n, (i,))
        coeffs[label] = coeffs.get(label, 0.0) - weight / 2.0
    for i in range(n):
        for j in range(i + 1, n):
            # x_i x_j = (I - Z_i - Z_j + Z_i Z_j) / 4
            weight = float(quad[i, j])
            if weight == 0.0:
                continue
            coeffs[_pauli_label(n, ())] = coeffs[_pauli_label(n, ())] + weight / 4.0
            left = _pauli_label(n, (i,))
            right = _pauli_label(n, (j,))
            both = _pauli_label(n, (i, j))
            coeffs[left] = coeffs.get(left, 0.0) - weight / 4.0
            coeffs[right] = coeffs.get(right, 0.0) - weight / 4.0
            coeffs[both] = coeffs.get(both, 0.0) + weight / 4.0
    items = [(label, value) for label, value in coeffs.items() if abs(value) > 1e-15]
    if not items:
        items = [(_pauli_label(n, ()), 0.0)]
    raw = SparsePauliOp.from_list(items).simplify()
    identity = "I" * n
    scale = 0.0
    for pauli, coeff in zip(raw.paulis, raw.coeffs, strict=False):
        if str(pauli) == identity:
            continue
        scale = max(scale, abs(float(np.real(coeff))))
    if scale == 0.0:
        scale = 1.0
    normalized = (raw / scale).simplify()
    return normalized, float(scale)


def raw_operator(model: CostModel) -> SparsePauliOp:
    """Un-normalized operator, so a basis-state expectation equals ``model.energy``."""
    return (model.operator * model.scale).simplify()


def indices_from_bitstring(bitstring: str, n: int) -> list[int]:
    """Qiskit bitstrings put qubit 0 on the right."""
    text = bitstring.replace(" ", "")
    if len(text) < n:
        text = text.zfill(n)
    if len(text) > n:
        text = text[-n:]
    if any(char not in "01" for char in text):
        raise ValueError("bitstring must be bits")
    chosen = [qubit for qubit, bit in enumerate(reversed(text)) if bit == "1"]
    return chosen


def _evolve(operator: SparsePauliOp, betas: np.ndarray, gammas: np.ndarray, measure: bool) -> QuantumCircuit:
    n = operator.num_qubits
    circuit = QuantumCircuit(n)
    circuit.h(range(n))
    for beta, gamma in zip(betas, gammas, strict=True):
        circuit.append(PauliEvolutionGate(operator, time=float(gamma)), range(n))
        circuit.rx(2.0 * float(beta), range(n))
    flat = circuit.decompose(reps=2)
    if measure:
        flat.measure_all()
    return flat


def _expectation(operator: SparsePauliOp, betas: np.ndarray, gammas: np.ndarray) -> float:
    from qiskit.quantum_info import Statevector

    circuit = _evolve(operator, betas, gammas, measure=False)
    value = Statevector.from_instruction(circuit).expectation_value(operator)
    return float(np.real(value))


def fixed_angles(p: int) -> tuple[np.ndarray, np.ndarray]:
    if p not in FIXED_BETA:
        raise ValueError("p must be 1 or 2")
    return np.asarray(FIXED_BETA[p], dtype=np.float64), np.asarray(FIXED_GAMMA[p], dtype=np.float64)


def optimize_angles(operator: SparsePauliOp, p: int, maxiter: int) -> tuple[np.ndarray, np.ndarray]:
    """Deterministic COBYLA on the exact statevector expectation. No shots and no QPU."""
    if p == 1:
        starts = ((0.4, 0.8), (0.2, 0.4), (1.0, 0.6))
    else:
        beta0, gamma0 = fixed_angles(p)
        starts = (tuple(beta0) + tuple(gamma0),)
    best_value = math.inf
    best_point: np.ndarray | None = None
    for start in starts:
        point0 = np.asarray(start, dtype=np.float64)

        def objective(point: np.ndarray) -> float:
            betas = np.asarray(point[:p], dtype=np.float64)
            gammas = np.asarray(point[p:], dtype=np.float64)
            return _expectation(operator, betas, gammas)

        result = minimize(objective, point0, method="COBYLA", options={"maxiter": int(maxiter), "rhobeg": 0.25})
        candidate = np.asarray(result.x, dtype=np.float64)
        value = float(objective(candidate))
        if value < best_value:
            best_value = value
            best_point = candidate
    if best_point is None:
        beta0, gamma0 = fixed_angles(p)
        return beta0, gamma0
    return best_point[:p].copy(), best_point[p:].copy()


def proxy_indices(mu: np.ndarray, proxy_n: int) -> np.ndarray:
    order = sorted(range(int(mu.shape[0])), key=lambda i: (-abs(float(mu[i])), i))
    return np.asarray(order[: int(proxy_n)], dtype=np.int64)


def choose_angles(
    mu: np.ndarray,
    sigma: np.ndarray,
    cost: np.ndarray,
    k: int,
    lam: float,
    p: int,
    *,
    strategy: str,
    full_optimize_qubits: int,
    proxy_qubits: int,
    maxiter: int,
) -> tuple[CostModel, AngleChoice]:
    model = portfolio_cost(mu, sigma, cost, k, lam)
    n = model.n
    if strategy not in {"aer_transfer", "fixed"}:
        raise ValueError("angle strategy must be aer_transfer or fixed")
    if strategy == "fixed":
        betas, gammas = fixed_angles(p)
        return model, AngleChoice(betas, gammas, "fixed", 0, strategy)
    if n <= int(full_optimize_qubits):
        betas, gammas = optimize_angles(model.operator, p, maxiter)
        return model, AngleChoice(betas, gammas, "full_instance", n, strategy)
    proxy_n = min(int(proxy_qubits), n)
    if proxy_n > AER_QUBIT_LIMIT:
        raise QaoaInstanceTooLarge(f"proxy has {proxy_n} qubits; the local limit is {AER_QUBIT_LIMIT}")
    if proxy_n < 2:
        betas, gammas = fixed_angles(p)
        return model, AngleChoice(betas, gammas, "fixed", 0, strategy)
    chosen = proxy_indices(mu, proxy_n)
    k_proxy = int(round(k * proxy_n / n))
    k_proxy = min(proxy_n - 1, max(1, k_proxy))
    sub_mu = np.asarray(mu, dtype=np.float64)[chosen]
    sub_sigma = np.asarray(sigma, dtype=np.float64)[np.ix_(chosen, chosen)]
    sub_cost = np.asarray(cost, dtype=np.float64)[chosen]
    sub_model = portfolio_cost(sub_mu, sub_sigma, sub_cost, k_proxy, lam)
    betas, gammas = optimize_angles(sub_model.operator, p, maxiter)
    return model, AngleChoice(betas, gammas, "proxy", proxy_n, strategy)


def sample_aer(circuit: QuantumCircuit, shots: int, seed: int) -> dict[str, int]:
    from qiskit_aer import AerSimulator

    simulator = AerSimulator(method="statevector")
    result = simulator.run(circuit, shots=int(shots), seed_simulator=int(seed)).result()
    counts = result.get_counts()
    return {str(key).replace(" ", ""): int(value) for key, value in counts.items()}


def counts_from_pub(pub: Any) -> dict[str, int]:
    data = getattr(pub, "data", None)
    meas = getattr(data, "meas", None)
    if meas is not None and hasattr(meas, "get_counts"):
        raw = meas.get_counts()
    elif hasattr(pub, "get_counts"):
        raw = pub.get_counts()
    else:
        raise RuntimeError("sampler result has no measurement counts")
    return {str(key).replace(" ", ""): int(value) for key, value in raw.items()}


def _mean_energy(counts: Mapping[str, int], model: CostModel) -> float:
    total = sum(int(value) for value in counts.values())
    if total <= 0:
        return 0.0
    acc = 0.0
    for bitstring, shots in counts.items():
        acc += int(shots) * model.energy(indices_from_bitstring(str(bitstring), model.n))
    return acc / float(total)


def _repair(
    selected: set[int],
    mu: np.ndarray,
    sigma: np.ndarray,
    cost: np.ndarray,
    k: int,
    lam: float,
) -> list[int]:
    n = int(mu.shape[0])
    while len(selected) > k:
        best_index = None
        best_score = -math.inf
        for index in sorted(selected):
            trial = selected - {index}
            score = objective_score(mu, sigma, cost, sorted(trial), lam)
            if score > best_score:
                best_score = score
                best_index = index
        if best_index is None:
            break
        selected.remove(best_index)
    while len(selected) < k:
        best_index = None
        best_score = -math.inf
        for index in range(n):
            if index in selected:
                continue
            trial = selected | {index}
            score = objective_score(mu, sigma, cost, sorted(trial), lam)
            if score > best_score:
                best_score = score
                best_index = index
        if best_index is None:
            break
        selected.add(best_index)
    return sorted(selected)


def decode_counts(
    counts: Mapping[str, int],
    mu: np.ndarray,
    sigma: np.ndarray,
    cost: np.ndarray,
    k: int,
    lam: float,
) -> dict[str, Any]:
    n = int(mu.shape[0])
    feasible: list[tuple[float, int, str, list[int]]] = []
    closest: tuple[int, int, str, list[int]] | None = None
    for bitstring, shots in counts.items():
        chosen = indices_from_bitstring(str(bitstring), n)
        weight = len(chosen)
        if weight == k:
            score = objective_score(mu, sigma, cost, chosen, lam)
            feasible.append((score, int(shots), str(bitstring), chosen))
        distance = abs(weight - k)
        rank = (distance, -int(shots), str(bitstring))
        if closest is None or rank < (closest[0], closest[1], closest[2]):
            closest = (distance, -int(shots), str(bitstring), chosen)
    if feasible:
        feasible.sort(key=lambda item: (-item[0], -item[1], item[2]))
        score, _shots, _text, chosen = feasible[0]
        return {
            "indices": chosen,
            "objective": score,
            "feasible_raw": True,
            "repaired": False,
            "raw_weight": k,
        }
    if closest is None:
        repaired = _repair(set(), mu, sigma, cost, k, lam)
        objective = objective_score(mu, sigma, cost, repaired, lam) if len(repaired) == k else None
        return {
            "indices": repaired,
            "objective": objective,
            "feasible_raw": False,
            "repaired": True,
            "raw_weight": None,
        }
    repaired = _repair(set(closest[3]), mu, sigma, cost, k, lam)
    objective = objective_score(mu, sigma, cost, repaired, lam) if len(repaired) == k else None
    return {
        "indices": repaired,
        "objective": objective,
        "feasible_raw": False,
        "repaired": True,
        "raw_weight": len(closest[3]),
    }


def prepare_instance(
    mu: np.ndarray,
    sigma: np.ndarray,
    cost: np.ndarray,
    k: int,
    lam: float,
    p: int,
    *,
    rebalance: str,
    tickers: Sequence[str],
    strategy: str,
    full_optimize_qubits: int,
    proxy_qubits: int,
    maxiter: int,
    solver: str,
) -> PreparedInstance:
    n = int(np.asarray(mu).shape[0])
    if solver == "qaoa_aer" and n > AER_QUBIT_LIMIT:
        raise QaoaInstanceTooLarge(
            f"qaoa_aer supports at most {AER_QUBIT_LIMIT} qubits; this instance has {n}. Use qaoa_ibm."
        )
    model, angles = choose_angles(
        mu,
        sigma,
        cost,
        k,
        lam,
        p,
        strategy=strategy,
        full_optimize_qubits=full_optimize_qubits,
        proxy_qubits=proxy_qubits,
        maxiter=maxiter,
    )
    logical = _evolve(model.operator, angles.betas, angles.gammas, measure=True)
    return PreparedInstance(
        rebalance=rebalance,
        p=int(p),
        k=int(k),
        lam=float(lam),
        tickers=list(tickers),
        model=model,
        angles=angles,
        logical=logical,
        mu=np.asarray(mu, dtype=np.float64),
        sigma=np.asarray(sigma, dtype=np.float64),
        cost=np.asarray(cost, dtype=np.float64),
    )


def classical_reference(
    mu: np.ndarray,
    sigma: np.ndarray,
    cost: np.ndarray,
    k: int,
    lam: float,
    picked: Sequence[int] | None,
) -> dict[str, Any]:
    milp = solve_milp(mu, sigma, cost, k, lam)
    annealed = solve_sa(mu, sigma, cost, k, lam, SA_SEED)
    qaoa_score = None
    if picked is not None and len(picked) == k:
        qaoa_score = objective_score(mu, sigma, cost, picked, lam)
    milp_score = None if milp is None else objective_score(mu, sigma, cost, milp, lam)
    sa_score = objective_score(mu, sigma, cost, annealed, lam) if len(annealed) == k else None

    def gap(left: float | None, right: float | None) -> float | None:
        if left is None or right is None:
            return None
        delta = left - right
        # Objective values agree well below the scale of the score. Keep a zero.
        if abs(delta) < 1e-9:
            return 0.0
        return delta

    def overlap(other: Sequence[int] | None) -> float | None:
        if picked is None or other is None or k < 1:
            return None
        return len(set(picked) & set(other)) / float(k)

    return {
        "objective": qaoa_score,
        "feasible_k": bool(picked is not None and len(picked) == k),
        "milp_indices": None if milp is None else [int(i) for i in milp],
        "milp_objective": milp_score,
        "sa_indices": [int(i) for i in annealed],
        "sa_objective": sa_score,
        "objective_gap_vs_milp": gap(milp_score, qaoa_score),
        "objective_gap_vs_sa": gap(sa_score, qaoa_score),
        "overlap_vs_milp": overlap(milp),
        "overlap_vs_sa": overlap(annealed),
        "eligible_for_live_trading": ELIGIBLE_FOR_LIVE_TRADING,
    }


def solve_local(
    mu: np.ndarray,
    sigma: np.ndarray,
    cost: np.ndarray,
    k: int,
    lam: float,
    p: int,
    *,
    shots: int,
    seed: int,
    strategy: str = "aer_transfer",
    full_optimize_qubits: int = DEFAULT_FULL_OPTIMIZE_QUBITS,
    proxy_qubits: int = DEFAULT_PROXY_QUBITS,
    maxiter: int = 25,
    rebalance: str = "",
    tickers: Sequence[str] | None = None,
) -> dict[str, Any]:
    prepared = prepare_instance(
        mu,
        sigma,
        cost,
        k,
        lam,
        p,
        rebalance=rebalance,
        tickers=list(tickers or []),
        strategy=strategy,
        full_optimize_qubits=full_optimize_qubits,
        proxy_qubits=proxy_qubits,
        maxiter=maxiter,
        solver="qaoa_aer",
    )
    counts = sample_aer(prepared.logical, shots, seed)
    decoded = decode_counts(counts, prepared.mu, prepared.sigma, prepared.cost, k, lam)
    reference = classical_reference(prepared.mu, prepared.sigma, prepared.cost, k, lam, decoded["indices"])
    return _public_row(prepared, decoded, reference, solver="qaoa_aer", seed=seed, shots=shots)


def _public_row(
    prepared: PreparedInstance,
    decoded: Mapping[str, Any] | None,
    reference: Mapping[str, Any],
    *,
    solver: str,
    seed: int,
    shots: int,
) -> dict[str, Any]:
    indices = [] if decoded is None else list(decoded["indices"])
    names = [prepared.tickers[i] for i in indices] if prepared.tickers else []
    row: dict[str, Any] = {
        "rebalance_date": prepared.rebalance,
        "solver": solver,
        "K": prepared.k,
        "lambda": canon_float(prepared.lam),
        "p": prepared.p,
        "tickers": names,
        "indices": indices,
        "seed": int(seed),
        "shots": int(shots),
        "angle_strategy": prepared.angles.strategy,
        "angle_source": prepared.angles.source,
        "angle_optimized_qubits": prepared.angles.optimized_qubits,
        "betas": [float(value) for value in prepared.angles.betas],
        "gammas": [float(value) for value in prepared.angles.gammas],
        "coeff_scale": prepared.model.scale,
        "penalty": prepared.model.penalty,
        "feasible_raw": None if decoded is None else bool(decoded["feasible_raw"]),
        "repaired": None if decoded is None else bool(decoded["repaired"]),
        "raw_weight": None if decoded is None else decoded["raw_weight"],
        "eligible_for_live_trading": ELIGIBLE_FOR_LIVE_TRADING,
    }
    row.update(reference)
    if prepared.tickers:
        if reference["milp_indices"] is None:
            row["milp_tickers"] = None
        else:
            row["milp_tickers"] = [prepared.tickers[i] for i in reference["milp_indices"]]
        row["sa_tickers"] = [prepared.tickers[i] for i in reference["sa_indices"]]
    else:
        row["milp_tickers"] = None
        row["sa_tickers"] = None
    if decoded is not None:
        row["objective"] = decoded["objective"]
        row["feasible_k"] = len(indices) == prepared.k
    return row


def _gate_duration(target: Any, name: str) -> float | None:
    try:
        props = target[name]
    except Exception:
        return None
    values = []
    for prop in props.values():
        duration = getattr(prop, "duration", None)
        if duration is None:
            continue
        number = float(duration)
        if number > 0.0 and math.isfinite(number):
            values.append(number)
    if not values:
        return None
    return float(np.median(np.asarray(values, dtype=np.float64)))


def _fallback_duration(circuit: QuantumCircuit, backend: Any) -> float:
    target = backend.target
    twoq = circuit.depth(lambda inst: getattr(inst.operation, "num_qubits", 0) == 2)
    oneq = circuit.depth(
        lambda inst: getattr(inst.operation, "num_qubits", 0) == 1 and getattr(inst.operation, "name", "") != "barrier"
    )
    t2 = _gate_duration(target, "cz") or _gate_duration(target, "ecr") or _gate_duration(target, "cx") or 0.0
    t1 = _gate_duration(target, "sx") or _gate_duration(target, "x") or 0.0
    measure = _gate_duration(target, "measure") or 0.0
    return float(twoq) * t2 + float(oneq) * t1 + measure


def _twoq_count(circuit: QuantumCircuit) -> int:
    return sum(int(circuit.count_ops().get(name, 0)) for name in TWO_Q_GATES)


def _twoq_depth(circuit: QuantumCircuit) -> int | None:
    try:
        return int(circuit.depth(lambda inst: getattr(inst.operation, "num_qubits", 0) == 2))
    except Exception:
        return None


def _as_rep_delay_seconds(value: float) -> float:
    # Configuration values are seconds after the runtime model converts them.
    # A figure of 1 or more is still in microseconds (the raw device field).
    if value >= 1.0:
        return value * 1e-6
    return value


def rep_delay_seconds(backend: Any) -> tuple[float, str]:
    for attr in ("default_rep_delay",):
        value = getattr(backend, attr, None)
        if isinstance(value, int | float) and math.isfinite(float(value)) and float(value) > 0:
            return _as_rep_delay_seconds(float(value)), f"backend.{attr}"
    configuration = getattr(backend, "configuration", None)
    if callable(configuration):
        try:
            config = configuration()
        except Exception:
            config = None
        if config is not None:
            value = getattr(config, "default_rep_delay", None)
            if isinstance(value, int | float) and math.isfinite(float(value)) and float(value) > 0:
                return _as_rep_delay_seconds(float(value)), "configuration.default_rep_delay"
    return HERON_DEFAULT_REP_DELAY_S, "documented_heron_default_250us"


def circuit_duration(circuit: QuantumCircuit, backend: Any) -> tuple[float, str]:
    try:
        duration = float(circuit.estimate_duration(backend.target, unit="s"))
    except Exception:
        duration = _fallback_duration(circuit, backend)
        return duration, "gate_duration_critical_path"
    if not math.isfinite(duration) or duration <= 0.0:
        return _fallback_duration(circuit, backend), "gate_duration_critical_path"
    return duration, "estimate_duration"


def transpile_isa(circuit: QuantumCircuit, backend: Any, optimization_level: int, seed: int) -> QuantumCircuit:
    manager = generate_preset_pass_manager(
        optimization_level=int(optimization_level),
        backend=backend,
        approximation_degree=1.0,
        seed_transpiler=int(seed),
    )
    return manager.run(circuit)


def price_circuits(
    circuits: Sequence[QuantumCircuit],
    backend: Any,
    *,
    shots: int,
    budget_seconds: float,
    max_hardware_evals: int,
    dynamical_decoupling: bool,
    twirling: bool,
) -> QpuEstimate:
    if shots < 1:
        raise ValueError("shots must be at least 1")
    if max_hardware_evals < 1:
        raise ValueError("max_hardware_evals must be at least 1")
    rep_delay, rep_source = rep_delay_seconds(backend)
    durations: list[float] = []
    sources: list[str] = []
    depths: list[int] = []
    twoq: list[int] = []
    twoq_depth: list[int | None] = []
    per_circuit: list[float] = []
    for circuit in circuits:
        duration, source = circuit_duration(circuit, backend)
        if duration <= 0.0:
            raise QpuEstimateUnavailable(
                "The transpiled circuit has no priced duration. Nothing was submitted."
            )
        durations.append(duration)
        sources.append(source)
        depths.append(int(circuit.depth()))
        twoq.append(_twoq_count(circuit))
        twoq_depth.append(_twoq_depth(circuit))
        per_circuit.append(float(shots) * (duration + rep_delay))
    per_job = float(sum(per_circuit))
    total = per_job * int(max_hardware_evals)
    name = str(getattr(backend, "name", "backend"))
    qubits = getattr(backend, "num_qubits", None)
    if qubits is None:
        qubits = getattr(getattr(backend, "target", None), "num_qubits", None)
    return QpuEstimate(
        backend_name=name,
        backend_qubits=None if qubits is None else int(qubits),
        shots=int(shots),
        n_circuits=len(circuits),
        n_jobs=int(max_hardware_evals),
        depth=depths,
        twoq_gates=twoq,
        twoq_depth=twoq_depth,
        circuit_duration_s=durations,
        duration_source=sources,
        rep_delay_s=rep_delay,
        rep_delay_source=rep_source,
        qpu_seconds_per_circuit=per_circuit,
        qpu_seconds_per_job=per_job,
        qpu_seconds_total=total,
        budget_seconds=float(budget_seconds),
        within_budget=total <= float(budget_seconds),
        max_hardware_evals=int(max_hardware_evals),
        dynamical_decoupling=bool(dynamical_decoupling),
        twirling=bool(twirling),
        formula=ESTIMATE_FORMULA,
    )


def build_sampler_options(
    *,
    shots: int,
    rep_delay_s: float,
    dynamical_decoupling: bool,
    twirling: bool,
) -> Any:
    from qiskit_ibm_runtime.options import SamplerOptions

    options = SamplerOptions()
    options.default_shots = int(shots)
    options.dynamical_decoupling.enable = bool(dynamical_decoupling)
    options.dynamical_decoupling.sequence_type = "XY4"
    options.twirling.enable_gates = bool(twirling)
    options.twirling.enable_measure = bool(twirling)
    options.twirling.num_randomizations = "auto"
    options.twirling.shots_per_randomization = "auto"
    options.execution.rep_delay = float(rep_delay_s)
    return options


def _perturb(betas: np.ndarray, gammas: np.ndarray, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    step = 0.15
    beta_step = rng.choice(np.array([-1.0, 1.0]), size=betas.shape[0])
    gamma_step = rng.choice(np.array([-1.0, 1.0]), size=gammas.shape[0])
    return (
        np.clip(betas + step * beta_step, -math.pi, math.pi),
        np.clip(gammas + step * gamma_step, -2.0 * math.pi, 2.0 * math.pi),
    )


SUBMITTED_JOB_IDS: list[str] = []
"""IBM job ids submitted by this process, in order. Ids only; no credential."""


def _run_sampler(sampler: Any, circuits: Sequence[QuantumCircuit], shots: int) -> list[dict[str, int]]:
    job = sampler.run(list(circuits), shots=int(shots))
    job_id = getattr(job, "job_id", None)
    if callable(job_id):
        SUBMITTED_JOB_IDS.append(str(job_id()))
    result = job.result()
    return [counts_from_pub(result[index]) for index in range(len(circuits))]


def execute_ibm(
    prepared: Sequence[PreparedInstance],
    backend: Any,
    *,
    shots: int,
    seed: int,
    budget_seconds: float,
    submit: bool,
    optimization_level: int = 3,
    max_hardware_evals: int = 1,
    dynamical_decoupling: bool = True,
    twirling: bool = True,
    sampler_factory: SamplerFactory | None = None,
) -> tuple[QpuEstimate, list[dict[str, Any]] | None]:
    """Transpile, price, and optionally sample. Over-budget runs return before ``SamplerV2.run``."""
    if not prepared:
        raise ValueError("no circuits to price")
    isas = [transpile_isa(item.logical, backend, optimization_level, seed) for item in prepared]
    estimate = price_circuits(
        isas,
        backend,
        shots=shots,
        budget_seconds=budget_seconds,
        max_hardware_evals=max_hardware_evals,
        dynamical_decoupling=dynamical_decoupling,
        twirling=twirling,
    )
    if not submit:
        return estimate, None
    if not estimate.within_budget:
        raise QpuBudgetExceeded(estimate)
    options = build_sampler_options(
        shots=shots,
        rep_delay_s=estimate.rep_delay_s,
        dynamical_decoupling=dynamical_decoupling,
        twirling=twirling,
    )
    angles = [(item.angles.betas.copy(), item.angles.gammas.copy()) for item in prepared]
    best_counts: list[dict[str, int]] | None = None
    best_energy = math.inf
    best_angles = angles
    current = angles
    rng = np.random.Generator(np.random.PCG64(int(seed) + 17))

    def _one_pass(sampler: Any, step_angles: list[tuple[np.ndarray, np.ndarray]], cached: list[QuantumCircuit] | None) -> list[dict[str, int]]:
        if cached is not None:
            circuits = cached
        else:
            logicals = [
                _evolve(item.model.operator, beta, gamma, measure=True)
                for item, (beta, gamma) in zip(prepared, step_angles, strict=True)
            ]
            circuits = [transpile_isa(circuit, backend, optimization_level, seed) for circuit in logicals]
        return _run_sampler(sampler, circuits, shots)

    def _loop(sampler: Any) -> list[dict[str, int]]:
        nonlocal best_counts, best_energy, best_angles, current
        for step in range(int(max_hardware_evals)):
            cached = isas if step == 0 else None
            counts_list = _one_pass(sampler, current, cached)
            energy = float(np.mean([_mean_energy(counts, item.model) for counts, item in zip(counts_list, prepared, strict=True)]))
            if energy < best_energy:
                best_energy = energy
                best_counts = counts_list
                best_angles = [(beta.copy(), gamma.copy()) for beta, gamma in current]
            if step + 1 == int(max_hardware_evals):
                break
            current = [_perturb(beta, gamma, rng) for beta, gamma in best_angles]
        if best_counts is None:
            raise RuntimeError("sampler returned no counts")
        return best_counts

    if sampler_factory is not None:
        sampler = sampler_factory(backend, options)
        counts_list = _loop(sampler)
    else:
        from qiskit_ibm_runtime import Batch, Session

        try:
            # qiskit-ibm-runtime >= 0.50 points the top-level SamplerV2 at the
            # client-side executor sampler, which rejects the server-side
            # ``options.SamplerOptions`` built above. Keep the server-side
            # primitive so twirling and XY4 dynamical decoupling stay server-side.
            from qiskit_ibm_runtime.server_side import SamplerV2
        except ImportError:  # older runtime: the top-level import is server-side
            from qiskit_ibm_runtime import SamplerV2

        mode_cm: Any
        if int(max_hardware_evals) == 1:
            mode_cm = Batch(backend=backend, max_time=max(1, int(math.ceil(budget_seconds))))
        else:
            mode_cm = Session(backend=backend, max_time=max(1, int(math.ceil(budget_seconds))))
        with mode_cm as mode:
            sampler = SamplerV2(mode=mode, options=options)
            counts_list = _loop(sampler)
    rows: list[dict[str, Any]] = []
    for item, counts in zip(prepared, counts_list, strict=True):
        decoded = decode_counts(counts, item.mu, item.sigma, item.cost, item.k, item.lam)
        reference = classical_reference(item.mu, item.sigma, item.cost, item.k, item.lam, decoded["indices"])
        rows.append(_public_row(item, decoded, reference, solver="qaoa_ibm", seed=seed, shots=shots))
    return estimate, rows


def instance_from_snapshot(snap: Snapshot, k: int) -> tuple[list[str], np.ndarray, np.ndarray, np.ndarray]:
    tickers, mu, sigma = estimable_panel(snap)
    if len(tickers) < k:
        return tickers, mu, sigma, np.zeros(len(tickers), dtype=np.float64)
    return tickers, mu, sigma, cost_vector(snap, tickers, k)


def holdout_net_return(snap: Snapshot, selected: Sequence[str], rows: Sequence[Mapping[str, Any]], k: int) -> float | None:
    """Equal-weight compounded holdout return minus the mean round-trip cost fraction.

    This is not ``simulate_book``. It is a net-of-cost diagnostic on the holdout
    file, which is not a selection input.
    """
    wanted = set(selected)
    if not wanted:
        return None
    by_ticker: dict[str, list[tuple[str, float]]] = {}
    day = snap.rebalance.isoformat()
    for row in rows:
        if str(row.get("rebalance_date")) != day:
            continue
        ticker = str(row.get("ticker") or "")
        if ticker not in wanted:
            continue
        value = row.get("adj_return")
        if value is None:
            continue
        by_ticker.setdefault(ticker, []).append((str(row["session_date"]), float(value)))
    compounds: list[float] = []
    for series in by_ticker.values():
        growth = 1.0
        for _session, value in sorted(series):
            growth *= 1.0 + value
        compounds.append(growth - 1.0)
    if not compounds:
        return None
    gross = float(np.mean(np.asarray(compounds, dtype=np.float64)))
    tickers, _mu, _sigma, cost = instance_from_snapshot(snap, k)
    index = {ticker: i for i, ticker in enumerate(tickers)}
    chosen = [index[ticker] for ticker in selected if ticker in index]
    if not chosen:
        return gross
    return gross - float(np.mean(cost[chosen]))


def _spec_params(solver: str, k: int, lam: float, p: int, seed: int, strategy: str) -> dict[str, Any]:
    return {
        "family": FAMILY_ID,
        "role": "pilot",
        "solver": solver,
        "K": int(k),
        "lambda": canon_float(float(lam)),
        "p": int(p),
        "seed": int(seed),
        "angle_strategy": strategy,
        "costs_included": True,
        "pnl": "holdout_equal_weight_minus_roundtrip",
        "selection_candidate": True,
        "eligible_for_live_trading": False,
    }


def _spec_key(params: Mapping[str, Any]) -> str:
    return json.dumps(params, sort_keys=True, default=str)


def score_pilot_gate(
    series_by_spec: Sequence[tuple[Mapping[str, Any], Sequence[float]]],
    registry_path: Path,
    periods_per_year: float,
) -> dict[str, Any]:
    """Register each new spec once and judge with the phase-1 decision N.

    N is this family plus the 32 rejected net-nets plus the 55 equal-weight
    trials, plus factor trials only when a registry actually holds them.
    Re-running the same spec does not append another trial. A series shorter
    than 3 is not registered and is not judged. The pilot verdict stays
    inconclusive: a diagnostic DSR is not the locked walk-forward rule.
    """
    from app.models.afml.trials import TrialRegistry

    registered: list[dict[str, Any]] = []
    with TrialRegistry(registry_path) as registry:
        known = {_spec_key(trial.params) for trial in registry.trials(FAMILY_ID) if isinstance(trial.params, Mapping)}
        for params, series in series_by_spec:
            key = _spec_key(params)
            if len(series) < 3:
                registered.append({"registered": False, "reason": "fewer than 3 net returns", "params": dict(params)})
                continue
            if key in known:
                registered.append({"registered": False, "reason": "spec already in the family", "params": dict(params)})
                continue
            registry.register(
                FAMILY_ID,
                dict(params),
                returns=list(series),
                costs_included=True,
                periods_per_year=float(periods_per_year),
                notes="qaoa_pilot",
                status="pilot",
            )
            known.add(key)
            registered.append({"registered": True, "reason": "appended", "params": dict(params)})
        priors = prior_ledger(registry)
    n_decision = float(priors["n_decision"])
    by_spec: list[dict[str, Any]] = []
    for params, series in series_by_spec:
        judged = judge(series, n_decision, periods_per_year)
        by_spec.append(
            {
                "params": dict(params),
                "n_returns": len(series),
                "gate": judged,
                "eligible_for_live_trading": ELIGIBLE_FOR_LIVE_TRADING,
            }
        )
    return {
        "priors": priors,
        "n_trials_decision": n_decision,
        "registered": registered,
        "by_spec": by_spec,
        "periods_per_year": float(periods_per_year),
        "pnl_source": "holdout_equal_weight_minus_roundtrip",
        "official_simulator": False,
        "costs_included": True,
        "verdict": "inconclusivo",
        "criterion_met": False,
        "paper_only": True,
        "eligible_for_live_trading": ELIGIBLE_FOR_LIVE_TRADING,
        "reason": (
            "Pilot diagnostic on a net-of-cost holdout series. "
            "The locked rule is still chosen only by the phase-1 walk-forward, "
            "on at least 36 design month-ends. A passing DSR here does not authorize paper promotion "
            "and does not authorize live trading."
        ),
    }


def _names_for(snap: Snapshot, tickers: Sequence[str], indices: Sequence[int]) -> tuple[str, ...]:
    chosen = {tickers[i] for i in indices}
    return tuple(name.ticker for name in snap.names if name.ticker in chosen)


def run_pilot(
    snapshots: Sequence[Snapshot],
    *,
    solver: str,
    k: int,
    lam: float,
    layers: Sequence[int],
    shots: int = DEFAULT_SHOTS,
    seed: int = 7,
    strategy: str = "aer_transfer",
    full_optimize_qubits: int = DEFAULT_FULL_OPTIMIZE_QUBITS,
    proxy_qubits: int = DEFAULT_PROXY_QUBITS,
    maxiter: int = 25,
    budget_seconds: float = DEFAULT_BUDGET_SECONDS,
    submit: bool = False,
    backend: Any = None,
    backend_name: str = DEFAULT_BACKEND_NAME,
    optimization_level: int = 3,
    max_hardware_evals: int = 1,
    dynamical_decoupling: bool = True,
    twirling: bool = True,
    sampler_factory: SamplerFactory | None = None,
    holdout_rows: Sequence[Mapping[str, Any]] | None = None,
    registry_path: Path | None = None,
    market_sample: bool = False,
) -> dict[str, Any]:
    """One (K, lambda) on the given dates, for each requested p, versus milp and sa."""
    if solver not in {"qaoa_aer", "qaoa_ibm"}:
        raise ValueError("solver must be qaoa_aer or qaoa_ibm")
    check_grid(k, lam, layers)
    if solver == "qaoa_ibm" and backend is None:
        token = load_token()
        instance = load_instance()
        _service, backend = connect_ibm(token, instance, backend_name)
    prepared_by_layer: list[tuple[int, list[PreparedInstance], list[Snapshot]]] = []
    for layer in layers:
        prepared: list[PreparedInstance] = []
        used: list[Snapshot] = []
        for snap in snapshots:
            tickers, mu, sigma, cost = instance_from_snapshot(snap, k)
            if len(tickers) < k:
                continue
            prepared.append(
                prepare_instance(
                    mu,
                    sigma,
                    cost,
                    k,
                    lam,
                    int(layer),
                    rebalance=snap.rebalance.isoformat(),
                    tickers=tickers,
                    strategy=strategy,
                    full_optimize_qubits=full_optimize_qubits,
                    proxy_qubits=proxy_qubits,
                    maxiter=maxiter,
                    solver=solver,
                )
            )
            used.append(snap)
        prepared_by_layer.append((int(layer), prepared, used))
    rows: list[dict[str, Any]] = []
    estimate: QpuEstimate | None = None
    submitted = False
    if solver == "qaoa_aer":
        for _layer, prepared, _used in prepared_by_layer:
            for item in prepared:
                counts = sample_aer(item.logical, shots, seed)
                decoded = decode_counts(counts, item.mu, item.sigma, item.cost, item.k, item.lam)
                reference = classical_reference(item.mu, item.sigma, item.cost, item.k, item.lam, decoded["indices"])
                row = _public_row(item, decoded, reference, solver="qaoa_aer", seed=seed, shots=shots)
                names = _names_for(
                    next(snap for snap in snapshots if snap.rebalance.isoformat() == item.rebalance),
                    item.tickers,
                    row["indices"],
                )
                row["tickers"] = list(names)
                rows.append(row)
    else:
        flat = [item for _layer, prepared, _used in prepared_by_layer for item in prepared]
        if not flat:
            raise ValueError("no estimable instance of size K")
        assert backend is not None
        estimate, sampled = execute_ibm(
            flat,
            backend,
            shots=shots,
            seed=seed,
            budget_seconds=budget_seconds,
            submit=submit,
            optimization_level=optimization_level,
            max_hardware_evals=max_hardware_evals,
            dynamical_decoupling=dynamical_decoupling,
            twirling=twirling,
            sampler_factory=sampler_factory,
        )
        submitted = sampled is not None
        if sampled is not None:
            for item, row in zip(flat, sampled, strict=True):
                snap = next(snap for snap in snapshots if snap.rebalance.isoformat() == item.rebalance)
                row["tickers"] = list(_names_for(snap, item.tickers, row["indices"]))
                rows.append(row)
        else:
            for item in flat:
                reference = classical_reference(item.mu, item.sigma, item.cost, item.k, item.lam, None)
                row = _public_row(item, None, reference, solver="qaoa_ibm", seed=seed, shots=shots)
                row["tickers"] = []
                row["feasible_k"] = False
                rows.append(row)
    gate_block = _pilot_gate_block(snapshots, rows, holdout_rows, registry_path, solver, k, lam, seed, strategy)
    if gate_block is not None:
        n_total = gate_block["n_trials_decision"]
        for row in rows:
            row["n_trials_total"] = int(n_total) if submitted or solver == "qaoa_aer" else None
    report = {
        "schema_version": "qaoa-b3-quantum-1",
        "family_id": FAMILY_ID,
        "solver": solver,
        "K": int(k),
        "lambda": canon_float(float(lam)),
        "p": [int(layer) for layer in layers],
        "n_dates": len(snapshots),
        "rebalance_dates": [snap.rebalance.isoformat() for snap in snapshots],
        "submitted": submitted,
        "paper_only": True,
        "market_sample": bool(market_sample),
        "eligible_for_live_trading": ELIGIBLE_FOR_LIVE_TRADING,
        "verdict": "inconclusivo",
        "criterion_met": False,
        "channel": CHANNEL if solver == "qaoa_ibm" else None,
        "backend_name": None if estimate is None else estimate.backend_name,
        "qpu_estimate": None if estimate is None else estimate.to_dict(),
        "rows": rows,
        "gate": gate_block,
        "comparisons": rows,
        "angle_strategy": strategy,
        "shots": int(shots),
        "seed": int(seed),
        "max_hardware_evals": int(max_hardware_evals) if solver == "qaoa_ibm" else 0,
        "heron_backends": list(HERON_BACKENDS),
    }
    if estimate is not None:
        report["qpu_estimate"]["submitted"] = submitted
    return report


def _pilot_gate_block(
    snapshots: Sequence[Snapshot],
    rows: Sequence[Mapping[str, Any]],
    holdout_rows: Sequence[Mapping[str, Any]] | None,
    registry_path: Path | None,
    solver: str,
    k: int,
    lam: float,
    seed: int,
    strategy: str,
) -> dict[str, Any] | None:
    if registry_path is None:
        return None
    by_p: dict[int, list[float]] = {}
    snaps = {snap.rebalance.isoformat(): snap for snap in snapshots}
    for row in rows:
        if not row.get("tickers"):
            continue
        snap = snaps.get(str(row["rebalance_date"]))
        if snap is None or not holdout_rows:
            continue
        net = holdout_net_return(snap, row["tickers"], holdout_rows, k)
        if net is None:
            continue
        by_p.setdefault(int(row["p"]), []).append(float(net))
    series_by_spec = []
    for layer, series in sorted(by_p.items()):
        series_by_spec.append((_spec_params(solver, k, lam, layer, seed, strategy), series))
    if not series_by_spec:
        # Still report the prior N so a reader sees the denominator a later registration would use.
        from app.models.afml.trials import TrialRegistry

        with TrialRegistry(registry_path) as registry:
            priors = prior_ledger(registry)
        return {
            "priors": priors,
            "n_trials_decision": priors["n_decision"],
            "registered": [],
            "by_spec": [],
            "periods_per_year": 4.0,
            "pnl_source": "not_scored",
            "official_simulator": False,
            "costs_included": False,
            "verdict": "inconclusivo",
            "criterion_met": False,
            "paper_only": True,
            "eligible_for_live_trading": ELIGIBLE_FOR_LIVE_TRADING,
            "reason": (
                "No net-of-cost holdout series was available, so the deflated Sharpe gate was not applied "
                "and no new trial was registered."
            ),
        }
    return score_pilot_gate(series_by_spec, registry_path, periods_per_year=4.0)


def load_holdout_rows(directory: Path | None) -> list[dict[str, Any]]:
    if directory is None or not directory.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.parquet")):
        rows.extend(read_table(path))
    return rows


def select_dates(snapshots: Sequence[Snapshot], n_dates: int, explicit: Sequence[date] | None) -> list[Snapshot]:
    if explicit:
        wanted = set(explicit)
        chosen = [snap for snap in snapshots if snap.rebalance in wanted]
        missing = sorted(day.isoformat() for day in wanted if day not in {snap.rebalance for snap in chosen})
        if missing:
            raise ValueError(f"requested dates are not in the snapshots: {', '.join(missing)}")
        return chosen
    ordered = sorted(snapshots, key=lambda snap: snap.rebalance)
    if n_dates < 1:
        raise ValueError("n-dates must be at least 1")
    return ordered[: int(n_dates)]
