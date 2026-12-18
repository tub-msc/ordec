# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

"""
Currently only supports generation of Symbols from LEF. In the future, it should
also generate frame views (Layouts for routing).
"""


from functools import partial
from collections import OrderedDict
from typing import Any

from .core import *

def lef_discover(path, extlib: 'ExtLibrary'):
    import sc_leflib

    lef_data = sc_leflib.parse(str(path))
    symbol_specs = lef_symbol_specs(lef_data)
    symbol_funcs = {}
    for cell_name, pin_spec in symbol_specs.items():
        symbol_funcs[cell_name] = partial(
            create_symbol,
            extlib=extlib,
            name=cell_name,
            port_spec=pin_spec
        )
    return symbol_funcs


def norm_direction(direction: Any) -> str:
    d = str(direction).strip().lower()
    if d in ('input', 'in'):
        return 'input'
    if d in ('output', 'out'):
        return 'output'
    return 'inout'


def dir_to_pintype(direction: str) -> PinType:
    if direction == 'input':
        return PinType.In
    if direction == 'output':
        return PinType.Out
    return PinType.Inout


def dir_to_orient(direction: str) -> D4:
    if direction == 'input':
        return Orientation.West
    if direction == 'output':
        return Orientation.East
    return Orientation.North


def macro_pins(macro: dict[str, Any]) -> OrderedDict[str, tuple[str, int]]:
    pins = OrderedDict()
    for pin_name, pin_data in macro.get('pins', {}).items():
        pins[pin_name] = (norm_direction(pin_data.get('direction', 'inout')), 1)
    return pins


def lef_symbol_specs(lef_data: dict[str, Any]) -> OrderedDict[str, OrderedDict[str, tuple[str, int]]]:
    """Pin specs per macro of an sc_leflib.parse() result, skipping macros without pins."""
    symbol_specs = OrderedDict()
    for name, macro in lef_data.get('macros', {}).items():
        pin_spec = macro_pins(macro)
        if pin_spec:
            symbol_specs[name] = pin_spec
    if not symbol_specs:
        raise ValueError("No LEF cells with pins found.")
    return symbol_specs


def create_symbol(extlib: 'ExtLibrary', name: str, port_spec: OrderedDict[str, tuple[str, int]]) -> Symbol:
    sym = Symbol(cell=extlib[name])
    sym.one(SymbolAnnotation.key_idx.query(AnnotationKind.CellName)).value = name
    for port_name, (direction, width) in port_spec.items():
        pin_kwargs = {
            'pintype': dir_to_pintype(direction),
            'orient': dir_to_orient(direction),
        }
        if width == 1:
            sym[port_name] = Pin(**pin_kwargs)
        else:
            sym[port_name] = PathNode()
            for i in range(width):
                sym[port_name][i] = Pin(**pin_kwargs)
    sym.place_pins(hpadding=3, vpadding=2)
    return sym.freeze()
