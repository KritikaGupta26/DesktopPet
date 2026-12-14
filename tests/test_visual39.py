import math
import runpy
import unittest
from pathlib import Path
from unittest.mock import Mock
from PIL import Image
from studio_visuals import breathing_pose, COLORS

ROOT = Path(__file__).resolve().parents[1]
M = runpy.run_path(str(ROOT / 'Start_Water_Puppy.pyw'))

class VisualUpgradeTests(unittest.TestCase):
    def test_breathing_preserves_floor_canvas_and_binary_desktop_alpha(self):
        source = Image.new('RGBA', (180,180))
        source.paste((80,60,45,255), (40,20,140,165))
        frames = [breathing_pose(source, phase/24) for phase in range(24)]
        for frame in frames:
            self.assertEqual(frame.size, source.size)
            self.assertEqual(frame.getchannel('A').getbbox()[3], 165)
            self.assertTrue(set(frame.getchannel('A').getdata()) <= {0,255})
            self.assertIsNone(frame.crop((0,0,180,5)).getbbox())
        self.assertNotEqual(frames[0].tobytes(), frames[12].tobytes())
        self.assertEqual(breathing_pose(source, 0).tobytes(), breathing_pose(source, 1).tobytes())

    def test_chart_fits_small_viewport_and_zero_days_are_not_bars(self):
        pet = M['WaterPet'].__new__(M['WaterPet'])
        pet.chart_canvas = canvas = Mock()
        canvas.winfo_exists.return_value = True
        canvas.winfo_width.return_value = 260
        pet._draw_week_chart({})
        canvas.create_rectangle.assert_not_called()
        labels = [call.kwargs['text'] for call in canvas.create_text.call_args_list]
        self.assertEqual(len(labels),7)
        self.assertTrue(all(len(label)==3 for label in labels))
        for call in canvas.create_oval.call_args_list:
            self.assertGreaterEqual(call.args[0],0)
            self.assertLessEqual(call.args[2],260)

    def test_dashboard_logging_does_not_dismiss_custom_alert(self):
        pet = M['WaterPet'].__new__(M['WaterPet'])
        pet.active_alert_kind = 'custom'
        pet.prompt_visible = False
        pet.record_water = Mock()
        pet.history_feedback_var = Mock()
        pet._log_home_water(200)
        pet.record_water.assert_not_called()
        self.assertFalse(pet.prompt_visible)
        pet.active_alert_kind = ''
        pet._log_home_water(200)
        pet.record_water.assert_called_once_with(200)

    def test_small_body_text_has_readable_contrast(self):
        def light(color):
            rgb = [int(color[i:i+2],16)/255 for i in (1,3,5)]
            rgb = [v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4 for v in rgb]
            return sum(a*b for a,b in zip(rgb,(.2126,.7152,.0722)))
        for fg,bg in [('muted','surface'),('nav_text','rail'),('nav_active','nav_bg'),('accent','surface_hover')]:
            a,b = sorted((light(COLORS[fg]), light(COLORS[bg])))
            self.assertGreaterEqual((b+.05)/(a+.05),4.5)
