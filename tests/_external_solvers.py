# tests/_external_solvers.py
"""
ngspice, OpenDSS and pandapower as test oracles for the stationary solver.

Why two programs next to the reference solver
---------------------------------------------
``tests/_reference_mna.py`` is a second formulation of the model, but it was
written in this repository from this repository's description: a
misunderstanding that sits in both would not show. ngspice (circuit
simulation) and OpenDSS (distribution networks) were written by others for
other purposes and know nothing about earthing. They get the network in their
own terms -- coupled coils and controlled sources, lines with an impedance
matrix and reactors to ground -- and return node voltages and element currents.

What goes in and what comes out
-------------------------------
:func:`solve_ngspice` and :func:`solve_opendss` read the plain data of
``_reference_mna.package_model`` (one frequency, ``zpp`` filled for every
branch) and return ``u``, ``I_s``, ``I_p`` and ``I_F`` in the physical sign
frame of ``_reference_mna.solve_coupled``. The impedances are those of the
package, so the two programs check the equations and their solution, not the
formulas behind the impedances. The coupling between branches in one trench
is the exception: it comes from ``_reference_mna.trench_mutuals``, which reads
the place of the branches itself. :func:`ngspice_transient` integrates the
same circuit in time.

:func:`solve_three_phase` drops the shared model as well. It writes a medium
voltage network conductor by conductor for OpenDSS -- three phase conductors
and three screens per cable with the capacitance spread along the cable, a
three-phase infeed, coil and resistor as elements between the neutral and the
earthing of the substation -- from the data-sheet rows of the library. What
``groundinsight`` states about the sum of the three phase currents then has
to come out of the full network.

:func:`pandapower_impedances` returns the earthing impedances as the short-
circuit impedances of a third program: electrodes are its external grids,
shields its lines.

ngspice and OpenDSS are optional, see :func:`installed`; pandapower belongs to
the dev group.
"""

from __future__ import annotations

import cmath
import importlib.util
import itertools
import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple, Union

import numpy as np

from groundinsight.library import MvCableData, OverheadLineData, cables, overhead_line_type
from groundinsight.library.earth_return import earth_value
from tests import _reference_mna as ref

#: Frequency at which a 0 Hz network is solved. It has resistances only, so
#: its solution does not depend on the frequency, and neither program has to
#: divide a reactance by ``2 pi 0``.
CARRIER_HZ = 50.0

#: Soil of the three-phase network, Ohm*m (the default of ``create_branch``).
RHO = 100.0


def installed(program: str) -> bool:
    """
    Whether a program of :data:`SOLVERS` can be used here.

    Parameters
    ----------
    program : {"ngspice", "OpenDSS"}
        ngspice is an executable on ``PATH``, OpenDSS the Python package
        OpenDSSDirect.py.

    Returns
    -------
    bool
        ``True`` if it is there.
    """
    if program == "ngspice":
        return shutil.which("ngspice") is not None
    return importlib.util.find_spec("opendssdirect") is not None


def _live_parts(net: dict) -> Tuple[List[str], Dict[str, dict], List[str], List[str], Dict[str, dict]]:
    """
    The parts of a reference network that become elements of a circuit.

    Inactive elements, open shields and open phase conductors are left out,
    and so are phase conductors and sources without a phase connection to the
    fault bus: they carry no current, and their floating nodes would make the
    matrix of a program singular.

    Parameters
    ----------
    net : dict
        Reference network with ``zpp``.

    Returns
    -------
    tuple
        Active buses, active branches by name, names of the branches with a
        phase conductor, names of those with a shield, sources by name.
    """
    buses = [name for name, bus in net["buses"].items() if bus.get("active", True)]
    branches = {
        name: d for name, d in net["branches"].items()
        if d.get("active", True) and d["a"] in buses and d["b"] in buses
    }
    phases = [name for name, d in branches.items() if not ref._isinf(d["zpp"])]
    fed = ref._components(
        buses, [(branches[name]["a"], branches[name]["b"]) for name in phases], net["fault_bus"]
    )
    phases = [name for name in phases if branches[name]["a"] in fed]
    shields = [
        name for name, d in branches.items()
        if d.get("gc", True) and d["zs"] is not None and not ref._isinf(d["zs"])
    ]
    sources = {name: d for name, d in net["sources"].items() if d["bus"] in fed}
    return buses, branches, phases, shields, sources


#: One conductor of a branch: ``("p", name)`` is its phase conductor, ``("s", name)`` its shield.
Conductor = Tuple[str, str]


def _bundles(net: dict) -> List[List[Conductor]]:
    """
    The conductors of a network, those that couple with each other together.

    Parameters
    ----------
    net : dict
        Reference network with ``zpp``.

    Returns
    -------
    list of list of tuple
        One list per branch, or per set of branches that share trenches.
    """
    _, branches, phases, shields, _ = _live_parts(net)
    left = [name for name in branches if name in phases or name in shields]
    bundles = []
    while left:
        pairs = [pair for pair in net.get("mutuals", {}) if pair[0] in left and pair[1] in left]
        together = ref._components(left, pairs, left[0])
        bundles.append([(kind, name) for name in left if name in together
                        for kind, present in (("p", phases), ("s", shields)) if name in present])
        left = [name for name in left if name not in together]
    return bundles


def _impedance(net: dict, one: Conductor, other: Conductor) -> complex:
    """
    Impedance of a conductor, or the mutual impedance of two, each with earth return.

    Parameters
    ----------
    net : dict
        Reference network with ``zpp``.
    one, other : tuple of str
        The conductors; the same one twice for its self impedance.

    Returns
    -------
    complex
        Ohm, for currents from ``a`` to ``b`` in both.
    """
    if one[1] != other[1]:
        mutuals = net.get("mutuals", {})
        return complex(mutuals.get((one[1], other[1]), mutuals.get((other[1], one[1]), 0)))
    d = net["branches"][one[1]]
    return complex(d["zm"] if one[0] != other[0] else d["zpp"] if one[0] == "p" else d["zs"])


# ---------------------------------------------------------------------------
# ngspice
# ---------------------------------------------------------------------------


def _number(value: float) -> str:
    """A float with all its digits, as both programs read it."""
    return f"{value:.17g}"


def _polar(value: complex) -> Tuple[str, str]:
    """Magnitude and angle in degrees of a phasor, as both programs read them."""
    return _number(abs(value)), _number(math.degrees(cmath.phase(value)))


def _series(name: str, start: str, end: str, z: complex, omega: float) -> List[str]:
    """
    Netlist lines of one impedance: R and L (or C) in series.

    Parameters
    ----------
    name : str
        Suffix of the element names.
    start, end : str
        The two nodes.
    z : complex
        Impedance in Ohm.
    omega : float
        Angular frequency in 1/s.

    Returns
    -------
    list of str
        One or two elements; a 0 V source for a zero impedance.
    """
    parts = [("R", z.real)] if z.real else []
    if z.imag > 0:
        parts.append(("L", z.imag / omega))
    elif z.imag < 0:
        parts.append(("C", -1.0 / (omega * z.imag)))
    if not parts:
        return [f"V{name} {start} {end} 0"]
    nodes = [start] + [f"{name}_{k}" for k in range(1, len(parts))] + [end]
    return [f"{kind}{name} {nodes[k]} {nodes[k + 1]} {_number(value)}" for k, (kind, value) in enumerate(parts)]


def _coupled_loops(
    loops: Mapping[str, Tuple[str, str, complex]], mutual: Mapping[Tuple[str, str], complex], omega: float,
) -> List[str]:
    """
    Netlist lines of conductors with earth return and of the coupling between them.

    A conductor is an ammeter ``V<tag>``, a resistor and an inductor in
    series. The mutual reactance of two is the coupling ``K`` of their
    inductors, their mutual resistance (the common earth return) a pair of
    current-controlled voltage sources ``H``, one in either conductor.

    Parameters
    ----------
    loops : mapping of str to tuple
        ``(start node, end node, impedance)`` per tag.
    mutual : mapping of tuple to complex
        ``{(tag, tag): impedance}`` for currents from start to end in both.
    omega : float
        Angular frequency in 1/s.

    Returns
    -------
    list of str
        The elements.
    """
    lines, controlled = [], {tag: [] for tag in loops}
    for (one, other), z in mutual.items():
        controlled[one].append((other, z.real))
        controlled[other].append((one, z.real))
        if z.imag:
            factor = z.imag / math.sqrt(loops[one][2].imag * loops[other][2].imag)
            lines.append(f"K{one}{other} Lz{one} Lz{other} {_number(factor)}")
    for tag, (start, end, z) in loops.items():
        nodes = [f"{tag}_h{k}" for k in range(len(controlled[tag]))] + [end]
        lines.append(f"V{tag} {start} {tag}_v 0")
        lines += _series(f"z{tag}", f"{tag}_v", nodes[0], z, omega)
        lines += [f"H{tag}_{k} {nodes[k]} {nodes[k + 1]} V{other} {_number(r)}"
                  for k, (other, r) in enumerate(controlled[tag])]
    return lines


def ngspice_netlist(net: dict, frequency: float) -> str:
    """
    The network as a SPICE netlist for one frequency.

    Bus number ``k`` has the earthing node ``e<k>`` and the phase node
    ``p<k>``; node ``0`` is remote earth.

    * An electrode is a resistor and an inductor from ``e<k>`` to ``0``.
    * Branch number ``k`` is two loops with earth return, the phase conductor
      ``p<k>`` and the shield ``s<k>``, see :func:`_coupled_loops`.
    * A current source draws its current from the earthing node of its bus and
      feeds the phase node there; a Thevenin source sits between the same nodes.
    * The fault is an ammeter ``Vf`` from the phase node to the earthing node
      of the fault bus.

    Parameters
    ----------
    net : dict
        Reference network with ``zpp`` at ``frequency``.
    frequency : float
        Frequency in Hz; 0 is solved at :data:`CARRIER_HZ`.

    Returns
    -------
    str
        The netlist, with the control lines of a batch run that writes every
        voltage and current to ``result.raw``.
    """
    solved_at = frequency or CARRIER_HZ
    omega = 2 * math.pi * solved_at
    buses, branches, _, _, sources = _live_parts(net)
    number = {bus: k for k, bus in enumerate(buses)}
    index = {name: k for k, name in enumerate(branches)}
    lines = [f"* earth fault at {net['fault_bus']}, {frequency:g} Hz"]
    for bus in buses:
        z = net["buses"][bus]["z"]
        if z is not None and not ref._isinf(z):
            lines += _series(f"e{number[bus]}", f"e{number[bus]}", "0", complex(z), omega)
    for bundle in _bundles(net):
        tags = {conductor: f"{conductor[0]}{index[conductor[1]]}" for conductor in bundle}
        rail = {"p": "p", "s": "e"}
        loops = {
            tag: (*(f"{rail[kind]}{number[branches[name][end]]}" for end in ("a", "b")),
                  _impedance(net, (kind, name), (kind, name)))
            for (kind, name), tag in tags.items()
        }
        pairs = ((one, other, _impedance(net, one, other)) for one, other in itertools.combinations(bundle, 2))
        lines += _coupled_loops(loops, {(tags[one], tags[other]): z for one, other, z in pairs if z}, omega)
    for k, d in enumerate(sources.values()):
        bus = number[d["bus"]]
        if d["kind"] == "current":
            magnitude, angle = _polar(net["scaling"] * complex(d["I"]))
            lines.append(f"Iq{k} e{bus} p{bus} DC 0 AC {magnitude} {angle}")
        else:
            magnitude, angle = _polar(net["scaling"] * complex(d["E"]))
            lines.append(f"Vq{k} q{k} e{bus} DC 0 AC {magnitude} {angle}")
            lines += _series(f"z{k}", f"q{k}", f"p{bus}", complex(d["Zsrc"]), omega)
    fault = number[net["fault_bus"]]
    lines.append(f"Vf p{fault} e{fault} 0")
    lines += [
        ".control", "set filetype=ascii", "set numdgt=16",
        f"ac lin 1 {_number(solved_at)} {_number(solved_at)}", "write result.raw all", "quit", ".endc", ".end",
    ]
    return "\n".join(lines) + "\n"


def run_ngspice(netlist: str) -> Tuple[Dict[str, np.ndarray], str]:
    """
    Run a netlist in batch mode.

    Parameters
    ----------
    netlist : str
        A netlist with its own control lines.

    Returns
    -------
    tuple of (dict of str to numpy.ndarray, str)
        The vectors of ``result.raw`` by name (``"e0"`` for a node voltage,
        ``"i(vf)"`` for a current), one value per frequency or instant, and
        the printed output. No vectors if the netlist writes no such file.
    """
    with tempfile.TemporaryDirectory() as folder:
        circuit, raw = Path(folder) / "circuit.cir", Path(folder) / "result.raw"
        circuit.write_text(netlist, encoding="utf-8")
        # -n: without the settings of a .spiceinit in the home directory
        run = subprocess.run(
            [shutil.which("ngspice") or "ngspice", "-n", "-b", circuit.name],
            cwd=folder, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )
        output = run.stdout + run.stderr
        if not raw.exists():
            return {}, output
        header, values = raw.read_text(encoding="utf-8").split("Values:\n", 1)
    names = re.findall(r"^\s*\d+\s+(\S+)\s+\S+", header.split("\nVariables:", 1)[1], re.M)
    # a point is its number and one entry per vector: a real number, or "real,imaginary"
    table = np.array(
        [complex(*map(float, entry.split(","))) for entry in values.split()]
    ).reshape(-1, len(names) + 1)[:, 1:]
    if "complex" not in header:
        table = table.real
    return {re.sub(r"^v\((.+)\)$", r"\1", name.lower()): table[:, k] for k, name in enumerate(names)}, output


def solve_ngspice(net: dict, frequency: float) -> dict:
    """
    Solve a reference network with ngspice.

    Parameters
    ----------
    net : dict
        Reference network with ``zpp`` at ``frequency``.
    frequency : float
        Frequency in Hz.

    Returns
    -------
    dict
        Physical frame: ``u`` per bus, ``I_s`` and ``I_p`` per branch (from
        ``a`` to ``b``) and the fault current ``I_F``.
    """
    vectors, output = run_ngspice(ngspice_netlist(net, frequency))
    if not vectors:
        raise RuntimeError(f"ngspice returned no result:\n{output[-2000:]}")
    vectors = {name: complex(value[0]) for name, value in vectors.items()}
    buses, branches, phases, shields, _ = _live_parts(net)
    index = {name: k for k, name in enumerate(branches)}
    return {
        "u": {bus: vectors[f"e{k}"] for k, bus in enumerate(buses)},
        "I_s": {n: vectors[f"i(vs{index[n]})"] if n in shields else 0j for n in net["branches"]},
        "I_p": {n: vectors[f"i(vp{index[n]})"] if n in phases else 0j for n in net["branches"]},
        "I_F": vectors["i(vf)"],
    }


def ngspice_transient(
    electrodes: Dict[str, float], sections: Sequence[Tuple[str, str, Dict[str, complex]]],
    infeed: str, fault: str, wave: str, t_end: float, dt: float, source_impedance: Optional[complex] = None,
) -> Tuple[np.ndarray, Dict[str, np.ndarray]]:
    """
    An earth fault in the time domain, integrated by ngspice.

    The circuit is that of :func:`ngspice_netlist` with inductors that hold
    for every frequency, starting from rest.

    Parameters
    ----------
    electrodes : dict of str to float
        Stations with the resistance of their electrode in Ohm.
    sections : sequence of tuple
        ``(from, to, impedances)`` with the 50 Hz impedances of the section in
        Ohm: ``"pp"`` of the phase conductor, and with a shield ``"ss"`` and
        the coupling ``"ps"``.
    infeed, fault : str
        Station of the source and the faulted station.
    wave : str
        Current of the source in A, or its EMF in V where it has an
        impedance: a SPICE expression in ``time``.
    t_end, dt : float
        End of the calculation and largest output step in s.
    source_impedance : complex, optional
        Impedance of a voltage source at 50 Hz in Ohm; without it the source
        prescribes its current.

    Returns
    -------
    tuple of (numpy.ndarray, dict of str to numpy.ndarray)
        Instants in s, and the potential of every station in the physical frame.
    """
    omega = 2 * math.pi * 50.0
    number = {station: k for k, station in enumerate(electrodes)}
    lines = ["* earth fault in the time domain"]
    lines += [f"Re{number[station]} e{number[station]} 0 {_number(r)}" for station, r in electrodes.items()]
    for k, (start, end, z) in enumerate(sections):
        a, b = number[start], number[end]
        loops, mutual = {f"p{k}": (f"p{a}", f"p{b}", z["pp"])}, {}
        if "ss" in z:
            loops[f"s{k}"] = (f"e{a}", f"e{b}", z["ss"])
            mutual[f"p{k}", f"s{k}"] = z["ps"]
        lines += _coupled_loops(loops, mutual, omega)
    earthing, phase = f"e{number[infeed]}", f"p{number[infeed]}"
    if source_impedance is None:
        lines.append(f"Bq {earthing} {phase} I = {wave}")
    else:
        lines += [f"Bq q {earthing} V = {wave}", *_series("q", "q", phase, source_impedance, omega)]
    lines += [
        f"Vf p{number[fault]} e{number[fault]} 0",
        ".options reltol=1e-7 abstol=1e-9 vntol=1e-9 method=trap",
        ".control", "set filetype=ascii", "set numdgt=12",
        f"tran {_number(dt)} {_number(t_end)} 0 {_number(dt / 2)} uic",
        "write result.raw " + " ".join(f"v(e{k})" for k in number.values()), "quit", ".endc", ".end",
    ]
    vectors, output = run_ngspice("\n".join(lines) + "\n")
    if not vectors:
        raise RuntimeError(f"ngspice returned no result:\n{output[-2000:]}")
    return vectors["time"], {station: vectors[f"e{k}"] for station, k in number.items()}


# ---------------------------------------------------------------------------
# OpenDSS
# ---------------------------------------------------------------------------


def run_opendss(commands: Sequence[str]) -> Dict[str, complex]:
    """
    Execute OpenDSS commands, the last of which solves the circuit.

    Parameters
    ----------
    commands : sequence of str
        The lines of a script.

    Returns
    -------
    dict of str to complex
        Node voltages by name, ``"b0.1"`` for node 1 of bus ``b0``.
    """
    import opendssdirect as dss

    for command in commands:
        dss.Text.Command(command)
    if not dss.Solution.Converged():
        raise RuntimeError("OpenDSS did not converge")
    voltages = dss.Circuit.YNodeVArray()
    return {
        node.lower(): complex(voltages[2 * k], voltages[2 * k + 1])
        for k, node in enumerate(dss.Circuit.YNodeOrder())
    }


def _solve_elements(elements: Sequence[str], frequency: float) -> Dict[str, complex]:
    """
    Node voltages of a circuit of the given elements.

    The circuit OpenDSS insists on starts with a source of its own; it sits on
    a bus ``ref`` that nothing else touches, at 1e-9 of its voltage. Every
    element carries ``frequency`` as its base frequency, so a reactance is
    used as it is written.

    Parameters
    ----------
    elements : sequence of str
        One command per element.
    frequency : float
        Frequency in Hz.

    Returns
    -------
    dict of str to complex
        As :func:`run_opendss`.
    """
    return run_opendss([
        "Clear", f"Set DefaultBaseFrequency={_number(frequency)}",
        "New Circuit.earthing bus1=ref basekv=1 pu=1e-9 phases=1", *elements,
        "Set mode=snapshot", "Set controlmode=off", "Set tolerance=1e-12", "Set maxiterations=500", "Solve",
    ])


def currents_into(element: str) -> List[complex]:
    """
    The currents into the terminals of an element of the solved OpenDSS circuit.

    Parameters
    ----------
    element : str
        Class and name, ``"Line.l0"``.

    Returns
    -------
    list of complex
        One current per conductor, terminal after terminal.
    """
    import opendssdirect as dss

    dss.Circuit.SetActiveElement(element)
    parts = dss.CktElement.Currents()
    return [complex(parts[2 * k], parts[2 * k + 1]) for k in range(len(parts) // 2)]


def _triangle(matrix: Sequence[Sequence[float]]) -> str:
    """A symmetric matrix as OpenDSS reads it: the rows of the lower triangle."""
    return "(" + " | ".join(" ".join(_number(v) for v in row[: k + 1]) for k, row in enumerate(matrix)) + ")"


def _line(name: str, terminals: str, z: Sequence[Sequence[complex]], c: Sequence[Sequence[float]],
          km: float, frequency: float) -> str:
    """An OpenDSS line from its series impedance (Ohm/km) and capacitance (nF/km) matrices."""
    return (
        f"New Line.{name} phases={len(z)} {terminals} "
        f"rmatrix={_triangle([[v.real for v in row] for row in z])} "
        f"xmatrix={_triangle([[v.imag for v in row] for row in z])} "
        f"cmatrix={_triangle(c)} length={_number(km)} units=km basefreq={_number(frequency)}"
    )


def _node(net: dict, buses: Sequence[str], kind: str, bus: str) -> int:
    """The OpenDSS node of the phase conductor (``"p"``) or of the earthing (``"s"``) at a bus."""
    return 2 * buses.index(bus) + (1 if kind == "p" and bus != net["fault_bus"] else 2)


def opendss_commands(net: dict, frequency: float) -> List[str]:
    """
    The network as OpenDSS elements for one frequency.

    The conductors of one ``Line`` couple, but they all begin at one OpenDSS bus
    and end at one. So the whole network lies on a single bus ``n``: bus number
    ``k`` of the network is its nodes ``2k + 1`` (phase conductor) and
    ``2k + 2`` (earthing), see :func:`_node`; node 0 is remote earth. At the
    fault bus the phase conductor sits on the earthing node: that is the fault.

    * An electrode is a ``Reactor`` from the earthing node to node 0.
    * A branch is a ``Line`` with its phase conductor and its shield, given by
      the impedance matrix without capacitance; branches that share a trench
      are one ``Line`` together (:func:`_bundles`).
    * A current source is an ``Isource``, a Thevenin source a ``Vsource``, both
      from the earthing node to the phase node of their bus.

    Parameters
    ----------
    net : dict
        Reference network with ``zpp`` at ``frequency``.
    frequency : float
        Frequency in Hz (not 0).

    Returns
    -------
    list of str
        One command per element.
    """
    buses, branches, _, _, sources = _live_parts(net)
    base = f"basefreq={_number(frequency)}"
    commands = []
    for k, bus in enumerate(buses):
        z = net["buses"][bus]["z"]
        if z is not None and not ref._isinf(z):
            z = complex(z)
            commands.append(
                f"New Reactor.e{k} phases=1 bus1=n.{_node(net, buses, 's', bus)} bus2=n.0 "
                f"R={_number(z.real)} X={_number(z.imag)} {base}"
            )
    for k, bundle in enumerate(_bundles(net)):
        terminals = " ".join(
            f"bus{t}=n." + ".".join(str(_node(net, buses, kind, branches[name][end])) for kind, name in bundle)
            for t, end in enumerate(("a", "b"), start=1)
        )
        z = [[_impedance(net, one, other) for other in bundle] for one in bundle]
        commands.append(_line(f"l{k}", terminals, z, [[0.0] * len(bundle)] * len(bundle), 1.0, frequency))
    for k, d in enumerate(sources.values()):
        terminals = f"phases=1 bus1=n.{_node(net, buses, 'p', d['bus'])} bus2=n.{_node(net, buses, 's', d['bus'])}"
        if d["kind"] == "current":
            magnitude, angle = _polar(net["scaling"] * complex(d["I"]))
            commands.append(
                f"New Isource.q{k} {terminals} amps={magnitude} angle={angle} frequency={_number(frequency)} {base}"
            )
        else:
            magnitude, angle = _polar(net["scaling"] * complex(d["E"]) / 1000.0)
            z = complex(d["Zsrc"])
            impedance = f"({_number(z.real)}, {_number(z.imag)})"
            commands.append(
                f"New Vsource.q{k} {terminals} basekv={magnitude} pu=1 angle={angle} "
                f"frequency={_number(frequency)} {base} Z1={impedance} Z0={impedance}"
            )
    return commands


def solve_opendss(net: dict, frequency: float) -> dict:
    """
    Solve a reference network with OpenDSS.

    Parameters
    ----------
    net : dict
        Reference network with ``zpp`` at ``frequency``.
    frequency : float
        Frequency in Hz; 0 is solved at :data:`CARRIER_HZ`.

    Returns
    -------
    dict
        As :func:`solve_ngspice`.
    """
    solved_at = frequency or CARRIER_HZ
    voltages = _solve_elements(opendss_commands(net, solved_at), solved_at)
    buses, branches, _, _, sources = _live_parts(net)
    currents = {kind: dict.fromkeys(net["branches"], 0j) for kind in ("p", "s")}
    for k, bundle in enumerate(_bundles(net)):
        # the currents into the first terminal, those into the second one follow them
        for (kind, name), current in zip(bundle, currents_into(f"Line.l{k}"), strict=False):
            currents[kind][name] = current
    fault_bus, i_f = net["fault_bus"], 0j
    for name, d in branches.items():
        i_f += currents["p"][name] * ((d["b"] == fault_bus) - (d["a"] == fault_bus))
    for d in sources.values():  # a source on the fault bus feeds the fault directly
        if d["bus"] == fault_bus:
            own = complex(d["I"]) if d["kind"] == "current" else complex(d["E"]) / complex(d["Zsrc"])
            i_f += net["scaling"] * own
    return {
        "u": {bus: voltages.get(f"n.{_node(net, buses, 's', bus)}", 0j) for bus in buses},
        "I_s": currents["s"], "I_p": currents["p"], "I_F": i_f,
    }


SOLVERS = {"ngspice": solve_ngspice, "OpenDSS": solve_opendss}


def measured_earthing_impedance(net: dict, frequency: float, program: str) -> complex:
    """
    The earthing impedance of the fault bus, measured in a program.

    The arrangement of a measurement at the station: 1 A from a remote
    auxiliary electrode through a lead that couples to nothing into the
    earthing of the fault bus, the phase conductors of the network open.

    Parameters
    ----------
    net : dict
        Reference network with ``zpp`` at ``frequency``.
    frequency : float
        Frequency in Hz.
    program : {"ngspice", "OpenDSS"}
        The program that solves it.

    Returns
    -------
    complex
        Potential of the fault bus per ampere, Ohm.
    """
    branches = {name: dict(d, zpp=ref.INF) for name, d in net["branches"].items()}
    branches["lead"] = dict(a="auxiliary", b=net["fault_bus"], zs=None, zm=0j, zpp=0.5 + 0j, gc=False, active=True)
    arrangement = dict(
        net, branches=branches, scaling=1.0,
        buses=dict(net["buses"], auxiliary={"z": 20.0 + 0j, "active": True}),
        sources={"test current": {"bus": "auxiliary", "kind": "current", "I": 1.0 + 0j}},
    )
    return SOLVERS[program](arrangement, frequency)["u"][net["fault_bus"]]


# ---------------------------------------------------------------------------
# pandapower
# ---------------------------------------------------------------------------


def pandapower_impedances(net: dict, frequency: float) -> Dict[str, complex]:
    """
    The earthing impedance of every bus as a short-circuit impedance of pandapower.

    An IEC 60909 calculation looks from a bus into a network of impedances
    behind which all infeeds are shorted; the earthing impedance looks from a
    bus into a network of shields that ends at remote earth through the
    electrodes. So an electrode is an external grid of impedance ``Z_B`` (given
    by its short-circuit power ``c U_n**2 / |Z_B|`` and its R/X), a shield is a
    line, and the short-circuit impedance of the maximum case is ``Z_E``.

    Parameters
    ----------
    net : dict
        Reference network.
    frequency : float
        Frequency in Hz.

    Returns
    -------
    dict of str to complex
        Impedance per active bus in Ohm, ``nan`` where no electrode is reached.
    """
    import pandapower as pp
    from pandapower import shortcircuit

    kv, c_max = 20.0, 1.1
    grid = pp.create_empty_network(f_hz=frequency or CARRIER_HZ)
    buses, branches, _, shields, _ = _live_parts(net)
    index = {bus: pp.create_bus(grid, vn_kv=kv) for bus in buses}
    for bus in buses:
        z = net["buses"][bus]["z"]
        if z is not None and not ref._isinf(z):
            z = complex(z)
            pp.create_ext_grid(grid, index[bus], s_sc_max_mva=c_max * kv**2 / abs(z),
                               rx_max=z.real / z.imag if z.imag else 1e15)
    for name in shields:
        d, zs = branches[name], complex(branches[name]["zs"])
        pp.create_line_from_parameters(grid, index[d["a"]], index[d["b"]], length_km=1.0,
                                       r_ohm_per_km=zs.real, x_ohm_per_km=zs.imag, c_nf_per_km=0.0, max_i_ka=1.0)
    shortcircuit.calc_sc(grid, case="max", ip=False, ith=False, branch_results=False)
    found = grid.res_bus_sc
    return {bus: complex(found.rk_ohm[k], found.xk_ohm[k]) for bus, k in index.items()}


# ---------------------------------------------------------------------------
# the full three-phase network
# ---------------------------------------------------------------------------


def _cable_matrices(row: MvCableData, frequency: float) -> Tuple[List[List[complex]], List[List[float]]]:
    """
    Impedances (Ohm/km) and capacitances (nF/km) of three single-core cables in trefoil.

    Conductors 1 to 3 are the cores, 4 to 6 their screens, each a loop with
    earth return; every core has a capacitance to its own screen only.
    """
    screen = (row.diameter_over_insulation_mm / 2 + cables.SEMICON_MM + cables.BEDDING_MM
              + cables.SCREEN_WIRE_MM / 2) * 1e-3
    core = (row.diameter_over_insulation_mm / 2 - row.insulation_thickness_mm - cables.SEMICON_MM) * 1e-3
    apart = earth_value(row.outer_diameter_mm * 1e-3, RHO, frequency)
    own = earth_value(screen, RHO, frequency)
    z = [[apart] * 6 for _ in range(6)]
    c = [[0.0] * 6 for _ in range(6)]
    for k in range(3):
        z[k][k] = row.conductor_resistance + earth_value(math.exp(-0.25) * core, RHO, frequency)
        z[k + 3][k + 3] = row.screen_resistance + own
        z[k][k + 3] = z[k + 3][k] = own
        c[k][k] = c[k + 3][k + 3] = row.capacitance_nf_per_km
        c[k][k + 3] = c[k + 3][k] = -row.capacitance_nf_per_km
    return z, c


def _overhead_matrices(row: OverheadLineData, frequency: float) -> Tuple[List[List[complex]], List[List[float]]]:
    """Impedances (Ohm/km) and capacitances to earth (nF/km) of a line without earth wire."""
    apart = earth_value(row.geometry.phase_distance_m, RHO, frequency)
    radius = math.exp(-0.25) * row.conductor.diameter_mm / 2 * 1e-3
    own = row.conductor.conductor_resistance + earth_value(radius, RHO, frequency)
    to_earth = overhead_line_type(row).c_earth_nf_per_km
    z = [[own if i == k else apart for i in range(3)] for k in range(3)]
    c = [[to_earth if i == k else 0.0 for i in range(3)] for k in range(3)]
    return z, c


def solve_three_phase(
    electrodes: Dict[str, complex],
    sections: Sequence[Tuple[str, str, float, Union[MvCableData, OverheadLineData]]],
    fault: str,
    *,
    neutral: Optional[Dict[str, float]] = None,
    voltage: float = 20e3,
    frequency: float = 50.0,
    pieces: int = 10,
    capacitance: bool = True,
    healthy_loops: bool = True,
    second_fault: Optional[str] = None,
    infeed_impedance: complex = 0.001 + 0.01j,
) -> dict:
    """
    An earth fault in the full three-phase network, solved by OpenDSS.

    Nothing about the earth fault is prescribed: the infeed is a balanced
    three-phase voltage at the first station, the charging currents flow
    through capacitances along the lines, coil and resistor are elements
    between the neutral and the earthing of that station, and the fault joins
    conductor 1 to the earthing of the faulted station. A second fault, of
    conductor 2 at another station, makes it a cross-country fault.

    Parameters
    ----------
    electrodes : dict of str to complex
        Stations with the impedance of their electrode in Ohm; the first is
        the infeed.
    sections : sequence of tuple
        ``(from, to, km, row)`` with a cable or overhead line row of the library.
    fault : str
        The faulted station.
    neutral : dict, optional
        ``"R"`` and ``"X"`` in Ohm of the elements between the neutral and the
        earthing of the infeed, in parallel; ``None`` for an isolated neutral.
    voltage : float
        Line-to-line voltage in V.
    frequency : float
        Frequency in Hz.
    pieces : int
        Pieces a section is cut into, so that its capacitance is spread.
    capacitance : bool
        ``False`` leaves the capacitances of the sections out.
    healthy_loops : bool
        ``False`` leaves conductors 2 and 3 of the last section unconnected at
        its far end. If that section closes a ring, the healthy conductors
        then form no loop, and without capacitance they carry no current.
    second_fault : str, optional
        Station at which conductor 2 has an earth fault at the same time.
    infeed_impedance : complex
        Impedance of the infeed per phase in Ohm.

    Returns
    -------
    dict
        ``u`` per station and the fault current ``I_F`` in the physical frame,
        ``I_N``, the current from the neutral into its elements, and ``I``,
        per section the currents that its conductors carry away from ``from``:
        the three phase conductors, then the screens of a cable.
    """
    number = {station: k for k, station in enumerate(electrodes)}
    infeed = number[next(iter(electrodes))]
    base = f"basefreq={_number(frequency)}"
    behind = f"({_number(infeed_impedance.real)}, {_number(infeed_impedance.imag)})"
    commands = []
    for station, k in number.items():
        z = complex(electrodes[station])
        commands.append(
            f"New Reactor.e{k} phases=1 bus1=b{k}.4 bus2=b{k}.0 R={_number(z.real)} X={_number(z.imag)} {base}"
        )
    for k in range(3):  # the infeed behind the neutral, node 7
        commands.append(
            f"New Vsource.phase{k + 1} phases=1 bus1=b{infeed}.{k + 1} bus2=b{infeed}.7 "
            f"basekv={_number(voltage / math.sqrt(3) / 1000)} pu=1 angle={-120 * k} "
            f"frequency={_number(frequency)} {base} Z1={behind} Z0={behind}"
        )
    for kind, value in (neutral or {}).items():
        r, x = (value, 0.0) if kind == "R" else (0.0, value)
        commands.append(
            f"New Reactor.neutral{kind} phases=1 bus1=b{infeed}.7 bus2=b{infeed}.4 R={_number(r)} X={_number(x)} {base}"
        )
    for n, (a, b, km, row) in enumerate(sections):
        cable = isinstance(row, MvCableData)
        z, c = (_cable_matrices if cable else _overhead_matrices)(row, frequency)
        if not capacitance:
            c = [[0.0] * len(z) for _ in z]
        # at the stations the three screens are bonded to the earthing, node 4
        station, joint = (".1.2.3.4.4.4", ".1.2.3.4.5.6") if cable else (".1.2.3", ".1.2.3")
        last = station if healthy_loops or n < len(sections) - 1 else station.replace(".2.3", ".8.9")
        for k in range(pieces):
            start = f"b{number[a]}{station}" if k == 0 else f"j{n}_{k}{joint}"
            end = f"b{number[b]}{last}" if k == pieces - 1 else f"j{n}_{k + 1}{joint}"
            commands.append(_line(f"l{n}_{k}", f"bus1={start} bus2={end}", z, c, km / pieces, frequency))
    commands.append(f"New Fault.fault phases=1 bus1=b{number[fault]}.1 bus2=b{number[fault]}.4 r=1e-6")
    if second_fault is not None:
        station = number[second_fault]
        commands.append(f"New Fault.second phases=1 bus1=b{station}.2 bus2=b{station}.4 r=1e-6")
    voltages = _solve_elements(commands, frequency)
    return {
        "u": {station: voltages[f"b{k}.4"] for station, k in number.items()},
        "I_F": currents_into("Fault.fault")[0],
        "I_N": sum((currents_into(f"Reactor.neutral{kind}")[0] for kind in neutral or {}), 0j),
        "I": [currents_into(f"Line.l{n}_0")[: 6 if isinstance(row, MvCableData) else 3]
              for n, (_, _, _, row) in enumerate(sections)],
    }
