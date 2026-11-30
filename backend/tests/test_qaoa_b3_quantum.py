"""QAOA Aer and the IBM hardware path. No network and no orders."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from qiskit import QuantumCircuit
from qiskit.providers.fake_provider import GenericBackendV2
from qiskit.quantum_info import Statevector

from app.models.qaoa_b3 import (
    K_GRID,
    objective_score,
    solve_milp,
)
from app.models.qaoa_b3_io import load_snapshot_json
from app.models.qaoa_b3_quantum import (
    AER_QUBIT_LIMIT,
    CHANNEL,
    ELIGIBLE_FOR_LIVE_TRADING,
    HERON_BACKENDS,
    MissingIbmCredentials,
    QaoaInstanceTooLarge,
    QpuBudgetExceeded,
    build_sampler_options,
    check_grid,
    connect_ibm,
    counts_from_pub,
    decode_counts,
    execute_ibm,
    indices_from_bitstring,
    portfolio_cost,
    prepare_instance,
    raw_operator,
    score_pilot_gate,
    solve_local,
)

_REPO = Path(__file__).resolve().parents[2]


class _Meas:
    def __init__(self, counts: dict[str, int]):
        self._counts = counts

    def get_counts(self) -> dict[str, int]:
        return dict(self._counts)


class _Pub:
    def __init__(self, counts: dict[str, int]):
        self.data = type("Data", (), {})()
        self.data.meas = _Meas(counts)


class _Job:
    def __init__(self, pubs: list[_Pub]):
        self._pubs = pubs

    def result(self) -> list[_Pub]:
        return self._pubs


class _Sampler:
    def __init__(self) -> None:
        self.runs = 0
        self.shots: int | None = None
        self.options = None
        self.counts = {"0011": 32}

    def run(self, pubs: list, shots: int | None = None) -> _Job:
        self.runs += 1
        self.shots = shots
        return _Job([_Pub(self.counts) for _ in pubs])


def _problem(n: int = 4, k: int = 2) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    mu = np.linspace(0.02, -0.01, n)
    sigma = np.diag(np.linspace(0.0002, 0.001, n))
    sigma[0, 1] = sigma[1, 0] = 0.00005
    cost = np.full(n, 0.002)
    return mu, sigma, cost


def _backend() -> GenericBackendV2:
    return GenericBackendV2(num_qubits=6, basis_gates=["cz", "sx", "x", "rz", "id"], seed=1)


def test_bitstring_puts_qubit_zero_on_the_right():
    assert indices_from_bitstring("0010", 4) == [1]
    assert indices_from_bitstring("0001", 4) == [0]


def test_transpiled_counts_still_name_logical_qubits():
    from qiskit.transpiler import CouplingMap
    from qiskit_aer import AerSimulator

    from app.models.qaoa_b3_quantum import transpile_isa

    backend = GenericBackendV2(
        num_qubits=6,
        basis_gates=["cz", "sx", "x", "rz", "id"],
        coupling_map=CouplingMap.from_line(6),
        seed=1,
    )
    circuit = QuantumCircuit(4)
    circuit.x(1)
    circuit.cz(0, 3)
    circuit.measure_all()
    isa = transpile_isa(circuit, backend, optimization_level=3, seed=7)
    counts = AerSimulator(method="statevector").run(isa, shots=32, seed_simulator=1).result().get_counts()
    assert indices_from_bitstring(next(iter(counts)), 4) == [1]


def test_cost_operator_matches_the_polynomial_and_the_optimum_is_feasible():
    mu, sigma, cost = _problem()
    model = portfolio_cost(mu, sigma, cost, 2, 1.0)
    operator = raw_operator(model)
    best_bits = 0
    best_energy = 1e300
    for bits in range(16):
        chosen = [i for i in range(4) if bits & (1 << i)]
        circuit = QuantumCircuit(4)
        for qubit in chosen:
            circuit.x(qubit)
        got = float(np.real(Statevector(circuit).expectation_value(operator)))
        assert got == pytest.approx(model.energy(chosen), abs=1e-8)
        if model.energy(chosen) < best_energy:
            best_energy = model.energy(chosen)
            best_bits = bits
    assert best_bits.bit_count() == 2
    milp = solve_milp(mu, sigma, cost, 2, 1.0)
    assert milp is not None
    feasible = [i for i in range(4) if best_bits & (1 << i)]
    assert objective_score(mu, sigma, cost, feasible, 1.0) == pytest.approx(
        objective_score(mu, sigma, cost, milp, 1.0)
    )


def test_qaoa_aer_is_deterministic_and_returns_k_names():
    mu, sigma, cost = _problem(n=5, k=2)
    first = solve_local(mu, sigma, cost, 2, 1.0, 1, shots=256, seed=7, strategy="fixed", tickers=[f"N{i}" for i in range(5)])
    second = solve_local(mu, sigma, cost, 2, 1.0, 1, shots=256, seed=7, strategy="fixed", tickers=[f"N{i}" for i in range(5)])
    assert first["feasible_k"] is True
    assert len(first["indices"]) == 2
    assert first["indices"] == second["indices"]
    assert first["eligible_for_live_trading"] is False
    assert first["solver"] == "qaoa_aer"
    assert set(first["tickers"]) <= {f"N{i}" for i in range(5)}
    assert first["overlap_vs_milp"] is not None
    assert first["objective_gap_vs_milp"] is not None


def test_qaoa_aer_refuses_more_than_28_qubits():
    mu = np.zeros(AER_QUBIT_LIMIT + 1)
    sigma = np.eye(AER_QUBIT_LIMIT + 1) * 0.0001
    cost = np.zeros(AER_QUBIT_LIMIT + 1)
    with pytest.raises(QaoaInstanceTooLarge):
        prepare_instance(
            mu,
            sigma,
            cost,
            2,
            1.0,
            1,
            rebalance="2012-06-30",
            tickers=[f"N{i}" for i in range(mu.shape[0])],
            strategy="fixed",
            full_optimize_qubits=4,
            proxy_qubits=4,
            maxiter=1,
            solver="qaoa_aer",
        )


def test_angle_transfer_uses_a_proxy_above_the_full_optimize_limit():
    mu, sigma, cost = _problem(n=6, k=2)
    prepared = prepare_instance(
        mu,
        sigma,
        cost,
        2,
        1.0,
        1,
        rebalance="2012-06-30",
        tickers=[f"N{i}" for i in range(6)],
        strategy="aer_transfer",
        full_optimize_qubits=4,
        proxy_qubits=4,
        maxiter=8,
        solver="qaoa_ibm",
    )
    assert prepared.angles.source == "proxy"
    assert prepared.angles.optimized_qubits == 4
    assert prepared.logical.num_qubits == 6


def test_dry_run_prices_the_circuit_and_does_not_sample():
    mu, sigma, cost = _problem()
    prepared = prepare_instance(
        mu,
        sigma,
        cost,
        2,
        1.0,
        1,
        rebalance="2012-06-30",
        tickers=[f"N{i}" for i in range(4)],
        strategy="fixed",
        full_optimize_qubits=12,
        proxy_qubits=4,
        maxiter=1,
        solver="qaoa_ibm",
    )
    sampler = _Sampler()

    def factory(backend, options):  # noqa: ARG001
        sampler.options = options
        raise AssertionError("dry-run must not build a sampler")

    estimate, rows = execute_ibm(
        [prepared],
        _backend(),
        shots=128,
        seed=7,
        budget_seconds=300,
        submit=False,
        optimization_level=1,
        sampler_factory=factory,
    )
    assert rows is None
    assert sampler.runs == 0
    assert estimate.shots == 128
    assert estimate.n_jobs == 1
    assert estimate.depth[0] > 0
    assert estimate.twoq_gates[0] > 0
    assert estimate.qpu_seconds_per_job > 0
    assert estimate.qpu_seconds_total == pytest.approx(estimate.qpu_seconds_per_job)
    assert estimate.within_budget is True
    assert estimate.dynamical_decoupling is True
    assert estimate.twirling is True
    assert "estimate_duration" in estimate.duration_source[0] or "gate_duration" in estimate.duration_source[0]
    body = json.dumps(estimate.to_dict())
    assert "eligible_for_live_trading" in body
    assert estimate.to_dict()["eligible_for_live_trading"] is False


def test_real_run_refuses_when_the_estimate_exceeds_the_budget():
    mu, sigma, cost = _problem()
    prepared = prepare_instance(
        mu,
        sigma,
        cost,
        2,
        1.0,
        1,
        rebalance="2012-06-30",
        tickers=[f"N{i}" for i in range(4)],
        strategy="fixed",
        full_optimize_qubits=12,
        proxy_qubits=4,
        maxiter=1,
        solver="qaoa_ibm",
    )

    def factory(backend, options):  # noqa: ARG001
        raise AssertionError("an over-budget run must not sample")

    with pytest.raises(QpuBudgetExceeded) as caught:
        execute_ibm(
            [prepared],
            _backend(),
            shots=1024,
            seed=7,
            budget_seconds=0,
            submit=True,
            optimization_level=1,
            sampler_factory=factory,
        )
    assert caught.value.estimate.qpu_seconds_total > 0
    assert "Nothing was submitted" in str(caught.value)


def test_mocked_sampler_returns_a_feasible_selection_and_a_second_eval_is_bounded():
    mu, sigma, cost = _problem()
    prepared = prepare_instance(
        mu,
        sigma,
        cost,
        2,
        1.0,
        1,
        rebalance="2012-06-30",
        tickers=[f"N{i}" for i in range(4)],
        strategy="fixed",
        full_optimize_qubits=12,
        proxy_qubits=4,
        maxiter=1,
        solver="qaoa_ibm",
    )
    sampler = _Sampler()

    def factory(backend, options):  # noqa: ARG001
        sampler.options = options
        return sampler

    estimate, rows = execute_ibm(
        [prepared],
        _backend(),
        shots=32,
        seed=7,
        budget_seconds=300,
        submit=True,
        optimization_level=1,
        max_hardware_evals=2,
        sampler_factory=factory,
    )
    assert estimate.n_jobs == 2
    assert estimate.qpu_seconds_total == pytest.approx(2 * estimate.qpu_seconds_per_job)
    assert sampler.runs == 2
    assert sampler.shots == 32
    assert rows is not None
    assert rows[0]["indices"] == [0, 1]
    assert rows[0]["feasible_raw"] is True
    assert rows[0]["repaired"] is False
    assert rows[0]["feasible_k"] is True
    assert rows[0]["eligible_for_live_trading"] is False
    assert sampler.options.dynamical_decoupling.enable is True
    assert sampler.options.twirling.enable_gates is True
    assert sampler.options.twirling.enable_measure is True


def test_sampler_options_enable_suppression_without_multiplying_shots():
    options = build_sampler_options(shots=4096, rep_delay_s=250e-6, dynamical_decoupling=True, twirling=True)
    assert options.default_shots == 4096
    assert options.dynamical_decoupling.sequence_type == "XY4"
    assert options.twirling.num_randomizations == "auto"
    assert options.twirling.shots_per_randomization == "auto"
    assert options.execution.rep_delay == pytest.approx(250e-6)


def test_connection_errors_do_not_repeat_the_token(monkeypatch: pytest.MonkeyPatch):
    token = "super-secret-token"

    class _Service:
        def __init__(self, *args, **kwargs):  # noqa: ARG002
            raise RuntimeError(f"rejected {token}")

    monkeypatch.setattr("qiskit_ibm_runtime.QiskitRuntimeService", _Service)
    with pytest.raises(MissingIbmCredentials) as caught:
        connect_ibm(token, "instance-crn", "ibm_fez")
    assert token not in str(caught.value)
    assert "[redacted]" in str(caught.value)


def test_missing_credentials_name_the_env_vars_and_not_a_file_secret(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("IBM_QUANTUM_TOKEN", raising=False)
    monkeypatch.delenv("IBM_QUANTUM_TOKEN_FILE", raising=False)
    monkeypatch.delenv("IBM_QUANTUM_INSTANCE", raising=False)
    from app.models.qaoa_b3_quantum import load_instance, load_token

    with pytest.raises(MissingIbmCredentials, match="IBM_QUANTUM_TOKEN"):
        load_token()
    with pytest.raises(MissingIbmCredentials, match="IBM_QUANTUM_INSTANCE"):
        load_instance()


def test_counts_parser_reads_the_meas_register():
    assert counts_from_pub(_Pub({"0100": 3})) == {"0100": 3}


def test_infeasible_sample_is_repaired_to_k():
    mu, sigma, cost = _problem()
    decoded = decode_counts({"0000": 10}, mu, sigma, cost, 2, 1.0)
    assert decoded["repaired"] is True
    assert decoded["feasible_raw"] is False
    assert len(decoded["indices"]) == 2


def test_grid_matches_the_phase1_contract():
    check_grid(15, 1.0, [1, 2])
    with pytest.raises(ValueError, match="K"):
        check_grid(14, 1.0, [1])
    with pytest.raises(ValueError, match="lambda"):
        check_grid(15, 0.25, [1])
    assert 15 in K_GRID


def test_gate_counts_the_new_spec_on_top_of_the_prior_trials(tmp_path: Path):
    series = [0.01, -0.02, 0.015, 0.0, 0.005, -0.004] * 2
    params = {
        "family": "b3_qaoa_portfolio",
        "role": "pilot",
        "solver": "qaoa_aer",
        "K": 15,
        "lambda": 1.0,
        "p": 1,
        "seed": 7,
        "angle_strategy": "fixed",
        "costs_included": True,
        "pnl": "holdout_equal_weight_minus_roundtrip",
        "selection_candidate": True,
        "eligible_for_live_trading": False,
    }
    registry = tmp_path / "trials.sqlite"
    first = score_pilot_gate([(params, series)], registry, periods_per_year=4.0)
    assert first["eligible_for_live_trading"] is False
    assert first["verdict"] == "inconclusivo"
    assert first["criterion_met"] is False
    assert first["paper_only"] is True
    assert first["n_trials_decision"] == 1 + 32 + 55
    assert first["registered"][0]["registered"] is True
    assert first["by_spec"][0]["gate"]["n_trials"] == 88
    assert first["by_spec"][0]["gate"]["costs_included"] is True
    second = score_pilot_gate([(params, series)], registry, periods_per_year=4.0)
    assert second["registered"][0]["registered"] is False
    assert second["n_trials_decision"] == 88
    short = score_pilot_gate([(dict(params, p=2), [0.01, -0.01])], registry, periods_per_year=4.0)
    assert short["registered"][0]["registered"] is False
    assert short["by_spec"][0]["gate"] is None
    assert short["n_trials_decision"] == 88


def test_fixture_snapshot_hash_round_trips():
    path = _REPO / "docs" / "reports" / "qaoa-b3" / "fixtures" / "2012-06-30.json"
    body = json.loads(path.read_text(encoding="utf-8"))
    from app.models.qaoa_b3 import payload_hash

    assert payload_hash(body["payload"]) == body["snapshot_hash"]
    assert body["eligible_for_live_trading"] is False
    snap = load_snapshot_json(path)
    assert len(snap.sigma_tickers) == 24
    assert snap.rebalance.isoformat() == "2012-06-30"


def test_constants_stay_paper_and_name_the_heron_backends():
    assert ELIGIBLE_FOR_LIVE_TRADING is False
    assert CHANNEL == "ibm_quantum_platform"
    assert HERON_BACKENDS == ("ibm_fez", "ibm_kingston")
    assert AER_QUBIT_LIMIT == 28


def test_server_side_sampler_accepts_the_built_options() -> None:
    """qiskit-ibm-runtime >= 0.50 moved the top-level SamplerV2 to the client-side
    executor, which rejects ``options.SamplerOptions``. The hardware path uses the
    server-side primitive; this checks the pairing without a network call."""
    import warnings

    from qiskit_ibm_runtime.fake_provider import FakeFez

    from app.models.qaoa_b3_quantum import build_sampler_options

    try:
        from qiskit_ibm_runtime.server_side import SamplerV2
    except ImportError:
        from qiskit_ibm_runtime import SamplerV2
    options = build_sampler_options(shots=128, rep_delay_s=0.00025, dynamical_decoupling=True, twirling=True)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        sampler = SamplerV2(mode=FakeFez(), options=options)
    built: Any = sampler.options
    assert built.default_shots == 128
    assert built.twirling.enable_gates is True
