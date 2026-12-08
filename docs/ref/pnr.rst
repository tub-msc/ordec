:mod:`ordec.layout.pnr` --- Gridded standard-cell place and route
=========================================================================

.. automodule:: ordec.layout.pnr

Place and route is a sequence of steps a ``viewgen layout`` body calls, each reading
the ``Schematic`` and the mutable ``Layout`` and writing its result into the ``Layout``:
:func:`~ordec.layout.pnr.place_rows` places the leaf cells in abutted rows and draws the
die, :func:`~ordec.layout.pnr.stripes` adds a layer of power stripes,
:func:`~ordec.layout.pnr.fill_rows` closes the rows with filler cells,
:func:`~ordec.layout.pnr.route` routes the signal nets and pins the ports, and
:func:`~ordec.layout.pnr.ring` optionally wraps the core in a supply ring. The ``Layout``
is the only state between them: the placement lives on its ``LayoutInstance`` nodes,
the die on its ``prBoundary`` rect, and the stripes on the supply-port pins they carry.
Any rect already in the layout, such as one drawn by hand, is fixed metal the router
keeps clear of. In an ORD ``viewgen layout`` body the bare dot passes the view's own
root:

.. code-block:: python

   layers = ihp130.SG13G2().layers
   stdcells = ExtLibrary()
   stdcells.read_lef(ihp130.pdk().stdcell_lef, layers)
   stdcells.read_gds(ihp130.pdk().stdcell_gds, layers)
   stdcells.read_spice(ihp130.pdk().stdcell_spice, device_map=ihp130.device_map)

   cell Block:
       # symbol and schematic viewgens with stdcells["sg13g2_inv_1"] etc. ...

       viewgen layout -> Layout:
           spec = ihp130.SG13G2().default_routing_spec
           place_rows(self.schematic, ., spec)
           stripes(self.schematic, ., spec, layers.TopMetal1, 2200, 75600)
           stripes(self.schematic, ., spec, layers.TopMetal2, 2200, 75600)
           fill_rows(., [stdcells[f"sg13g2_fill_{n}"] for n in (1, 2, 4, 8)])
           route(self.schematic, ., spec)

The engine is PDK-agnostic, and nothing about a PDK or a cell library is passed as
configuration. The PDK's :class:`~ordec.core.schema.RoutingSpec`, shared with
:doc:`SRouter <layout>`, gives the layer stack, the routing tracks and the design rules,
and the engine derives its grid and geometry from it (``GridConfig.from_spec``). The
leaf cells give the rest through their ``abstract`` views (:meth:`ExtLibrary.read_lef
<ordec.extlibrary.ExtLibrary.read_lef>`):
their pins, obstructions and sizes, and, from the LEF USE, which pins carry the supplies
(:class:`~ordec.core.schema.PinSupply`). A supply pin on a metal is a rail and sets the
pin-access metal; one without metal is a well pin, connected by abutment. Cells such as
the filler and well-tap cells are arguments of the step that places them. An "is this a
routing leaf?" predicate can be passed too, but defaults to treating every cell loaded
from an :class:`~ordec.extlibrary.ExtLibrary` as a leaf, which is what a foundry
standard cell is. The engine sits alongside :doc:`SRouter <layout>` and the
:doc:`KLayout integration <layout_klayout>`.

The steps run the same pipeline a production flow does, applied to a single block. They
flatten the schematic to foundry leaf cells, order and fold them into abutted
standard-cell rows, route all signal nets on a fixed track grid, and emit geometry that
is DRC-clean by construction. The algorithms are textbook ones: simulated-annealing
placement, flipped-row floorplanning, and negotiated-congestion maze routing with A\*
(see `Scope`_).

The engine wants a standard-cell library: abutting rails, pins on the access layer
(Metal1, or a sub-layer such as sky130's li1), integer-site cell widths. An analog
placement flow would be a sibling package rather than a mode of this one.

The package is one module per phase. ``place`` orders cells and folds them into rows,
``router`` does pin access, pattern and maze search and the rip-up loop, and ``flow``
holds the ORDeC boundary: the steps and the configuration. ``place`` and ``router``
import nothing from their siblings, and they take only plain geometry values from ORDeC
(``Rect4I``, ``D4``), never a Schematic or a Layout, so a placement or a routing problem
can be built from plain values.

Standard-cell coverage
----------------------

The engine routes most IHP sg13g2 logic and sequential cells. The rest fail loudly. A
cell with geometry on the routing metals above the pin-access metal or on their cuts
(``sdfbbp``) is rejected with a clear exception when the engine reads its abstract,
since the engine routes those layers. A few cells with very small or staircase pins (``a21o``, ``dlhrq``) can hit a Via1 endcap
landing that cannot be satisfied without an M1.b or V1.c1 violation, and fixing those
would take a polygon-exact via-access engine. Antenna and decap cells are out of scope,
while fill and well-tap cells are placed by the flow itself rather than routed.

The routing grid
----------------

Tracks come from the RoutingSpec, not from the engine: the ``route_pitch`` and
``route_offset`` of each metal, the values of the cell library's tech LEF, with the
finest common grid per axis as the base grid. The pin-access metal and every second
metal above it run horizontally, the others vertically. The row height is the height of
the cells. For sg13g2, Metal2 is vertical on a
0.48 µm pitch, Metal3 is horizontal on 0.42 µm, and the row is 3.78 µm, which is 9 Metal3
tracks tall. Cells are an integer number of Metal2 tracks wide. Because the foundry leaf
cells are Metal1-only for signals, Metal2 and Metal3 over them are free, so routing
happens *on the grid, over the cells*, with pin access a Via1 up from the Metal1 pin onto
a Metal2 track. This grid, captured in ``GridConfig``, is the shared coordinate system for
everything downstream.

Placement
---------

#. **Flatten** (``flatten_schematic``) expands the schematic recursively to its foundry
   leaf cells. Cells loaded from the PDK reference files into an ``ExtLibrary`` (so
   inverter, mux2, dff and the rest) are leaves and are kept as-is. Any instance that is
   itself an ORDeC-authored composite is replaced by the contents of its schematic, with
   internal nets uniquified by an instance prefix and the sub-cell's ports rewired to the
   parent's nets.
#. **Order** (``order_cells_sa``) orders cells to minimise wirelength by *simulated
   annealing*, seeded from an iterated-barycenter order. The cost is half-perimeter
   wirelength with the vertical span weighted 2×, since a net that crosses rows is far
   harder to route than one that stays within a row. Moves are scored *incrementally*, as
   production annealers do. A swap re-measures only the nets touching the two swapped
   cells, with a periodic exact re-fold bounding the drift. A fixed seed keeps the result
   deterministic.
#. **Fold into rows** (``place_rows``) folds the one-dimensional order into *N* abutted
   rows. Odd rows are *mirrored* (D4.MX) *and reversed*, a boustrophedon or snake.
   Mirroring lets adjacent rows share a vdd/vss rail, which is the standard flipped-row
   layout, and reversing keeps the dataflow adjacent across the turn. The result is
   applied to the layout's ``LayoutInstance`` nodes, which are the engine's placement
   representation, and the die-coordinate pin rectangles the router works on are derived
   from them (``transform_pins``).
#. **Floorplan.** The core area is the cell area over the target utilization, and the
   row count shapes it towards the target aspect, unless ``rows`` or ``width`` fix it.
   The die ends at the last row the fold fills, and is at least as wide as the widest
   row and as one escape column per port. A routing failure is raised, not retried: a
   ``CongestionError`` or ``EscapeCapacityError`` asks for a larger floorplan, while a
   pin with no reachable access point (``PinAccessError``) is permanent.

Routing: negotiated congestion
------------------------------

All signal nets are routed together by rip-up-and-reroute (``route_nets``), using
negotiated-congestion maze routing. A coarse **global-routing** pass (``global_route``)
first gives each net a *corridor* of grid cells, balancing congestion on a cheap gcell
grid. Detailed routing then stays inside that corridor, falling back to the full grid only
when a net cannot be realised there, which keeps the maze search local as blocks grow:

* Multi-terminal nets are decomposed into independent 2-pin *segments* along a minimum
  spanning tree over their terminals. Each segment first tries the two one-bend
  **L patterns**, then the two-bend **Z patterns** (sweeping the crossover track), on
  conflict-free nodes. That is a few dict probes instead of a maze search, and in the
  uncongested initial pass almost every segment is a clean pattern. Only a blocked
  segment falls back to **A\*** (``astar``) on the track grid, where vertical layers
  (Metal2, Metal4) step in y, horizontal layers (Metal3, Metal5) step in x, and a via cost
  switches layer. Metal4 and Metal5 are enabled by ``use_upper`` and double the routing
  capacity, otherwise Metal2 and Metal3 route alone. The A\* heuristic is *via-aware*: it
  adds the provable minimum number of layer changes to the distance bound, which prunes
  most off-layer exploration. Vertical wires may pass *through* a rail track to reach
  another row. Vias and horizontal wires sit only on signal tracks.
* After the initial routing, each **conflict** raises the cost of the offending grid
  nodes and *only the nets touching it* are ripped up and rerouted. This incremental
  rip-up, a handful of nets per pass rather than all of them, is what lets the engine
  scale. A conflict is a node used by two nets, **or** two nets whose facing wire *ends*
  are one grid step apart on the same track. The 150 nm end extension puts those ends
  closer than the metal spacing, one x-step apart for a horizontal wire and one y-step for
  a vertical one. Adjacent *parallel* tracks are a full pitch apart and legal, so they are
  deliberately not flagged. The penalty accumulates as *historical* congestion, so nets
  that keep colliding are progressively pushed apart until the routing is legal. That
  growing history cost on the contested nodes is what stops two nets oscillating over one
  resource, and the conflicting nets themselves are rerouted in a deterministic sorted
  order each pass. The conflict sets are maintained *incrementally* as segments are placed
  and ripped up, so a negotiation pass costs proportional to the conflicts it fixes rather
  than to the total wirelength routed so far.

Because the spacing rules are encoded directly in the conflict model, a converged routing
is DRC-clean by construction rather than clean by luck.

Geometry emission
-----------------

Wires and via stacks are emitted directly at concrete grid coordinates
(``emit_net_direct``) rather than through ORDeC's constraint solver, which is fast for a
single cell but does not scale to the few-hundred-net blocks this engine targets. Every
dimension the emitter uses comes from the design rules of the RoutingSpec (wire width,
spacing and end extension, via cut, spacing and enclosures, minimum area), and where a
rule leaves the shape open, the geometry is the smallest that meets it.

Two choices of the engine matter when binding another library. Pin access works on the clean
per-pin LEF rectangles, never on GDS bounding boxes, since pins can overlap by bounding
box (nor2's Y and B do) and a bbox-driven via would short two nets. And the metal
min-area and via-endcap rules are carried by the wires themselves rather than by
isolated via landings, which cannot satisfy them at this pitch. That is why every run
spans a minimum number of tracks (``extend_min_area``) and overhangs its end vias.

The geometry model is per layer throughout: wire widths, spacings, extensions, via cuts
and minimum areas sit in one record per metal and per via of the routing window
(``GridConfig.metals`` and ``cuts``, by level), and each layer runs on its own track
lattice, a multiple and offset of the base grids (``track_mult``, ``track_off``). A uniform stack such as sg13g2 keeps every multiple at 1; sky130hd runs
met3/met4 on every second base track and met5 on every tenth, offset by half a pitch
each. Where a min-width wire cannot enclose its vias, explicit via pads on each metal
(``pad_below``, ``pad_above``) take over, and ``route``'s ``top_layer`` withholds a layer whose wires
cannot fit the base grid at all (sky130hd's met5). Three further conventions cover cell
libraries other than sg13g2: signal pins on a sub-layer under the pin-access metal
(sky130's li1, reached through the cut under the Metal1 landing; Metal1 then carries
no signal pins and routes horizontally too, on tracks far enough apart for the Via1
pads of neighbours), well pins whose
terminals are never routed, and well-tap insertion (``place_rows``' ``tap`` and
``tap_distance``), which re-abuts each packed row with a tap cell wherever the run since
the last one would exceed the limit, at least one per row. ``fill_rows`` closes each
row's tail out to the die edge, so the rails and wells stay continuous and the die
carries no bare stretch, and the die width is a whole number of placement sites so the
tiling always closes.

Power delivery
--------------

Within a row, power is carried by rail abutment, as in any standard-cell flow. Above the
rails, the block carries a power distribution network of **stripes**, one ``stripes``
call per layer. The sg13g2 tests put them on the thick TopMetal1 and TopMetal2, the
sky130hd ones on met4, inside the routing window, and met5. Their spacing and the cuts
between them follow the RoutingSpec. Without stripes a block is limited to a single row,
since the boustrophedon's inner rails would float, which ``route`` checks.

Each stripe layer alternates the two supply nets at an even spacing across the die,
targeting one supply pair per pitch. The first layer runs vertically and **taps** every
rail of its net where it crosses one: a via stack from the Metal1 rail through the
routing metals, topped by a cut row sized to the stripe width. Each further layer
crosses the one below at right angles and connects with a cut array at every same-net
crossing. Rail current then flows at most half a
stripe pitch on thin Metal1 instead of the full row length, which is what bounds IR drop
as blocks grow wider. The taps sit on rail lines, where the router can never place a
wire because a layer change is forbidden on rail tracks, and the stripe metals lie above
the routing window, so the whole network costs almost no routing capacity.

Stripes are drawn before routing, and their tap via stacks and landings, like any shape
already in the layout, are fixed metal to ``route`` (``shape_blockage``): hard blockages
that terminal access, the pattern router, the maze router and the min-area growth all
respect. Because those blockages are hard,
the stripe columns are chosen around the placement's pin accesses
(``tap_avoid_columns``). A tap that invalidates a terminal's every access candidate
would deadlock the rip-up negotiation, since such a terminal cannot retreat to an
alternative. It can do that by strangling the terminal's min-area growth against a
neighbor or by crowding out its off-track access bridge, so each nominal stripe column
is nudged to the nearest harmless one instead.

A layer is emitted only if two stripes plus their spacing fit the die extent
perpendicular to them, so a small block simply carries fewer layers, and a single-row
die too narrow for any stripes falls back to its two self-tied rails. A multi-row die is
widened to fit the first layer if necessary, since without stripes the boustrophedon's
inner rails would float, so ``stripes`` comes before ``fill_rows``. A stripe overhangs a
die edge only just far enough to enclose its edge-rail tap cuts, sitting in the parent's
channel like the signal port pads do. Every stripe carries a pin of its supply port,
which is how the next ``stripes`` call and ``ring`` find it.

The supply pin names (``VDD``, ``VPWR`` and so on) are the library's. The supply nets
are the nets on those pins, whatever the schematic names them.

The block interface
-------------------

Every signal port is routed out to one of the four die edges and exposed on a pad flush
with that edge, reaching ``port_pad_inner`` into the block: a Metal4 pad on the top and
bottom edges, a Metal3 one on the left and right. All pin geometry stays within the die
outline, so blocks can abut. The parent lands on the pad and never routes over the block
interior, which is what keeps a composition robust: a placement change inside the block
cannot drop a parent wire onto an internal net. The supplies need no escape, since they
leave on their stripes; a block without stripes exposes them on a rail.

Which edge a port takes is normally the parent's decision, since only the parent knows
what surrounds the block. Pass it in, as the die side of each symbol pin::

    route(schematic, layout, spec, port_edges={self.symbol.clk: South,
        self.symbol.data: West, self.symbol.done: North})

This is the same constraint a production flow applies at the floorplan stage, where pin
placement is decided top-down and pushed into each block. A parent's layout view
generator is the natural place to derive the mapping, since it has already placed the
block and its neighbours.

A port left out of ``port_edges`` falls back to its nearest edge, so a block routed on
its own still does something sensible: a net driven from deep inside the block does not
cross it to leave, only for the parent to bring the wire straight back.

The fallback is worth understanding before relying on it. It sees only the block's own
terminals, never the parent's connectivity, so it is uninformed about the very thing that
should decide the answer. A port driven from the bottom row whose consumer sits above the
block will be sent out of the bottom and make the parent's route longer, not shorter.
Constrain those ports rather than leaving them to the heuristic.

Within an edge, every port gets its own reserved track near the mean of its pin
candidates: a column on the top and bottom edges, a row on the sides. Uniqueness removes
pad contention by construction and keeps each escape a directed single-goal search.
Opposite edges allocate independently, since their pads on the same track never meet.
The pad layers follow the usual convention that a wire reaches an edge perpendicular to
it: the vertical Metal4 for the top and bottom, the horizontal Metal3 for the sides.

Scope
-----

The techniques are the standard ones production place-and-route tools build on:
negotiated-congestion routing, A\* maze search, simulated-annealing placement and
flipped-row floorplanning, run as one flow from schematic to geometry that is DRC-clean
against the maximal sign-off rule set and LVS-matched to the source. What separates it
from a production flow is scale and scope:

* **Scale.** It targets blocks of tens of cells, where production tools handle millions.
  At that scale modern placement is *analytical* (electrostatic or quadratic) rather than
  annealing, and the global and detailed routing split, which this engine mirrors in
  miniature with gcell corridors, relies on far more elaborate congestion models. Measured
  envelope on the DFF and INV benchmark, single core: about 100 cells route in well under
  a second, about 200 cells in 2 s, about 250 cells in 4 s. Three structural choices carry
  this scaling. The MST 2-pin decomposition with segment-level rip-up means a conflict on
  a high-fan-out net reroutes one 2-pin connection rather than the whole tree. The
  L/Z-pattern fast path with incremental conflict bookkeeping keeps both the maze search
  and the congestion scan proportional to the contested part of the design rather than to
  all of it. The per-port reserved escape columns give single-goal, contention-free escape
  searches.
* **Timing.** Production P&R is timing-driven, with STA-guided placement, buffering and
  useful-skew clock-tree synthesis. This engine optimises wirelength and leaves timing
  closure to the designer.
* **Design rules.** The engine encodes the handful of rules that actually constrain this
  geometry (via enclosure, min area, spacing), read from the RoutingSpec, into the router, so the
  result is correct by construction. Full sign-off DRC is hundreds of rules
  (parallel-run-length tables, end-of-line, cut spacing, min-step and more), for which
  the KLayout deck remains the authority. That sign-off (``ihp130.run_drc``) covers the
  main and maximal rule sets plus, by default, the PDK's **antenna** deck. Antenna ratios
  on long upper-metal routes into gate pins are exactly the pattern this router produces,
  so they are checked rather than assumed. The **density** deck is off by default
  (``run_drc(..., density=True)`` enables it), since its 200 µm check windows exceed
  these block sizes, making it intrinsically a chip-assembly concern.
* **Out of scope by design:** clock-tree synthesis, antenna fixing and multi-Vt
  libraries. Signal routing stays on Metal2 to the top routing layer, so the metals
  above carry only the power stripes.

Public API
----------

.. autofunction:: ordec.layout.pnr.place_rows

.. autofunction:: ordec.layout.pnr.stripes

.. autofunction:: ordec.layout.pnr.fill_rows

.. autofunction:: ordec.layout.pnr.route

.. autofunction:: ordec.layout.pnr.ring

.. autofunction:: ordec.layout.pnr.is_extlibrary_leaf

.. autoexception:: ordec.layout.pnr.PinAccessError

.. autoexception:: ordec.layout.pnr.CongestionError

.. autoexception:: ordec.layout.pnr.EscapeCapacityError
