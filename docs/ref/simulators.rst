Simulators
==========

ORDeC simulates with `ngspice <https://ngspice.sourceforge.io/>`_ by default
and with `VACASK <https://codeberg.org/arpadbuermen/VACASK>`_ as
alternative. Both run in batch mode and write their results to rawfiles,
which :class:`~ordec.sim.Simulator` maps back onto the
:class:`~ordec.core.schema.SimHierarchy` (SimNet, SimPin and SimParam
nodes). Further simulators (Xyce, GNUCAP) can be added as backends, see
`Adding a simulator`_.

Choosing a simulator
--------------------

The simulator is an argument of :meth:`SimHierarchy.simulate
<ordec.core.schema.SimHierarchy.simulate>` (or of
:class:`~ordec.sim.Simulator`); the analyses (op, tran, ac, dc_sweep,
temp_sweep) are the same for all simulators:

.. code-block:: python

    viewgen sim_tran(self) -> Simulation:
        .simulate(simulator='vacask').tran(1n, 1u)

    viewgen sim_hot(self) -> Simulation:
        .simulate(simulator='vacask', temp=125, reltol=1e-4).op()

Keyword arguments other than ``simulator``, ``enable_savecurrents`` and
``corner`` are options of the selected simulator, fields of
:class:`~ordec.sim.NgspiceOptions` or :class:`~ordec.sim.VacaskOptions`. A
set of options can also be passed as ``options=``; its class must match the
simulator.

There is no global default other than ngspice: each view generator states
its simulator, as its results depend on it (view generators are pure, see
:doc:`/dev/design_decisions`).

Support
-------

All analyses are supported by both simulators, for the cells of
:mod:`ordec.lib.base` and :mod:`ordec.lib.generic_mos` and the devices of
:mod:`ordec.lib.ihp130` and :mod:`ordec.lib.sky130`, with the following
exceptions on VACASK. Netlisting raises
:class:`~ordec.sim.SimulatorUnsupported` for them.

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Cell
     - Reason
   * - ``Iexpr``, ``Vexpr``
     - The expression is in ngspice syntax.
   * - ``Cap`` with ``ic`` in a subcircuit
     - VACASK takes initial conditions per node of the analysis, which
       ORDeC only maps for top-level capacitors.
   * - ``ihp130.Svaricap``
     - The model converted by sg13g2tovc has a voltage-dependent resistance,
       which VACASK does not support.
   * - ``ihp130.PnpMPA`` with ``m`` > 1
     - The converted subcircuit has no multiplier parameter.
   * - ``sky130.NmosLatch``, ``NmosPass``, ``NmosPassFlash``, ``PmosPass``
     - BSIM3 3.2 models, which VACASK runs on BSIM3 3.3: the results deviate
       from ngspice (latch: 26%) or do not converge (pass PMOS).
   * - ``sky130.NmosG5v0d16v0``
     - Deviates from ngspice by 16%.
   * - ``sky130.PmosG5v0d16v0``
     - VACASK reads the model's level 5.4 as unknown and falls back to
       BSIM3.
   * - ``sky130.RfNmos``, ``RfPmos``
     - VACASK's ngspice reader fails on the model files.

Further differences of VACASK:

- VACASK has no counterpart of ngspice's savecurrents. Pin currents are the
  branch currents of voltage sources and inductors and the current output
  variables of device models, as given by ``vacask_current_pins`` (ideal
  resistors and controlled sources, generic_mos). The PDK devices have
  none, and in AC analyses there are only branch currents.
- The device parameters (``save_params``) are the output variables of the
  device models, without a Quantity.
- Unset times of the pulse sources ``Vpulse`` and ``Ipulse`` have defaults
  of their own (see ``vacask_pulse_netlist`` in :mod:`ordec.lib.base`).
- In sky130's resistor ``Rpd``, the parasitic diodes to the well do not
  conduct: with the well on a lower potential than the resistor, the
  current is up to 8% lower than with ngspice.

Installing VACASK
-----------------

The Nix setup (see :doc:`/dev/setup`) has VACASK with everything needed.
Otherwise, install VACASK 0.3.4 or later built with its Cadnip parsers,
as the release packages are, with OpenVAF (``openvaf-r``) on the PATH: the
sky130 models are read in ngspice format and contain behavioral resistors,
which VACASK compiles at run time.

The PDKs need some preparation, which the Nix PDKs have:

- **IHP**: The models for VACASK are made by VACASK's converter, which
  writes them to *libs.tech/vacask* of the PDK. In the directory containing
  *ihp-sg13g2*::

      PDK_ROOT=$PWD PDK=ihp-sg13g2 PYTHONPATH=$(vacask -dp | sed -n 's/^Python path addition: //p') \
          python3 -m sg13g2tovc --openvaf-options --target_cpu generic

  PDK versions older than VACASK's converter may need a symlink
  *libs.ref/sg13g2_io/spice/sg13g2_io.spice* to *sg13g2_io.spi*.
- **SKY130**: VACASK reads the double-quoted ``dw`` of ``res_generic_po`` in
  *libs.tech/ngspice/sky130_fd_pr__model__r+c.model.spice* as string and
  rejects it. ngspice ignores it, so removing it keeps ngspice's results::

      sed -i 's| dw="-tol_poly/2-poly_dw/2"||' sky130A/libs.tech/ngspice/sky130_fd_pr__model__r+c.model.spice

Testing
-------

*tests/test_simulators.py* runs the same circuits, analyses and reference
values on every simulator: ideal devices and analyses, the PDK device
tables, the PDK corners and the example circuits. The references are
analytic or captured from ngspice; the PDK tests and
*tests/test_sim_highlevel.py* check ngspice against the same ones in more
detail. Unsupported combinations are listed in ``UNSUPPORTED`` there and
must raise :class:`~ordec.sim.SimulatorUnsupported`. Deviations of a
simulator are accepted per case in ``TOLERANCE``, with the reason, up to 10%
relative; larger ones make the case unsupported. Tests needing VACASK carry
the pytest marker ``vacask``.

Adding a simulator
------------------

A simulator is added in three parts:

- A backend class in *src/ordec/sim/*, registered in
  ``ordec.sim.simulator.SIMULATORS`` (see :class:`ordec.sim.ngspice.Ngspice`
  and :class:`ordec.sim.vacask.Vacask`): its options class, its netlister
  (a :class:`~ordec.schematic.Netlister` subclass for its netlist syntax),
  the analysis cards, the batch run (using :mod:`ordec.sim.batch`), the
  saves and the parsing of its result names.
- Netlisting hooks of the leaf cells, named after the simulator like
  ``ngspice_netlist`` and ``vacask_netlist`` (see
  :class:`~ordec.core.cell.SimLeafCell`), and the PDK setup functions they
  require. Simulators reading SPICE netlists can share the ngspice hooks'
  parameters, as the sky130 cells do through ``spice_params``.
- The simulator in ``SIMULATORS`` of *tests/test_simulators.py*, with its
  unsupported cases and tolerances, and in the Nix setup.

Reference
---------

.. autoclass:: ordec.sim.Simulator
   :members: op, tran, ac, dc_sweep, temp_sweep

.. autoexception:: ordec.sim.SimulatorUnsupported

.. autoclass:: ordec.sim.NgspiceOptions
   :members:
   :undoc-members:

.. autoclass:: ordec.sim.VacaskOptions
   :members:
   :undoc-members:
