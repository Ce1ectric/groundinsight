# docs/snippets/type_designer.py
"""
Branch types without a data sheet: the type designer.

The example of the how-to "Bus and branch types from data sheets", section
"Without a data sheet: the type designer": a 20 kV cable system from
materials and cross-sections alone, the same cables in flat formation, with
other screens and at operating temperature, and an overhead line with two
earth wires. Every row prints the reduction factor of the bundle formula the
type uses next to the exact reduction of the three screens.

Run it as a script: ``python docs/snippets/type_designer.py``.
"""

from dataclasses import replace

import groundinsight as gi

# --8<-- [start:cable]
design = gi.CableDesign(conductor_material="Al", conductor_cross_section_mm2=150.0,
                        screen_material="Cu", screen_cross_section_mm2=25.0, voltage_level=20.0)
result = gi.design_branch_type(design)          # figures at rho = 100 Ohm*m and 50 Hz
cable = result.branch_type                      # a BranchType like any other
# --8<-- [end:cable]

# --8<-- [start:variants]
VARIANTS = {
    "trefoil, touching": design,
    "flat, touching": replace(design, formation="flat"),
    "flat, axial spacing 200 mm": replace(design, formation="flat", axial_spacing_mm=200.0),
    "trefoil, screen 16 mm² Cu": replace(design, screen_cross_section_mm2=16.0),
    "trefoil, screen 25 mm² Al": replace(design, screen_material="Al"),
    "trefoil, 70 °C": replace(design, temperature_C=70.0),
    "screen bonded at one end": replace(design, bonding="single-point"),
}
ROWS = {label: gi.design_branch_type(variant).figures for label, variant in VARIANTS.items()}
# --8<-- [end:variants]

# --8<-- [start:line]
line = gi.design_branch_type(gi.OverheadLineDesign(
    conductor="243-AL1/39-ST1A", voltage_level=110.0, earthing_conductor="44-AL1/32-ST1A",
    earth_wires=2, earth_wire_spacing_m=8.0, earthing_conductor_distance_m=12.0))
one_wire = gi.design_branch_type(gi.OverheadLineDesign(
    conductor="243-AL1/39-ST1A", voltage_level=110.0, earthing_conductor="44-AL1/32-ST1A"))
# --8<-- [end:line]

if __name__ == "__main__":
    print(cable.name)
    for note in result.assumptions:
        print(f"  {note}")
    print()
    print(f"{'formation':28s} {'R_S [Ohm/km]':>12s} {'GMR [mm]':>9s} {'r':>7s} {'r exact, mean':>14s} {'worst core':>11s}")
    for label, figures in ROWS.items():
        if "r_exact_mean" not in figures:
            print(f"{label:28s} {figures['R_earthing_Ohm_per_km']:12.4f} {'-':>9s} {figures['r']:7.4f}")
            continue
        print(f"{label:28s} {figures['R_earthing_Ohm_per_km']:12.4f} {figures['GMR_earthing_m'] * 1e3:9.2f} "
              f"{figures['r']:7.4f} {figures['r_exact_mean']:14.4f} {figures['r_exact_max']:11.4f}")
    print()
    print(f"{one_wire.branch_type.name}: r = {one_wire.figures['r']:.4f}")
    print(f"{line.branch_type.name}: r = {line.figures['r']:.4f}")
