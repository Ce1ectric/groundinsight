# Cross-country fault

A network with an isolated or resonant-earthed neutral stays in operation with
one earth fault. Until that fault is found, the two healthy conductors are at up
to the line-to-line voltage against earth. If the insulation of one of them fails
at another place, there is a cross-country fault (in EN 50522 a double earth fault):
a short-circuit current of several kiloamperes flows from one location to the other,
partly through screens, electrodes and soil. This guide computes the current, the
earth potential rise at both locations and the load on the screens. The script is
[`cross_country_fault.py`](../snippets/cross_country_fault.py); its output is at the
[end of the page](#output).

EN 50522 calls this current $I''_{kEE}$. In networks of this kind it assigns
$I''_{kEE}$ to the thermal design of earthing conductors and electrodes, and the
current of the single earth fault to the earth potential rise and the touch
voltages (Table 1 of the 2010 edition; check it in the edition you apply).

## Two faults, one current { #idea }

Conductor L2 has an earth fault at one station, conductor L3 at another. On the
sections that lead from the infeed to both stations, L2 and L3 carry the same
current in opposite directions. Together they induce nothing in the screens. What
remains is one current: from the earthing system of the second station through the
phase conductors to the first one, and back through screens, electrodes and soil.
That is a network with one source and one fault:

| Cross-country fault | In `groundinsight` |
|---|---|
| fault of L2 at the first station | `gi.create_fault` there |
| fault of L3 at the second station | `gi.create_voltage_source` there |
| voltage between L2 and L3 | `voltage`: $c\,U_n$, line to line |
| infeed and common way, which the current passes in L2 and in L3 | `source_impedance`: $2\,(Z_Q + Z_{(1),\text{common}})$ |
| substation with the infeed | a station like the others, without a source |
| coil and charging currents | left out: take a neutral-point element out with `net.remove_neutral` |

The solver finds the current from the voltage and the impedance of the whole loop:

$$
I''_{kEE} = \frac{c\,U_n}{\left|\,2\,(Z_Q + Z_{(1),\text{common}}) + Z_\text{loop}\right|},
\qquad |Z_Q| = \frac{c\,U_n}{\sqrt{3}\,I''_{k3}} .
$$

$Z_\text{loop}$ leads from the second station through the phase conductors to the
first and back through the earthing system. The branch types on this way need a
`phase_impedance_formula`; the types of the library have one.

## The network

A substation `UW` with an earthing of 0.5 Ω and two feeders with three stations
each, whose electrodes have 5.9 Ω. The cables have screens of 16, 25 and 35 mm². An
overhead line without an earth wire leads to the last station of feeder B.

```python
--8<-- "docs/snippets/cross_country_fault.py:network"
```

`route` holds, for every station, the sections between the infeed and the station
with their positive-sequence impedance. What the entries of two stations share is
their common way:

```python
--8<-- "docs/snippets/cross_country_fault.py:loop"
```

## One pair of locations

```python
--8<-- "docs/snippets/cross_country_fault.py:pair"
```

With the faults at A3 and B2 a current of 5252 A flows. A3 rises to 3527 V and B2 to
3200 V. The current enters the earthing system at one location and leaves it at the
other, so the two potentials are nearly in opposite phase: between A3 and B2 there
are 6709 V, almost the sum of both.

`res_fault` gives $Z_E$ and $r$ for the station with the fault. For the other one,
swap the two. The current stays the same.

```python
--8<-- "docs/snippets/cross_country_fault.py:swap"
```

## All locations

Where the second fault will be is not known in advance. As a rule the substation is
the worst place, because it has the lowest earthing impedance and no line between
itself and the infeed. No section leads to it, so the source impedance is the same
for every first location, and one call solves them all:

```python
--8<-- "docs/snippets/cross_country_fault.py:sweep"
```

Every pair, as a check:

```python
--8<-- "docs/snippets/cross_country_fault.py:pairs"
```

The [output](#output) has both side by side. The substation is the worst second
location for five of the seven stations. B1 and the substation itself rise higher
with the second fault at B3: behind the overhead line the whole current returns
through the soil. B3 reaches 14.5 kV, since its electrode carries the full 2451 A.
In the row of the substation both faults are at the busbar. That is the two-phase
short circuit, $\sqrt{3}/2$ of $I''_{k3}$, and it does not use the earthing system.

In a network with hundreds of stations keep to the sweep, with the second fault at
the substation and then at each station behind an overhead line. For stations of the
same feeder the common way is then missing, and the current comes out too high,
never too low: by 3 % for B1 and B3, by 42 % for A2 and A3.

## The formula of IEC 60909-3 { #iec-60909-3 }

IEC 60909-3 gives the current without a network calculation. For a radial network:

$$
I''_{kEE} = \frac{3\,c\,U_n}
  {\left|\,6\,(Z_Q + Z_{(1),\text{common}}) + \sum \left(2\,Z_{(1)} + Z_{(0)}\right)\right|} .
$$

The sum runs over the sections that lead to one of the two locations only.
$(2\,Z_{(1)} + Z_{(0)})/3$ of a section is its `phase_impedance`: one phase conductor
with earth return, the screens bonded to an ideal earth at both ends. The formula is
the network calculation with electrodes of 0 Ω.

```python
--8<-- "docs/snippets/cross_country_fault.py:iec"
```

For A3 and B2, connected by cables, the formula gives 4901 A instead of 5252 A. For
A3 and B3 it gives 4153 A instead of 2060 A, because there the current has to pass
through the electrode of B3. So let the voltage source find the current. As a
prescribed current, the value of the formula would raise B3 to
4153 A · 5.90 Ω = 24.5 kV, more than the voltage that drives it.

## The screens

The screens of a cable carry the highest current when the two faults sit at or near
its ends. Between B1 and B2 they return 94 % of it:

```python
--8<-- "docs/snippets/cross_country_fault.py:screens"
```

The cable is in operation when the fault occurs, hence 70 °C at the start; 250 °C is
the limit of the XLPE insulation. If the fault lasts for 1 s, the thermally
equivalent current is 7374 A, and the screens of 16 mm² admit 6946 A. For 0.5 s they
admit 9824 A. `gi.check_node_limits` checks the earthing conductors and electrodes in
the same way; [Thermal limits](thermal.md) explains both.

## What the calculation leaves out { #limits }

- **Closed rings.** The common way exists where every station has one way to the
  infeed; rings that are run open belong to these networks. In a closed ring the
  healthy conductors carry induced currents too, with the
  [deviations](../explanation/program-comparison.md#healthy-phases) known from the
  single earth fault.
- **Charging currents**, as in IEC 60909-3. In this network, with a capacitive
  earth-fault current of 23 A, they change $U_E$ at the two locations by less than
  1 %. With 90 km of further cables (268 A) they change it by up to 4 % if the neutral
  is resonant-earthed, and by up to 14 % if it is isolated.
- **The single screen.** The three screens of a cable are one conductor in the model.
  With the faults at stations, the check covers the screen with the highest current:
  per mm² it carries 4 to 5 % less than the type assumes. Inside a cable the whole
  current enters the screen of the faulted core, which carries at least half of it on
  one side of the fault. The check does not cover that.
- **Faults between stations.** Split the branch and add a bus there: with the
  electrode of the pole, or inside a cable with an impedance far above those of the
  stations.
- **Loads and the resistance of the arc**, as in IEC 60909-3. The resistance lowers
  the current.

In a network with a low-impedance neutral the first earth fault is already a short
circuit that the protection clears. This guide does not apply there.

## Output

```text title="Output of cross_country_fault.py"
faults at A3 and B2: I_kEE = 5252 A
  A3: U_E = 3527 V, Z_E = 1.979 Ohm, r = 0.339
  B2: U_E = 3200 V, Z_E = 1.627 Ohm, r = 0.374
  between A3 and B2: 6709 V

           second fault at UW     highest of all pairs
station   I_kEE / A   U_E / V    U_E / V  second fault
     UW       10392         0        883            B3
     A1        8868      2624       2624            UW
     A2        7964      3320       3320            UW
     A3        6787      4384       4384            UW
     B1        9582      1924       2267            B3
     B2        8078      4439       4439            UW
     B3        2451     14460      14460            UW

I_kEE after IEC 60909-3 and with the electrodes
  A3 and B2: 4901 A, 5252 A
  A3 and B3: 4153 A, 2060 A

faults at B1 and B2: I_kEE = 7823 A
  screens of B1-B2: 7347 A, for 1 s I_th = 7374 A, I_adm = 6946 A
```

**Check it by hand.** The infeed has $|Z_Q| = 22\,000/(\sqrt{3}\cdot 12\,000) = 1.058\ \Omega$.
Both faults at the busbar draw $22\,000/(2\cdot 1.0585) = 10\,392$ A. The only way from
the overhead line to earth at B3 is the electrode of 5.8997 Ω, so
$U_E = 2451 \cdot 5.8997 = 14\,460$ V. For A3 and B2 the phase impedances of the five
cables add up to $2.759 + j\,1.259\ \Omega$. With $2\,Z_Q = 0.211 + j\,2.106\ \Omega$
the loop has 4.4885 Ω, and the formula gives $22\,000/4.4885 = 4901$ A.

OpenDSS solves the same cross-country faults in the full three-phase network, with
every conductor and screen and with the charging currents. For all 42 pairs the
current agrees within 0.3 %, and $U_E$ at both locations within 0.8 %
([comparison](../explanation/program-comparison.md#cross-country-fault)). The notebook
[Cross-country fault](../examples/cross_country_fault.ipynb) follows the current through
the network and varies the electrode at the end of the overhead line.

## References

1. IEC 60909-3:2009, *Short-circuit currents in three-phase a.c. systems — Part 3:
   Currents during two separate simultaneous line-to-earth short circuits and
   partial short-circuit currents flowing through earth*, edition 3.0:
   <https://standards.iteh.ai/catalog/standards/iec/6a4bc3ab-2e41-4046-8067-c5c558ea1ab5/iec-60909-3-2009>.
2. EN 50522:2010, *Earthing of power installations exceeding 1 kV a.c.*, Table 1,
   relevant currents for the design of earthing systems. The current edition is
   EN 50522:2022.
3. F. M. Gatta, A. Geri, S. Lauria, M. Maccioni, "An Equivalent Circuit for the
   Evaluation of Cross-Country Fault Currents in Medium Voltage (MV) Distribution
   Networks", *Energies* 11 (2018) 1929,
   [doi:10.3390/en11081929](https://doi.org/10.3390/en11081929). The same current from
   an equivalent circuit with electrodes and screens, compared with ATP.
