"""In-place upgrades must never redirect the other installation's data or update feed."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from hypothesis import given, settings, strategies as st
from qml_proto import live_hud
from linux_updates import InstallLayout


class Channels(unittest.TestCase):
    @given(st.sampled_from(['PlanetHelper', 'PlanetHelperQML']), st.booleans(),
           st.one_of(st.none(), st.text(alphabet=' abc한글012', min_size=1)))
    def test_mac_data_survives_relaunch_and_renames(self, exe, frozen, custom):
        env = {'HOME': '/tmp/test-home'}
        if custom is not None:
            env['PLANET_EXP_DATA_DIR'] = '/tmp/' + custom
        with patch.dict(os.environ, env, clear=True), patch.object(sys, 'platform', 'darwin'), \
             patch.object(sys, 'executable', '/renamed.app/Contents/MacOS/' + exe), \
             patch.object(sys, 'frozen', frozen, create=True):
            stable = frozen and exe == 'PlanetHelper'
            self.assertEqual(live_hud.production_channel(), stable)
            folder = 'Maple Planet Helper Auto Trial' if stable else 'Maple Planet Helper QML Trial'
            self.assertEqual(live_hud.trial_data_dir(), Path(env.get('PLANET_EXP_DATA_DIR',
                             '/tmp/test-home/Library/Application Support/' + folder)))

    @settings(max_examples=25, deadline=None)
    @given(st.lists(st.booleans(), min_size=2, max_size=10))
    def test_interleaved_upgrades_and_rollbacks(self, steps):
        layouts = [InstallLayout(), InstallLayout(qml=True)]
        with TemporaryDirectory() as d:
            root = Path(d)
            for layout in layouts:
                for folder in (root, root / layout.versions / 'v1.4.64-upgrade'):
                    for name in (layout.main, '.venv/bin/python'):
                        (folder / name).parent.mkdir(exist_ok=True, parents=True)
                        (folder / name).touch()
            for use_qml in steps:
                active, other = layouts[use_qml], layouts[not use_qml]
                before = other.state(root)
                old = active.state(root)['current']
                new = 'v1.4.64-upgrade' if old == '.' else '.'
                active.switch(root, old, new)
                with self.assertRaises(ValueError):
                    active.switch(root, old, new)
                self.assertEqual(active.state(root), {'current': new, 'previous': old})
                self.assertEqual(other.state(root), before)
                for layout in layouts:
                    layout.entry(root, layout.state(root)['current'])
