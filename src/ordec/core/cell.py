# SPDX-FileCopyrightText: 2025 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

from abc import ABC, ABCMeta, abstractmethod
from typing import Self
from functools import partial
from concurrent.futures import Future
import re
import threading
from pyrsistent import freeze, PMap
from public import public
from .ordb import MutableNode
from .rational import R
from .genrun import checkpoint, cancelable_wait, GenCancelled
from .context import run_viewgen_body, run_noctx_body

class ViewGenerator:
    def __new__(cls, func=None, **kwargs):
        # This __new__ makes @decorator() equivalent to @decorator.
        if func:
            return super().__new__(cls)
        else:
            return partial(cls, **kwargs)

    def __init__(self, func, auto_refresh: bool=True):
        # Re-decorating a ViewGenerator reconfigures it: take over the
        # wrapped function instead of nesting ViewGenerators. The outer
        # decorator picks the protocol; `@viewgen(auto_refresh=False)` on
        # top of an ORD viewgen keeps the managed-context protocol (see
        # e.g. the drc/lvs viewgens in vco_pseudodiff.ord).
        if isinstance(func, ViewGenerator):
            func = func.func
        code = func.__code__
        if (code.co_argcount > 1 or code.co_kwonlyargcount
                or func.__defaults__):
            raise TypeError(
                f"{func.__qualname__}: a view generator takes at most a "
                "receiver parameter; use Cell Parameters for parametrization."
            )
        self.func = func
        self.auto_refresh = auto_refresh
        self.cache = {} #: cache for function-form usage (__call__)
        self.cache_lock = threading.Lock()
        # Use docstring of func instead of docstring of ViewGenerator subclass
        # for instances.
        self.__doc__ = func.__doc__

    def info_dict(self):
        return {
            'auto_refresh': self.auto_refresh,
        }

    def __get__(self, obj, owner=None):
        if obj is None: # for the class: return self
            return self
        else: # for instances: create view if not present yet, return view
            return self.eval_cached(obj.cached_results, obj.cached_results_lock, obj)

    def __set__(self, obj, value):
        raise TypeError("ViewGenerator cannot be set.")

    def __delete__(self, obj):
        raise TypeError("ViewGenerator cannot be deleted.")

    def __call__(self):
        # Preflight before invoking the body, so the error names the actual
        # misuse instead of surfacing as an arity TypeError from the call.
        if self.func.__code__.co_argcount == 1:
            raise TypeError(
                f"{self.func.__qualname__} declares a receiver parameter, "
                "which is only for view generators bound as Cell class "
                "attributes; called as a function, a view generator takes "
                "no parameters."
            )
        return self.eval_cached(self.cache, self.cache_lock)

    def cached_result(self, cell=None):
        """
        Returns the cached view of this view generator, or None if there is
        none; nothing is generated. For a view generator bound as Cell class
        attribute, cell is the cell instance.
        """
        if cell is None:
            cache, cache_lock = self.cache, self.cache_lock
        else:
            cache, cache_lock = cell.cached_results, cell.cached_results_lock
        with cache_lock:
            fut = cache.get(self)
            # Failed generations are removed from the cache (see
            # eval_cached), so a done Future in it holds a result.
            if fut is not None and fut.done():
                return fut.result()
        return None

    def _finalize(self, ret):
        # Freeze if not already frozen:
        if isinstance(ret, MutableNode):
            if ret.nid != 0:
                raise TypeError("MutableNode returned by ViewGenerator must be SubgraphRoot.")
            ret = ret.freeze()

        # ViewGenerator return value must be hashable (not sure whether this is really useful):
        try:
            hash(ret)
        except TypeError:
            raise TypeError("ViewGenerator result must be hashable.") from None

        return ret

    def eval_cached(self, cache: dict, cache_lock, *args):
        """
        Evaluate func_eval(*args) with per-view Future-based caching.

        cache maps self to a Future; cache_lock is held only to guard the
        dict, never for the duration of the generation, so views of the
        same cell can be generated concurrently by different threads.

        Successful results are cached permanently. Exceptions propagate to
        the owner and all current waiters, but are not cached (later calls
        regenerate). A waiter whose owner got cancelled (GenCancelled)
        retries the generation itself; a waiter that is itself cancelled
        raises instead of returning the owner's result.

        A waiter blocks on an Event that both the owner's Future and its
        own cancellation set, so neither wakeup needs polling.
        """
        while True:
            with cache_lock:
                fut = cache.get(self)
                if fut is None:
                    fut = Future()
                    # Ad-hoc attribute on Future, used below to detect a
                    # generator asking for the view it is generating.
                    fut.owner_thread = threading.get_ident()
                    cache[self] = fut
                    is_owner = True
                else:
                    is_owner = False
            if is_owner:
                try:
                    result = self.func_eval(*args)
                except BaseException as e:
                    with cache_lock:
                        del cache[self]
                    fut.set_exception(e)
                    raise
                fut.set_result(result)
                return result
            if not fut.done() and fut.owner_thread == threading.get_ident():
                raise RuntimeError("Recursive evaluation of view generator.")
            # Wait for the owner, but stay interruptible: cancelable_wait
            # makes our own cancellation set wake, too.
            wake = threading.Event()
            fut.add_done_callback(lambda _: wake.set())
            with cancelable_wait(wake):
                wake.wait()
            checkpoint()  # raises if it was our own cancellation
            try:
                return fut.result()  # done, so this does not block
            except GenCancelled:
                continue  # owner was cancelled, not us: retry as owner

@public
class viewgen(ViewGenerator):
    """
    Decorator for view generators with a **managed view context** — what the
    ORD ``viewgen`` keyword emits.

    The body populates an implicit view root instead of returning one: the
    root is adopted from a ``. = <root>`` assignment or materialized from the
    return annotation when first needed. Returning a value is an error.

    Bound as a :class:`Cell` class attribute, the decorated body is a method
    (its receiver parameter binds the cell instance) and the view is cached
    per cell instance; used as a plain function, the body must be
    parameterless and the view is cached on the generator itself.

    Decorated view generators are visible in the web UI.
    """
    def func_eval(self, *args):
        return self._finalize(run_viewgen_body(self.func, *args))

@public
class viewgen_noctx(ViewGenerator):
    """
    Decorator for **plain-function view generators**: the body builds and
    returns the finished view itself. No view context is installed — a stray
    node operation or ``. = ...`` in the body raises — and the return
    annotation is never consulted.

    Supports the same two usage forms as :class:`viewgen` (Cell class
    attribute with receiver parameter, or parameterless function).

    Decorated view generators are visible in the web UI.
    """
    def func_eval(self, *args):
        return self._finalize(run_noctx_body(self.func, *args))

@public
class ParameterError(Exception):
    """
    Exception raised during :class:`Cell` instantiation upon:

    - missing mandatory parameter,
    - invalid type for parameter,
    - too many positional arguments
    - parameter set using both positional and keyword argument,
    - unknown paramter name,
    - parameter outside valid range,
    - inconsistent combination of parameter values.
    """
    pass

@public
class Parameter:
    """
    Defines a :class:`Cell` parameter.

    Accessing the parameter from a :class:`Cell` instance returns its value;
    accessing it from a :class:`Cell` class returns the :class:`Parameter`
    object. This behavior is achieved by Parameter acting as a Python
    Descriptor.

    Args:
        t: The type that the parameter must be an instance of. Instances of the
            type should be immutable and hashable.
        optional: Indicate whether None is a valid parameter value.
        default: Default value of the parameter.
        factory: Function applied to the value at instantiation, before type
            checking, in place of the built-in coercion. Use it to
            canonicalize values so that equal parameters always compare and
            hash equal, e.g. PWL waveform tuples to (R, R) pairs (see
            lib.base.PwlMixin.pwl_waveform).
        value_repr: Function returning the repr form of a value for
            :meth:`Cell.__repr__`, in place of the built-in formatting.
            The returned expression must coerce back to the value at
            instantiation, so a parameter with a factory whose canonical
            values do not repr evaluably on their own pairs it with a
            value_repr (see lib.base.PwlMixin.pwl_waveform_repr).
        hide_default: Whether the default symbol annotations hide the
            parameter while it is left at its default (see
            :class:`Symbol`). Set it to False for
            parameters needed to read a schematic, such as device
            dimensions. Boolean parameters at their default are always
            omitted (see :meth:`Cell.params_items`).
    """
    def __init__(self, t: type, optional: bool = False, default=None,
            factory=None, value_repr=None, hide_default=True):
        self.type = t
        self.optional = optional
        self.default = default
        self.factory = factory
        self.custom_value_repr = value_repr
        self.hide_default = hide_default
        self.name = None
        # Prevent the docstring of Parameter to be shown for every individual
        # Parameter instance in a Cell subclass.
        self.__doc__ = None

    def __get__(self, obj, owner=None):
        if obj is None: # for the class: return self
            return self
        else: # for instances: return parameter value
            return obj.params[self.name]

    def __set__(self, obj, value):
        raise TypeError("Parameter cannot be set.")

    def __delete__(self, obj):
        raise TypeError("Parameter cannot be deleted.")

    def value_repr(self, value) -> str:
        """
        Repr form of a parameter value for :meth:`Cell.__repr__`. By default,
        R('1k') is abbreviated to '1k', which is fine due to the coercion
        str -> R in :meth:`coerce_type`.
        """
        if self.custom_value_repr is not None:
            return self.custom_value_repr(value)
        if isinstance(value, R):
            return repr(str(value))
        return repr(value)

    def coerce_type(self, value):
        if self.factory is not None:
            # None is passed through so check() can handle optional/mandatory.
            return None if value is None else self.factory(value)
        coerce_between_types = (R, float, int)
        if self.type in coerce_between_types and isinstance(value, coerce_between_types):
            return self.type(value)
        elif self.type == R and isinstance(value, str):
            return R(value)
        else:
            return value

    def check(self, value):
        if value is None:
            if self.optional:
                return
            else:
                raise ParameterError(f"Mandatory parameter {self.name!r} is missing.")    
        if not isinstance(value, self.type):
            raise ParameterError(f"Expected type {self.type.__name__} for parameter {self.name!r}.")

class MetaCell(ABCMeta):
    @staticmethod
    def _collect_class_params(d, bases):
        class_params = {} # The order in raw_attrs defines the tuple layout later on.

        # First come inherited attributes:
        for b in bases:
            try:
                class_params |= b._class_params
            except AttributeError:
                pass

        # Then newly added attributes:
        for k, v in list(d.items()):
            if isinstance(v, Parameter):
                class_params[k] = v
                if v.name:
                    assert v.name == k
                else:
                    v.name = k

        return class_params

    @staticmethod
    def _check_view_generator(cls_name, attr_name, value):
        """
        Rejects view generators without a receiver parameter as Cell class
        attributes. Such a generator would look like a view method but its
        body could not access the cell; fail loudly at class creation.
        """
        if isinstance(value, ViewGenerator):
            code = value.func.__code__
            if code.co_argcount != 1:
                raise TypeError(
                    f"{cls_name}.{attr_name} "
                    f"({code.co_filename}:{code.co_firstlineno}): a view "
                    "generator bound as a Cell class attribute must declare "
                    "a receiver parameter (add `self`)."
                )

    def __new__(mcs, name, bases, attrs):
        for k, v in attrs.items():
            mcs._check_view_generator(name, k, v)
        attrs['_class_params'] = mcs._collect_class_params(attrs, bases)
        return super(MetaCell, mcs).__new__(mcs, name, bases, attrs)

    def __setattr__(cls, name, value):
        cls._check_view_generator(cls.__name__, name, value)
        super().__setattr__(name, value)

    def __init__(cls, name, bases, attrs):
        cls.instances = {}
        cls.instances_lock = threading.RLock()  # Protect instances dict from concurrent access

        attrs.setdefault('__annotations__', {})
        for k, v in cls._class_params.items():
           cls.__annotations__.setdefault(k, v.type)

        return super().__init__(name, bases, attrs)

    def _process_params(cls, args, kwargs) -> PMap:
        args, kwargs = cls.params_preprocess(args, kwargs)

        # Map args, kwargs to params dict:
        params = {}
        missing_cls_params = list(cls._class_params.keys())
        for v in args:
            try:
                k = missing_cls_params.pop(0)
            except IndexError:
                raise ParameterError(f"Too many parameters passed as positional arguments to {cls.__name__}.") from None
            params[k] = v
        for k, v in kwargs.items():
            try:
                missing_cls_params.remove(k)
            except ValueError:
                if k in cls._class_params:
                    raise ParameterError(f"Parameter {k!r} to {cls.__name__} passed both as positional and keyword argument.") from None
                else:    
                    raise ParameterError(f"{cls.__name__} has no parameter {k!r}.") from None
            params[k] = v
        for k in missing_cls_params:
            params[k] = cls._class_params[k].default
        assert set(params.keys()) == set(cls._class_params.keys())

        # Parameter type coercion:
        for k in params:
            clsparam = cls._class_params[k]
            params[k] = clsparam.coerce_type(params[k])

        params = cls.params_rewrite(params)

        # Per-parameter type checking:
        for k in params:
            clsparam = cls._class_params[k]
            clsparam.check(params[k])

        cls.params_check(params)

        # We need a immutable dict as return type here. We use pyrsistent / PMap
        # for this purpose, because the library is already used elsewhere in ordec.
        return freeze(params)

    def __call__(cls, *args, **kwargs):
        #print(f"__call__ called with {cls}, {args}, {kwargs}")

        params = cls._process_params(args, kwargs)

        # Thread-safe singleton pattern: acquire lock before check-then-act
        with cls.instances_lock:
            if params in cls.instances:
                return cls.instances[params]
            else:
                obj = cls.__new__(cls, params)
                cls.instances[params] = obj
                cls.__init__(obj, params)
                return obj

@public
class Cell(metaclass=MetaCell):
    """
    Subclass this class to define (parametric) design cells.

    When a Cell subclass is instantiated multiple times with identical effective
    parameters, the same instance is returned. In other words, each Cell
    subclass in combination with a particular parameter setting acts as
    singleton. This magic is accomplished by the metaclass :class:`MetaCell`.
    """
    def __init__(self, params: PMap):
        self.params = params
        self.cached_results = {}
        self.cached_results_lock = threading.RLock()  # Protect cached_results from concurrent access
    
    @classmethod
    def params_preprocess(cls, args, kwargs):
        """
        A subclass can override this method to modify args and kwargs at
        instantiation. This method is called using the original args and kwargs
        provided, before any processing of their values is done.

        Override this to modify how args and kwargs are handled.

        Example uses:

        - restrict use of positional parameters,
        - rename parameters (aliases).
        """
        return args, kwargs

    @classmethod
    def params_rewrite(cls, params: dict) -> dict:
        """
        A subclass can override this method to modify the parameter dict
        before per-parameter type checking.

        This method is called after args and kwargs are mapped to the parameter
        dict and after basic per-parameter type coercion.

        Example uses:

        - custom type conversion of parameters,
        - calculation of missing parameters based on parameters provided.
        """
        return params

    @classmethod
    def params_check(cls, params: dict):
        """
        A subclass can override this method to implement parameter checking.
        This method is called after successful per-parameter type checking and
        should not modify the parameter dictionary. If the parameters are found
        to be invalid, a descriptive :class:`ParameterError` should be raised.

        Example uses:

        - check whether transistor dimensions are within technology ranges,
        - check whether values of dependent parameters are consistent.
        """
        pass

    def params_items(self) -> list[tuple[str, object]]:
        """
        Parameters as (key, value) pairs, omitting parameters that are None
        and boolean parameters left at their default.
        """
        items = []
        for k, param in self._class_params.items():
            v = getattr(self, k)
            if v is None:
                continue
            if isinstance(v, bool) and v == param.default:
                continue
            items.append((k, v))
        return items

    def annotation_params(self) -> list[tuple[str, object, bool]]:
        """
        Parameter lines of the default symbol annotations (see
        :class:`Symbol`) as (key, value, shown): the params_items, hidden
        while left at their default unless the Parameter sets
        hide_default=False.
        """
        ret = []
        for k, v in self.params_items():
            param = self._class_params[k]
            ret.append((k, v, v != param.default or not param.hide_default))
        return ret

    def params_list(self, use_repr=False) -> list[str]:
        """Parameters as key=value strings, see params_items."""
        if use_repr:
            return [f"{k}={self._class_params[k].value_repr(v)}"
                for k, v in self.params_items()]
        else:
            return [f"{k}={v}" for k, v in self.params_items()]

    def __repr__(self):
        return f"{type(self).__name__}({','.join(self.params_list(use_repr=True))})"

    def unescaped_name(self):
        """
        Human-readable name of this cell instance, overridable by subclasses.
        May contain arbitrary characters; use :meth:`escaped_name` where a
        restricted character set is required.
        """
        params = self.params_list()
        if len(params) > 0:
            return f"{type(self).__name__}_{'_'.join(params)}"
        else:
            return type(self).__name__

    def escaped_name(self):
        """
        Like :meth:`unescaped_name`, but restricted to the characters
        a-z, A-Z, 0-9 and underscore (_), for use in netlists, GDS and
        other exports.
        """
        return re.sub(r"[^a-zA-Z0-9]", "_", self.unescaped_name())

    @classmethod
    def discoverable_instances(cls) -> list[Self]:
        """
        This classmethod defines which instances of a Cell subclass are
        discoverable for the web UI, i.e. shown to the user.

        By default, only the Cell's instance with empty parameter set is
        discoverable. If this instance is unavailable due to a ParameterError
        (e.g. mandatory parameters), no instances are discoverable. In this
        case, a Cell subclass could override this method and return a list
        of one or multiple of its instances created from valid parameters.

        The web UI names each instance's views by the name the Cell class is
        bound to in the user's namespace, called with the instance's
        parameters in their repr form (see :meth:`params_list`), and
        resolves a selected view by evaluating that name (see server.py).
        Evaluating it must yield the instance again. This holds
        automatically as long as parameter values coerce back from their
        repr form (see :meth:`Parameter.value_repr` and the factory
        argument).
        """
        if cls.__abstractmethods__:
            return []

        r = []
        try:
            r.append(cls())
        except ParameterError:
            pass
        return r

@public
class SimLeafCell(Cell, ABC):
    """
    Abstract base class for cells netlisted directly as devices (rather than
    as subcircuit of their schematic). Each simulator has its own hooks:
    ngspice_* for ngspice, vacask_* for VACASK. A cell without the
    vacask_netlist hook is not supported by VACASK.
    """

    @abstractmethod
    def ngspice_netlist(self, netlister, inst):
        """Add this leaf instance to a netlist."""

    def ngspice_current_pins(self) -> dict[str, str]:
        """Map ngspice current subnames to symbol pin attribute names."""
        return {}

    def ngspice_save_params(self) -> list[str]:
        """Return device parameter names to save via ngspice."""
        return []

    def ngspice_internal_device(self) -> str | None:
        """
        Name of the real device inside the model subcircuit that
        ngspice_netlist wraps this cell in, or None if it netlists a plain
        device.

        Device parameters live on the inner device, so they must be
        addressed as @<letter>.<path>.<inner>[param] rather than through the
        subcircuit call (see Ngspice.add_saves).
        """
        return None

    def vacask_netlist(self, netlister, inst):
        """Add this leaf instance to a VACASK netlist (VacaskNetlister)."""
        from ..sim import SimulatorUnsupported
        raise SimulatorUnsupported(f"{self} is not supported by VACASK.")

    def vacask_current_pins(self) -> dict[str, str]:
        """
        Map VACASK current names to symbol pin attribute names: "branch" for
        the branch current of voltage sources and inductors, otherwise the
        name of a device output variable (e.g. "i" of resistors).
        """
        return {}

    def vacask_save_params(self) -> list[str]:
        """Return device output variables to save via VACASK."""
        return []

    def vacask_internal_device(self) -> str | None:
        """
        Name of the device instance inside the model subcircuit that
        vacask_netlist wraps this cell in (see ngspice_internal_device).
        """
        return None
