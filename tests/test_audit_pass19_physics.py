# tests/test_audit_pass19_physics.py
"""Physics of the stationary solver against an independent oracle (audit pass 19).

Finding IDs: PQ-REF and PQ-INV (permanent regression tests that pin what the
audit verified), PH1 (PQ-PH1b), PH3 (PQ-PH3), PH4 (PQ-PH4) and PH6 (PQ-PH6).

Every assertion here compares ``gi.run_fault`` with a second, independent
method: the reference solver in :mod:`tests._reference_mna` (modified nodal
analysis with the branch currents as unknowns, physical sign frame), a closed
form, or an algebraic identity that must hold for any passive network (KCL,
reciprocity, Tellegen). The networks are built through the public API only.
"""

from __future__ import annotations

import logging
import random
import warnings
from itertools import pairwise
from typing import Dict, Optional

import numpy as np
import pytest

import groundinsight as gi
from tests import _reference_mna as ref

try:  # hypothesis drives one variant of the invariant tests when available
    from hypothesis import HealthCheck, given, settings
    from hypothesis import strategies as st
except ImportError:  # pragma: no cover - the seeded variant always runs
    given = None


TOL = 1e-12

CAB = dict(zs="(0.29+0.625*j*f/50)*l", zm="(0.049+0.625*j*f/50)*l", zp="(0.13+0.12*j*f/50)*l")
OHL = dict(zs="(0.65+0.785*j*f/50)*l", zm="(0.049+0.372*j*f/50)*l", zp="(0.32+0.62*j*f/50)*l")
NOEW = dict(zs="(0.65+0.785*j*f/50)*l", zm="0", zp="(0.355+0.759*j*f/50)*l", gc=False)


# ---------------------------------------------------------------------------
# building networks from a plain specification
# ---------------------------------------------------------------------------


def build(spec: dict, name: str = "t") -> gi.Network:
    """Build a network from a plain specification through the public API.

    ``spec`` keys: ``freqs``; ``buses`` ``{name: (formula, rho)}``;
    ``branches`` ``{name: dict(a, b, l, zs, zm[, zp][, gc][, rho])}``;
    ``sources`` ``{name: dict(kind="current", bus, I={f: I}) | dict(kind=
    "voltage", bus, E={f: E}, Zsrc={f: Z})}``; ``faults`` ``{name: (bus,
    scalings)}``; optional ``inactive_buses`` / ``inactive_branches``.
    """
    net = gi.create_network(name=name, frequencies=list(spec["freqs"]))
    bus_types: Dict[str, gi.BusType] = {}
    for bus_name, (formula, rho) in spec["buses"].items():
        if formula not in bus_types:
            bus_types[formula] = gi.BusType(
                name=f"bt{len(bus_types)}", system_type="S", voltage_level=20.0,
                impedance_formula=formula,
            )
        gi.create_bus(
            name=bus_name, type=bus_types[formula],
            specific_earth_resistance=rho, network=net,
        )
    branch_types: Dict[tuple, gi.BranchType] = {}
    for branch_name, d in spec["branches"].items():
        key = (d["zs"], d["zm"], d.get("zp"), d.get("gc", True))
        if key not in branch_types:
            kwargs = dict(
                name=f"brt{len(branch_types)}", grounding_conductor=d.get("gc", True),
                self_impedance_formula=d["zs"], mutual_impedance_formula=d["zm"],
            )
            if d.get("zp") is not None:
                kwargs["phase_impedance_formula"] = d["zp"]
            branch_types[key] = gi.BranchType(**kwargs)
        gi.create_branch(
            name=branch_name, type=branch_types[key], from_bus=d["a"], to_bus=d["b"],
            length=d["l"], specific_earth_resistance=d.get("rho", 100.0), network=net,
        )
    for source_name, d in spec["sources"].items():
        if d["kind"] == "current":
            gi.create_source(name=source_name, bus=d["bus"], values=dict(d["I"]), network=net)
        else:
            gi.create_voltage_source(
                name=source_name, bus=d["bus"], voltage=dict(d["E"]),
                source_impedance=dict(d["Zsrc"]), network=net,
            )
    for fault_name, (bus, scalings) in spec["faults"].items():
        gi.create_fault(name=fault_name, bus=bus, scalings=dict(scalings), network=net)
    for bus_name in spec.get("inactive_buses", []):
        net.buses[bus_name].active = False
    for branch_name in spec.get("inactive_branches", []):
        net.branches[branch_name].active = False
    return net


def solve(net: gi.Network, fault: str = "F1", **kwargs) -> gi.Result:
    """``run_fault`` with logging and warnings silenced (they are tested elsewhere)."""
    logging.getLogger("groundinsight").setLevel(logging.ERROR)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return gi.run_fault(net, fault, **kwargs)
    finally:
        logging.getLogger("groundinsight").setLevel(logging.NOTSET)


def package_vectors(result: gi.Result, frequency: float) -> dict:
    """Per-bus and per-branch phasors of a result at one frequency."""
    return {
        "u": {b.name: complex(b.uepr_freq[frequency]) for b in result.buses},
        "ia": {b.name: complex(b.ia_freq[frequency]) for b in result.buses},
        "i_inj": {b.name: complex(b.i_inj_freq[frequency]) for b in result.buses},
        "i_s": {br.name: complex(br.i_s_freq[frequency]) for br in result.branches},
    }


def br(a: str, b: str, length: float, typ: dict, **override) -> dict:
    d = dict(a=a, b=b, l=length)
    d.update(typ)
    d.update(override)
    return d


def at50(value) -> dict:
    return {50.0: value}


def strip_phase(spec: dict) -> dict:
    """The same network without any declared phase impedance (proxy cases)."""
    out = dict(spec)
    out["branches"] = {
        k: {kk: vv for kk, vv in v.items() if kk != "zp"} for k, v in spec["branches"].items()
    }
    return out


# ---------------------------------------------------------------------------
# PQ-REF -- seventeen structural cases against the reference solver
# ---------------------------------------------------------------------------


def _structural_cases() -> Dict[str, dict]:
    cases: Dict[str, dict] = {}
    cases["single line"] = dict(
        freqs=[50.0], buses={"S": ("0.5", 100.0), "F": ("2.0", 100.0)},
        branches={"L": dict(a="S", b="F", l=5.0, zs="(0.2+0.4*j)*l", zm="(0.05+0.35*j)*l")},
        sources={"src": dict(kind="current", bus="S", I=at50(1000.0))},
        faults={"F1": ("F", {50.0: 1.0})},
    )
    cases["chain"] = dict(
        freqs=[50.0],
        buses={"S": ("0.3", 100.0), "A": ("2.0", 100.0), "B": ("3.0", 100.0), "F": ("1.5", 100.0)},
        branches={"L1": br("S", "A", 1.2, CAB), "L2": br("A", "B", 0.8, CAB), "L3": br("B", "F", 1.5, CAB)},
        sources={"src": dict(kind="current", bus="S", I=at50(1000.0))},
        faults={"F1": ("F", {50.0: 1.0})},
    )
    cases["chain reversed orientation"] = dict(
        cases["chain"],
        branches={"L1": br("A", "S", 1.2, CAB), "L2": br("A", "B", 0.8, CAB), "L3": br("F", "B", 1.5, CAB)},
    )
    ring_buses = {n: ("2.0", 100.0) for n in "ABCDE"}
    ring_buses["S"] = ("0.3", 100.0)
    cases["uniform ring"] = dict(
        freqs=[50.0], buses=ring_buses,
        branches={
            "R1": br("S", "A", 1.0, CAB), "R2": br("A", "B", 1.0, CAB), "R3": br("B", "C", 1.0, CAB),
            "R4": br("C", "D", 1.0, CAB), "R5": br("D", "E", 1.0, CAB), "R6": br("E", "S", 1.0, CAB),
        },
        sources={"src": dict(kind="current", bus="S", I=at50(1000.0))},
        faults={"F1": ("C", {50.0: 1.0})},
    )
    grid_buses = {f"N{i}{j}": ("2.5", 100.0) for i in range(3) for j in range(3)}
    grid_buses["N00"] = ("0.3", 100.0)
    grid_branches = {}
    for i in range(3):
        for j in range(3):
            if i < 2:
                grid_branches[f"V{i}{j}"] = br(f"N{i}{j}", f"N{i + 1}{j}", 0.5 + 0.1 * j, CAB)
            if j < 2:
                grid_branches[f"H{i}{j}"] = br(f"N{i}{j}", f"N{i}{j + 1}", 0.7 + 0.1 * i, CAB)
    cases["mesh 3x3"] = dict(
        freqs=[50.0], buses=grid_buses, branches=grid_branches,
        sources={"src": dict(kind="current", bus="N00", I=at50(1000.0))},
        faults={"F1": ("N22", {50.0: 1.0})},
    )
    cases["parallel cables"] = dict(
        freqs=[50.0], buses={"S": ("0.3", 100.0), "F": ("2.0", 100.0)},
        branches={"P1": br("S", "F", 2.0, CAB), "P2": br("S", "F", 2.0, CAB), "P3": br("F", "S", 3.0, OHL)},
        sources={"src": dict(kind="current", bus="S", I=at50(1000.0))},
        faults={"F1": ("F", {50.0: 1.0})},
    )
    cases["mixed ring cable/OHL/no earth wire"] = dict(
        freqs=[50.0],
        buses={"S": ("0.3", 100.0), "A": ("2.0", 100.0), "B": ("8.0", 100.0), "C": ("10.0", 100.0),
               "D": ("1.5", 100.0)},
        branches={
            "K1": br("S", "A", 2.0, CAB), "K2": br("A", "D", 1.5, CAB), "O1": br("S", "B", 3.0, OHL),
            "O2": br("B", "C", 2.0, NOEW), "O3": br("C", "D", 2.5, OHL),
        },
        sources={"src": dict(kind="current", bus="S", I=at50(1000.0))},
        faults={"F1": ("D", {50.0: 1.0})},
    )
    cases["open ends (nan)"] = dict(
        freqs=[50.0],
        buses={"S": ("0.3", 100.0), "A": ("nan", 100.0), "B": ("4.0", 100.0), "F": ("2.0", 100.0)},
        branches={
            "L1": br("S", "A", 1.0, CAB), "L2": br("A", "F", 1.0, CAB), "L3": br("S", "B", 1.0, CAB),
            "L4": br("B", "F", 1.0, CAB, zs="nan"),
        },
        sources={"src": dict(kind="current", bus="S", I=at50(1000.0))},
        faults={"F1": ("F", {50.0: 1.0})},
    )
    cases["two sources"] = dict(
        cases["uniform ring"],
        sources={"s1": dict(kind="current", bus="S", I=at50(800.0)),
                 "s2": dict(kind="current", bus="A", I=at50(300.0 - 200j))},
    )
    cases["source on the fault bus"] = dict(
        cases["chain"],
        sources={"s1": dict(kind="current", bus="S", I=at50(1000.0)),
                 "s2": dict(kind="current", bus="F", I=at50(500.0))},
    )
    multi = [0.0, 50.0, 150.0, 250.0]
    cases["0/50/150/250 Hz chain"] = dict(
        cases["chain"], freqs=multi,
        sources={"src": dict(kind="current", bus="S",
                             I={0.0: 50.0, 50.0: 1000.0, 150.0: 120.0, 250.0: 80.0 + 10j})},
        faults={"F1": ("F", {0.0: 1.0, 50.0: 1.0, 150.0: 0.8, 250.0: 0.5})},
    )
    cases["0/50/150/250 Hz mesh"] = dict(
        cases["mesh 3x3"], freqs=multi,
        sources={"src": dict(kind="current", bus="N00",
                             I={0.0: 50.0, 50.0: 1000.0, 150.0: 120.0, 250.0: 80.0 + 10j})},
        faults={"F1": ("N22", {0.0: 1.0, 50.0: 1.0, 150.0: 0.8, 250.0: 0.5})},
    )
    cases["inactive bus and branch"] = dict(
        cases["mesh 3x3"], inactive_buses=["N11"], inactive_branches=["H01"],
    )
    cases["rho-dependent formulas"] = dict(
        freqs=[50.0, 250.0],
        buses={"S": ("0.002*rho + 0.01*j*f/50", 100.0), "A": ("0.02*rho+0.1*j*f/50", 300.0),
               "F": ("0.015*rho", 80.0)},
        branches={"L1": br("S", "A", 1.0, CAB), "L2": br("A", "F", 2.0, OHL), "L3": br("S", "F", 4.0, CAB)},
        sources={"src": dict(kind="current", bus="S", I={50.0: 1000.0, 250.0: 100.0})},
        faults={"F1": ("F", {50.0: 1.0, 250.0: 1.0})},
    )
    cases["uniform ring, proxy"] = strip_phase(cases["uniform ring"])
    cases["mixed ring, proxy"] = strip_phase(cases["mixed ring cable/OHL/no earth wire"])
    cases["mesh 3x3, proxy"] = strip_phase(cases["mesh 3x3"])
    return cases


STRUCTURAL_CASES = _structural_cases()


def result_is_meshed(net: gi.Network) -> bool:
    """Whether the active branches of ``net`` close a mesh (more branches
    than a spanning forest of their buses)."""
    active = [b for b in net.branches.values() if b.active]
    parent = {name: name for name in net.buses}

    def root(x):
        while parent[x] != x:
            x = parent[x]
        return x

    for branch in active:
        a, b = root(branch.from_bus), root(branch.to_bus)
        if a == b:
            return True
        parent[a] = b
    return False


def test_there_are_seventeen_structural_cases():
    assert len(STRUCTURAL_CASES) == 17


@pytest.mark.parametrize("case", sorted(STRUCTURAL_CASES))
def test_run_fault_matches_the_reference_solver(case):
    """PQ-REF: EPR, shield and electrode currents, the earth current and the
    reduction factor agree with the branch-current MNA of the coupled
    multi-conductor model to <= 1e-12. The reference forms I_E = U_E / Z_E
    from its own potential and driving point; where the phase split cannot
    depend on the earthing -- no mesh, current sources only -- it also holds
    the fault bus at remote earth and reads the current into that ideal
    electrode (Norton)."""
    spec = STRUCTURAL_CASES[case]
    net = build(spec, case.replace(" ", "_"))
    result = solve(net)
    factor = result.reduction_factor
    for f in spec["freqs"]:
        rd = ref.reference_network(net, f, "F1")
        solution = ref.solve_package(rd)
        mapped = ref.to_package_frame(solution)
        pkg = package_vectors(result, f)
        assert ref.max_relative_deviation(pkg["u"], mapped["u"]) <= TOL, (case, f, "u")
        assert ref.max_relative_deviation(pkg["ia"], mapped["ia"]) <= TOL, (case, f, "ia")
        assert ref.max_relative_deviation(pkg["i_s"], mapped["i_s"]) <= TOL, (case, f, "i_s")

        i_earth = mapped["u"][rd["fault_bus"]] / ref.driving_point_impedance(rd, rd["fault_bus"])
        assert abs(complex(factor.i_earth[f]) - i_earth) <= TOL * abs(i_earth), (case, f, "I_E")
        if not result_is_meshed(net) and all(d["kind"] == "current" for d in rd["sources"].values()):
            shorted = ref.solve_oneway(rd, thevenin_phase="norton", shorted=True)
            assert abs(-shorted["I_short"] - i_earth) <= TOL * abs(i_earth), (case, f, "Norton")
        r_ref = abs(i_earth) / abs(solution["I_F"])
        assert factor.value[f] == pytest.approx(r_ref, rel=TOL), (case, f, "r")


# ---------------------------------------------------------------------------
# PQ-INV -- invariants every passive solution has to satisfy
# ---------------------------------------------------------------------------


def random_spec(seed: int, n: int = 8, extra: int = 4, freqs=(50.0, 150.0),
                gc_frac: float = 0.85, coupled: bool = True) -> dict:
    """A random meshed network with current sources only (seeded, reproducible)."""
    rnd = random.Random(seed)
    names = [f"B{i}" for i in range(n)]
    buses = {b: (f"{rnd.uniform(0.2, 8):.4f}+{rnd.uniform(0, 0.5):.4f}*j*f/50", 100.0) for b in names}
    edges = [(names[rnd.randrange(i)], names[i]) for i in range(1, n)]
    for _ in range(extra):
        a, b = rnd.sample(names, 2)
        edges.append((a, b))
    branches = {}
    for k, (a, b) in enumerate(edges):
        if rnd.random() < 0.5:
            a, b = b, a
        rs, xs = rnd.uniform(0.1, 0.7), rnd.uniform(0.3, 0.8)
        xm = xs * rnd.uniform(0.3, 0.98)
        branches[f"L{k}"] = dict(
            a=a, b=b, l=round(rnd.uniform(0.2, 3.0), 3),
            zs=f"({rs:.4f}+{xs:.4f}*j*f/50)*l",
            zm=f"(0.049+{xm:.4f}*j*f/50)*l" if coupled else "0",
            gc=rnd.random() < gc_frac,
            zp=f"({rnd.uniform(0.1, 0.4):.4f}+{rnd.uniform(0.1, 0.7):.4f}*j*f/50)*l",
        )
    source_bus, fault_bus = rnd.sample(names, 2)
    sources = {"s1": dict(kind="current", bus=source_bus,
                          I={f: complex(rnd.uniform(200, 1500), rnd.uniform(-300, 300)) for f in freqs})}
    if rnd.random() < 0.5:
        second = rnd.choice([x for x in names if x != fault_bus])
        sources["s2"] = dict(kind="current", bus=second,
                             I={f: complex(rnd.uniform(100, 500), 0.0) for f in freqs})
    return dict(freqs=list(freqs), buses=buses, branches=branches, sources=sources,
                faults={"F1": (fault_bus, {f: 1.0 for f in freqs})})


def _kcl_residuals(spec: dict, result: gi.Result):
    """Largest per-bus and global KCL residual, relative to the injections.

    Package frame: the shield current ``i_s`` of a branch leaves its from-bus
    as ``-i_s`` and its to-bus as ``+i_s``; the electrode current ``ia``
    leaves into the soil; ``i_inj`` is what the sources put into the node.
    """
    worst_bus = worst_global = 0.0
    for f in spec["freqs"]:
        pkg = package_vectors(result, f)
        leaving = dict(pkg["ia"])
        for name, d in spec["branches"].items():
            leaving[d["a"]] += -pkg["i_s"][name]
            leaving[d["b"]] += pkg["i_s"][name]
        scale = max(abs(v) for v in pkg["i_inj"].values())
        worst_bus = max(worst_bus, max(abs(pkg["i_inj"][b] - leaving[b]) for b in leaving) / scale)
        worst_global = max(worst_global, abs(sum(pkg["ia"].values())) / scale)
    return worst_bus, worst_global


def _check_invariants(seed: int) -> None:
    spec = random_spec(seed)
    net = build(spec, f"inv{seed}")
    result = solve(net)
    worst_bus, worst_global = _kcl_residuals(spec, result)
    assert worst_bus <= TOL, ("KCL per bus", seed, worst_bus)
    assert worst_global <= TOL, ("KCL global", seed, worst_global)
    # second way for the same solve: the reference solver
    for f in spec["freqs"]:
        rd = ref.reference_network(net, f, "F1")
        mapped = ref.to_package_frame(ref.solve_package(rd))
        pkg = package_vectors(result, f)
        assert ref.max_relative_deviation(pkg["u"], mapped["u"]) <= TOL
        assert ref.max_relative_deviation(pkg["i_s"], mapped["i_s"]) <= TOL

    # reciprocity of the coupling-free network: port (a,b) -> (c,d) == (c,d) -> (a,b)
    base = random_spec(seed, freqs=(50.0,), coupled=False)
    names = list(base["buses"])
    a, b, c, d = random.Random(1000 + seed).sample(names, 4)
    forward = dict(base, sources={"s": dict(kind="current", bus=a, I=at50(1.0))},
                   faults={"F1": (b, {50.0: 1.0})})
    backward = dict(base, sources={"s": dict(kind="current", bus=c, I=at50(1.0))},
                    faults={"F1": (d, {50.0: 1.0})})
    u_forward = package_vectors(solve(build(forward, "fw")), 50.0)["u"]
    u_backward = package_vectors(solve(build(backward, "bw")), 50.0)["u"]
    transfer_1 = u_forward[c] - u_forward[d]
    transfer_2 = u_backward[a] - u_backward[b]
    assert abs(transfer_1 - transfer_2) <= TOL * max(abs(transfer_1), 1e-12), ("reciprocity", seed)

    # passivity and Tellegen on the coupling-free network
    passive = random_spec(seed, freqs=(50.0, 250.0), coupled=False)
    net_p = build(passive, "pass")
    result_p = solve(net_p)
    for f in passive["freqs"]:
        pkg = package_vectors(result_p, f)
        power_in = sum(pkg["u"][bus] * pkg["i_inj"][bus].conjugate() for bus in pkg["u"])
        power_electrodes = sum(
            abs(pkg["ia"][bus]) ** 2 * complex(net_p.buses[bus].impedance[f]) for bus in pkg["ia"]
        )
        power_shields = sum(
            abs(pkg["i_s"][name]) ** 2 * complex(net_p.branches[name].self_impedance[f])
            for name in pkg["i_s"] if net_p.branches[name].type.grounding_conductor
        )
        assert power_in.real > 0, ("passivity", seed, f)
        residual = abs(power_in - power_electrodes - power_shields) / abs(power_in)
        assert residual <= TOL, ("Tellegen", seed, f, residual)


@pytest.mark.parametrize("seed", range(20))
def test_kcl_reciprocity_and_passivity_hold_on_random_networks(seed):
    """PQ-INV, seeded variant (always runs): KCL per bus and globally,
    agreement with the reference solver, reciprocity for ``Z_m = 0`` and
    ``Re sum(u * conj(i)) > 0`` with the Tellegen balance closing."""
    _check_invariants(seed)


if given is not None:

    @settings(
        max_examples=15, derandomize=True, deadline=None,
        suppress_health_check=[HealthCheck.too_slow],
    )
    @given(seed=st.integers(min_value=10_000, max_value=2**31 - 1))
    def test_invariants_hold_for_hypothesis_generated_seeds(seed):
        """PQ-INV, hypothesis variant: the same invariants on seeds chosen by
        hypothesis (derandomized, so the suite stays deterministic)."""
        _check_invariants(seed)

else:

    def test_invariants_hold_for_hypothesis_generated_seeds():
        """PQ-INV, hypothesis variant -- hypothesis is not installed.

        Without this stand-in the test would simply not exist, and nobody
        would notice that it never ran. It skips like any optional import,
        and fails in CI strict mode (``GROUNDINSIGHT_CI=1``, see
        ``tests/conftest.py``), where hypothesis comes with the dev group.
        """
        pytest.importorskip("hypothesis")


# ---------------------------------------------------------------------------
# PQ-PH4 -- the EN 50522 quantities U_E, Z_E (decision F4)
# ---------------------------------------------------------------------------

import cmath  # noqa: E402

ZS_KM, ZM_KM = complex(0.29, 0.625), complex(0.049, 0.625)
SECTION_KM, Z_STATION, I_FAULT = 0.5, 2.0, 1000.0


def _uniform_chain(n_sections: int) -> gi.Network:
    """Homogeneous cable chain, source at the start, fault at the end: the
    standard's ideal case of a fault far from the infeed on a long bonded run."""
    buses = {f"N{i}": (f"{Z_STATION}", 100.0) for i in range(n_sections + 1)}
    buses["N0"] = ("0.2", 100.0)
    cable = dict(zs=f"({ZS_KM.real}+{ZS_KM.imag}*j*f/50)*l",
                 zm=f"({ZM_KM.real}+{ZM_KM.imag}*j*f/50)*l")
    branches = {f"L{i}": dict(a=f"N{i}", b=f"N{i + 1}", l=SECTION_KM, **cable)
                for i in range(n_sections)}
    spec = dict(freqs=[50.0], buses=buses, branches=branches,
                sources={"s": dict(kind="current", bus="N0", I=at50(I_FAULT))},
                faults={"F1": (f"N{n_sections}", {50.0: 1.0})})
    return build(spec, f"chain{n_sections}")


def test_pq_ph4_u_e_and_z_e_are_the_fault_bus_quantities_on_a_long_chain():
    """PQ-PH4: on a homogeneous chain of 64 sections the reported U_E is the
    EPR at the fault bus and Z_E the driving-point impedance there.

    First way, closed form: the Norton injections telescope to (1-k)*I at the
    two ends, so with the source far away u_F = (1-k) * I * Z_dp(F) and
    Z_dp(F) tends to the ladder limit Z_inf = -Z'/2 + sqrt(Z'^2/4 + Z_E*Z').
    Second way: the driving point from bus_response (network without the
    local electrode, recombined in parallel). Third way: the reference MNA.
    """
    net = _uniform_chain(64)
    result = solve(net)
    factor = result.reduction_factor
    fault_bus = "N64"
    z_series, z_mutual = ZS_KM * SECTION_KM, ZM_KM * SECTION_KM
    k = z_mutual / z_series
    z_inf = -z_series / 2 + cmath.sqrt(z_series ** 2 / 4 + Z_STATION * z_series)

    u_f = next(complex(b.uepr_freq[50.0]) for b in result.buses if b.name == fault_bus)
    assert abs(u_f) == pytest.approx(abs(1 - k) * I_FAULT * abs(z_inf), rel=1e-5)

    u_e = complex(factor.u_earthing[50.0])
    z_e = complex(factor.z_earthing[50.0])
    assert u_e == u_f                                   # same number, not a recomputation
    assert abs(z_e) == pytest.approx(abs(z_inf), rel=1e-5)
    assert z_e == pytest.approx(z_inf, rel=1e-5)
    assert complex(result.grounding_impedance.value[50.0]) == z_e

    response = gi.bus_response(net, fault="F1", bus=fault_bus)
    z_dp_response = 1.0 / (1.0 / Z_STATION + 1.0 / response.z_network[50.0])
    assert abs(z_e - z_dp_response) <= 1e-12 * abs(z_e)
    rd = ref.reference_network(net, 50.0, "F1")
    assert abs(z_e - ref.driving_point_impedance(rd, fault_bus)) <= 1e-12 * abs(z_e)

    # In the standard's ideal case the reduction factor is the cable's 1 - k
    # (physics: the source end is far away and well earthed).
    assert factor.value[50.0] == pytest.approx(abs(1 - k), rel=1e-5)
    assert complex(factor.i_fault[50.0]) == I_FAULT


@pytest.mark.parametrize("case", sorted(STRUCTURAL_CASES))
def test_pq_ph4_definitions_hold_on_every_structural_case(case):
    """U_E is the fault-bus EPR, Z_E the driving point of the earthing network
    (reference MNA, shield currents as unknowns, no coupling), I_F the sum of
    the scaled source currents, and the grounding impedance equals Z_E."""
    spec = STRUCTURAL_CASES[case]
    net = build(spec, case.replace(" ", "_"))
    result = solve(net)
    factor = result.reduction_factor
    fault_bus = spec["faults"]["F1"][0]
    for f in spec["freqs"]:
        rd = ref.reference_network(net, f, "F1")
        u_f = next(complex(b.uepr_freq[f]) for b in result.buses if b.name == fault_bus)
        assert complex(factor.u_earthing[f]) == u_f
        z_ref = ref.driving_point_impedance(rd, fault_bus)
        z_e = complex(factor.z_earthing[f])
        assert abs(z_e - z_ref) <= TOL * abs(z_ref), (case, f)
        assert complex(result.grounding_impedance.value[f]) == z_e
        i_f_ref = ref.solve_package(rd)["I_F"]
        assert abs(complex(factor.i_fault[f]) - i_f_ref) <= TOL * abs(i_f_ref)


def test_pq_ph4_thevenin_loops_are_not_part_of_the_earthing_impedance():
    """Z_E is a property of the earthing network: the loop closure 1/Z_src a
    voltage source puts between its bus and the fault bus is not part of it
    (second way: the reference MNA, which never sees that admittance)."""
    spec = dict(STRUCTURAL_CASES["chain"],
                sources={"v": dict(kind="voltage", bus="S", E=at50(11547.0), Zsrc=at50(1 + 3j))})
    net = build(spec, "thevenin_chain")
    result = solve(net)
    rd = ref.reference_network(net, 50.0, "F1")
    z_ref = ref.driving_point_impedance(rd, "F")
    assert abs(complex(result.reduction_factor.z_earthing[50.0]) - z_ref) <= TOL * abs(z_ref)
    analysis = gi.analyze_cuts(net, fault="F1", cuts=[gi.Cut(name="all", branches=["L3"])])
    assert abs(analysis.z_driving_point[50.0] - z_ref) <= TOL * abs(z_ref)
    # the solved matrix (with the loop closure) has a different driving point
    system = net.electrical_network
    unit = np.zeros(system.num_buses, dtype=complex)
    unit[system.bus_indices["F"]] = 1.0
    with_loop = np.linalg.solve(system.Y_matrices[50.0], unit)[system.bus_indices["F"]]
    assert abs(with_loop - z_ref) > 1e-3 * abs(z_ref)


LEGACY_RESULT = {
    "buses": [], "branches": [], "fault": "F1",
    "reduction_factor": {
        "name": None, "fault_bus": "F",
        "value": {"50.0": 0.35}, "value_current": {"50.0": 0.36},
        "i_earth": {"50.0": {"real": -300.0, "imag": 20.0}},
        "earth_buses": {"50.0": ["F", "A"]},
        "u_earthing": {"50.0": {"real": -120.0, "imag": 8.0}},
        "z_earthing": {"50.0": {"real": 0.4, "imag": 0.0}},
    },
    "grounding_impedance": {"name": None, "fault_bus": "F",
                            "value": {"50.0": {"real": 0.4, "imag": 0.0}}},
}


def test_a_result_stored_with_the_previous_definition_loads_without_claiming_the_new_one():
    """Results written before F4 carry group quantities under the names that
    now mean U_E = u_F and Z_E = Z_dp(F). They still load; the earthing
    quantities, the earth current and the reduction factor stay empty, and
    the result says so -- a stored number never claims a meaning it was not
    computed with."""
    import json

    restored = gi.Result.model_validate_json(json.dumps(LEGACY_RESULT))
    factor = restored.reduction_factor
    assert factor.u_earthing == {} and factor.z_earthing == {} and factor.i_earth == {}
    assert restored.grounding_impedance.value == {}
    assert factor.value == {50.0: None}
    assert "value_current" not in json.loads(factor.model_dump_json())
    assert [d.code for d in restored.diagnostics] == ["LEGACY_EARTHING_DEFINITION"]
    # a result written now round-trips unchanged
    net = _uniform_chain(4)
    current = solve(net)
    again = gi.Result.model_validate_json(current.model_dump_json())
    assert again.model_dump() == current.model_dump()


@pytest.mark.parametrize("bus", ["A", "B", "F"])
@pytest.mark.parametrize("z_bus", ["0.1", "3.0", "200.0"])
def test_pq_ph4_bus_response_reports_the_same_z_e_for_every_electrode(bus, z_bus):
    """bus_response's Z_G column is the fault-bus driving point for the
    electrode under test (Möbius form, no further solve). Second way: a fresh
    run_fault with that electrode installed. The network carries a Thevenin
    source, so the loop closure has to be taken out of both."""
    def network(electrode: Optional[str]) -> gi.Network:
        spec = dict(STRUCTURAL_CASES["chain"])
        spec["buses"] = dict(spec["buses"])
        if electrode is not None:
            spec["buses"][bus] = (f"rho*0 + {electrode}", 100.0)
        spec["sources"] = {"v": dict(kind="voltage", bus="S", E=at50(11547.0), Zsrc=at50(1 + 3j))}
        return build(spec, f"mobius_{bus}")

    base = network(None)
    solve(base)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        row = gi.bus_response(base, fault="F1", bus=bus).evaluate(float(z_bus))
    fresh = network(z_bus)
    expected = abs(complex(solve(fresh).reduction_factor.z_earthing[50.0]))
    assert row["Z_G_Ohm"][0] == pytest.approx(expected, rel=1e-10)


# ---------------------------------------------------------------------------
# PQ-PH3 -- a broken shield must not open the phase conductor
# ---------------------------------------------------------------------------

from groundinsight.diagnostics import ModelAssumptionWarning  # noqa: E402

CAB_NO_PHASE = dict(zs="(0.29+0.625*j*f/50)*l", zm="(0.049+0.625*j*f/50)*l")


def _broken_shield_ring(phase_formula: Optional[str] = None, broken: bool = True) -> dict:
    """Ring S - A - F - B - S of one cable type, fault opposite the source;
    the shield of R1 broken (``"nan"`` self impedance), its phase conductor
    intact. Without a phase formula the split falls to the proxy."""
    branches = {}
    for name, (a, b) in dict(R1=("S", "A"), R2=("A", "F"), R3=("F", "B"), R4=("B", "S")).items():
        d = dict(a=a, b=b, l=1.0, **CAB_NO_PHASE)
        if phase_formula is not None:
            d["zp"] = phase_formula
        branches[name] = d
    if broken:
        branches["R1"]["zs"] = "nan"
    return dict(
        freqs=[50.0],
        buses={"S": ("0.3", 100.0), "A": ("2.0", 100.0), "F": ("2.0", 100.0), "B": ("2.0", 100.0)},
        branches=branches,
        sources={"src": dict(kind="current", bus="S", I=at50(1000.0))},
        faults={"F1": ("F", {50.0: 1.0})},
    )


def test_pq_ph3_a_broken_shield_keeps_its_phase_conductor():
    """PQ-PH3: the proxy ``1/Z_self`` of a broken shield (Z_self infinite) used
    to remove the *phase* conductor from the phase network: 0 A on R1,
    1000 A on R4, the EPR 39 % low, and -- the ring now looking radial -- no
    warning at all. The phase conductor of R1 must carry current, Kirchhoff
    must hold at the source, and the proxy must be announced naming R1.

    Second way: the reference solver's coupled model with the same proxy rule
    (length proxy for a branch without an intact shield)."""
    net = build(_broken_shield_ring(), "ph3_broken")
    with pytest.warns(ModelAssumptionWarning) as record:
        result = gi.run_fault(net, "F1")
    phase = net.electrical_network.phase_currents[50.0]
    assert abs(phase["R1"]) > 100.0
    assert abs(phase["R1"] - phase["R4"] - 1000.0) <= 1e-9 * 1000.0
    proxy = [w.message for w in record if getattr(w.message, "code", None) == "PHASE_PROXY"]
    assert len(proxy) == 1
    assert ("branch", "R1") in proxy[0].elements
    assert "broken" in str(proxy[0]) and "R1" in str(proxy[0])
    assert "PHASE_PROXY" in [d.code for d in result.diagnostics]

    rd = ref.reference_network(net, 50.0, "F1")
    coupled = ref.solve_package(rd)
    for name in ("R1", "R2", "R3", "R4"):
        assert abs(phase[name] - coupled["I_p"][name]) <= TOL * 1000.0
    mapped = ref.to_package_frame(coupled)
    assert ref.max_relative_deviation(package_vectors(result, 50.0)["u"], mapped["u"]) <= TOL


def test_pq_ph3_a_declared_phase_impedance_splits_the_ring_by_the_shields_too():
    """With the phase impedance declared (identical conductors) the split of
    the symmetric ring is 500/500 A while both halves keep their shields; a
    broken shield on one half moves it, because the phase-shield coupling of
    the intact half lowers its loop impedance (coupled model). Second way:
    the reference solver's coupled model."""
    formula = "(0.33+0.16*j*f/50)*l"
    intact = build(_broken_shield_ring(phase_formula=formula, broken=False), "ph3_declared_intact")
    solve(intact)
    phase = intact.electrical_network.phase_currents[50.0]
    assert abs(phase["R1"]) == pytest.approx(500.0, rel=1e-12)
    assert abs(phase["R4"]) == pytest.approx(500.0, rel=1e-12)
    net = build(_broken_shield_ring(phase_formula=formula), "ph3_declared")
    solve(net)
    phase = net.electrical_network.phase_currents[50.0]
    assert abs(abs(phase["R1"]) - 500.0) > 50.0
    coupled = ref.solve_package(ref.reference_network(net, 50.0, "F1"))
    for name in ("R1", "R2", "R3", "R4"):
        assert abs(phase[name] - coupled["I_p"][name]) <= TOL * 1000.0


def test_pq_ph3_the_proxy_note_names_the_branches_on_an_intact_ring():
    """The proxy note is a structured ModelAssumptionWarning with the
    branches of the cycle as elements, once per run."""
    net = build(_broken_shield_ring(broken=False), "ph3_intact")
    with pytest.warns(ModelAssumptionWarning):
        result = gi.run_fault(net, "F1")
    records = [d for d in result.diagnostics if d.code == "PHASE_PROXY"]
    assert len(records) == 1
    assert {name for kind, name in records[0].elements if kind == "branch"} == {"R1", "R2", "R3", "R4"}
    assert ("fault", "F1") in records[0].elements


# ---------------------------------------------------------------------------
# PQ-PH1b -- the loop current of a Thevenin source (closed by the coupled solve)
# ---------------------------------------------------------------------------

import math  # noqa: E402


def _carson_cable_per_km(f: float = 50.0, rho: float = 100.0):
    """Loop impedances (Ohm/km) of a 20 kV cable 1x240/25 in trefoil, three
    screens bonded at both ends, by the simplified Carson formulas:
    ``R_e = pi^2 f 1e-4``, ``X = 2 pi f 2e-4 ln(658.87 sqrt(rho/f) / d)``."""
    r_earth = math.pi ** 2 * f * 1e-4

    def x(d: float) -> float:
        return 2 * math.pi * f * 2e-4 * math.log(658.87 * math.sqrt(rho / f) / d)

    bundle = (0.0165 * 0.036 * 0.036) ** (1 / 3)
    z_pp = complex(0.125 + r_earth, x(0.0072))
    z_ss = complex(0.727 / 3 + r_earth, x(bundle))
    z_ps = complex(r_earth, x(bundle))
    return z_pp, z_ss, z_ps


def _formula(z50: complex) -> str:
    return f"({z50.real:.6f}+{z50.imag:.6f}*j*f/50)*l"


def _thevenin_chain(z_src: complex, explicit_phase: bool) -> dict:
    """Chain S-A-B-F of the Carson cable with a voltage source at S. With
    ``explicit_phase`` the source impedance is the transformer only (the
    coupled reference models the phase conductor); otherwise the screened
    phase path sum(Z_red * l) is lumped into it, as the package needs."""
    z_pp, z_ss, z_ps = _carson_cable_per_km()
    z_red = z_pp - z_ps ** 2 / z_ss
    lengths = [1.2, 0.8, 1.5]
    branches = {}
    for i, (a, b) in enumerate((("S", "A"), ("A", "B"), ("B", "F"))):
        branches[f"L{i + 1}"] = dict(a=a, b=b, l=lengths[i], zs=_formula(z_ss),
                                     zm=_formula(z_ps), zp=_formula(z_red))
    source_impedance = z_src if explicit_phase else z_src + z_red * sum(lengths)
    return dict(
        freqs=[50.0],
        buses={"S": ("0.3", 100.0), "A": ("2.0", 100.0), "B": ("3.0", 100.0), "F": ("1.5", 100.0)},
        branches=branches,
        sources={"vs": dict(kind="voltage", bus="S", E=at50(11547.0), Zsrc=at50(source_impedance))},
        faults={"F1": ("F", {50.0: 1.0})},
    )


def test_pq_ph1b_the_path_mode_announces_its_thevenin_approximation():
    """PQ-PH1b: the deprecated path mode still couples a voltage source with
    its Norton current E/Z_src and says so with THEVENIN_COUPLING, naming
    the source (second way: the reference solver with the Norton phase
    current reproduces it to 1e-12). The default mode solves the loop current
    and stays silent."""
    net = build(_thevenin_chain(1 + 3j, explicit_phase=False), "ph1b")
    with pytest.warns(ModelAssumptionWarning) as record:
        result = gi.run_fault(net, "F1", phase_current_mode="paths")
    coupling = [w.message for w in record if getattr(w.message, "code", None) == "THEVENIN_COUPLING"]
    assert len(coupling) == 1
    assert ("source", "vs") in coupling[0].elements
    assert "THEVENIN_COUPLING" in [d.code for d in result.diagnostics]
    rd = ref.reference_network(net, 50.0, "F1")
    mapped = ref.to_package_frame(ref.solve_oneway(rd, thevenin_phase="norton"))
    assert ref.max_relative_deviation(package_vectors(result, 50.0)["u"], mapped["u"]) <= TOL
    assert "THEVENIN_COUPLING" not in [d.code for d in solve(net).diagnostics]


@pytest.mark.parametrize(
    "z_transformer, path_mode_percent",
    [(5 + 15j, -5.8), (1 + 3j, -22.2), (0.3 + 1j, -37.9)],
)
def test_pq_ph1b_the_loop_current_is_solved(z_transformer, path_mode_percent):
    """PH1 closed: with the transformer as Z_src and the phase conductor in
    the branches, run_fault equals the fully coupled multi-conductor
    reference to 1e-12. The deprecated path mode, which needs the screened
    phase path lumped into Z_src, keeps the error the THEVENIN_COUPLING
    warning quotes: EPR 6 to 38 % too low."""
    coupled = ref.solve_coupled(_coupled_reference(z_transformer))
    net = build(_thevenin_chain(z_transformer, explicit_phase=True), "ph1b_exact")
    result = solve(net)
    u_fault = next(complex(b.uepr_freq[50.0]) for b in result.buses if b.name == "F")
    # Z_pp from the stored Z_red, Z_s and Z_m, as the package builds it (the
    # reference above rounds Z_pp itself to the six decimals of its formula).
    exact = ref.solve_package(ref.reference_network(net, 50.0, "F1"))
    assert abs(u_fault + exact["u"]["F"]) <= TOL * abs(exact["u"]["F"])
    assert abs(u_fault + coupled["u"]["F"]) <= 1e-5 * abs(coupled["u"]["F"])
    lumped = build(_thevenin_chain(z_transformer, explicit_phase=False), "ph1b_size")
    old = solve(lumped, phase_current_mode="paths")
    u_old = abs(next(complex(b.uepr_freq[50.0]) for b in old.buses if b.name == "F"))
    deviation = 100.0 * (u_old / abs(coupled["u"]["F"]) - 1.0)
    assert deviation == pytest.approx(path_mode_percent, abs=0.1)


def _coupled_reference(z_transformer: complex) -> dict:
    """The reference dict of the explicit-phase chain with Z_pp per branch."""
    spec = _thevenin_chain(z_transformer, explicit_phase=True)
    net = build(spec, "ph1b_coupled")
    rd = ref.reference_network(net, 50.0, "F1")
    z_pp, _, _ = _carson_cable_per_km()
    for name, branch in rd["branches"].items():
        branch["zpp"] = complex(_formula_value(z_pp, spec["branches"][name]["l"]))
    return rd


def _formula_value(z50: complex, length: float) -> complex:
    """The value the 6-decimal formula string of ``z50`` evaluates to."""
    return complex(round(z50.real, 6), round(z50.imag, 6)) * length


@pytest.mark.parametrize("variant", ["current source", "no coupling", "source on the fault bus"])
def test_pq_ph1b_stays_silent_where_ph1_cannot_act(variant):
    """No Thevenin source, no coupling, or a Thevenin source on the fault bus
    (its loop current *is* E/Z_src): nothing to warn about."""
    spec = _thevenin_chain(1 + 3j, explicit_phase=False)
    if variant == "current source":
        spec["sources"] = {"q": dict(kind="current", bus="S", I=at50(1000.0))}
    elif variant == "no coupling":
        spec["branches"] = {k: dict(v, zm="0") for k, v in spec["branches"].items()}
    else:
        spec["sources"] = {"vs": dict(kind="voltage", bus="F", E=at50(11547.0), Zsrc=at50(1 + 3j)),
                           "q": dict(kind="current", bus="S", I=at50(1000.0))}
    result = solve(build(spec, "ph1b_silent"))
    assert "THEVENIN_COUPLING" not in [d.code for d in result.diagnostics]


# ---------------------------------------------------------------------------
# PQ-PH6 -- a missing scaling means full contribution (decision F7)
# ---------------------------------------------------------------------------

from groundinsight.diagnostics import InputWarning  # noqa: E402


def _dc_chain() -> dict:
    return dict(
        freqs=[0.0, 50.0],
        buses={"S": ("0.3", 100.0), "F": ("2.0", 100.0)},
        branches={"L": dict(a="S", b="F", l=2.0, zs="(0.29+0.625*j*f/50)*l",
                            zm="(0.049+0.625*j*f/50)*l")},
        sources={"s": dict(kind="current", bus="S", I={0.0: 100.0, 50.0: 1000.0})},
        faults={"F_missing": ("F", {50.0: 1.0}),
                "F_full": ("F", {0.0: 1.0, 50.0: 1.0}),
                "F_zero": ("F", {0.0: 0.0, 50.0: 1.0})},
    )


def test_pq_ph6_a_missing_scaling_key_means_full_contribution():
    """PQ-PH6: a fault without a 0 Hz key scales the DC bin with 1.0 -- the
    documentation used to say it "contributes nothing at DC". Second way:
    the reference solver with the scaling written out as 1.0. A 0.0 key
    excludes the bin."""
    net = build(_dc_chain(), "ph6")
    missing = solve(net, "F_missing")
    full = solve(net, "F_full")
    zero = solve(net, "F_zero")
    for f in (0.0, 50.0):
        assert package_vectors(missing, f)["u"] == package_vectors(full, f)["u"]
    rd = ref.reference_network(net, 0.0, "F_missing")
    assert rd["scaling"] == 1.0
    mapped = ref.to_package_frame(ref.solve_oneway(rd, thevenin_phase="norton"))
    assert ref.max_relative_deviation(package_vectors(missing, 0.0)["u"], mapped["u"]) <= TOL
    assert abs(package_vectors(missing, 0.0)["u"]["F"]) == pytest.approx(33.4722, rel=1e-5)
    assert package_vectors(zero, 0.0)["u"]["F"] == 0


def test_pq_ph6_an_incomplete_mapping_is_announced_once_per_run():
    net = build(_dc_chain(), "ph6_warn")
    with pytest.warns(InputWarning, match="0 Hz") as record:
        result = gi.run_fault(net, "F_missing")
    incomplete = [w.message for w in record if getattr(w.message, "code", None) == "SCALINGS_INCOMPLETE"]
    assert len(incomplete) == 1
    assert incomplete[0].elements == (("fault", "F_missing"),)
    assert [d.code for d in result.diagnostics].count("SCALINGS_INCOMPLETE") == 1
    with warnings.catch_warnings():
        warnings.simplefilter("error", InputWarning)
        gi.run_fault(net, "F_full")


# ---------------------------------------------------------------------------
# PH9 -- a source without phase path still feeds the earthing system
# ---------------------------------------------------------------------------


def test_ph9_a_source_without_phase_path_is_announced_with_what_it_still_does():
    """A source the earthing network connects to the fault while the phase
    conductor between them is open (declared ``"nan"``) induces no coupling
    -- but its current is still injected into the earthing system, as if it
    returned entirely through soil and shields. That is kept (conservative)
    and said once per source and run as a SOURCE_WITHOUT_PHASE_PATH
    ModelAssumptionWarning. Without coupling the reduction factor is set by
    the galvanic paths alone: the current into an ideal fault electrode
    against what returns through the shields to the source station. Second way: the reference solver, which drops
    the open phase conductor the same way and shorts the fault bus."""
    spec = dict(
        freqs=[50.0, 150.0],
        buses={"S": ("0.3", 100.0), "A": ("2.0", 100.0), "F": ("1.5", 100.0)},
        branches={"L1": br("S", "A", 1.2, CAB), "L2": br("A", "F", 0.8, CAB, zp="nan")},
        sources={"src": dict(kind="current", bus="S", I={50.0: 1000.0, 150.0: 100.0})},
        faults={"F1": ("F", {50.0: 1.0, 150.0: 1.0})},
    )
    net = build(spec, "ph9")
    with pytest.warns(ModelAssumptionWarning, match="still injected") as record:
        result = gi.run_fault(net, "F1")
    notes = [w.message for w in record if getattr(w.message, "code", None) == "SOURCE_WITHOUT_PHASE_PATH"]
    assert len(notes) == 1
    assert ("source", "src") in notes[0].elements
    assert "50 Hz" in str(notes[0]) and "150 Hz" in str(notes[0])
    for f in spec["freqs"]:
        rd = ref.reference_network(net, f, "F1")
        r_ref = ref.reduction_factor_short_circuit(rd, thevenin_phase="norton")
        assert result.reduction_factor.value[f] == pytest.approx(r_ref, rel=1e-12)
        mapped = ref.to_package_frame(ref.solve_oneway(rd, thevenin_phase="norton"))
        assert ref.max_relative_deviation(package_vectors(result, f)["u"], mapped["u"]) <= TOL


# ---------------------------------------------------------------------------
# PH13 -- the driving point is monotone only for an in-phase electrode
# ---------------------------------------------------------------------------


def test_ph13_the_module_documentation_states_the_condition():
    """The bus_response module documentation used to say that the driving
    point runs monotonically from Z_net to zero for every electrode."""
    from groundinsight.analysis import response

    doc = " ".join(response.__doc__.split())
    assert "runs monotonically from ``Z_net`` down to zero" not in doc
    assert "if and only if" in doc and "A resistive electrode" in doc
    assert "first *raises* ``|Z_dp|`` above ``|Z_net|``" in doc


def test_ph13_the_driving_point_is_monotone_only_for_a_resistive_electrode():
    """|Z_dp(Y_B)| = 1/|Y_B + 1/Z_net| falls monotonically for a resistive
    electrode (real Y_B >= 0), but a reactive one first raises it above
    |Z_net| -- the worst_passive case. Checked on bus_response against the
    closed form 1/(Y_B + 1/Z_net) computed here."""
    net = build(STRUCTURAL_CASES["chain"], "ph13")
    solve(net)
    response = gi.bus_response(net, fault="F1", bus="F")
    z_net = response.z_network[50.0]
    resistive = [response.driving_point(1.0 / g, 50.0) for g in (1e-3, 0.1, 0.5, 1, 2, 5, 20, 100)]
    magnitudes = [abs(z) for z in resistive]
    assert all(b < a for a, b in pairwise(magnitudes))
    for g, z in zip((1e-3, 0.1, 0.5, 1, 2, 5, 20, 100), resistive, strict=True):
        assert abs(z - 1.0 / (g + 1.0 / z_net)) <= 1e-12 * abs(z)
    y_reactive = complex(0.0, -(1.0 / z_net).imag)
    z_reactive = response.driving_point(1.0 / y_reactive, 50.0)
    assert abs(z_reactive) > abs(z_net)
    assert abs(z_reactive) == pytest.approx(1.0 / (1.0 / z_net).real, rel=1e-12)


def test_ph13_monotone_if_and_only_if_the_electrode_is_within_90_degrees_of_the_network():
    """Along Y_B = t e^{j phi}: |Z_dp| falls for every t exactly when
    cos(phi - arg(1/Z_net)) >= 0, otherwise it first rises. The bound
    1/Re(1/Z_net) = |Z_net|/cos(arg Z_net) is 57 % above |Z_net| at the far
    end of the cable chain (arg Z_net = 50 deg) and 0.08 % on a nearly
    resistive site (arg Z_net = 2.2 deg). Second way for the bound: a real
    solve with that reactive electrode installed, read by the reference
    solver's driving point and by ResultReductionFactor.z_earthing."""
    net = build(STRUCTURAL_CASES["chain"], "ph13_ray")
    solve(net)
    response = gi.bus_response(net, fault="F1", bus="F")
    z_net = response.z_network[50.0]
    y_net = 1.0 / z_net
    for phi_deg in range(-90, 91, 15):
        direction = np.exp(1j * np.radians(phi_deg))
        ts = np.geomspace(1e-4, 1e4, 400)
        magnitudes = [abs(response.driving_point(1.0 / (t * direction), 50.0)) for t in ts]
        falls_everywhere = all(b < a for a, b in pairwise(magnitudes))
        assert falls_everywhere == (np.cos(np.radians(phi_deg) - np.angle(y_net)) >= 0.0), phi_deg
    assert np.degrees(np.angle(z_net)) == pytest.approx(50.33, abs=0.01)
    bound = 1.0 / y_net.real
    assert bound / abs(z_net) == pytest.approx(1.0 / np.cos(np.angle(z_net)), rel=1e-12)
    assert bound / abs(z_net) == pytest.approx(1.5665, abs=1e-4)

    z_b = 1.0 / complex(0.0, -y_net.imag)
    spec = dict(STRUCTURAL_CASES["chain"])
    spec["buses"] = dict(spec["buses"], F=(f"({z_b.real!r})+({z_b.imag!r})*j", 100.0))
    installed = build(spec, "ph13_installed")
    result = solve(installed)
    oracle = ref.driving_point_impedance(ref.reference_network(installed, 50.0, "F1"), "F")
    assert abs(oracle) == pytest.approx(bound, rel=1e-12)
    assert complex(result.reduction_factor.z_earthing[50.0]) == pytest.approx(oracle, rel=1e-12)

    resistive_site = dict(
        freqs=[50.0],
        buses={n: ("10", 100.0) for n in ("S", "A", "F", "R1")},
        branches={n: br(a, b, 1.0, dict(zs="(0.1+0.2*j)*l", zm="(0.05+0.1*j)*l"))
                  for n, a, b in (("SA", "S", "A"), ("AF", "A", "F"), ("FR1", "F", "R1"))},
        sources={"src": dict(kind="current", bus="S", I=at50(1000.0))},
        faults={"F1": ("F", {50.0: 1.0})},
    )
    site = build(resistive_site, "ph13_site")
    solve(site)
    z_site = gi.bus_response(site, fault="F1", bus="F").z_network[50.0]
    assert np.degrees(np.angle(z_site)) == pytest.approx(2.23, abs=0.01)
    assert (1.0 / (1.0 / z_site).real) / abs(z_site) == pytest.approx(1.00076, abs=1e-5)
