from __future__ import annotations

import json

from os_agent.ax_tree import collect_sensitive, parse


def test_executor_position_size_wire_format_yields_frame():
    node = {
        "role": "AXWindow",
        "title": "dahai",
        "label": None,
        "position": [500.0, 177.0],
        "size": [920.0, 464.0],
        "enabled": None,
        "actions": ["AXRaise"],
        "children": [
            {
                "role": "AXSecureField",
                "title": None,
                "label": "password",
                "position": [600.0, 300.0],
                "size": [200.0, 24.0],
                "children": [],
            }
        ],
    }
    tree = parse(json.dumps(node))
    assert tree is not None
    assert tree.frame == [500.0, 177.0, 920.0, 464.0]
    assert tree.has_frame
    child = tree.children[0]
    assert child.frame == [600.0, 300.0, 200.0, 24.0]
    assert child.has_frame
    assert child.is_sensitive


def test_executor_position_size_sensitive_collected():
    node = {
        "role": "AXWindow",
        "title": "t",
        "label": None,
        "position": [0.0, 0.0],
        "size": [800.0, 600.0],
        "children": [
            {
                "role": "AXTextField",
                "title": None,
                "label": "user",
                "position": [100.0, 100.0],
                "size": [200.0, 24.0],
                "children": [],
            },
            {
                "role": "AXSecureTextField",
                "title": None,
                "label": "pw2",
                "position": [400.0, 300.0],
                "size": [300.0, 24.0],
                "children": [],
            },
        ],
    }
    tree = parse(json.dumps(node))
    sens = collect_sensitive(tree)
    assert [n.label for n in sens] == ["pw2"]
    assert sens[0].frame == [400.0, 300.0, 300.0, 24.0]


def test_frame_key_still_wins_over_position_size():
    node = {
        "role": "AXButton",
        "title": None,
        "label": "OK",
        "frame": [1.0, 2.0, 3.0, 4.0],
        "position": [9.0, 9.0],
        "size": [9.0, 9.0],
        "children": [],
    }
    tree = parse(json.dumps(node))
    assert tree.frame == [1.0, 2.0, 3.0, 4.0]


def test_short_position_without_size_stays_none():
    node = {
        "role": "AXGroup",
        "title": None,
        "label": None,
        "position": [10.0, 10.0],
        "children": [],
    }
    tree = parse(json.dumps(node))
    assert tree is not None
    assert tree.frame is None
    assert not tree.has_frame
