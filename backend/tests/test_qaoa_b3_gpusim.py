"""CPU tests for the diagonal-cost QAOA simulator (NumPy fallback path)."""
from __future__ import annotations

import math

import numpy as np
import pytest

from app.models.qaoa_b3_gpusim import (
    DiagQaoa,
    _chunks,
    cost_vector_numpy,
    energy_of,
    interp,
    mix_tiled_numpy,
    pauli_scale,
)
from app.models.qaoa_b3_quantum import _evolve, portfolio_cost


def _instance(n: int, k: int, seed: int):
    rng = np.random.default_rng(seed)
    mu = rng.normal(0.0005, 0.001, n)
    a = rng.normal(0, 0.01, (n, n))
    sigma = a @ a.T / n + np.eye(n) * 1e-4
    cost = rng.uniform(0.0005, 0.003, n)
    return portfolio_cost(mu, sigma, cost, k, 1.0)


def _sim(model, use_gpu=False):
    return DiagQaoa(model.linear, model.quad, model.constant, model.scale, model.k, use_gpu=use_gpu)


def test_scale_and_cost_vector_match_cost_model():
    model = _instance(9, 4, 1)
    assert math.isclose(pauli_scale(model.linear, model.quad), model.scale, rel_tol=1e-12)
    C = cost_vector_numpy(model.linear, np.triu(model.quad, 1), model.constant, model.scale)
    for x in range(1 << model.n):
        chosen = [i for i in range(model.n) if (x >> i) & 1]
        assert math.isclose(float(C[x]) * model.scale, model.energy(chosen), rel_tol=1e-5, abs_tol=1e-5)
        assert math.isclose(energy_of(chosen, model.linear, model.quad, model.constant), model.energy(chosen), rel_tol=1e-12, abs_tol=1e-12)


@pytest.mark.parametrize("n,k,p", [(8, 3, 1), (10, 4, 2), (12, 5, 3)])
def test_statevector_matches_qiskit(n, k, p):
    from qiskit.quantum_info import Statevector

    model = _instance(n, k, n)
    rng = np.random.default_rng(p)
    betas, gammas = rng.uniform(0, 1.2, p), rng.uniform(0, 1.2, p)
    ref = Statevector.from_instruction(_evolve(model.operator, betas, gammas, measure=False))
    sim = _sim(model)
    e = sim.expectation(betas, gammas)
    assert abs(e - float(np.real(ref.expectation_value(model.operator)))) < 2e-5
    fid = abs(np.vdot(ref.data, sim.state_numpy().astype(np.complex128))) ** 2
    assert fid > 1 - 1e-5


@pytest.mark.parametrize("n", [5, 11, 12, 14, 16, 19])
def test_tiled_mixer_matches_per_qubit(n):
    rng = np.random.default_rng(n)
    psi = (rng.normal(size=1 << n) + 1j * rng.normal(size=1 << n)).astype(np.complex128)
    beta = 0.37
    ref = psi.copy()
    c, s = math.cos(beta), math.sin(beta)
    for q in range(n):
        v = ref.reshape(-1, 2, 1 << q)
        a, b = v[:, 0, :].copy(), v[:, 1, :].copy()
        v[:, 0, :] = c * a - 1j * s * b
        v[:, 1, :] = -1j * s * a + c * b
    assert np.allclose(mix_tiled_numpy(psi, n, beta), ref, atol=1e-10)
    covered = sorted(q for q0, k, _m in _chunks(n) for q in range(q0, q0 + k))
    assert covered == list(range(n))


def test_moments_sampling_and_interp():
    model = _instance(10, 4, 3)
    sim = _sim(model)
    sim.evolve([0.3, 0.2], [0.5, 0.7])
    mom = sim.moments()
    p = np.abs(sim.state_numpy().astype(np.complex128)) ** 2
    pc = np.array([bin(i).count("1") for i in range(1 << 10)])
    assert math.isclose(mom.norm, 1.0, abs_tol=1e-5)
    assert math.isclose(mom.feasible_mass, float(p[pc == 4].sum()), rel_tol=1e-9)
    draws = sim.sample(20000, seed=1)
    emp = np.bincount(draws, minlength=1 << 10) / 20000
    assert np.abs(emp - p / p.sum()).sum() < 0.12
    assert np.allclose(interp(np.array([0.3])), [0.3, 0.3])
    assert np.allclose(interp(np.array([0.3, 0.5])), [0.3, 0.4, 0.5])
