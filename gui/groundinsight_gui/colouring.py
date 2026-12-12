# groundinsight_gui/colouring.py
"""
Colouring of the network diagram: a colour per element and a legend.

The plan offers what an earthing engineer reads off it: the types, the
topology (earthing groups and supply areas), the earth potential rise and the
currents. Pure functions of DTOs -- the diagram, a fault result, the supply
areas -- so they are tested without a browser and contain no physics: a
numerical mode maps a number the result already carries (the RMS ``EPR_V``
and the electrode current ``I_bus_A`` of ``res_buses``, the shield current
``I_branch_A`` of ``res_branches`` -- the current in a branch's earthing
conductor or cable shield) onto a colour scale, a categorical mode maps a
property (type, supply area) onto a palette. The only derived quantity is the
*earthing group*: the connected parts of the graph of active branches with a
grounding conductor, which is topology read off the diagram DTO, not a
computation of the solver.

The categorical palette is Okabe and Ito's, distinguishable with the common
colour-vision deficiencies; the scale runs through five stops of viridis,
which is perceptually uniform and prints in greyscale.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .formatting import format_number

__all__ = ["MODES", "NEUTRAL", "RESULT_MODES", "Colouring", "LegendEntry", "colour", "mode_of"]

#: The colouring modes, in menu order: the types, the topology (earthing
#: groups, supply areas) and the results (EPR, currents).
MODES = ("type", "group", "supply_area", "epr", "currents")

#: Modes that need a fault result.
RESULT_MODES = ("epr", "currents")

#: Colour of an element a mode says nothing about.
NEUTRAL = "#9aa3ad"

#: Okabe-Ito, without the yellow that vanishes on white.
PALETTE = ("#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#000000", "#7f6a3a")

#: Five stops of viridis, low to high.
SCALE = ("#440154", "#3b528b", "#21918c", "#5ec962", "#fde725")


@dataclass(frozen=True)
class LegendEntry:
    """
    One line of a categorical legend.

    Attributes
    ----------
    colour : str
        CSS colour.
    label : str
        What it stands for; ``key`` is a text key of the GUI when ``True``.
    key : bool
        Whether ``label`` is translated by the GUI.
    """

    colour: str
    label: str
    key: bool = False


@dataclass
class Colouring:
    """
    Colours of nodes and edges, and their legend.

    Attributes
    ----------
    mode : str
        One of :data:`MODES`.
    nodes, edges : dict of str to str
        Element name to CSS colour.
    entries : list of LegendEntry
        A categorical legend; empty for a scale.
    scale : tuple, optional
        ``(minimum, maximum, unit)`` of a numerical mode; ``None`` when
        categorical or when there is no number to show.
    gradient : str
        CSS ``linear-gradient`` of the scale.
    node_values, edge_values : dict of str to float
        The number a numerical mode coloured each element by (elements
        without one are left out); empty for a categorical mode. The plan
        writes it beside the element.
    unit : str
        Unit of the values; empty without values.
    node_quantity, edge_quantity : str
        Text key of the quantity written at the nodes and at the edges
        (``"value_epr"``, ``"value_i_bus"``, ``"value_i_branch"``); empty
        where the mode writes no number.
    """

    mode: str
    nodes: Dict[str, str] = field(default_factory=dict)
    edges: Dict[str, str] = field(default_factory=dict)
    entries: List[LegendEntry] = field(default_factory=list)
    scale: Optional[Tuple[float, float, str]] = None
    node_values: Dict[str, float] = field(default_factory=dict)
    edge_values: Dict[str, float] = field(default_factory=dict)
    unit: str = ""
    node_quantity: str = ""
    edge_quantity: str = ""
    gradient: str = "linear-gradient(to right, " + ", ".join(SCALE) + ")"


def _hex(colour: str) -> Tuple[int, int, int]:
    """``#rrggbb`` as integers."""
    return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]


def scale_colour(fraction: float) -> str:
    """
    The colour of a position on the scale.

    Parameters
    ----------
    fraction : float
        0 (low) to 1 (high); clipped.

    Returns
    -------
    str
        ``#rrggbb``, linear between the two neighbouring stops.

    Examples
    --------
    >>> scale_colour(0.0), scale_colour(1.0)
    ('#440154', '#fde725')
    """
    t = min(max(fraction, 0.0), 1.0) * (len(SCALE) - 1)
    i = min(int(t), len(SCALE) - 2)
    w = t - i
    a, b = _hex(SCALE[i]), _hex(SCALE[i + 1])
    return "#" + "".join(f"{round(x + w * (y - x)):02x}" for x, y in zip(a, b, strict=True))


def _categorical(values: Dict[Any, Any], *, label=str) -> Tuple[Dict[Any, str], List[LegendEntry]]:
    """
    Colours for categories, in order of first appearance.

    Parameters
    ----------
    values : dict
        Element (a name, or a ``(kind, name)`` pair) to category; ``None``
        is neutral.
    label : callable
        Category to its legend text.

    Returns
    -------
    colours : dict
        Element to colour.
    entries : list of LegendEntry
        One per category.
    """
    order: List[Any] = []
    for value in values.values():
        if value is not None and value not in order:
            order.append(value)
    palette = {value: PALETTE[i % len(PALETTE)] for i, value in enumerate(order)}
    colours = {name: palette.get(value, NEUTRAL) for name, value in values.items()}
    return colours, [LegendEntry(palette[value], label(value)) for value in order]


def _numerical(values: Dict[str, Optional[float]], unit: str) -> Tuple[Dict[str, str], Optional[Tuple[float, float, str]]]:
    """
    Colours on the scale between the smallest and the largest value.

    Parameters
    ----------
    values : dict of str to float or None
        Element name to value; ``None`` is neutral.
    unit : str
        Unit of the values.

    Returns
    -------
    colours : dict of str to str
        Element name to colour; all at the middle when the values are equal.
    scale : tuple or None
        ``(minimum, maximum, unit)``; ``None`` without values.
    """
    present = [v for v in values.values() if v is not None]
    if not present:
        return {name: NEUTRAL for name in values}, None
    low, high = min(present), max(present)
    span = high - low
    colours = {
        name: NEUTRAL if v is None else scale_colour((v - low) / span if span > 0 else 0.5)
        for name, v in values.items()
    }
    return colours, (low, high, unit)


def _of_kind(values: Dict[Any, Any], kind: str) -> Dict[str, Any]:
    """The elements of one kind (``"bus"``, ``"branch"``) of a table keyed by ``(kind, name)``."""
    return {name: value for (which, name), value in values.items() if which == kind}


def _present(values: Dict[str, Optional[float]]) -> Dict[str, float]:
    """The elements that have a value."""
    return {name: value for name, value in values.items() if value is not None}


def _groups(diagram: Any) -> Dict[str, Optional[int]]:
    """
    The earthing group of every bus: connected through active earth conductors.

    Parameters
    ----------
    diagram : DiagramDTO
        The diagram.

    Returns
    -------
    dict of str to int or None
        Bus name to the group's number (1, 2, ... in bus order); ``None`` for
        an inactive bus.
    """
    active = {node.name for node in diagram.nodes if node.active}
    parent = {name: name for name in active}

    def root(name: str) -> str:
        """
        The representative of a bus's group.

        Parameters
        ----------
        name : str
            The bus.

        Returns
        -------
        str
            The root of its union-find tree.
        """
        while parent[name] != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    for edge in diagram.edges:
        if edge.active and edge.grounding_conductor and edge.from_bus in active and edge.to_bus in active:
            parent[root(edge.from_bus)] = root(edge.to_bus)
    numbers: Dict[str, int] = {}
    groups: Dict[str, Optional[int]] = {}
    for node in diagram.nodes:
        if node.name not in active:
            groups[node.name] = None
            continue
        groups[node.name] = numbers.setdefault(root(node.name), len(numbers) + 1)
    return groups


def _rms(rows: Iterable[Dict[str, Any]], key: str, column: str) -> Dict[str, Optional[float]]:
    """
    The RMS row value of every element of a result table.

    Parameters
    ----------
    rows : iterable of dict
        Rows of ``res_buses`` / ``res_branches`` as a DTO carries them.
    key : str
        The name column (``bus_name``, ``branch_name``).
    column : str
        The value column.

    Returns
    -------
    dict of str to float or None
        Element name to the value of its RMS row.
    """
    return {row[key]: row.get(column) for row in rows if row.get("is_rms")}


def _colour_supply_areas(out: "Colouring", areas: List[Dict[str, Any]], language: str = "en") -> None:
    """
    Colour buses and branches by the supply area they belong to.

    Parameters
    ----------
    out : Colouring
        The colouring, changed in place: every area its colour, what no
        feeding element reaches stays neutral.
    areas : list of dict
        The rows of ``ProjectSession.supply_areas``.
    language : {"en", "de"}, optional
        The language the voltage level is written in; ``"de"`` uses a
        decimal comma.
    """
    for index, area in enumerate(areas):
        shade = PALETTE[index % len(PALETTE)]
        for bus in area["buses"]:
            # A bus where two levels meet shows the area listed first.
            if out.nodes.get(bus) == NEUTRAL:
                out.nodes[bus] = shade
        for branch in area["branches"]:
            if branch in out.edges:
                out.edges[branch] = shade
        level = format_number(area["voltage_level_kV"], language, 6)
        out.entries.append(LegendEntry(shade, f"{level} kV · {', '.join(area['feeding_elements'])}"))
    out.entries.append(LegendEntry(NEUTRAL, "legend_unfed", True))


def mode_of(scheme: str) -> str:
    """
    The colouring mode a stored scheme stands for.

    Parameters
    ----------
    scheme : str
        ``Diagram.color_scheme`` of a project; the library keeps any name,
        also one that another front end wrote.

    Returns
    -------
    str
        The scheme itself where it is one of :data:`MODES`, and ``"type"``
        for anything else.

    Examples
    --------
    >>> mode_of("epr"), mode_of("default"), mode_of("rainbow")
    ('epr', 'type', 'type')
    """
    return scheme if scheme in MODES else "type"


def _colour_result(out: "Colouring", mode: str, diagram: Any, result: Any) -> None:
    """
    Colour by a fault result: the EPR of the buses, or the currents.

    Parameters
    ----------
    out : Colouring
        The colouring, changed in place.
    mode : {"epr", "currents"}
        The EPR colours the buses. The currents colour the buses by the
        current into their earth electrode and the branches by their shield
        current, both on one scale: the fault current is seen dividing.
    diagram : DiagramDTO
        The diagram.
    result : FaultResultDTO
        The fault result (RMS rows).
    """
    if mode == "epr":
        values = _rms(result.buses.rows, "bus_name", "EPR_V")
        shown = {n.name: values.get(n.name) for n in diagram.nodes}
        out.nodes, out.scale = _numerical(shown, "V")
        out.node_values, out.unit, out.node_quantity = _present(shown), "V", "value_epr"
        return
    electrodes = _rms(result.buses.rows, "bus_name", "I_bus_A")
    shields = _rms(result.branches.rows, "branch_name", "I_branch_A")
    shown = {("bus", n.name): electrodes.get(n.name) for n in diagram.nodes}
    shown.update({("branch", e.name): shields.get(e.name) for e in diagram.edges})
    colours, out.scale = _numerical(shown, "A")
    out.nodes, out.edges = _of_kind(colours, "bus"), _of_kind(colours, "branch")
    out.node_values, out.edge_values = _present(_of_kind(shown, "bus")), _present(_of_kind(shown, "branch"))
    out.unit, out.node_quantity, out.edge_quantity = "A", "value_i_bus", "value_i_branch"


def colour(mode: str, diagram: Any, *, result: Any = None, areas: Optional[List[Dict[str, Any]]] = None,
           language: str = "en") -> Colouring:
    """
    Colour the diagram in one mode.

    Parameters
    ----------
    mode : str
        One of :data:`MODES`.
    diagram : DiagramDTO
        The diagram.
    result : FaultResultDTO, optional
        The fault result the numerical modes read.
    areas : list of dict, optional
        The rows of ``ProjectSession.supply_areas``, which the mode
        ``"supply_area"`` reads.
    language : {"en", "de"}, optional
        The language the voltage levels of the legend are written in;
        ``"de"`` uses a decimal comma (``0,4 kV``).

    Returns
    -------
    Colouring
        Colours of every node and edge, and the legend. Without the result
        a mode that needs it leaves everything neutral.

    Raises
    ------
    ValueError
        For an unknown mode.

    Examples
    --------
    >>> from groundinsight.api import ProjectSession
    >>> session = ProjectSession.from_example("minimal")
    >>> [entry.label for entry in colour("group", session.diagram()).entries]
    ['#1']
    """
    if mode not in MODES:
        raise ValueError(f"unknown colouring {mode!r}; modes: {', '.join(MODES)}")
    nodes = {node.name: NEUTRAL for node in diagram.nodes}
    edges = {edge.name: NEUTRAL for edge in diagram.edges}
    out = Colouring(mode=mode, nodes=nodes, edges=edges)
    if mode == "supply_area":
        _colour_supply_areas(out, areas or [], language)
    elif mode == "type":
        values: Dict[Any, Any] = {("bus", n.name): n.bus_type for n in diagram.nodes}
        values.update({("branch", e.name): e.branch_type for e in diagram.edges})
        colours, out.entries = _categorical(values)
        out.nodes, out.edges = _of_kind(colours, "bus"), _of_kind(colours, "branch")
    elif mode == "group":
        out.nodes, out.entries = _categorical(_groups(diagram), label=lambda g: f"#{g}")
    elif result is not None:
        _colour_result(out, mode, diagram, result)
    return out
