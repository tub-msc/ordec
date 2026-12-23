# SPDX-FileCopyrightText: 2025 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

import pytest
import re
from ordec.core import *
from ordec.core import ordb
from tabulate import tabulate
import ordec.core.ordb.base

@pytest.fixture(autouse=True, params=ordb.available_backends())
def ordb_backend(request):
    """Run every test in this module under every storage backend.

    The backends are meant to be interchangeable, so the ordb unit suite is
    the natural place to hold them to it: anything the tests pin down about
    nodes, cursors, indices or the updater has to hold for all of them.
    """
    with ordb.use_backend(request.param):
        yield request.param

# Custom schema for testing:
class MyHead(SubgraphRoot):
    label = Attr(str)

class MyNode(Node):
    in_subgraphs=[MyHead]
    label = Attr(str)

class MyArrayNode(Node):
    in_subgraphs=[MyHead]
    arrayable = True
    val = Attr(int)

def test_insert_array_at_interleaved():
    """Array rows with nids between those of earlier array rows."""
    import numpy as np
    s = MyHead()
    def insert(nids):
        with s.updater() as u:
            u.insert_array_at(MyArrayNode, np.array(nids), {'val': np.array(nids) * 2})
    insert([10, 20])
    insert([15])
    assert [n.nid for n in s.all(MyArrayNode)] == [10, 15, 20]
    for nid in s.arrays(MyArrayNode)['nid']: # numpy ints
        assert nid in s.subgraph.nodes
        assert s.subgraph.nodes[nid].val == 2 * nid
        assert s.subgraph.cursor_at(nid).val == 2 * nid
    with pytest.raises(OrdbException, match="Duplicate nid"):
        insert([14, 15])
    for nid in (10, 15, 20):
        s.subgraph.cursor_at(nid).remove()
    assert list(s.all(MyArrayNode)) == []

def test_backend_in_effect(ordb_backend):
    """Guard the fixture itself: if use_backend ever stopped reaching newly
    built subgraphs, a second engine would silently go untested."""
    assert MyHead().subgraph.backend.name == ordb_backend

class test_node_tuple():
    t = MyNode(label='hello')
    assert isinstance(t, MyNode.Tuple)
    assert t == MyNode.Tuple(label='hello')
    assert t.label == 'hello'
    assert t.set(label='world') == MyNode.Tuple(label='world')

    assert isinstance(MyNode.Tuple.label, ordec.core.ordb.base.NodeTupleAttrDescriptor)

def test_schema_attr_inheritance():
    assert [ad.name for ad in MyNode.Tuple._layout] == ['label']
    assert MyNode.Tuple.indices == []
    assert isinstance(MyNode.label, Attr) # This checks if AttrDescriptor works properly on the class itself.
    assert MyNode.label.type == str
    
    class ExtMyNode(MyNode):
        label = Attr(bytes)
    assert [ad.name for ad in ExtMyNode.Tuple._layout] == ['label']
    assert MyNode.label != ExtMyNode.label

    class ExtMyNode2(MyNode):
        weight = Attr(float)
        color = Attr(str)
        height = Attr(float)

        C1 = Index(weight, unique=True)
        C2 = CombinedIndex([color, height], unique=True)
    assert [ad.name for ad in ExtMyNode2.Tuple._layout] == ['label', 'weight', 'color', 'height']
    assert isinstance(ExtMyNode2.C1, Index)
    assert ExtMyNode2.Tuple.indices == [ExtMyNode2.C1, ExtMyNode2.C2]
    assert ExtMyNode2.label == MyNode.label

    class ExtMyNode3(ExtMyNode2):
        rating = Attr(int)
        weight = Attr(str)
    assert [ad.name for ad in ExtMyNode3.Tuple._layout] == ['label', 'weight', 'color', 'height', 'rating']
    assert ExtMyNode3.label == ExtMyNode2.label
    assert ExtMyNode3.weight != ExtMyNode2.weight
    assert ExtMyNode3.Tuple.indices == [ExtMyNode2.C2] # ExtMyNode2.C1 is not in indices anymore, because the corresponding attribute was removed.

def test_mixin_attr_inheritance():
    class MixinA:
        __slots__ = ()
        attr_a = Attr(int)

    class MixinB(MixinA):
        __slots__ = ()
        attr_b = Attr(int)

    # MixinB contributes both its own attr_b and attr_a from its base MixinA.
    class MixinNode(Node, MixinB):
        own = Attr(int)
    assert [ad.name for ad in MixinNode.Tuple._layout] == ['attr_a', 'attr_b', 'own']
    assert isinstance(MixinNode.attr_a, Attr) # AttrDescriptor works on the class.
    assert isinstance(MixinNode.attr_b, Attr)

    n = MixinNode(attr_a=1, attr_b=2, own=3)
    assert (n.attr_a, n.attr_b, n.own) == (1, 2, 3)

def test_node():
    #n = Node()
    n = Pin(pintype=PinType.Inout, pos=Vec2R(x=2, y=4), orient=R180)
    m = n.set(pintype=PinType.Out)
    assert n.pintype == PinType.Inout
    assert m.pintype == PinType.Out
    assert n.orient == R180
    assert m.orient == R180
    # align is the former name of orient; mirroring (MY keeps (0, 1)) is dropped:
    assert Pin(align=MY).orient == R0
    assert SchemInstance(orientation=MY).orient == MY # former name, mirroring kept
    assert LayoutInstance(orientation=MY).orient == MY

    with pytest.raises(AttributeError, match='has no attribute'):
        n.hello = 'world'

    with pytest.raises(AttributeError, match='read-only'):
        n.pintype = 123

    with pytest.raises(AttributeError, match='Unknown attributes provided: invalid'):
        n = Pin(invalid='hello')

    with pytest.raises(TypeError, match="is not iterable"):
        for x in n:
            pass

def test_node_hash_and_equiv():    
    class NodeA(Node):
        in_subgraphs=[MyHead]
        text = Attr(str)

    class NodeB(Node):
        in_subgraphs=[MyHead]
        text = Attr(str)

    a = NodeA(text='hello')
    b = NodeB(text='hello')

    assert a != b
    assert hash(a) != hash(b)

def test_node_attrs_hashable():
    with pytest.raises(TypeError):
        MyNode(label=['lists are not hashable'])

    s = MyHead()

    with pytest.raises(TypeError):
        s.label = ['lists are not hashable']

    with pytest.raises(TypeError):
        MyNode().set(label=['lists are not hashable'])

def test_attr_default():
    p = Pin(pos=Vec2R(0, 2))
    assert p.pos == Vec2R(0, 2)
    assert p.orient == R0
    assert p.pintype == PinType.Inout

def test_attr_undefined():
    with pytest.raises(AttributeError, match=r'Unknown attributes provided: invalid'):
        p = Pin(pos=Vec2R(4, 2), invalid='example')

def test_subgraph_load():
    with pytest.raises(ModelViolation, match=r"Missing root node"):
        MutableSubgraph.load({
            100: Pin(pintype=PinType.In, pos=Vec2R(x=0, y=2), orient=R0),
        })

    with pytest.raises(ModelViolation, match=r"Missing root node"):
        MutableSubgraph.load({
            100: Symbol.Tuple(outline=None),
        })

    s_dict = {
        0: Symbol.Tuple(outline=None),
        100: Pin(pintype=PinType.In, pos=Vec2R(x=0, y=2), orient=R0),
        101: NPath(parent=None, name='a', ref=100),
        102: Pin(pintype=PinType.Out, pos=Vec2R(x=4, y=2), orient=R0),
        103: NPath(parent=None, name='y', ref=102),
    }
    s = MutableSubgraph.load(s_dict).subgraph
    assert s.nodes[0] == s_dict[0]
    assert s.nodes[101] == s_dict[101]
    assert s.nodes[103] == s_dict[103]
    assert s.nodes[100] == s_dict[100]
    assert s.nodes[102] == s_dict[102]
    assert len(s.nodes) == len(s_dict)

def test_subgraph_dump():
    s = MyHead(label='head label')
    s.nodeA = MyNode(label='hello')
    s.nodeB = MyNode(label='world')

    d = s.subgraph.dump()

    s_restored = eval(d, globals(), locals())
    assert s.freeze() == s_restored.freeze()

def test_subgraph_table():
    ref_table = """Subgraph MyHead.Mutable(0x123):
  MyHead
  |   nid | label      |
  |-------|------------|
  |     0 | head label |
  MyNode
  |   nid | label   |
  |-------|---------|
  |    93 | hello   |
  |    95 | world   |
  NPath
  |   nid | parent   | name   |   ref |
  |-------|----------|--------|-------|
  |    94 |          | nodeA  |    93 |
  |    96 |          | nodeB  |    95 |"""

    s = MyHead(label='head label')
    s.nodeA = MyNode(label='hello')
    s.nodeB = MyNode(label='world')
    #print(s.tables())

    table = s.subgraph.tables()

    def normalize_ids(text: str) -> str:
        text = re.sub(r"0x[0-9a-fA-F]+", "0x<id>", text)
        return re.sub(r"\s*[0-9]+", '<num>', text)

    assert normalize_ids(table) == normalize_ids(ref_table)

    assert MutableSubgraph().tables().startswith("Subgraph NoneType")

def test_root_cursor_rollback():
    """The cached root cursor does not outlive a rollback of its node."""
    sg = MutableSubgraph()
    with pytest.raises(RuntimeError):
        with sg.updater() as u:
            u.add_single(Symbol.Tuple(), 0)
            assert isinstance(sg.root_cursor, Symbol)
            raise RuntimeError
    assert sg.root_cursor is None
    with sg.updater() as u:
        u.add_single(Schematic.Tuple(), 0)
    assert isinstance(sg.root_cursor, Schematic)

def test_short_tuple():
    """A NodeTuple with missing items raises instead of crashing."""
    short = tuple.__new__(Pin.Tuple, (None,))
    with pytest.raises(IndexError):
        short.set(pintype=PinType.In)

def test_subgraph_matches():
    ref = MutableSubgraph.load({
        0: Symbol.Tuple(outline=None),
        100: Pin.Tuple(pintype=PinType.In, pos=Vec2R(x=0, y=2), orient=R0),
        101: NPath.Tuple(parent=None, name='a', ref=100),
        102: Pin.Tuple(pintype=PinType.Out, pos=Vec2R(x=4, y=2), orient=R0),
        103: NPath.Tuple(parent=None, name='y', ref=102),
    })

    # 1. create subgraph via Subgraph.add():
    s = Symbol()
    assert s.subgraph.root_cursor is s
    a_nid = s.subgraph.add(Pin(pintype=PinType.In, pos=Vec2R(0, 2)))
    a_path_nid = s.subgraph.add(NPath(name='a', ref=a_nid))
    y_nid = s.subgraph.add(Pin(pintype=PinType.Out, pos=Vec2R(4, 2)))
    y_path_nid = s.subgraph.add(NPath(name='y', ref=y_nid))
    assert s.matches(ref)

    # Change of attribute should lead to inequivalence:
    s2 = s.copy()
    assert s2.subgraph.root_cursor is s2
    s2.outline = Rect4R(0, 0, 4, 4)
    assert not s2.matches(ref)
    # Original subgraph s should be unaffected:
    assert s.matches(ref)

    # Adding nodes should also lead to inequivalence:
    s3 = s.copy()
    s3.subgraph.add(Pin(pintype=PinType.In, pos=Vec2R(2, 0)))
    assert not s3.matches(ref)
    # Original subgraph s should be unaffected:
    assert s.matches(ref)

    # Removing nodes also lead to inequivalence:
    s4 = s.copy()
    with s4.updater() as u:
        u.remove_nid(a_nid)
        u.remove_nid(a_path_nid)
    assert not s4.matches(ref)
    # Original subgraph s should not unaffected:
    assert s.matches(ref)

    # 2. create subgraph using '%' shorthand (Subgraph.__mod__) instead of Subgraph.add:
    s5 = Symbol()
    a_cursor = s5 % Pin(pintype=PinType.In, pos=Vec2R(0, 2))
    with s5.updater() as u:
        NPath(name='a', ref=a_cursor.nid).insert_into(u, u.nid_generate())
    y_cursor = s5 % Pin(pintype=PinType.Out, pos=Vec2R(4, 2))
    with s5.updater() as u:
        NPath(name='y', ref=y_cursor.nid).insert_into(u, u.nid_generate())
    assert s5.matches(ref)

    # 3. create subgraph using implicit Node:
    s6 = Symbol()
    s6.a = Pin(pintype=PinType.In, pos=Vec2R(0, 2))
    s6.y = Pin(pintype=PinType.Out, pos=Vec2R(4, 2))
    assert s6.matches(ref)

def test_funcinserter():
    class Person(Node):
        in_subgraphs=[MyHead]
        best_friend = LocalRef(Node)

    ref = MutableSubgraph.load({
        0: MyHead.Tuple(label=None),
        22: Person(best_friend=23),
        23: Person(best_friend=22),
    })

    s = MyHead()
    def f(sgu, primary_nid):
        alice_nid = primary_nid
        bob_nid = sgu.nid_generate()
        sgu.add_single(Person(best_friend=bob_nid), alice_nid)
        sgu.add_single(Person(best_friend=alice_nid), bob_nid)
    inserter = FuncInserter(f)
    s.subgraph.add(inserter)

    assert isinstance(inserter, Inserter)
    assert s.matches(ref)

def test_inserter_node():
    assert isinstance(MyNode(), Inserter)
    assert issubclass(MyNode.Tuple, Inserter)

def test_nid_generator():
    s = MyHead()
    # Initial nid_alloc range:
    assert s.subgraph.nid_alloc == range(1, 2**32)
    assert len(s.subgraph.nodes) == 1

    # Adding a node changes nid_alloc. The new node will have nid=2.
    with s.updater() as u:
        MyNode(label='hello').insert_into(u, u.nid_generate())
    assert s.subgraph.nid_alloc == range(2, 2**32)
    assert len(s.subgraph.nodes) == 2
    assert s.subgraph.nodes[1].label == 'hello'

    # Just generating nids but not adding nodes will not change s.nid_alloc:
    with s.updater() as u:
        assert u.nid_generate() == 2
        assert u.nid_generate() == 3
    assert s.subgraph.nid_alloc == range(2, 2**32)

    # Adding a custom nid will increase s.nid_alloc more:
    with s.updater() as u:
        u.add_single(MyNode(label='world'), 1234)
    assert s.subgraph.nodes[1234].label == 'world'
    assert s.subgraph.nid_alloc == range(1235, 2**32)

def test_updater():
    s_orig = MyHead()
    assert s_orig.subgraph.nid_alloc.start == 1
    s = s_orig.copy()
    assert s.subgraph.internally_equal(s_orig.subgraph)

    # This updater has no effect on s, because commit is set to False manually:
    with s.updater() as u:
        MyNode(label='hello').insert_into(u, u.nid_generate())
        MyNode(label='world').insert_into(u, u.nid_generate())
        MyNode(label='foo').insert_into(u, u.nid_generate())
        MyNode(label='bar').insert_into(u, u.nid_generate())
        u.commit = False    
    assert s.subgraph.internally_equal(s_orig.subgraph)

    # This updater has no effect on s, because a constraint check fails:
    with pytest.raises(DanglingLocalRef):
        with s.updater() as u:
            NPath(parent=None, name='a', ref=100).insert_into(u, u.nid_generate())
    assert s.subgraph.internally_equal(s_orig.subgraph)

    # This updater mutates s, as commit is True (default) and no constraint check fails:
    with s.updater() as u:
        MyNode(label='hello').insert_into(u, u.nid_generate())
        MyNode(label='world').insert_into(u, u.nid_generate())
        MyNode(label='foo').insert_into(u, u.nid_generate())
        MyNode(label='bar').insert_into(u, u.nid_generate())
    assert not s.subgraph.internally_equal(s_orig.subgraph)
    assert s.subgraph.nid_alloc.start == 5

    s = s_orig.copy()
    with s.updater() as u:
        MyNode(label='hello').insert_into(u, u.nid_generate())

    # s was mutated by the committed updater...
    assert not s.subgraph.internally_equal(s_orig.subgraph)
    assert s.subgraph.nid_alloc.start == 2
    assert s.subgraph.nodes[1].label == 'hello'
    # ...but s_orig is unaffected (copy is independent).
    assert s_orig.subgraph.nid_alloc.start == 1
    assert len(s_orig.subgraph.nodes) == 1

    # update keeps the node type:
    with pytest.raises(OrdbException, match="cannot change the type"):
        s.subgraph.update(MyArrayNode.Tuple(val=1), 1)
    assert s.subgraph.nodes[1].label == 'hello'

def test_localref_integrity():
    class Person(Node):
        in_subgraphs=[MyHead]
        best_friend = LocalRef(Node)
        worst_enemy = LocalRef(Node)

    s = MyHead()

    alice = s % Person()
    bob = s % Person(best_friend=alice)
    charlie = s % Person(worst_enemy=bob)

    alice.update(best_friend=bob, worst_enemy=charlie)
    
    dangling_ref = 123456

    # Dangling reference on node add:
    s_before = s.copy()
    with pytest.raises(DanglingLocalRef) as exc_info:
        s % Person(worst_enemy=dangling_ref)
    assert exc_info.value.nid == dangling_ref
    assert s.matches(s_before)

    # Dangling reference on node removal:
    s_before = s.copy()
    with pytest.raises(DanglingLocalRef) as exc_info:
        with s.updater() as u:
            u.remove_nid(bob.nid)
            # This fails because bob is missing!
    assert exc_info.value.nid == bob.nid
    assert s.matches(s_before)

    # Dangling reference on node update:
    s_before = s.copy()
    with pytest.raises(DanglingLocalRef) as exc_info:
        charlie.worst_enemy = dangling_ref
    assert exc_info.value.nid == dangling_ref
    assert s.matches(s_before)

    s_before = s.copy()
    with pytest.raises(DanglingLocalRef) as exc_info:
        s.subgraph.remove_nid(alice.nid)
        # We cannot remove alice (dangling LocalRef).
    assert exc_info.value.nid == alice.nid
    assert s.matches(s_before)

    # But if we remove its reference first, we can remove alice:
    bob.best_friend = charlie
    s.subgraph.remove_nid(alice.nid)

def test_index():
    class NodeA(Node):
        in_subgraphs=[MyHead]
        color = Attr(int)
        color_idx = Index(color)

    s = MyHead()
    s.node1 = NodeA(color=123)
    s.node2 = NodeA(color=123)
    s.node3 = NodeA(color=456)

    # Low-level query by index and key:
    assert s.subgraph.query(NodeA.color_idx, 123) == [s.node1.nid, s.node2.nid]
    assert s.subgraph.query(NodeA.color_idx, 456) == [s.node3.nid]

    # Query API returns all nodes matching the key:
    got123 = {c.nid for c in s.all(NodeA.color_idx.query(123))}
    assert got123 == {s.node1.nid, s.node2.nid}
    got456 = {c.nid for c in s.all(NodeA.color_idx.query(456))}
    assert got456 == {s.node3.nid}
    # Non-existent key yields no results:
    assert list(s.all(NodeA.color_idx.query(999))) == []

def test_unique():
    class NodeU1(Node):
        in_subgraphs=[MyHead]
        label = Attr(str)
        unique_label = Index(label, unique=True)

    s = MyHead()
    s % NodeU1(label='hello')
    s2 = s.copy()
    with pytest.raises(UniqueViolation):
        s2 % NodeU1(label='hello')
    # Make sure neither the nodes nor the index was modified here:
    assert s2.subgraph.internally_equal(s.subgraph)
    assert len(s2.subgraph.query(NodeU1.unique_label, 'hello')) == 1

    # Updating an existing node to collide with another must also fail,
    # and leave the subgraph unchanged.
    s3 = MyHead()
    n_a = s3 % NodeU1(label='hello')
    n_b = s3 % NodeU1(label='world')
    s3_before = s3.copy()
    with pytest.raises(UniqueViolation):
        n_b.label = 'hello'
    assert s3.subgraph.internally_equal(s3_before.subgraph)
    assert s3.subgraph.query(NodeU1.unique_label, 'world') == [n_b.nid]

    # Removing a node then re-inserting the same label must succeed.
    s3.subgraph.remove_nid(n_a.nid)
    s3 % NodeU1(label='hello')

    # None values are not indexed by the unique constraint, so multiple
    # nodes with label=None are allowed.
    s4 = MyHead()
    s4 % NodeU1(label=None)
    s4 % NodeU1(label=None)

    # Updater rollback on UniqueViolation leaves state untouched.
    s5 = MyHead()
    s5 % NodeU1(label='hello')
    s5_before = s5.copy()
    with pytest.raises(UniqueViolation):
        with s5.updater() as u:
            NodeU1(label='world').insert_into(u, u.nid_generate())
            NodeU1(label='hello').insert_into(u, u.nid_generate())
    assert s5.subgraph.internally_equal(s5_before.subgraph)
    assert s5.subgraph.query(NodeU1.unique_label, 'world') == []

def test_cursor_remove():
    s = MyHead()
    s.node1 = MyNode(label='hello')
    s.node2 = MyNode(label='world')
    assert s.matches(MutableSubgraph.load({
        0: MyHead.Tuple(label=None),
        28: MyNode(label='hello'),
        29: NPath(parent=None, name='node1', ref=28),
        30: MyNode(label='world'),
        31: NPath(parent=None, name='node2', ref=30),
    }))

    del s.node2

    assert s.matches(MutableSubgraph.load({
        0: MyHead.Tuple(label=None),
        28: MyNode(label='hello'),
        29: NPath(parent=None, name='node1', ref=28),
    }))

    # Cannot delete node that does not exist:
    with pytest.raises(QueryException, match=r'Attribute or path .* not found'):
        del s.node2

    # Cannot delete attributes:
    with pytest.raises(TypeError, match=r'Attributes cannot be deleted.'):
        del s.node1.label

    # Cannot delete attributes, also for root node:
    with pytest.raises(TypeError, match=r'Attributes cannot be deleted.'):
        del s.label

def test_freeze():
    s = MyHead(label='head label')
    assert isinstance(s, MutableNode)
    assert isinstance(s, MyHead.Mutable)
    assert isinstance(s, MyHead)
    s.node1 = MyNode(label='hello')
    assert isinstance(s.node1, MutableNode)
    assert isinstance(s.node1, MyNode.Mutable)
    assert isinstance(s.node1, MyNode)
    s.node2 = MyNode(label='world')
    s.node1.label = 'ahoy'
    assert s.mutable

    s=s.freeze()
    assert not s.mutable
    assert isinstance(s, FrozenNode)
    assert isinstance(s, MyHead.Frozen)
    assert isinstance(s, MyHead)
    assert isinstance(s.node1, FrozenNode)
    assert isinstance(s.node1, MyNode.Frozen)
    assert isinstance(s.node1, MyNode)

    with pytest.raises(TypeError, match=r'Subgraph is already frozen.'):
        s.freeze()

    s_copy = s.thaw()
    assert s_copy.mutable
    s_copy.freeze()

    with pytest.raises(TypeError, match=r'Unsupported operation on FrozenSubgraph.'):
        s.node1.label = 'beep'

def test_hash_eq():
    a1 = MyHead(label='alice')
    a2 = MyHead(label='alice')
    b = MyHead(label='bob')

    # Mutable nodes/subgraphs behave like objects (each has an own 'identity'):
    assert len({hash(a1), hash(a2), hash(b)}) == 3
    assert len({hash(a1.subgraph), hash(a2.subgraph), hash(b.subgraph)}) == 3
    assert a1 != a2
    assert b != a1

    # Frozen subgraphs behave like immutable types (eq and hash match when they are internally equal):
    assert a1.subgraph.freeze() == a2.subgraph.freeze()
    assert a1.subgraph.freeze() is not a2.subgraph.freeze()
    assert len({
        hash(a1.subgraph.freeze()),
        hash(a2.subgraph.freeze()),
        hash(b.subgraph.freeze()),
        }) == 2
    assert len({
        hash(a1.subgraph.freeze()),
        hash(a2.subgraph.freeze()),
        hash(b.subgraph.freeze()),
        hash(a1.subgraph),
        hash(a2.subgraph),
        hash(b.subgraph),
        }) == 5

    # Frozen nodes also behave like immutable types:
    assert a1.freeze() == a2.freeze()
    assert a1.freeze() == a1.freeze()
    assert a1.freeze() is not a2.freeze()
    assert a1.freeze() is not a1.freeze()
    assert a1.freeze() != a1
    assert a1 != a1.freeze()
    assert b.freeze() != a1.freeze()
    assert len({
        hash(a1.freeze()),
        hash(a2.freeze()),
        hash(b.freeze()),
        }) == 2
    assert len({
        hash(a1.freeze()),
        hash(a2.freeze()),
        hash(b.freeze()),
        hash(a1),
        hash(a2),
        hash(b),
        }) == 5

def test_copy():
    from copy import copy
    
    a1 = MyHead(label='alice')
    a1.node1 = MyNode(label='hello')
    
    # copy() of SubgraphRoot is deep:
    a2 = a1.copy()
    a3 = copy(a1)
    assert a1 != a2
    assert a1 != a3
    assert a1.freeze() == a2.freeze()
    assert a1.freeze() is not a2.freeze()

    # Frozen Nodes are not copied.
    f = a1.freeze()
    assert f.copy() == f
    assert copy(f) == f
    assert f.copy() is f
    assert copy(f) is f

    # copy() of Nodes that are not SubgraphRoot is shallow:
    n1 = a1.node1
    n2 = copy(n1)
    assert n1 == n2
    assert n1 is n2
    with pytest.raises(AttributeError):
        n2.copy() # To prevent confusion, this method does not exist.

def test_cursor_attribute():
    s = MyHead(label='hi')
    assert s.label == 'hi'
    assert type(s) is MyHead.Mutable
    
    s.label = 'blub'

    with pytest.raises(TypeError, match=r'Attributes cannot be deleted.'):
        del s.label

def test_cursor_paths():
    class MyNodeNonLeaf(NonLeafNode):
        in_subgraphs=[MyHead]
        label = Attr(str)

    s = MyHead()
    s.sub = PathNode()

    npath_nid = s.sub.npath_nid
    npath  = s.sub.npath
    assert isinstance(s.sub.npath, NPath.Tuple)
    assert (npath.name, npath.parent, npath.ref) == ('sub', None, None)

    with pytest.raises(OrdbException):
        s['undefined']

    with pytest.raises(AttributeError):
        s.undefined

    # Attribute assignment does not create children that reading the
    # attribute would not return; item assignment does.
    with pytest.raises(AttributeError, match=r"use x\['update'\] = "):
        s.update = PathNode()
    s['update'] = PathNode()
    assert isinstance(s['update'], PathNode)
    del s['update']
    with pytest.raises(AttributeError, match="MyHead has no attribute 'labl'"):
        s.labl = 'hello'

    s.sub.sub = PathNode()
    npath2 = s.sub.sub.npath
    assert (npath2.name, npath2.parent, npath2.ref) == ('sub', npath_nid, None)

    s.node1 = MyNode()
    npath3 = s.node1.npath
    assert (npath3.name, npath3.parent, npath3.ref) == ('node1', None, s.node1.nid)

    # Leaf nodes cannot have NPath children:
    with pytest.raises(AttributeError):
        s.node1.subnode = MyNode()

    # Non-leaf nodes can have NPath children. Not sure if this is helpful in any situation.
    s.node2 = MyNodeNonLeaf(label='hello')
    s.node2.subnode = MyNode(label='world')
    assert s.node2.subnode.label == 'world'
    assert s.node2.label == 'hello'

    # .parent:
    assert s.node2.parent == s
    assert s.node2.subnode.parent == s.node2
    assert s.sub.sub.parent.parent == s
    with pytest.raises(QueryException, match="Subgraph root has no parent"):
        s.parent

    # Test item access (x[y]):
    assert s['sub'] == s.sub # But the root cursor is.
    assert s.sub['sub'] == s.sub.sub # And other cursors are, too.

def test_full_path():
    s = MyHead()
    assert s.full_path_list() == []
    # The root has no hierarchical path: full_path_str() raises, while the
    # non-raising full_path_label() returns the "??<nid>" placeholder.
    with pytest.raises(TypeError):
        s.full_path_str()
    assert s.full_path_label() == "??0"
    s.hello = PathNode()
    assert s.hello.full_path_list() == ['hello']
    assert s.hello.full_path_str() == 'hello'
    assert repr(s.hello) == 'PathNode.Mutable(path=hello)'
    s.hello.world = PathNode()
    assert s.hello.world.full_path_list() == ['hello', 'world']
    assert s.hello.world.full_path_str() == 'hello.world'
    assert repr(s.hello.world) == 'PathNode.Mutable(path=hello.world)'

    s.array = PathNode()
    s.array[0] = PathNode()
    s.array[123456789] = PathNode()
    s.array[0].sub = PathNode()
    assert s.array[0].sub.full_path_list() == ['array', 0, 'sub']
    assert s.array[0].sub.full_path_str() == 'array[0].sub'
    assert repr(s.array[0].sub) == 'PathNode.Mutable(path=array[0].sub)'
    assert s.array[123456789].full_path_str() == 'array[123456789]'
    assert repr(s.array[123456789]) == 'PathNode.Mutable(path=array[123456789])'

def test_add_pathnode():
    """Test that two equivalent PathNode() constructions produce equal results."""
    a = MyHead()
    a.hello = PathNode()
    a.hello[123] = PathNode()

    b = MyHead()
    b.hello = PathNode()
    b.hello[123] = PathNode()

    assert a.freeze() == b.freeze()


def test_cursor_paths_unique():
    s = MyHead()
    s.sub = PathNode()
    s.node1 = MyNode()

    s2 = s.copy()

    with pytest.raises(OrdbException, match=r"Path exists"):
        s2.sub = PathNode()
    assert s2.matches(s) # Make sure no partial insertion was done.

    with pytest.raises(OrdbException, match=r"Path exists"):
        s2.sub = MyNode()
    assert s2.matches(s) # Make sure no partial insertion was done.

    with pytest.raises(OrdbException, match=r"Path exists"):
        s2.node1 = PathNode()
    assert s2.matches(s) # Make sure no partial insertion was done.

    with pytest.raises(OrdbException, match=r"Path exists"):
        s2.node1 = MyNode()
    assert s2.matches(s) # Make sure no partial insertion was done.

def test_polyvec2r():
    s = Symbol()
    s.poly = SymbolPoly(vertices=[Vec2R(1, 1), Vec2R(1, 3), Vec2R(3, 3)])
    s.poly2 = SymbolPoly(vertices=[(1, 1), (1, 3), (3, 3)])
    assert s.poly.vertices() == [Vec2R(1, 1), Vec2R(1, 3), Vec2R(3, 3)]
    assert s.poly2.vertices() == [Vec2R(1, 1), Vec2R(1, 3), Vec2R(3, 3)]

def test_polyvec2r_typecheck():
    s = Symbol()
    s.poly = SymbolPoly()
    s.poly % PolyVec2R(order=1, pos=Vec2R(1,2))
    s.poly % PolyVec2R(order=2, pos=Vec2R(3,4))

    with pytest.raises(ModelViolation):
        s.poly % PolyVec2I(order=1, pos=Vec2I(3,4))

    assert s.poly.vertices() == [Vec2R(1, 2), Vec2R(3, 4)]

def test_polyvec2r_remove():
    s = Symbol()
    s.poly = SymbolPoly(vertices=[Vec2R(1, 1), Vec2R(1, 3), Vec2R(3, 3)])
    assert len(list(s.all(PolyVec2R))) == 3
    del s.poly # does the same as s.poly.remove()
    with pytest.raises(AttributeError):
        s.poly
    assert len(list(s.all(PolyVec2R))) == 0


def test_npath_double_reference():
    s = MyHead()
    nid = s.subgraph.add(MyNode(label='hello'))
    s.subgraph.add(NPath(parent=None, name='path1', ref=nid))
    # Two NPaths are not allowed to reference the same node:
    with pytest.raises(UniqueViolation):
        s.subgraph.add(NPath(parent=None, name='path2', ref=nid))

def test_cursor_at_npath():
    s = MyHead()
    node_without_npath = s % MyNode(label='hello')
    s.node_with_npath = MyNode(label='world')
    assert s.node_with_npath.npath_nid > 0
    
    # cursor_at for a node without NPath returns a cursor without npath_nid.
    c_node_without_npath = s.subgraph.cursor_at(node_without_npath.nid)
    assert c_node_without_npath.nid == node_without_npath.nid
    assert c_node_without_npath.npath_nid is None

    # cursor_at for a node with NPath returns a cursor where npath_nid was looked up:
    c_node_with_npath = s.cursor_at(s.node_with_npath.nid)
    assert c_node_with_npath.nid == s.node_with_npath.nid
    assert c_node_with_npath.npath_nid == s.node_with_npath.npath_nid

    # ...unless lookup_npath is set to False.
    c_node_with_npath = s.cursor_at(s.node_with_npath.nid, lookup_npath=False)
    assert c_node_with_npath.nid == s.node_with_npath.nid
    assert c_node_with_npath.npath_nid is None

def test_index_sort_nid():
    class MyItem(Node):
        in_subgraphs=[MyHead]
        ref    = LocalRef(MyNode)
        order  = Attr(int)
        idx_ref = Index(ref)

    s = MyHead()
    with s.updater() as u:
        u.add_single(MyNode(), 1)
        u.add_single(MyItem(order=3, ref=1), 100)
        u.add_single(MyItem(order=2, ref=1), 98)
        u.add_single(MyItem(order=1, ref=1), 99)
        u.add_single(MyItem(order=4, ref=1), 102)
        u.add_single(MyItem(order=5, ref=1), 101)

    index_values = s.all(MyItem.idx_ref.query(1), wrap_cursor=False)
    assert list(index_values) == [98, 99, 100, 101, 102] # ordered by nid

def test_index_custom_sort():
    class MyItem(Node):
        in_subgraphs=[MyHead]
        ref    = LocalRef(MyNode)
        order  = Attr(int)
        idx_ref = Index(ref, sortkey=lambda node: node.order)
        idx_desc = Index(ref, sortkey=lambda node: -node.order) # called per node

    s = MyHead()
    with s.updater() as u:
        u.add_single(MyNode(), 1)
        u.add_single(MyItem(order=3, ref=1), 100)
        u.add_single(MyItem(order=True, ref=1), 98) # stored boxed
        u.add_single(MyItem(order=-2**63 + 1, ref=1), 99) # stored boxed
        u.add_single(MyItem(order=4, ref=1), 102)
        u.add_single(MyItem(order=5, ref=1), 101)

    index_values = s.all(MyItem.idx_ref.query(1), wrap_cursor=False)
    assert index_values == [99, 98, 100, 102, 101] # ordered by node.order
    assert s.all(MyItem.idx_desc.query(1), wrap_cursor=False) == index_values[::-1]
    with pytest.raises(OverflowError):
        with s.updater() as u:
            u.add_single(MyItem(order=2**70, ref=1), 103)

def test_subgraph_ntype():
    s = MyHead()
    assert isinstance(s, MyHead)
    assert isinstance(s.tuple, MyHead.Tuple)

def test_all_ntype():
    class NodeA(Node):
        in_subgraphs=[MyHead]
        text = Attr(str)

    class NodeB(Node):
        in_subgraphs=[MyHead]
        text = Attr(str)

    s = MyHead()
    s % NodeA(text="A1")
    s % NodeA(text="A2")
    s % NodeB(text="B1")
    s % NodeB(text="B2")

    q1 = s.all(NodeA)
    assert [c.text for c in q1] == ['A1', 'A2']
    q2 = s.all(NodeB)
    assert [c.text for c in q2] == ['B1', 'B2']

def test_cursor_localref():
    class MyNodeItem(Node):
        in_subgraphs=[MyHead]
        ref = LocalRef(MyNode)
        text = Attr(str)

    s = MyHead()
    s.n1 = MyNode()
    n1_foo = s.n1 % MyNodeItem(text='n1 foo')

    assert n1_foo.ref == s.n1

    # '%' on a node sets ref itself: passing ref as well, or adding a node
    # without LocalRef 'ref', is rejected (NodeTuple and Inserter case).
    for item in MyNodeItem(ref=s.n1), FuncInserter(MyNodeItem(ref=s.n1).insert_into):
        with pytest.raises(TypeError, match="ref was also passed"):
            s.n1 % item
    for item in MyNode(), FuncInserter(MyNode().insert_into):
        with pytest.raises(TypeError, match="MyNode has no LocalRef attribute 'ref'"):
            s.n1 % item
    # Nothing was inserted by the rejected statements:
    assert list(s.all(MyNodeItem)) == [n1_foo] and list(s.all(MyNode)) == [s.n1]

def test_cursor_externalref():
    class NodeExtRef(Node):
        in_subgraphs=[MyHead]
        subg = SubgraphRef(MyHead)
        eref = ExternalRef(MyNode, of_subgraph=lambda c: c.subg)

    s1 = MyHead()
    s1.n1 = MyNode(label='hello')
    s1 = s1.freeze()

    s2 = MyHead()
    s2.n1 = MyNode(label='world')
    s2 = s2.freeze()

    s3 = MyHead()
    s3.e1 = NodeExtRef(subg=s1, eref=s1.n1.nid)
    s3.e2 = NodeExtRef(subg=s2, eref=s2.n1.nid)

    assert s3.e1.eref == s1.n1
    assert s3.e2.eref == s2.n1

# The native check of attribute chains and the per-node call of other
# functions must agree.
@pytest.mark.parametrize('of_subg', [lambda c: c.subg, lambda c: getattr(c, 'subg')],
    ids=['native', 'called'])
def test_externalref_validation(of_subg):
    class NodeA(Node):
        in_subgraphs=[MyHead]
        text = Attr(str)

    class NodeB(Node):
        in_subgraphs=[MyHead]
        text = Attr(str)

    class NodeExtRef(Node):
        in_subgraphs=[MyHead]
        subg = SubgraphRef(MyHead)
        eref = ExternalRef(NodeB, of_subgraph=of_subg)

    s_ref = MyHead()
    s_ref.a = NodeA(text='A')
    s_ref.b = NodeB(text='B')
    s_ref = s_ref.freeze()

    # factory accepts Node and int values
    NodeExtRef(subg=s_ref, eref=s_ref.b)
    NodeExtRef(subg=s_ref, eref=s_ref.b.nid)
    with pytest.raises(TypeError):
        NodeExtRef(subg=s_ref, eref='not-an-int')

    # deferred integrity check for wrong referenced type
    s = MyHead()
    with pytest.raises(ModelViolation, match="ExternalRef invalid reference"):
        s.bad = NodeExtRef(subg=s_ref, eref=s_ref.a)

    # deferred integrity check for dangling reference
    class NodeExtRefMandatory(Node):
        in_subgraphs=[MyHead]
        subg = SubgraphRef(MyHead)
        eref = ExternalRef(NodeB, of_subgraph=of_subg, optional=False)

    s.good = NodeExtRef(subg=s_ref, eref=s_ref.b.nid)
    s.good2 = NodeExtRefMandatory(subg=s_ref, eref=s_ref.b.nid)
    s.unset = NodeExtRef(subg=s_ref)
    assert s.good.eref == s_ref.b and type(s.good.eref) is type(s_ref.b)
    assert s.unset.eref is None

    dangling_ref = 123456
    with pytest.raises(DanglingExternalRef) as exc_info:
        s.bad_dangling = NodeExtRefMandatory(subg=s_ref, eref=dangling_ref)
    assert exc_info.value.nid == dangling_ref

def test_schema_lambdas_native():
    """All sortkey and of_subgraph functions of the ORDeC schema are attribute
    chains evaluated natively, except the ones computing the subgraph."""
    from ordec.core.ordb.base import _attr_chain, _ext_native, _sort_native

    def subclasses(c):
        for sc in c.__subclasses__():
            yield sc
            yield from subclasses(sc)

    called = set()
    for cls in set(subclasses(Node)):
        if not cls.__module__.startswith('ordec.') or not cls.in_subgraphs:
            continue
        if cls.Tuple._cursor_type is not cls: # Mutable/Frozen variants
            continue
        by_name = cls.Tuple._attrdesc_by_name
        for name, ad in by_name.items():
            if isinstance(ad.attr, ExternalRef) and not _ext_native(cls, ad.attr, by_name):
                called.add(f'{cls.__name__}.{name}')
        for index in cls.Tuple.indices:
            if isinstance(index, Index) and index.sortkey and _sort_native(index, by_name) is None:
                called.add(f'{cls.__name__} sortkey')
    assert called == {'SimInstance.eref', 'SimNet.eref', 'SimPin.eref'}

    # Decided from the bytecode, not by calling the function:
    assert _attr_chain(lambda c: c.a if isinstance(c, int) else c.b) is None

def test_index_externalref_by_node():
    class NodeExtRef(Node):
        in_subgraphs=[MyHead]
        subg = SubgraphRef(MyHead)
        eref = ExternalRef(MyNode, of_subgraph=lambda c: c.subg)
        eref_idx = Index(eref)

    s_ref = MyHead()
    s_ref.n1 = MyNode(label='subgraph')
    s_ref = s_ref.freeze()

    s = MyHead()
    s.e1 = NodeExtRef(subg=s_ref, eref=s_ref.n1)
    s.e2 = NodeExtRef(subg=s_ref, eref=s_ref.n1)

    q = list(s.all(NodeExtRef.eref_idx.query(s_ref.n1)))
    assert [n.nid for n in q] == [s.e1.nid, s.e2.nid]

def test_subgraph_mismatch():
    """A Node assigned to a reference must be of the referenced subgraph, not
    just have a nid that exists there."""
    class Person(Node):
        in_subgraphs=[MyHead]
        friend = LocalRef(Node)

    class NodeExtRef(Node):
        in_subgraphs=[MyHead]
        subg = SubgraphRef(MyHead)
        eref = ExternalRef(MyNode, of_subgraph=lambda c: c.subg)

    other = MyHead()
    other.x = Person()
    s = MyHead()
    s.a = Person()
    before = s.freeze()
    with pytest.raises(SubgraphMismatch, match="LocalRef Person.friend was"
        " assigned a node of another subgraph"):
        s % Person(friend=other.x)
    with pytest.raises(SubgraphMismatch):
        s.a.friend = before.a # a snapshot is another subgraph
    assert s.freeze() == before
    # Rejected before writing: the updater stays usable.
    with s.updater():
        s.b = Person(friend=s.a)
        with pytest.raises(SubgraphMismatch):
            s.b.friend = other.x
    assert s.b.friend == s.a

    def ref_subgraph(label):
        r = MyHead()
        r[label] = MyNode(label=label)
        return r.freeze()
    s1, s2 = ref_subgraph('a'), ref_subgraph('b')
    with pytest.raises(SubgraphMismatch):
        s.e = NodeExtRef(subg=s1, eref=s2.b)
    # Nodes of a frozen subgraph of equal content are accepted:
    s.e = NodeExtRef(subg=s1, eref=ref_subgraph('a').a)
    # Checked against the subgraph referenced by the written record:
    s.e.update(subg=s2, eref=s2.b)
    assert s.e.eref.label == 'b'

def test_typecheck_simple():
    class NodeA(Node):
        in_subgraphs=[MyHead]
        text = Attr(str)

    with pytest.raises(TypeError):
        NodeA(text=123)

def test_typecheck_custom():
    class NodeA(Node):
        in_subgraphs=[MyHead]
        size = Attr(int, typecheck_custom=lambda v: isinstance(v, int) and v >=0)

    NodeA(size=123)

    with pytest.raises(TypeError):
        NodeA(size=-1)

def test_mandatory():
    class NodeA(Node):
        in_subgraphs=[MyHead]
        text = Attr(str, optional=False)

    h = MyHead()

    h % NodeA(text='hello')

    with pytest.raises(ModelViolation, match="'text' is not optional"):
        h % NodeA()

    with pytest.raises(ModelViolation, match="'text' is not optional"):
        h % NodeA(text=None)

def test_refcheck_localref():
    class NodeA(Node):
        in_subgraphs=[MyHead]
        text = Attr(str)

    class NodeB(Node):
        in_subgraphs=[MyHead]
        text = Attr(str)

    class NodeRef(Node):
        in_subgraphs=[MyHead]
        ref = LocalRef(NodeB)

    s = MyHead()
    s.a = NodeA()
    s.b = NodeB()
    s % NodeRef(ref=s.b)

    with pytest.raises(ModelViolation):
        s % NodeRef(ref=s.a)

def test_replace():
    class NodeA(Node):
        in_subgraphs=[MyHead]
        text = Attr(str)

    class NodeB(Node):
        in_subgraphs=[MyHead]
        text = Attr(str)

    s = MyHead()
    s.x = NodeA()
    assert len(list(s.all(NodeA))) == 1
    s.x.replace(NodeB())
    assert len(list(s.all(NodeA))) == 0
    assert isinstance(s.x, NodeB)

def test_replace_nonleaf_to_leaf():
    class NodeA(NonLeafNode):
        in_subgraphs=[MyHead]
        text = Attr(str)

    class NodeB(Node):
        in_subgraphs=[MyHead]
        text = Attr(str)

    s = MyHead()
    s.x = NodeA()
    s.y = NodeA()
    s.y.sub = PathNode()
    assert len(list(s.all(NodeA))) == 2
    s.x.replace(NodeB())
    assert len(list(s.all(NodeA))) == 1
    assert isinstance(s.x, NodeB)
    with pytest.raises(OrdbException, match="Cannot replace non-leaf node that has children."):
        s.y.replace(NodeB())
    assert len(list(s.all(NodeA))) == 1
    assert isinstance(s.y, NodeA)

def test_nonleafnode_children():
    class NodeA(NonLeafNode):
        in_subgraphs=[MyHead]
        text = Attr(str)

    class NodeB(Node):
        in_subgraphs=[MyHead]
        text = Attr(str)

    s = MyHead()
    s.branch = NodeA(text='branch')
    s.branch.a = NodeB(text='A')
    s.branch.b = NodeB(text='B')
    s.branch.empty = PathNode()

    children = list(s.branch.children())
    assert [c.npath.name for c in children] == ['a', 'b', 'empty']
    assert isinstance(children[0], NodeB)
    assert isinstance(children[1], NodeB)
    assert isinstance(children[2], PathNode)
    assert children[2].nid is None

def test_localref_mandatory():
    class NodeA(Node):
        in_subgraphs=[MyHead]
        text = Attr(str)

    class NodeRef(Node):
        in_subgraphs=[MyHead]
        ref = LocalRef(NodeA, optional=False)

    # No problem if we do not attach the NodeTuple:
    NodeRef()
    NodeRef(ref=None)

    h = MyHead()
    h.a = NodeA()

    h.a % NodeRef()

    h % NodeRef(ref=h.a)

    with pytest.raises(ModelViolation, match="'ref' is not optional"):
        h % NodeRef()
        
    with pytest.raises(ModelViolation, match="'ref' is not optional"):
        h % NodeRef(ref=None)
        
def test_statements_join_updater():
    """Inside an updater, statements run in its transaction: a LocalRef may
    point forward, and an invalid value is found at with-exit, which rolls
    back the whole updater."""
    class Item(Node):
        in_subgraphs = [MyHead]
        ref = LocalRef(MyNode)

    h = MyHead()
    with h.updater() as u:
        item = h % Item()
        nid = u.nid_generate()
        item.ref = nid # no node at nid yet
        u.add_single(MyNode(label='later'), nid)
    assert item.ref.label == 'later'

    count = h.subgraph.count()
    with pytest.raises(DanglingLocalRef) as exc_info:
        with h.updater():
            h.m = MyNode(label='m')
            item.ref = 12345
            assigned = True
    assert assigned
    assert f"Item(nid={item.nid}), attribute 'ref'" in exc_info.value.__notes__[0]
    assert h.subgraph.count() == count and item.ref.label == 'later'

def test_typecheck_subgraphref():
    class AnotherHead(SubgraphRoot):
        label = Attr(str)

    class NodeExtRef(Node):
        in_subgraphs=[MyHead]
        subg = SubgraphRef(MyHead)

    e1 = MyHead().freeze()
    e2 = AnotherHead().freeze()

    NodeExtRef(subg=e1)

    with pytest.raises(TypeError):
        NodeExtRef(subg=e2)

def test_subgraphref_mandatory():
    class NodeExtRef(Node):
        in_subgraphs=[MyHead]
        subg = SubgraphRef(MyHead, optional=False)

    e1 = MyHead().freeze()

    h = MyHead()
    
    h % NodeExtRef(subg=e1)

    with pytest.raises(ModelViolation, match="'subg' is not optional"):
        h % NodeExtRef()

    with pytest.raises(ModelViolation, match="'subg' is not optional"):
        h % NodeExtRef(subg=None)

def test_set_byattr():
    class NodeA(NonLeafNode):
        in_subgraphs=[MyHead]
        text1 = Attr(str)
        text2 = Attr(str)

    class UnrelatedNode(NonLeafNode):
        in_subgraphs=[MyHead]
        text1 = Attr(str)
        text2 = Attr(str)

    h = MyHead()
    h.a = NodeA(text1="Hello", text2="world")

    #print(h.a.tuple.set_byattr(NodeA.text2, 'you!'))
    h.a.update_byattr(NodeA.text2, 'you!')

    assert h.a.text1 == "Hello"
    assert h.a.text2 == "you!"

    # Passing an Attr that belongs to an unrelated node type must raise:
    with pytest.raises(OrdbException):
        h.a.update_byattr(UnrelatedNode.text2, 'test')

def test_assign_npath():
    """Assign a NPath to a node that as previously inserted anonymously."""

    class NodeA(NonLeafNode):
        in_subgraphs=[MyHead]
        text = Attr(str)

    s = MyHead()
    x = s % NodeA(text='hello')
    s.x = x
    assert s.x.nid == x.nid

    # Cursors are equal if they select the same node (the NPath is not part
    # of the identity):
    assert s.x == x

    with pytest.raises(UniqueViolation):
        # Ensure that we cannot assign multiple paths to a node:
        s.y = x

# Query results and node values are snapshots
# ---------------------------------------------

class GuardNode(Node):
    in_subgraphs = [MyHead]
    color = Attr(int)
    color_idx = Index(color)

def test_query_snapshot():
    s = MyHead()
    s.node1 = GuardNode(color=123)
    s.node2 = GuardNode(color=123)
    frozen = s.freeze()
    h = hash(frozen)
    nids = s.all(GuardNode.color_idx.query(123), wrap_cursor=False)
    nids.append(999) # query results are detached from the index
    assert s.all(GuardNode.color_idx.query(123), wrap_cursor=False) == nids[:2]
    with pytest.raises(TypeError):
        s.subgraph.nodes[1] = 'garbage'
    # Iterating a query result while removing exactly its nodes:
    for node in s.all(GuardNode.color_idx.query(123)):
        node.remove()
    assert list(s.all(GuardNode)) == []
    assert len(frozen.subgraph.query(GuardNode.color_idx, 123)) == 2
    assert hash(frozen) == h

# Transactions: reads through the subgraph see uncommitted changes; freeze
# and copy are refused while an updater is open; nested updaters roll back
# as a unit.

def _labels(sg):
    return sorted(node.label for node in sg.all(MyNode))

def test_open_updater():
    s = MyHead().subgraph
    with s.updater() as u:
        u.add_single(MyNode(label='pre'), u.nid_generate())
    with s.updater() as u:
        u.add_single(MyNode(label='mid'), u.nid_generate())
        assert _labels(s) == ['mid', 'pre']
        with pytest.raises(OrdbException, match="while an updater is open"):
            s.freeze()
        with pytest.raises(OrdbException, match="while an updater is open"):
            s.copy()
    snap = s.freeze()
    with pytest.raises(RuntimeError):
        with s.updater() as outer:
            outer.add_single(MyNode(label='outer'), outer.nid_generate())
            with s.updater() as inner:
                inner.add_single(MyNode(label='inner'), inner.nid_generate())
            assert _labels(s) == ['inner', 'mid', 'outer', 'pre']
            raise RuntimeError()
    assert s.freeze() == snap
    with s.updater() as u: # the mutable stays usable
        u.add_single(MyNode(label='post'), u.nid_generate())
    assert _labels(s) == ['mid', 'post', 'pre']
    assert _labels(snap) == ['mid', 'pre']
    # An updater abandoned without __exit__ is rolled back with the updaters
    # opened inside it, which refuse further use.
    outer = s.updater()
    outer.__enter__()
    outer.add_single(MyNode(label='lost'), outer.nid_generate())
    inner = s.updater()
    inner.__enter__()
    del outer
    assert _labels(s) == ['mid', 'post', 'pre']
    with pytest.raises(OrdbException, match="rolled back"):
        inner.nid_generate()
    with pytest.raises(OrdbException, match="rolled back"):
        inner.__exit__(None, None, None)
    s.freeze()

class ValueNode(Node):
    in_subgraphs = [MyHead]
    arrayable = True
    num = Attr(int)
    pos = Attr(Vec2I)

def test_stored_values():
    """Values outside the native slot encoding (None, big ints, bools)
    round-trip and compare like plain values."""
    s = MyHead()
    values = [(1, Vec2I(1, 2)), (None, None), (2**80, Vec2I(-2**63 + 5, 7)),
        (True, Vec2I(0, 0)), (-2**63, Vec2I(2**70, 1))]
    nids = [(s % ValueNode(num=n, pos=p)).nid for n, p in values]
    for nid, (n, p) in zip(nids, values):
        node = s.subgraph.cursor_at(nid)
        assert (node.num, node.pos) == (n, p)
        assert type(node.num) is type(n)
    arrays = s.arrays(ValueNode, partial=True)
    assert arrays['nid'].tolist() == [nids[0], nids[3]]
    assert arrays['pos'].tolist() == [[1, 2], [0, 0]]
    with pytest.raises(ValueError):
        s.arrays(ValueNode)
    t = s.copy()
    t.subgraph.cursor_at(nids[2]).num = 2**80 # equal value, new object
    assert s.freeze() == t.freeze() and hash(s.freeze()) == hash(t.freeze())

def test_array_width_checked():
    class Vec9(tuple):
        array_width = 9
    with pytest.raises(TypeError, match="array_width"):
        class Vec9Node(Node):
            in_subgraphs = [MyHead]
            v = Attr(Vec9)

def test_gc_shared_blocks():
    """Cycles through storage shared by snapshots are collected."""
    import gc, weakref
    class Holder:
        pass
    class ObjHead(SubgraphRoot):
        obj = Attr(object)
    h = Holder()
    root = ObjHead(obj=h)
    frozen = root.freeze()
    h.back = (root, frozen)
    refs = [weakref.ref(root.subgraph), weakref.ref(frozen.subgraph)]
    del h, root, frozen
    gc.collect()
    assert [r() for r in refs] == [None, None]

class KeyNode(Node):
    in_subgraphs = [MyHead]
    key = Attr(object)
    key_idx = Index(key)

def test_concurrent_writes_rejected():
    """Writes from a second thread while an updater is open, and writes
    from Python code running inside an ORDB operation, raise instead of
    corrupting the storage."""
    import threading
    s = MyHead()

    class Key:
        armed = False
        def __hash__(self):
            if self.armed:
                s % MyNode(label='from __hash__')
            return 1
    key = Key()
    node = KeyNode(key=key)
    key.armed = True
    with pytest.raises(OrdbException, match="while ORDB is modifying it"):
        s % node
    assert list(s.all(KeyNode)) == [] and list(s.all(MyNode)) == []

    errors = []
    def other_thread():
        try:
            s % MyNode(label='other')
        except OrdbException as e:
            errors.append(e)
        errors.append(len(list(s.all(MyNode)))) # reading is allowed
    with s.updater() as u:
        u.add_single(MyNode(label='owner'), u.nid_generate())
        t = threading.Thread(target=other_thread)
        t.start()
        t.join()
    assert "another thread" in str(errors[0]) and errors[1] == 1
    assert [n.label for n in s.all(MyNode)] == ['owner']

def test_key_hash_matches_eq():
    """Index queries and content hashes agree with ==, also across value
    types (int vs. float or numpy int, tuple vs. Vec2I)."""
    import numpy as np
    s = MyHead()
    a = s % KeyNode(key=(1, 2))
    b = s % KeyNode(key=-1)
    assert list(s.all(KeyNode.key_idx.query((np.int64(1), 2.0)))) == [a]
    assert list(s.all(KeyNode.key_idx.query(Vec2I(1, 2)))) == [a]
    assert list(s.all(KeyNode.key_idx.query(-1.0))) == [b]
    t = MyHead()
    t % KeyNode(key=(True, 2))
    t % KeyNode(key=np.int64(-1))
    assert s.freeze() == t.freeze() and hash(s.freeze()) == hash(t.freeze())
