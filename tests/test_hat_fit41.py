"""Water Panda v41. Test the actual contact area of each hat with the fur."""
import unittest
from pathlib import Path
from PIL import Image, ImageChops
from grove_motion import GroveMotion
from pose_appearance import fit_sequence
from wardrobe import BRIMS, Wardrobe, hat_layer, landmarks, headgear_geometry

ASSETS = Path(__file__).resolve().parents[1] / "assets"


def poses():
    for i, frame in enumerate(GroveMotion(ASSETS).faces):
        key = f"grove_{i}"
        yield key, frame, landmarks(frame, key)
    for motion in ("walk", "walk_left", "run", "run_left"):
        keys = [f"pack_{motion}_{i}" for i in range(8)]
        frames = []
        for key in keys:
            with Image.open(ASSETS / (key+".png")) as im:
                frames.append(im.convert("RGBA"))
        for key, (frame, geometry) in zip(keys,fit_sequence(frames,keys)):
            yield key, frame, geometry


class HatFitTests(unittest.TestCase):
    def test_every_brim_overlaps_the_head_throughout_the_middle(self):
        wardrobe = Wardrobe(ASSETS)
        for key, base, geometry in poses():
            for theme in BRIMS:
                with self.subTest(key=key, theme=theme):
                    part = wardrobe.part(theme, "head_front")
                    layer = hat_layer(base, part, *geometry[:2], theme, key)
                    edge = layer.getchannel("A").point(lambda a: 255 if a>=128 else 0)
                    left, top, right, bottom = edge.getbbox()
                    self.assertGreaterEqual(min(left,top,180-right,180-bottom),2)
                    overlap = ImageChops.multiply(edge,base.getchannel("A"))
                    self.assertGreater(overlap.histogram()[255],edge.histogram()[255]*.12)
                    _, _, _, (x, _) = headgear_geometry(*geometry[:2],part.size,theme,key)
                    # Don't count pom-poms or open ornament loops as gaps.
                    for column in range(round(x)-7, round(x)+8):
                        self.assertIsNotNone(overlap.crop((column,0,column+1,180)).getbbox(),column)

    def test_santa_blink_has_no_daylight_under_the_brim(self):
        w=Wardrobe(ASSETS)
        for i,im in enumerate(GroveMotion(ASSETS).faces):
            result=w.dress(im,"christmas",f"grove_{i}")
            for x in range(77,104):
                ys=[y for y in range(61) if result.getpixel((x,y))[3]]
                self.assertEqual(ys,list(range(min(ys),61)),(i,x))
            self.assertEqual(result.crop((61,62,116,87)).tobytes(),im.crop((61,62,116,87)).tobytes())

    def test_winter_scarf_is_continuous_over_the_shoulder(self):
        w=Wardrobe(ASSETS)
        for key,im,geometry in poses():
            if not key.startswith("pack_"):
                continue
            w.geometry[key]=geometry
            result=w.dress(im,"winter",key)
            (l,t,r,b),_,_,left=geometry
            x=(l+r)//2 + (6 if left else -6)
            for col in range(x-13,x+14):
                blues=[y for y in range(b-4,b+12) if result.getpixel((col,y))[2]>result.getpixel((col,y))[0]+25]
                self.assertGreaterEqual(len(blues),5,(key,col))

    def test_side_roll_keeps_every_outfit_visible(self):
        import json
        w=Wardrobe(ASSETS)
        keys=[f"pack_side_roll_{i}" for i in range(4)]
        originals=[]
        for key in keys:
            with Image.open(ASSETS/(key+".png")) as source:
                originals.append(source.convert("RGBA"))
        for key,(base,g) in zip(keys,fit_sequence(originals,keys)):
            w.geometry[key]=g
            for theme in json.loads((ASSETS/"wardrobe_manifest.json").read_text()):
                frame=w.dress(base,theme,key)
                change=ImageChops.difference(frame.convert("RGB"),base.convert("RGB")).convert("L")
                self.assertGreater(sum(change.histogram()[10:]),60,(key,theme))
