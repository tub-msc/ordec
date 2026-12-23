# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

"""
WebSocket protocol tests for progress reporting and view-generation
cancellation (no browser; raw websockets.sync client against the server).
"""

import cbor2
import queue
import socket
import sys
import threading
import pytest
from textwrap import dedent
from websockets.sync.client import connect

from ordec import server
from ordec.jobrunner import ThreadedJobRunner

TEST_SRC = '''
from ordec.core import *
import time

@viewgen_noctx
def quick():
    return "quick result"

@viewgen_noctx
def slow():
    for i in range(100):
        progress(f"step {i}", i/100)
        time.sleep(0.05)
    return "slow result"

@viewgen_noctx
def infinite_loop():
    while True:
        pass

@viewgen_noctx
def with_progress():
    for i in range(4):
        progress(f"phase {i}", i/4)
    with progress_scope("inner"):
        progress("deep", 0.5)
    return "progressed"

@viewgen_noctx
def failing():
    raise ValueError("boom")

class Unencodable(Report):
    def webdata(self, viewnamer):
        return 'report', object()

@viewgen_noctx
def unencodable():
    return Unencodable()

@viewgen_noctx
def layers():
    layers = LayerStack()
    layers.unit = R('1n')
    return layers

# Returns the layout of a cell, and precedes it in the view list.
@viewgen_noctx
def wrapped():
    return Alias().layout

@viewgen_noctx
def sub_layout():
    return Layout(ref_layers=layers())

class Named(Cell):
    @viewgen_noctx
    def layout(self):
        return Layout(ref_layers=layers(), cell=self)

# The view list names the views by the variable, not by the class name.
Alias = Named
del Named

@viewgen_noctx
def drc_report():
    from ordec.core.schema import DrcReport, DrcCell
    report = DrcReport(ref_layout=wrapped(), top_cell_name='top')
    report % DrcCell(name='sub', ref_layout=sub_layout())
    return report
'''

@pytest.fixture(scope="module")
def proto_server():
    """Backend-only server on a free port with fast cancel timeouts."""
    jobrunner = ThreadedJobRunner(4)
    jobrunner.cooperative_timeout = 0.3
    jobrunner.async_exc_timeout = 2.0

    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]

    key = server.ServerKey()
    startup_queue = queue.Queue(maxsize=1)
    t = threading.Thread(target=server.server_thread,
        args=('127.0.0.1', port, server.StaticHandler(), key, startup_queue),
        kwargs={'jobrunner': jobrunner}, daemon=True)
    t.start()
    startup_error = startup_queue.get()
    if startup_error is not None:
        raise RuntimeError(f"Test server failed to start: {startup_error}")
    yield f"ws://127.0.0.1:{port}/api/websocket", key

class Client:
    """Minimal protocol client: authenticates, sends the test source,
    consumes the viewlist, then exposes send/recv of JSON messages."""
    def __init__(self, url, key, src=TEST_SRC, srctype='python',
            expect_exception=False):
        self.sock = connect(url)
        self.send({'msg': 'source', 'srctype': srctype, 'src': src,
            'auth': key.token()})
        first = self.recv()
        if expect_exception:
            assert first['msg'] == 'exception'
            self.exception = first['exception']
            self.views = set()
        else:
            assert first['msg'] == 'viewlist'
            self.views = {v['name'] for v in first['views']}

    def send(self, payload):
        self.sock.send(cbor2.dumps(payload))

    def recv(self, timeout=30):
        return cbor2.loads(self.sock.recv(timeout=timeout))

    def getview(self, view, req):
        self.send({'msg': 'getview', 'view': view, 'req': req})

    def cancelview(self, req):
        self.send({'msg': 'cancelview', 'req': req})

    def recv_until_terminal(self, req):
        """Collects viewprogress messages until the terminal 'view'
        message for req arrives; returns (progress_msgs, terminal)."""
        progress_msgs = []
        while True:
            msg = self.recv()
            if msg['msg'] == 'viewprogress' and msg['req'] == req:
                progress_msgs.append(msg)
            elif msg['msg'] == 'view' and msg['req'] == req:
                return progress_msgs, msg

    def close(self):
        self.sock.close()

def test_getview_and_progress(proto_server):
    url, key = proto_server
    c = Client(url, key)
    try:
        assert 'with_progress()' in c.views
        c.getview('with_progress()', req=1)
        progress_msgs, terminal = c.recv_until_terminal(1)
        assert terminal['view'] == 'with_progress()'
        assert 'type' in terminal and 'exception' not in terminal
        # Throttling may drop some updates, but status and scope changes
        # always pass.
        trees = [m['tree'] for m in progress_msgs]
        assert [t['status'] for t in trees[:4]] == [f"phase {i}" for i in range(4)]
        assert trees[3]['fraction'] == pytest.approx(0.75)
        assert [t['children'] for t in trees[4:]] == [
            [{'label': "inner", 'status': None, 'fraction': None,
                'detail': None, 'children': []}],
            [{'label': "inner", 'status': "deep", 'fraction': 0.5,
                'detail': None, 'children': []}],
            [],
        ]
    finally:
        c.close()

def test_concurrent_requests(proto_server):
    url, key = proto_server
    c = Client(url, key)
    try:
        c.getview('slow()', req=10)
        c.getview('quick()', req=11)
        # quick must finish while slow is still running (parallel jobs).
        msgs, terminal_quick = c.recv_until_terminal(11)
        assert terminal_quick['type'] == 'report'
        c.cancelview(10)
        _, terminal_slow = c.recv_until_terminal(10)
        assert terminal_slow.get('cancelled') is True
    finally:
        c.close()

def test_cancel_slow_view(proto_server):
    url, key = proto_server
    c = Client(url, key)
    try:
        c.getview('slow()', req=20)
        # Wait for at least one progress message, then cancel.
        msg = c.recv()
        assert msg['msg'] == 'viewprogress' and msg['req'] == 20
        c.cancelview(20)
        _, terminal = c.recv_until_terminal(20)
        assert terminal.get('cancelled') is True
        assert 'type' not in terminal and 'exception' not in terminal
        # The connection must remain healthy afterwards.
        c.getview('quick()', req=21)
        _, terminal = c.recv_until_terminal(21)
        assert 'type' in terminal
    finally:
        c.close()

def test_cancel_infinite_loop(proto_server):
    url, key = proto_server
    c = Client(url, key)
    try:
        c.getview('infinite_loop()', req=30)
        c.cancelview(30)  # exercises the async-exc rung
        _, terminal = c.recv_until_terminal(30)
        assert terminal.get('cancelled') is True
    finally:
        c.close()
    # A NEW connection (fresh build_cells taking import_lock as writer)
    # proves the cancelled job released the import lock.
    c2 = Client(url, key)
    try:
        c2.getview('quick()', req=31)
        _, terminal = c2.recv_until_terminal(31)
        assert 'type' in terminal
    finally:
        c2.close()

def test_linked_view_names(proto_server):
    """A view that links to other views names them as the view list does:
    by the view generator whose result they are, of the view's own cell
    rather than of one returning the same view."""
    url, key = proto_server
    c = Client(url, key)
    try:
        assert 'Alias().layout' in c.views
        assert not any(v.startswith('Named(') for v in c.views)
        c.getview('drc_report()', req=50)
        _, terminal = c.recv_until_terminal(50)
        data = terminal['data']
        assert data['layout_view'] == 'Alias().layout'
        assert [cell['layout_view'] for cell in data['cells']] == ['sub_layout()']
    finally:
        c.close()

def test_cancel_unknown_req_ignored(proto_server):
    url, key = proto_server
    c = Client(url, key)
    try:
        c.cancelview(999)  # must not kill the connection
        c.getview('quick()', req=40)
        _, terminal = c.recv_until_terminal(40)
        assert 'type' in terminal
    finally:
        c.close()

def test_build_exception_structured(proto_server):
    """Module-level errors arrive as structured tracebacks (see server.py
    format_user_exception): frames locating the editor line, plus a
    plain-text fallback."""
    url, key = proto_server
    c = Client(url, key, src="x = 1\ny = 1/0\n", expect_exception=True)
    try:
        exc = c.exception
        assert exc['etype'] == 'ZeroDivisionError'
        assert 'division' in exc['message']
        frame = exc['frames'][-1]
        assert frame['filename'] == '<webeditor>'
        assert frame['lineno'] == 2
        assert frame['line'] == 'y = 1/0'
        assert exc['text'].startswith('Traceback')
    finally:
        c.close()

@pytest.mark.parametrize('src,etype', [
    ("raise SystemExit(1)\n", 'SystemExit'),
    (dedent("""\
        from ordec.core import Cell
        class MyCell(Cell):
            @classmethod
            def discoverable_instances(cls):
                raise ValueError
        """), 'ValueError'),
])
def test_build_exception_kinds(proto_server, src, etype):
    """sys.exit() and errors while listing the views are reported, too."""
    url, key = proto_server
    c = Client(url, key, src=src, expect_exception=True)
    try:
        assert c.exception['etype'] == etype
    finally:
        c.close()

def test_modified_during_import(tmp_path, monkeypatch):
    """A file saved while it is imported counts as modified since."""
    src = tmp_path / "saved_during_import.py"
    src.write_text("open(__file__, 'a').write('# saved')\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    handler = server.ConnectionHandler(server.ServerKey(), sys.modules)
    _, watch_files, exc = handler.build_localmodule("saved_during_import")
    assert exc is None
    assert watch_files[str(src)] != server.file_snapshot(src)

def test_build_syntax_error_pos(proto_server):
    """Syntax errors (Python and ORD alike) carry a structured position
    so the frontend can annotate the editor."""
    url, key = proto_server
    c = Client(url, key, src="def broken(:\n", expect_exception=True)
    try:
        assert c.exception['etype'] == 'SyntaxError'
        assert c.exception['pos']['filename'] == '<webeditor>'
        assert c.exception['pos']['lineno'] == 1
    finally:
        c.close()
    c = Client(url, key, src="cell Foo:\n    x = = 1\n", srctype='ord',
        expect_exception=True)
    try:
        exc = c.exception
        assert exc['etype'] == 'SyntaxError'
        assert exc['pos'] == {'filename': '<webeditor>', 'lineno': 2,
            'col': 9, 'end_col': None, 'line': '    x = = 1'}
    finally:
        c.close()

def test_view_exception_structured(proto_server):
    """View-generation errors carry the structured traceback on the
    terminal message."""
    url, key = proto_server
    c = Client(url, key)
    try:
        c.getview('failing()', req=60)
        _, terminal = c.recv_until_terminal(60)
        exc = terminal['exception']
        assert exc['etype'] == 'ValueError'
        assert exc['message'] == 'boom'
        assert any(f['filename'] == '<webeditor>' and f['name'] == 'failing'
            for f in exc['frames'])
        # Data that cannot be sent is an error, too:
        c.getview('unencodable()', req=61)
        _, terminal = c.recv_until_terminal(61)
        assert 'cannot serialize' in terminal['exception']['message']
    finally:
        c.close()

@pytest.mark.parametrize('auth', ['wrong-token', None])
def test_auth_error_structured(proto_server, auth):
    """Operational errors (here: a bad or missing auth token, the latter
    sent by a browser without a stored token) use the same structured
    dict shape as tracebacks (see server.py message_exception), so the
    frontend never has to special-case plain strings."""
    url, key = proto_server
    sock = connect(url)
    try:
        sock.send(cbor2.dumps({'msg': 'source', 'srctype': 'python',
            'src': 'x = 1\n', 'auth': auth}))
        msg = cbor2.loads(sock.recv(timeout=30))
        assert msg['msg'] == 'exception'
        exc = msg['exception']
        assert isinstance(exc, dict)
        assert exc['frames'] == [] and 'pos' not in exc
        assert 'auth token' in exc['message']
    finally:
        sock.close()
