# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

import threading
import time
import subprocess
import sys
import pytest

from ordec.core import (
    progress, progress_scope, parallel_map, checkpoint,
    cancelable_subprocess, cancelable_wait, GenCancelled)
from ordec.core.genrun import GenRun

def test_noop_without_active_run():
    # Must be safe to call from pytest / plain scripts.
    progress("doing something", 0.5)
    progress("message only")
    with progress_scope("scope", steps=2):
        progress("in scope")
    checkpoint()
    with cancelable_subprocess(None):
        pass

def test_progress_reported():
    events = []
    run = GenRun(on_progress=lambda t: events.append((t['status'], t['fraction'])))
    with run.activate():
        progress("step 1")
        progress("step 2", 0.5)
    assert events == [("step 1", None), ("step 2", 0.5)]

def test_progress_detail_reported():
    events = []
    run = GenRun(on_progress=lambda t: events.append((t['status'], t['fraction'], t['detail'])))
    with run.activate():
        progress("Transient simulation", 0.25, detail="1.2ms / 5ms")
        progress("plain")
    assert events == [
        ("Transient simulation", 0.25, "1.2ms / 5ms"),
        ("plain", None, None),
    ]

def test_progress_scopes():
    trees = []
    run = GenRun(on_progress=trees.append)
    def sweep():
        return trees[-1]['children'][0]
    with run.activate():
        progress("Sweeping")
        with progress_scope("Sweep", steps=2):
            with progress_scope("a"):
                progress("Transient simulation", 0.5, detail="1ms / 2ms")
                assert sweep()['children'] == [{'label': "a",
                    'status': "Transient simulation", 'fraction': 0.5,
                    'detail': "1ms / 2ms", 'children': []}]
                assert (sweep()['fraction'], sweep()['detail']) == (0.25, "0/2")
                # A second simulation in the same scope restarts its
                # fraction; the derived fraction above must not drop.
                progress("Running ngspice")
                assert sweep()['fraction'] == 0.25
            with progress_scope("b"):
                progress("Transient simulation", 0.5)
                assert (sweep()['fraction'], sweep()['detail']) == (0.75, "1/2")
    assert trees[-1]['status'] == "Sweeping"
    assert trees[-1]['children'] == []

def test_progress_scope_slots():
    # A new scope takes the slot of a closed sibling, so that running
    # siblings keep their place.
    trees = []
    run = GenRun(on_progress=trees.append)
    a, b, c = (run.scope(run.root, label) for label in "abc")
    for scope in (a, b, c):
        scope.__enter__()
    def labels():
        return [n and n['label'] for n in trees[-1]['children']]
    a.__exit__(None, None, None)
    assert labels() == [None, "b", "c"]
    with run.scope(run.root, "d"):
        assert labels() == ["d", "b", "c"]
    c.__exit__(None, None, None)
    assert labels() == [None, "b", None]
    b.__exit__(None, None, None)
    assert labels() == []  # free slots go with the last sibling

def test_parallel_map():
    trees = []
    run = GenRun(on_progress=trees.append)
    barrier = threading.Barrier(3)
    def fn(i):
        with progress_scope(f"item {i}"):
            barrier.wait(timeout=5)  # all three scopes are open at once
            return 2 * i
    with run.activate():
        assert parallel_map(fn, range(3)) == [0, 2, 4]
        assert max(len(t['children']) for t in trees) == 3
        # A failure drops the calls that have not started yet.
        started = []
        def fail_first(i):
            started.append(i)
            if i == 0:
                raise ValueError
            time.sleep(0.1)
        with pytest.raises(ValueError):
            parallel_map(fail_first, range(10), max_workers=2)
        assert len(started) < 10
        # The calls see the run, and with it its cancellation.
        run.request_cancel()
        with pytest.raises(GenCancelled):
            parallel_map(lambda i: progress("never"), range(3))
    with pytest.raises(ValueError, match="max_workers"):
        parallel_map(fn, range(3), max_workers=0)

def test_progress_without_sink():
    run = GenRun()
    with run.activate():
        progress("no sink attached", 0.1)

def test_checkpoint_raises_after_cancel():
    run = GenRun()
    with run.activate():
        checkpoint()
        run.request_cancel()
        with pytest.raises(GenCancelled):
            checkpoint()

def test_progress_raises_after_cancel():
    events = []
    run = GenRun(on_progress=lambda t: events.append((t['status'], t['fraction'])))
    with run.activate():
        run.request_cancel()
        with pytest.raises(GenCancelled):
            progress("should not be reported")
    assert events == []

def test_cancelled_is_not_exception_subclass():
    # User code catching Exception must not swallow cancellation.
    assert not issubclass(GenCancelled, Exception)

def test_contextvar_reset_after_activate():
    run = GenRun(on_progress=lambda t: pytest.fail("run leaked"))
    with run.activate():
        pass
    progress("outside")  # no-op again

def sleeper_process():
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])

def test_cancel_kills_registered_subprocess():
    run = GenRun()
    p = sleeper_process()
    try:
        with run.activate(), cancelable_subprocess(p):
            run.request_cancel()
            assert p.wait(timeout=5) != 0
    finally:
        p.kill()
        p.wait()

def test_cancel_before_register_kills_subprocess():
    # Cancellation racing with process launch: registering after cancel
    # must kill immediately.
    run = GenRun()
    run.request_cancel()
    p = sleeper_process()
    try:
        with run.process_registered(p):
            assert p.wait(timeout=5) != 0
    finally:
        p.kill()
        p.wait()

def test_deregistered_subprocess_not_killed():
    run = GenRun()
    p = sleeper_process()
    try:
        with run.process_registered(p):
            pass
        run.request_cancel()
        assert p.poll() is None  # still running
    finally:
        p.kill()
        p.wait()

def test_cancel_sets_registered_wakeup():
    run = GenRun()
    ev = threading.Event()
    with run.activate(), cancelable_wait(ev):
        assert not ev.is_set()
        run.request_cancel()
        assert ev.wait(timeout=5)

def test_cancel_before_register_sets_wakeup():
    # Cancellation racing with registration: a thread that registers after
    # the cancel must not block forever.
    run = GenRun()
    run.request_cancel()
    ev = threading.Event()
    with run.wakeup_registered(ev):
        assert ev.wait(timeout=5)

def test_deregistered_wakeup_not_set():
    run = GenRun()
    ev = threading.Event()
    with run.wakeup_registered(ev):
        pass
    run.request_cancel()
    assert not ev.is_set()

def test_wakeup_unblocks_waiting_thread():
    # The point of the registry: block on ev, get woken by cancellation.
    run = GenRun()
    ev = threading.Event()
    woke = []
    def waiter():
        with run.activate(), cancelable_wait(ev):
            ev.wait()
        woke.append(True)
    t = threading.Thread(target=waiter)
    t.start()
    run.request_cancel()
    t.join(timeout=5)
    assert not t.is_alive()
    assert woke == [True]

def test_noop_wait_without_active_run():
    # No run active: pass-through, ev must still work normally.
    ev = threading.Event()
    with cancelable_wait(ev):
        ev.set()
        assert ev.wait(timeout=5)

def test_run_is_thread_local():
    # A run activated in one thread must not leak into another thread.
    events = []
    run = GenRun(on_progress=lambda t: events.append(t['status']))
    barrier = threading.Barrier(2)
    def other_thread():
        barrier.wait()
        progress("from other thread")  # must be a no-op there
        barrier.wait()
    t = threading.Thread(target=other_thread)
    t.start()
    with run.activate():
        barrier.wait()
        barrier.wait()
        progress("from main thread")
    t.join()
    assert events == ["from main thread"]
