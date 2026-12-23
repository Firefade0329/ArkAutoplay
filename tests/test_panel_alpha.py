"""小窗透明度（选单“游戏”，用户 2026-12-23）。不开视窗：用假的变量和根窗口。"""
import unittest
from types import SimpleNamespace

from arkautoplay import panel


class Var:
    def __init__(self, v):
        self.v = v

    def get(self):
        return self.v


class Transparency(unittest.TestCase):
    def me(self, text):
        root = SimpleNamespace(set={}, attributes=None)
        root.attributes = lambda k, v: root.set.__setitem__(k, v)
        saved = []
        me = SimpleNamespace(v_clear=Var(text), root=root, _save_cfg=lambda: saved.append(1))
        me._clear = lambda: panel.Panel._clear(me)
        me._alpha = lambda: panel.Panel._alpha(me)
        return me, saved

    def test_default_is_the_old_alpha(self):
        self.assertIn(15, panel.TRANSPARENCY)
        me, _ = self.me("15%")
        self.assertAlmostEqual(me._alpha(), 0.85)

    def test_choice_applies_and_saves_only_when_changed(self):
        me, saved = self.me("40%")
        panel.Panel._apply_alpha(me)
        self.assertAlmostEqual(me.root.set["-alpha"], 0.6)
        self.assertEqual(saved, [])                       # 开程序时套用不写设置
        panel.Panel._apply_alpha(me, save=True)
        self.assertEqual(saved, [1])

    def test_unknown_values_fall_back(self):
        for text in ("", "abc", "95%", "-5%"):
            with self.subTest(text=text):
                me, _ = self.me(text)
                self.assertEqual(me._clear(), 15)

    def test_never_fully_invisible(self):
        self.assertLessEqual(max(panel.TRANSPARENCY), 60)


if __name__ == "__main__":
    unittest.main()
