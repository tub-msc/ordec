# SPDX-FileCopyrightText: 2025 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

import inspect
import math
import re
from abc import abstractmethod

from public import public

from ..core import *

# Passives
# ========

def vacask_passive(netlister, inst, prefix: str, device: str, param: str):
    """Adds a resistor, capacitor or inductor (VACASK's own device models,
    terminals p, n) to a VACASK netlist."""
    netlister.require_load(f"{device}.osdi")
    netlister.require_model(device, device)
    netlister.add(netlister.name_obj(inst, prefix=prefix),
        netlister.terminals(inst, [inst.symbol.p, inst.symbol.n]), device, param)

@public
class Res(SimLeafCell):
    """Ideal resistor"""
    r = Parameter(R) #: Resistance in ohm
    def ngspice_current_pins(self):
        return {"i": "p"}
    
    @viewgen_noctx
    def symbol(self) -> Symbol:
        s = Symbol(cell=self)
        s.one(SymbolAnnotation.key_idx.query(AnnotationKind.CellName)).shown = False

        s.n = Pin(pos=Vec2R(2, 0), pintype=PinType.Inout, orient=South, show_arrow=False, show_label=False, rotate_label=False)
        s.p = Pin(pos=Vec2R(2, 4), pintype=PinType.Inout, orient=North, show_arrow=False, show_label=False, rotate_label=False)

        use_box_symbol = False

        if use_box_symbol:
            # Box symbol
            s % SymbolPoly(vertices=[Vec2R(1.5, 3), Vec2R(2.5, 3), Vec2R(2.5, 1), Vec2R(1.5, 1), Vec2R(1.5, 3)])
            s % SymbolPoly(vertices=[Vec2R(2, 3), Vec2R(2, 4)])
            s % SymbolPoly(vertices=[Vec2R(2, 1), Vec2R(2, 0)])
        else:
            # Zigzag symbol
            zigzag_height = R(2)
            zigzag_width_half = R(0.625)
            zigzag_start = (R(4) - zigzag_height)/R(2)
            s % SymbolPoly(vertices=[
                Vec2R(2, 0),
                Vec2R(2, zigzag_start),
                Vec2R(2 - zigzag_width_half, zigzag_start+zigzag_height*R(1)/R(12) ),
                Vec2R(2 + zigzag_width_half, zigzag_start+zigzag_height*R(3)/R(12) ),
                Vec2R(2 - zigzag_width_half, zigzag_start+zigzag_height*R(5)/R(12) ),
                Vec2R(2 + zigzag_width_half, zigzag_start+zigzag_height*R(7)/R(12) ),
                Vec2R(2 - zigzag_width_half, zigzag_start+zigzag_height*R(9)/R(12) ),
                Vec2R(2 + zigzag_width_half, zigzag_start+zigzag_height*R(11)/R(12)),
                Vec2R(2, zigzag_start+zigzag_height),
                Vec2R(2, 4),
                ])

        s.outline = Rect4R(lx=0, ly=0, ux=4, uy=4)
        return s

    def ngspice_netlist(self, netlister, inst):
        pins = [inst.symbol.p, inst.symbol.n]
        netlister.add(netlister.name_obj(inst, prefix="r"), netlister.portmap(inst, pins), f'r={self.r.compat_str()}')

    def vacask_current_pins(self):
        return {"i": "p"}

    def vacask_netlist(self, netlister, inst):
        vacask_passive(netlister, inst, "r", "resistor", f'r={self.r.compat_str()}')

    @classmethod
    def discoverable_instances(cls):
        return [cls('1k')]

@public
class Cap(SimLeafCell):
    """Ideal capacitor"""
    c = Parameter(R) #: Capacitance in farad
    def ngspice_current_pins(self):
        return {"i": "p"}
    ic = Parameter(R, optional=True) #: Initial condition voltage in volt

    @viewgen_noctx
    def symbol(self) -> Symbol:
        s = Symbol(cell=self)
        s.one(SymbolAnnotation.key_idx.query(AnnotationKind.CellName)).shown = False

        s.n = Pin(pos=Vec2R(2, 0), pintype=PinType.Inout, orient=South, show_arrow=False, show_label=False, rotate_label=False)
        s.p = Pin(pos=Vec2R(2, 4), pintype=PinType.Inout, orient=North, show_arrow=False, show_label=False, rotate_label=False)

        #Kondensator
        s % SymbolPoly(vertices=[Vec2R(1.25, 1.8), Vec2R(2.75, 1.8)])
        s % SymbolPoly(vertices=[Vec2R(1.25, 2.2), Vec2R(2.75, 2.2)])

        #Linien
        s % SymbolPoly(vertices=[Vec2R(2, 2.2), Vec2R(2, 4)])
        s % SymbolPoly(vertices=[Vec2R(2, 1.8), Vec2R(2, 0)])

        #s % SymbolPoly(vertices=[Vec2R(1.6, 1.05), Vec2R(2, 1.25), Vec2R(1.6, 1.45)])

        s.outline = Rect4R(lx=0, ly=0, ux=4, uy=4)
        return s

    def ngspice_netlist(self, netlister, inst):
        pins = [inst.symbol.p, inst.symbol.n]
        netlist_str = f'c={self.c.compat_str()}'
        if self.ic is not None:
            netlist_str += f' ic={self.ic.compat_str()}'
        netlister.add(netlister.name_obj(inst, prefix="c"), netlister.portmap(inst, pins), netlist_str)

    def vacask_netlist(self, netlister, inst):
        vacask_passive(netlister, inst, "c", "capacitor", f'c={self.c.compat_str()}')
        if self.ic is not None:
            netlister.add_ic(inst, [inst.symbol.p, inst.symbol.n], self.ic)

    @classmethod
    def discoverable_instances(cls):
        return [cls('1p')]

@public
class Ind(SimLeafCell):
    """Ideal inductor"""
    l = Parameter(R) #: Inductance in henry
    def ngspice_current_pins(self):
        return {"branch": "p", "i": "p"}

    @viewgen_noctx
    def symbol(self) -> Symbol:
        s = Symbol(cell=self)
        s.one(SymbolAnnotation.key_idx.query(AnnotationKind.CellName)).shown = False

        s.n = Pin(pos=Vec2R(2, 0), pintype=PinType.Inout, orient=South, show_arrow=False, show_label=False, rotate_label=False)
        s.p = Pin(pos=Vec2R(2, 4), pintype=PinType.Inout, orient=North, show_arrow=False, show_label=False, rotate_label=False)

        r=0.35
        s % SymbolArc(pos=Vec2R(2, 3-r), radius=R(r), angle_start=R(-0.25), angle_end=R(0.25))
        s % SymbolArc(pos=Vec2R(2, 3-(3*r)), radius=R(r), angle_start=R(-0.25), angle_end=R(0.25))
        s % SymbolArc(pos=Vec2R(2, 3-(5*r)), radius=R(r), angle_start=R(-0.25), angle_end=R(0.25))

        s % SymbolPoly(vertices=[Vec2R(2, 3), Vec2R(2, 4)])
        s % SymbolPoly(vertices=[Vec2R(2, 3-(6*r)), Vec2R(2, 0)])

        s.outline = Rect4R(lx=0, ly=0, ux=4, uy=4)
        return s

    def ngspice_netlist(self, netlister, inst):
        pins = [inst.symbol.p, inst.symbol.n]
        netlister.add(netlister.name_obj(inst, prefix="l"), netlister.portmap(inst, pins), f'l={self.l.compat_str()}')

    def vacask_current_pins(self):
        return {"branch": "p"}

    def vacask_netlist(self, netlister, inst):
        vacask_passive(netlister, inst, "l", "inductor", f'l={self.l.compat_str()}')

    @classmethod
    def discoverable_instances(cls):
        return [cls('1u')]

# Misc
# ====

@public
class Gnd(SimLeafCell):
    """Global ground connection"""
    def ngspice_current_pins(self):
        return {"branch": "p"}
    @viewgen_noctx
    def symbol(self) -> Symbol:
        s = Symbol(cell=self)
        s.one(SymbolAnnotation.key_idx.query(AnnotationKind.CellName)).shown = False

        s.p = Pin(pos=Vec2R(2, 4), pintype=PinType.Inout, orient=North, show_arrow=False, show_label=False, rotate_label=False)

        s % SymbolPoly(vertices=[Vec2R(2, 2.5), Vec2R(2, 4)])
        s % SymbolPoly(vertices=[Vec2R(1, 2.5), Vec2R(3, 2.5), Vec2R(2, 1),Vec2R(1, 2.5)])

        s.outline = Rect4R(lx=0, ly=0, ux=4, uy=4)
        return s

    def ngspice_netlist(self, netlister, inst):
        pins = [inst.symbol.p]
        netlister.add(netlister.name_obj(inst, prefix="v"), netlister.portmap(inst, pins), '0', f'dc 0')

    def vacask_current_pins(self):
        return {"branch": "p"}

    def vacask_netlist(self, netlister, inst):
        netlister.require_model("vsource", "vsource")
        netlister.add(netlister.name_obj(inst, prefix="v"),
            f"({netlister.portmap(inst, [inst.symbol.p])[0]} 0)", "vsource", "dc=0")

@public
class NoConn(SimLeafCell):
    """No connection"""
    @viewgen_noctx
    def symbol(self) -> Symbol:
        s = Symbol(cell=self)
        s.one(SymbolAnnotation.key_idx.query(AnnotationKind.CellName)).shown = False

        s.a = Pin(pos=Vec2R(0, 2), pintype=PinType.In, orient=West, show_arrow=False, show_label=False, rotate_label=False)

        s % SymbolPoly(vertices=[Vec2R(0, 2), Vec2R(2, 2)])
        s % SymbolPoly(vertices=[Vec2R(1.5, 2.5), Vec2R(2.5, 1.5)])
        s % SymbolPoly(vertices=[Vec2R(1.5, 1.5), Vec2R(2.5, 2.5)])

        s.outline = Rect4R(lx=0, ly=0, ux=4, uy=4)
        return s

    def ngspice_netlist(self, netlister, inst):
        # We need to name the instance, else highlevel.py raises an error at some point.
        netlister.name_obj(inst)
        # But nothing is added to the netlist.

    def vacask_netlist(self, netlister, inst):
        self.ngspice_netlist(netlister, inst)

# Voltage & current sources
# =========================

class AcStimulusMixin:
    """
    Mixin for independent sources that can carry a small-signal stimulus for
    AC analysis (SPICE "ac" specification), orthogonal to the DC/transient
    behavior of the source. In an AC analysis, the stimuli of all sources are
    superposed; typically exactly one source has ac_mag set (usually to 1).

    Subclasses must declare the ac_mag and ac_phase Parameters themselves,
    after their other Parameters: declaring them in this mixin would place
    them first in positional parameter order (inherited parameters precede
    newly declared ones), changing the meaning of e.g. Vdc('1').
    """
    def ngspice_current_pins(self):
        return {"branch": "p"}

    @staticmethod
    def ngspice_wave_args(args):
        """
        Format positional waveform arguments (e.g. for SIN/PULSE): trailing
        unset (None) arguments are omitted so ngspice's defaults apply,
        interior unset arguments are emitted as 0 placeholders.
        """
        args = list(args)
        while args and args[-1] is None:
            args.pop()
        return " ".join((R(0) if a is None else a).compat_str() for a in args)

    def ngspice_dc_spec(self):
        """
        The "dc ..." netlist fragment as list (for Netlister.add, which
        flattens list arguments), empty if dc is unset (ngspice then defaults
        to 0 or to the transient value at t=0). Requires a dc Parameter on
        the subclass.
        """
        if self.dc is None:
            return []
        return [f"dc {self.dc.compat_str()}"]

    def ngspice_ac_spec(self):
        """
        The "ac ..." netlist fragment as list (for Netlister.add, which
        flattens list arguments), empty if ac_mag is unset.
        """
        if self.ac_mag is None:
            return []
        spec = f"ac {self.ac_mag.compat_str()}"
        if self.ac_phase is not None:
            spec += f" {self.ac_phase.compat_str()}"
        return [spec]

    def vacask_current_pins(self):
        # vsource has a branch current, isource only an output variable.
        return {"branch": "p"} if self.spice_letter == "v" else {"i": "p"}

    def vacask_source(self, netlister, inst, *params):
        """
        Adds the source as VACASK vsource or isource (by spice_letter)
        with the given waveform parameters and the AC stimulus.
        """
        master = {"v": "vsource", "i": "isource"}[self.spice_letter]
        netlister.require_model(master, master)
        ac = []
        if self.ac_mag is not None:
            ac.append(f"mag={self.ac_mag.compat_str()}")
            if self.ac_phase is not None:
                ac.append(f"phase={self.ac_phase.compat_str()}")
        netlister.add(
            netlister.name_obj(inst, prefix=self.spice_letter),
            netlister.terminals(inst, [inst.symbol.p, inst.symbol.n]),
            master, *params, *ac)

    @staticmethod
    def vacask_params(**params) -> list[str]:
        """name=value parameters of the set (not None) values."""
        return [f"{k}={R(v).compat_str()}" for k, v in params.items() if v is not None]

@public
class Vdc(AcStimulusMixin, SimLeafCell):
    """DC voltage source"""
    spice_letter = "v"
    dc = Parameter(R, optional=True) #: DC voltage in volt; 0 if unset.
    ac_mag = Parameter(R, optional=True) #: AC magnitude for small-signal (AC) analysis; no AC stimulus if unset.
    ac_phase = Parameter(R, optional=True) #: AC phase in degrees; 0 if unset.

    @viewgen_noctx
    def symbol(self) -> Symbol:
        s = Symbol(cell=self)
        s.one(SymbolAnnotation.key_idx.query(AnnotationKind.CellName)).shown = False

        s.n = Pin(pos=Vec2R(2, 0), pintype=PinType.Inout, orient=South, show_arrow=False, show_label=False, rotate_label=False)
        s.p = Pin(pos=Vec2R(2, 4), pintype=PinType.Inout, orient=North, show_arrow=False, show_label=False, rotate_label=False)

        #Kreis
        s % SymbolArc(pos=Vec2R(2, 2), radius=R(1))

        #Linien
        s % SymbolPoly(vertices=[Vec2R(2, 3), Vec2R(2, 4)])
        s % SymbolPoly(vertices=[Vec2R(2, 1), Vec2R(2, 0)])

        
        #+
        s % SymbolPoly(vertices=[Vec2R(2, 2.2), Vec2R(2, 2.8)])
        s % SymbolPoly(vertices=[Vec2R(1.7, 2.5), Vec2R(2.3, 2.5)])
        #-
        s % SymbolPoly(vertices=[Vec2R(1.65, 1.5), Vec2R(2.35, 1.5)])

        s.outline = Rect4R(lx=0, ly=0, ux=4, uy=4)
        return s

    def ngspice_netlist(self, netlister, inst):
        pins = [inst.symbol.p, inst.symbol.n]
        netlister.add(
            netlister.name_obj(inst, prefix="v"),
            netlister.portmap(inst, pins),
            self.ngspice_dc_spec(),
            self.ngspice_ac_spec(),
        )

    def vacask_netlist(self, netlister, inst):
        self.vacask_source(netlister, inst, *self.vacask_params(dc=self.dc))

    @classmethod
    def discoverable_instances(cls):
        return [cls('1')]

@public
class Idc(AcStimulusMixin, SimLeafCell):
    """DC current source"""
    spice_letter = "i"
    dc = Parameter(R, optional=True) #: DC current in ampere; 0 if unset.
    ac_mag = Parameter(R, optional=True) #: AC magnitude for small-signal (AC) analysis; no AC stimulus if unset.
    ac_phase = Parameter(R, optional=True) #: AC phase in degrees; 0 if unset.

    @viewgen_noctx
    def symbol(self) -> Symbol:
        s = Symbol(cell=self)
        s.one(SymbolAnnotation.key_idx.query(AnnotationKind.CellName)).shown = False

        s.n = Pin(pos=Vec2R(2, 0), pintype=PinType.Inout, orient=South, show_arrow=False, show_label=False, rotate_label=False)
        s.p = Pin(pos=Vec2R(2, 4), pintype=PinType.Inout, orient=North, show_arrow=False, show_label=False, rotate_label=False)
    
        s % SymbolPoly(vertices=[Vec2R(2, 3), Vec2R(2, 4)])
        s % SymbolPoly(vertices=[Vec2R(2, 1), Vec2R(2, 0)])
        s % SymbolArc(pos=Vec2R(2, 2), radius=R(1))

        # Arrow:
        b = Vec2R(2, 1.25)
        s % SymbolPoly(vertices=[b, Vec2R(2, 2.75)])
        s % SymbolPoly(vertices=[b + Vec2R(-0.5, 0.5), b, b + Vec2R(0.5, 0.5)])

        s.outline = Rect4R(lx=0, ly=0, ux=4, uy=4)
        return s

    def ngspice_netlist(self, netlister, inst):
        pins = [inst.symbol.p, inst.symbol.n]
        netlister.add(
            netlister.name_obj(inst, prefix="i"),
            netlister.portmap(inst, pins),
            self.ngspice_dc_spec(),
            self.ngspice_ac_spec(),
        )

    def vacask_netlist(self, netlister, inst):
        self.vacask_source(netlister, inst, *self.vacask_params(dc=self.dc))

    @classmethod
    def discoverable_instances(cls):
        return [cls('1u')]

class PwlMixin(Cell):
    """
    Mixin for piecewise linear (SPICE PWL) sources, providing the pwl
    Parameter. Unlike the plain AcStimulusMixin, this mixin subclasses
    Cell, because _class_params only collects Parameters from Cell-family
    bases. The inherited pwl thereby comes first in positional parameter
    order, which is intended: the waveform is the principal parameter of
    a PWL source.
    """
    @staticmethod
    def pwl_waveform(points) -> tuple:
        """
        Canonicalize a PWL waveform to a tuple of (R, R) pairs, so that
        equal waveforms always yield the same Cell instance regardless of
        how their values were spelled.
        """
        return tuple((R(t), R(v)) for t, v in points)

    @staticmethod
    def pwl_waveform_repr(points) -> str:
        """
        Repr form of a canonical PWL waveform, abbreviating the R values
        to their compat strings, which pwl_waveform coerces back at
        instantiation.
        """
        inner = ", ".join(f"({str(t)!r}, {str(v)!r})" for t, v in points)
        return f"({inner},)" if len(points) == 1 else f"({inner})"

    pwl = Parameter(tuple, factory=pwl_waveform, value_repr=pwl_waveform_repr) #: Tuple of (time, value) tuples defining the waveform.

    @staticmethod
    def hide_pwl_annotation(s: Symbol):
        """Hides the pwl parameter in the annotation block: waveform data is too long for it."""
        s.one(SymbolAnnotation.key_idx.query('pwl')).shown = False

    def ngspice_pwl_spec(self) -> str:
        """The PWL(...) netlist fragment from the canonical waveform."""
        args = " ".join(x.compat_str() for point in self.pwl for x in point)
        return f"PWL({args})"

    def vacask_netlist(self, netlister, inst):
        wave = ", ".join(x.compat_str() for point in self.pwl for x in point)
        self.vacask_source(netlister, inst, 'type="pwl"', f"wave=[{wave}]")

@public
class Vpwl(AcStimulusMixin, PwlMixin, SimLeafCell):
    """Piecewise linear voltage source (SPICE PWL)."""
    spice_letter = "v"
    ac_mag = Parameter(R, optional=True) #: AC magnitude for small-signal (AC) analysis; no AC stimulus if unset.
    ac_phase = Parameter(R, optional=True) #: AC phase in degrees; 0 if unset.

    @viewgen_noctx
    def symbol(self) -> Symbol:
        """ Defines the schematic symbol for the PWL source. """
        s = Symbol(cell=self)
        s.one(SymbolAnnotation.key_idx.query(AnnotationKind.CellName)).shown = False
        self.hide_pwl_annotation(s)

        s.n = Pin(pos=Vec2R(2, 0), pintype=PinType.Inout, orient=South, show_arrow=False, show_label=False, rotate_label=False)
        s.p = Pin(pos=Vec2R(2, 4), pintype=PinType.Inout, orient=North, show_arrow=False, show_label=False, rotate_label=False)

        s % SymbolArc(pos=Vec2R(2, 2), radius=R(1))

        s % SymbolPoly(vertices=[Vec2R(2, 3), Vec2R(2, 4)]) # To positive pin
        s % SymbolPoly(vertices=[Vec2R(2, 1), Vec2R(2, 0)]) # To negative pin

        s % SymbolPoly(vertices=[
            Vec2R(1.4, 1.8),
            Vec2R(1.7, 2.4),
            Vec2R(2.0, 1.6),
            Vec2R(2.3, 2.4),
            Vec2R(2.6, 2.4),

        ])
        #+
        s % SymbolPoly(vertices=[Vec2R(2, 2.3), Vec2R(2, 2.9)])
        s % SymbolPoly(vertices=[Vec2R(1.7, 2.6), Vec2R(2.3, 2.6)])
        #-
        s % SymbolPoly(vertices=[Vec2R(1.65, 1.3), Vec2R(2.35, 1.3)])

        s.outline = Rect4R(lx=0, ly=0, ux=4, uy=4)
        return s

    def ngspice_netlist(self, netlister, inst):
        pins = [inst.symbol.p, inst.symbol.n]

        netlister.add(
            netlister.name_obj(inst, prefix="v"),
            netlister.portmap(inst, pins),
            self.ngspice_ac_spec(),
            self.ngspice_pwl_spec()
        )

    @classmethod
    def discoverable_instances(cls):
        return [cls(pwl=((0, 0), ("1u", 1)))]

def vacask_pulse_netlist(cell, netlister, inst):
    """
    VACASK netlisting of the pulse sources Vpulse and Ipulse. VACASK's
    defaults for unset times differ from ngspice's, whose depend on the
    transient analysis: without pulse_width, the pulse stays at
    pulsed_value (ngspice: width tstop), an unset fall_time equals the rise
    time (ngspice: tstep; VACASK would not fall at all).
    """
    rise = cell.rise_time
    fall = None
    if cell.pulse_width is not None:
        fall = cell.rise_time if cell.fall_time is None else cell.fall_time
        if fall is None:
            fall = rise = R("1n") # VACASK's default rise time
    cell.vacask_source(netlister, inst, 'type="pulse"', *cell.vacask_params(
        val0=cell.initial_value, val1=cell.pulsed_value, delay=cell.delay_time,
        rise=rise, fall=fall, width=cell.pulse_width, period=cell.period))

@public
class Vpulse(AcStimulusMixin, SimLeafCell):
    """Pulse voltage source (SPICE PULSE)."""
    spice_letter = "v"
    initial_value = Parameter(R, optional=True) #: Voltage before pulse; 0 if unset.
    pulsed_value = Parameter(R) #: Voltage during pulse.
    delay_time = Parameter(R, optional=True) #: Delay before first pulse; 0 if unset.
    rise_time = Parameter(R, optional=True) #: Rise time; ngspice default if unset.
    fall_time = Parameter(R, optional=True) #: Fall time; ngspice default if unset.
    pulse_width = Parameter(R, optional=True) #: Pulse width; ngspice default if unset.
    period = Parameter(R, optional=True) #: Repetition period; ngspice default if unset.
    ac_mag = Parameter(R, optional=True) #: AC magnitude for small-signal (AC) analysis; no AC stimulus if unset.
    ac_phase = Parameter(R, optional=True) #: AC phase in degrees; 0 if unset.

    @viewgen_noctx
    def symbol(self) -> Symbol:
        s = Symbol(cell=self)

        s.n = Pin(pos=Vec2R(2, 0), pintype=PinType.Inout, orient=South, show_arrow=False, show_label=False, rotate_label=False)
        s.p = Pin(pos=Vec2R(2, 4), pintype=PinType.Inout, orient=North, show_arrow=False, show_label=False, rotate_label=False)

        s % SymbolArc(pos=Vec2R(2, 2), radius=R(1))

        s % SymbolPoly(vertices=[Vec2R(2, 3), Vec2R(2, 4)])  # To positive pin 'p'
        s % SymbolPoly(vertices=[Vec2R(2, 1), Vec2R(2, 0)])  # To negative pin 'n'

        # Pulse symbol
        s % SymbolPoly(vertices=[
            Vec2R(1.5, 1.75),
            Vec2R(1.5, 2.25),
            Vec2R(2.0, 2.25),
            Vec2R(2.0, 1.75),
            Vec2R(2.5, 1.75),
            Vec2R(2.5, 2.25)
        ])


        # +
        s % SymbolPoly(vertices=[Vec2R(2, 2.55), Vec2R(2, 2.95)]) # Vertical bar
        s % SymbolPoly(vertices=[Vec2R(1.8, 2.75), Vec2R(2.2, 2.75)]) # Horizontal bar
        # -
        s % SymbolPoly(vertices=[Vec2R(1.8, 1.2), Vec2R(2.2, 1.2)]) # Horizontal bar

        s.outline = Rect4R(lx=0, ly=0, ux=4, uy=4)
        return s

    def ngspice_netlist(self, netlister, inst):
        pins = [inst.symbol.p, inst.symbol.n]

        tran_spec = "PULSE({})".format(self.ngspice_wave_args([
            self.initial_value, self.pulsed_value, self.delay_time,
            self.rise_time, self.fall_time, self.pulse_width, self.period,
        ]))

        netlister.add(
            netlister.name_obj(inst, prefix="v"),
            netlister.portmap(inst, pins),
            [] if self.initial_value is None else [f"dc {self.initial_value.compat_str()}"],
            self.ngspice_ac_spec(),
            tran_spec
        )

    def vacask_netlist(self, netlister, inst):
        vacask_pulse_netlist(self, netlister, inst)

    @classmethod
    def discoverable_instances(cls):
        return [cls(pulsed_value=1)]

@public
class Vsin(AcStimulusMixin, SimLeafCell):
    """Sinusoidal voltage source (SPICE SIN)."""
    spice_letter = "v"
    dc = Parameter(R, optional=True) #: DC offset; 0 if unset.
    amplitude = Parameter(R) #: Peak amplitude of the sinusoid (transient analysis only).
    freq = Parameter(R) #: Frequency in Hz.
    delay = Parameter(R, optional=True) #: Delay before start of sinusoid; 0 if unset.
    damping = Parameter(R, optional=True) #: Exponential damping factor; 0 if unset.
    ac_mag = Parameter(R, optional=True) #: AC magnitude for small-signal (AC) analysis; no AC stimulus if unset.
    ac_phase = Parameter(R, optional=True) #: AC phase in degrees; 0 if unset.

    @viewgen_noctx
    def symbol(self) -> Symbol:
        s = Symbol(cell=self)

        s.n = Pin(pos=Vec2R(2, 0), pintype=PinType.Inout, orient=South, show_arrow=False, show_label=False, rotate_label=False)
        s.p = Pin(pos=Vec2R(2, 4), pintype=PinType.Inout, orient=North, show_arrow=False, show_label=False, rotate_label=False)

        s % SymbolArc(pos=Vec2R(2, 2), radius=R(1))

        s % SymbolPoly(vertices=[Vec2R(2, 3), Vec2R(2, 4)]) # To positive pin 'p'
        s % SymbolPoly(vertices=[Vec2R(2, 1), Vec2R(2, 0)]) # To negative pin 'n'

        sine_wave_points = [
            Vec2R(1.2 + 0.1 * t, 2.0 + 0.6 * math.sin(math.pi * t / 4))
            for t in range(17)
        ]
        s % SymbolPoly(vertices=sine_wave_points)

        # +
        s % SymbolPoly(vertices=[Vec2R(2, 2.5), Vec2R(2, 2.9)]) # Vertical bar
        s % SymbolPoly(vertices=[Vec2R(1.8, 2.75), Vec2R(2.2, 2.75)]) # Horizontal bar
        # -
        s % SymbolPoly(vertices=[Vec2R(1.8, 1.2), Vec2R(2.2, 1.2)]) # Horizontal bar

        s.outline = Rect4R(lx=0, ly=0, ux=4, uy=4)
        return s

    def ngspice_netlist(self, netlister, inst):
        pins = [inst.symbol.p, inst.symbol.n]

        tran_spec = "SIN({})".format(self.ngspice_wave_args([
            self.dc, self.amplitude, self.freq, self.delay, self.damping,
        ]))

        netlister.add(
            netlister.name_obj(inst, prefix="v"),
            netlister.portmap(inst, pins),
            self.ngspice_dc_spec(),
            self.ngspice_ac_spec(),
            tran_spec
        )

    def vacask_netlist(self, netlister, inst):
        # The amplitude has no default here, while VACASK's is 1.
        self.vacask_source(netlister, inst, 'type="sine"', *self.vacask_params(
            sinedc=self.dc, ampl=self.amplitude, freq=self.freq,
            delay=self.delay, theta=self.damping))

    @classmethod
    def discoverable_instances(cls):
        return [cls(amplitude=1, freq="1k")]

@public
class Ipwl(AcStimulusMixin, PwlMixin, SimLeafCell):
    """Piecewise linear current source (SPICE PWL)."""
    spice_letter = "i"
    ac_mag = Parameter(R, optional=True) #: AC magnitude for small-signal (AC) analysis; no AC stimulus if unset.
    ac_phase = Parameter(R, optional=True) #: AC phase in degrees; 0 if unset.

    @viewgen_noctx
    def symbol(self) -> Symbol:
        """ Defines the schematic symbol for the PWL current source. """
        s = Symbol(cell=self)
        s.one(SymbolAnnotation.key_idx.query(AnnotationKind.CellName)).shown = False
        self.hide_pwl_annotation(s)

        s.p = Pin(pos=Vec2R(2, 4), pintype=PinType.Inout, orient=North, show_arrow=False, show_label=False, rotate_label=False)
        s.n = Pin(pos=Vec2R(2, 0), pintype=PinType.Inout, orient=South, show_arrow=False, show_label=False, rotate_label=False)

        s % SymbolArc(pos=Vec2R(2, 2), radius=R(1))
        s % SymbolPoly(vertices=[Vec2R(2, 3), Vec2R(2, 4)]) # To positive pin 'p'
        s % SymbolPoly(vertices=[Vec2R(2, 1), Vec2R(2, 0)]) # To negative pin 'n'

        s % SymbolPoly(vertices=[
            Vec2R(1.4, 1.7),
            Vec2R(1.7, 2.3),
            Vec2R(2.0, 1.5),
            Vec2R(2.3, 2.3),
            Vec2R(2.6, 2.3),
        ])

        arrow_tip_y = 2.7
        arrow_base_y = 2.3
        arrow_barb_y = 2.5
        arrow_width = 0.2

        # Shaft
        s % SymbolPoly(vertices=[Vec2R(2, arrow_base_y), Vec2R(2, arrow_tip_y)])
        # Head
        s % SymbolPoly(vertices=[
            Vec2R(2 - arrow_width, arrow_barb_y), # Left barb base
            Vec2R(2, arrow_tip_y),                # Tip
            Vec2R(2 + arrow_width, arrow_barb_y)  # Right barb base
        ])

        s.outline = Rect4R(lx=0, ly=0, ux=4, uy=4)
        return s

    def ngspice_netlist(self, netlister, inst):
        pins = [inst.symbol.p, inst.symbol.n]

        netlister.add(
            netlister.name_obj(inst, prefix="i"),
            netlister.portmap(inst, pins),
            self.ngspice_ac_spec(),
            self.ngspice_pwl_spec()
        )

    @classmethod
    def discoverable_instances(cls):
        return [cls(pwl=((0, 0), ("1u", "1m")))]

@public
class Ipulse(AcStimulusMixin, SimLeafCell):
    """Pulse current source (SPICE PULSE)."""
    spice_letter = "i"
    initial_value = Parameter(R, optional=True) #: Current before pulse; 0 if unset.
    pulsed_value = Parameter(R) #: Current during pulse.
    delay_time = Parameter(R, optional=True) #: Delay before first pulse; 0 if unset.
    rise_time = Parameter(R, optional=True) #: Rise time; ngspice default if unset.
    fall_time = Parameter(R, optional=True) #: Fall time; ngspice default if unset.
    pulse_width = Parameter(R, optional=True) #: Pulse width; ngspice default if unset.
    period = Parameter(R, optional=True) #: Repetition period; ngspice default if unset.
    ac_mag = Parameter(R, optional=True) #: AC magnitude for small-signal (AC) analysis; no AC stimulus if unset.
    ac_phase = Parameter(R, optional=True) #: AC phase in degrees; 0 if unset.

    @viewgen_noctx
    def symbol(self) -> Symbol:
        s = Symbol(cell=self)

        s.n = Pin(pos=Vec2R(2, 0), pintype=PinType.Inout, orient=South, show_arrow=False, show_label=False, rotate_label=False)
        s.p = Pin(pos=Vec2R(2, 4), pintype=PinType.Inout, orient=North, show_arrow=False, show_label=False, rotate_label=False)

        # Draw the symbol
        # Circle
        s % SymbolArc(pos=Vec2R(2, 2), radius=R(1))

        # Lines
        s % SymbolPoly(vertices=[Vec2R(2, 3), Vec2R(2, 4)]) # To positive pin 'p'
        s % SymbolPoly(vertices=[Vec2R(2, 1), Vec2R(2, 0)]) # To negative pin 'n'

        # Pulse symbol
        s % SymbolPoly(vertices=[
            Vec2R(1.5, 1.3),
            Vec2R(1.5, 2.3),
            Vec2R(2.0, 2.3),
            Vec2R(2.0, 1.3),
            Vec2R(2.5, 1.3),
            Vec2R(2.5, 2.3)
        ])

        # Arrow pointing UP (from n towards p)
        arrow_tip_y = 3.0
        arrow_base_y = 2.5
        arrow_barb_y = 2.7
        arrow_width = 0.3
        s % SymbolPoly(vertices=[Vec2R(2, arrow_base_y), Vec2R(2, arrow_tip_y)]) # Shaft
        s % SymbolPoly(vertices=[
            Vec2R(2 - arrow_width, arrow_barb_y), # Left barb base
            Vec2R(2, arrow_tip_y),                # Tip
            Vec2R(2 + arrow_width, arrow_barb_y)  # Right barb base
        ])

        s.outline = Rect4R(lx=0, ly=0, ux=4, uy=4)
        return s

    def ngspice_netlist(self, netlister, inst):
        pins = [inst.symbol.p, inst.symbol.n]

        tran_spec = "PULSE({})".format(self.ngspice_wave_args([
            self.initial_value, self.pulsed_value, self.delay_time,
            self.rise_time, self.fall_time, self.pulse_width, self.period,
        ]))

        netlister.add(
            netlister.name_obj(inst, prefix="i"),
            netlister.portmap(inst, pins),
            [] if self.initial_value is None else [f"dc {self.initial_value.compat_str()}"],
            self.ngspice_ac_spec(),
            tran_spec
        )

    def vacask_netlist(self, netlister, inst):
        vacask_pulse_netlist(self, netlister, inst)

    @classmethod
    def discoverable_instances(cls):
        return [cls(pulsed_value="1m")]

@public
class Isin(AcStimulusMixin, SimLeafCell):
    """Sinusoidal current source (SPICE SIN)."""
    spice_letter = "i"
    dc = Parameter(R, optional=True) #: DC offset; 0 if unset.
    amplitude = Parameter(R) #: Peak amplitude of the sinusoid (transient analysis only).
    freq = Parameter(R) #: Frequency in Hz.
    delay = Parameter(R, optional=True) #: Delay before start of sinusoid; 0 if unset.
    damping = Parameter(R, optional=True) #: Exponential damping factor; 0 if unset.
    ac_mag = Parameter(R, optional=True) #: AC magnitude for small-signal (AC) analysis; no AC stimulus if unset.
    ac_phase = Parameter(R, optional=True) #: AC phase in degrees; 0 if unset.

    @viewgen_noctx
    def symbol(self) -> Symbol:
        s = Symbol(cell=self)

        s.n = Pin(pos=Vec2R(2, 0), pintype=PinType.Inout, orient=South, show_arrow=False, show_label=False, rotate_label=False)
        s.p = Pin(pos=Vec2R(2, 4), pintype=PinType.Inout, orient=North, show_arrow=False, show_label=False, rotate_label=False)

        # Circle
        s % SymbolArc(pos=Vec2R(2, 2), radius=R(1))

        # Lines
        s % SymbolPoly(vertices=[Vec2R(2, 3), Vec2R(2, 4)]) # To positive pin 'p'
        s % SymbolPoly(vertices=[Vec2R(2, 1), Vec2R(2, 0)]) # To negative pin 'n'

        # Sinusoidal symbol
        sine_wave_points = [
            Vec2R(1.2 + 0.1 * t, 1.9 + 0.6 * math.sin(math.pi * t / 4))
            for t in range(17)
        ]
        s % SymbolPoly(vertices=sine_wave_points)

        # Arrow pointing UP
        arrow_tip_y = 3.0
        arrow_base_y = 2.5
        arrow_barb_y = 2.7
        arrow_width = 0.3

        s % SymbolPoly(vertices=[Vec2R(2, arrow_base_y), Vec2R(2, arrow_tip_y)]) # Shaft
        s % SymbolPoly(vertices=[
            Vec2R(2 - arrow_width, arrow_barb_y), # Left barb base
            Vec2R(2, arrow_tip_y),                # Tip
            Vec2R(2 + arrow_width, arrow_barb_y)  # Right barb base
        ])

        s.outline = Rect4R(lx=0, ly=0, ux=4, uy=4)
        return s

    def ngspice_netlist(self, netlister, inst):
        pins = [inst.symbol.p, inst.symbol.n]

        tran_spec = "SIN({})".format(self.ngspice_wave_args([
            self.dc, self.amplitude, self.freq, self.delay, self.damping,
        ]))

        netlister.add(
            netlister.name_obj(inst, prefix="i"),
            netlister.portmap(inst, pins),
            self.ngspice_dc_spec(),
            self.ngspice_ac_spec(),
            tran_spec
        )

    def vacask_netlist(self, netlister, inst):
        # The amplitude has no default here, while VACASK's is 1.
        self.vacask_source(netlister, inst, 'type="sine"', *self.vacask_params(
            sinedc=self.dc, ampl=self.amplitude, freq=self.freq,
            delay=self.delay, theta=self.damping))

    @classmethod
    def discoverable_instances(cls):
        return [cls(amplitude="1m", freq="1k")]

# Dependent & behavioral sources
# ==============================

def diamond_source_symbol(cell, voltage_out: bool) -> Symbol:
    """
    Symbol of a dependent source: a diamond with output pins p (north) and
    n (south), marked with +/- (voltage output) or an arrow (current output).
    """
    s = Symbol(cell=cell)
    s.one(SymbolAnnotation.key_idx.query(AnnotationKind.CellName)).shown = False

    s.n = Pin(pos=Vec2R(2, 0), pintype=PinType.Inout, orient=South, show_arrow=False, show_label=False, rotate_label=False)
    s.p = Pin(pos=Vec2R(2, 4), pintype=PinType.Inout, orient=North, show_arrow=False, show_label=False, rotate_label=False)

    s % SymbolPoly(vertices=[Vec2R(2, 1), Vec2R(3, 2), Vec2R(2, 3), Vec2R(1, 2), Vec2R(2, 1)])
    s % SymbolPoly(vertices=[Vec2R(2, 3), Vec2R(2, 4)])
    s % SymbolPoly(vertices=[Vec2R(2, 1), Vec2R(2, 0)])

    if voltage_out:
        s % SymbolPoly(vertices=[Vec2R(2, 2.3), Vec2R(2, 2.7)])
        s % SymbolPoly(vertices=[Vec2R(1.8, 2.5), Vec2R(2.2, 2.5)])
        s % SymbolPoly(vertices=[Vec2R(1.8, 1.5), Vec2R(2.2, 1.5)])
    else:
        b = Vec2R(2, 1.4)
        s % SymbolPoly(vertices=[b, Vec2R(2, 2.6)])
        s % SymbolPoly(vertices=[b + Vec2R(-0.3, 0.3), b, b + Vec2R(0.3, 0.3)])

    s.outline = Rect4R(lx=0, ly=0, ux=4, uy=4)
    return s

class DependentSource(SimLeafCell):
    """
    Common base of the linear dependent sources, with output pins p, n and
    control pins cp, cn.
    """
    gain = Parameter(R) #: Gain; unit depends on the subclass (V/V, A/V, V/A or A/A).

    @property
    @abstractmethod
    def spice_letter(self) -> str:
        """SPICE element letter: e, g, h or f."""

    @property
    @abstractmethod
    def voltage_out(self) -> bool:
        """True for voltage output (E, H), False for current output (G, F)."""

    @property
    @abstractmethod
    def current_ctrl(self) -> bool:
        """True if controlled by the current through cp/cn (H, F)."""

    def ngspice_current_pins(self):
        return {"branch": "p"}

    @viewgen_noctx
    def symbol(self) -> Symbol:
        s = diamond_source_symbol(self, self.voltage_out)

        s.cp = Pin(pos=Vec2R(0, 3), pintype=PinType.Inout, orient=West, show_arrow=False, show_label=False, rotate_label=False)
        s.cn = Pin(pos=Vec2R(0, 1), pintype=PinType.Inout, orient=West, show_arrow=False, show_label=False, rotate_label=False)

        if self.current_ctrl:
            # Series branch from cp to cn with arrow:
            s % SymbolPoly(vertices=[Vec2R(0, 3), Vec2R(0.5, 3), Vec2R(0.5, 1), Vec2R(0, 1)])
            b = Vec2R(0.5, 1.7)
            s % SymbolPoly(vertices=[b + Vec2R(-0.25, 0.25), b, b + Vec2R(0.25, 0.25)])
        else:
            # Stubs with +/- of the control voltage:
            s % SymbolPoly(vertices=[Vec2R(0, 3), Vec2R(0.5, 3)])
            s % SymbolPoly(vertices=[Vec2R(0, 1), Vec2R(0.5, 1)])
            s % SymbolPoly(vertices=[Vec2R(0.5, 2.3), Vec2R(0.5, 2.7)])
            s % SymbolPoly(vertices=[Vec2R(0.3, 2.5), Vec2R(0.7, 2.5)])
            s % SymbolPoly(vertices=[Vec2R(0.3, 1.5), Vec2R(0.7, 1.5)])

        return s

    def ngspice_netlist(self, netlister, inst):
        out = netlister.portmap(inst, [inst.symbol.p, inst.symbol.n])
        ctrl = netlister.portmap(inst, [inst.symbol.cp, inst.symbol.cn])
        if self.current_ctrl:
            # SPICE H/F sources refer to the current through a voltage
            # source: a 0 V sense source between cp and cn.
            sense = netlister.name_sense(inst, inst.symbol.cp)
            netlister.add(sense, ctrl, '0')
            ctrl = [sense]
        netlister.add(
            netlister.name_obj(inst, prefix=self.spice_letter),
            out, ctrl, self.gain.compat_str(),
        )

    def vacask_current_pins(self):
        # Voltage outputs have a branch current, current outputs only an
        # output variable.
        return {"branch": "p"} if self.voltage_out else {"i": "p"}

    def vacask_netlist(self, netlister, inst):
        master = {"e": "vcvs", "g": "vccs", "h": "ccvs", "f": "cccs"}[self.spice_letter]
        netlister.require_model(master, master)
        params = [f"gain={self.gain.compat_str()}"]
        if self.current_ctrl:
            # Controlled by the branch current of a 0 V sense source between
            # cp and cn, as in ngspice_netlist.
            sense = netlister.name_sense(inst, inst.symbol.cp)
            netlister.require_model("vsource", "vsource")
            netlister.add(sense, netlister.terminals(inst, [inst.symbol.cp, inst.symbol.cn]),
                "vsource", "dc=0")
            pins = [inst.symbol.p, inst.symbol.n]
            params.append(f'ctlinst="{sense}"')
        else:
            pins = [inst.symbol.p, inst.symbol.n, inst.symbol.cp, inst.symbol.cn]
        netlister.add(netlister.name_obj(inst, prefix=self.spice_letter),
            netlister.terminals(inst, pins), master, *params)

    @classmethod
    def discoverable_instances(cls):
        if inspect.isabstract(cls):
            return []
        return [cls(1)]

@public
class Vcvs(DependentSource):
    """
    Voltage-controlled voltage source (SPICE E):
    V(p)-V(n) = gain * (V(cp)-V(cn)), gain in V/V.
    """
    spice_letter = "e"
    voltage_out = True
    current_ctrl = False

@public
class Vccs(DependentSource):
    """
    Voltage-controlled current source (SPICE G): the current
    gain * (V(cp)-V(cn)) flows into p, through the source and out of n;
    gain in A/V.
    """
    spice_letter = "g"
    voltage_out = False
    current_ctrl = False

@public
class Ccvs(DependentSource):
    """
    Current-controlled voltage source (SPICE H): V(p)-V(n) = gain * I,
    gain in V/A. I flows into cp and out of cn, so cp/cn must be in series
    with the controlling branch. I is stored as current of pin cp.
    """
    spice_letter = "h"
    voltage_out = True
    current_ctrl = True

@public
class Cccs(DependentSource):
    """
    Current-controlled current source (SPICE F): the current gain * I flows
    into p, through the source and out of n; gain in A/A. I flows into cp
    and out of cn, so cp/cn must be in series with the controlling branch.
    I is stored as current of pin cp.
    """
    spice_letter = "f"
    voltage_out = False
    current_ctrl = True

class ExprSource(SimLeafCell):
    """
    Common base of the behavioral sources Iexpr and Vexpr (ngspice B
    source). The expression refers to the cell's own pins by name, e.g.
    V(p) or V(p,n). Everything else (time, temper, functions such as max,
    exp, ln) is passed to ngspice unchanged.
    """
    expr = Parameter(str) #: ngspice expression, e.g. "1m*max(V(p,n)-3.3,0)".

    @property
    @abstractmethod
    def quantity(self) -> str:
        """Output quantity: "I" for current, "V" for voltage."""

    def ngspice_current_pins(self):
        return {"branch": "p"}

    @viewgen_noctx
    def symbol(self) -> Symbol:
        return diamond_source_symbol(self, self.quantity == "V")

    def ngspice_expr(self, nets: dict[str, str]) -> str:
        """Returns expr with pin names inside V(...) replaced by nets[pin]."""
        def replace(m):
            names = [name.strip() for name in m.group(1).split(",")]
            for name in names:
                if name not in nets:
                    raise ValueError(f"{self}: unknown pin {name!r} in V(...) of expr.")
            return "V(" + ",".join(nets[name] for name in names) + ")"
        return re.sub(r"\b[vV]\s*\(([^()]*)\)", replace, self.expr)

    def ngspice_netlist(self, netlister, inst):
        pins = [inst.symbol.p, inst.symbol.n]
        nets = netlister.portmap(inst, pins)
        netlister.add(
            netlister.name_obj(inst, prefix="b"),
            nets,
            f"{self.quantity}={self.ngspice_expr(dict(zip(['p', 'n'], nets)))}",
        )

    def vacask_netlist(self, netlister, inst):
        from ..sim import SimulatorUnsupported
        raise SimulatorUnsupported(f"{self}: expr is in ngspice syntax, which VACASK does not support.")

    @classmethod
    def discoverable_instances(cls):
        if inspect.isabstract(cls):
            return []
        return [cls("1m")]

@public
class Iexpr(ExprSource):
    """
    Behavioral current source (ngspice B source with I=expr). The current
    flows into p, through the source and out of n (as for Idc).
    """
    quantity = "I"

@public
class Vexpr(ExprSource):
    """Behavioral voltage source (ngspice B source with V=expr): V(p)-V(n)"""
    quantity = "V"
