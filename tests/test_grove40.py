from pathlib import Path
import json
import unittest
from types import SimpleNamespace
from grove_motion import GroveMotion, expression, cel, SIP, keyed
from wardrobe import Wardrobe

ASSETS=Path(__file__).resolve().parents[1]/'assets'


class GroveTests(unittest.TestCase):
    def test_hover_returns_to_idle_and_blink_is_visible_at_idle_cadence(self):
        self.assertEqual(expression(1, .29), 5)
        self.assertEqual(expression(1, 2.1), 0)
        self.assertIn(1, {expression(i*.08) for i in range(60)})

    def test_sip_has_four_different_drawings_and_settles(self):
        motion=GroveMotion(ASSETS)
        poses=[cel(SIP,ts) for ts in (.2,.7,1.3,2.6)]
        self.assertEqual(len({motion.sips[i].tobytes() for i in poses}),4)
        self.assertEqual(cel(SIP,4),poses[0])
        for sprite in motion.faces+[keyed(s) for s in motion.sips]:
            alpha=sprite.getchannel("A")
            self.assertTrue(all(i in (0,255) for _,i in alpha.getcolors()))
            l,t,r,b=alpha.getbbox()
            self.assertAlmostEqual(b,172,delta=2)
            self.assertGreater(min(l,t,180-r),3)

    def test_seasonal_expressions_keep_clear_canvas_edges(self):
        motion=GroveMotion(ASSETS)
        pet=SimpleNamespace(wardrobe=Wardrobe(ASSETS))
        for key in json.loads((ASSETS/'wardrobe_manifest.json').read_text()):
            for idx in range(6):
                frame=motion.dressed(pet,idx,key)
                self.assertEqual(frame.size,(180,180))
                self.assertNotEqual(frame.tobytes(),motion.faces[idx].tobytes())
                l,t,r,b=frame.getchannel("A").getbbox()
                self.assertGreaterEqual(min(l,t,180-r,180-b),1,(key,idx))

