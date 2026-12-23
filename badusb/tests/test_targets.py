"""Tests for the target OS profiles and the portable payload commands."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import keymaps.us as us  # noqa: E402
import targets.linux as t_linux  # noqa: E402
import targets.macos as t_macos  # noqa: E402
import targets.windows as t_windows  # noqa: E402
from duckyscript import compile_script, DuckyError  # noqa: E402

ALL_TARGETS = (t_linux, t_windows, t_macos)


class ProfileContractTests(unittest.TestCase):
    def test_profiles_define_the_contract(self):
        for prof in ALL_TARGETS:
            for attr in ("NAME", "DESCRIPTION", "PRIMARY_MOD", "LAUNCHER", "TERMINAL"):
                self.assertTrue(hasattr(prof, attr),
                                "%s is missing %s" % (prof.__name__, attr))

    def test_primary_mod_is_a_known_modifier(self):
        for prof in ALL_TARGETS:
            self.assertIn(prof.PRIMARY_MOD, us.MODIFIERS, prof.__name__)

    def test_profile_sequences_compile(self):
        # Every profile's own sequences must be valid DuckyScript.
        for prof in ALL_TARGETS:
            for name in ("LAUNCHER", "TERMINAL"):
                text = "\n".join(getattr(prof, name))
                self.assertTrue(compile_script(text, us, prof),
                                "%s.%s compiled to nothing" % (prof.__name__, name))

    def test_name_matches_module(self):
        for prof in ALL_TARGETS:
            self.assertEqual(prof.NAME, prof.__name__.split(".")[-1])


class ModCommandTests(unittest.TestCase):
    def test_mod_is_ctrl_on_linux_and_windows(self):
        # 'c' usage is 0x06
        for prof in (t_linux, t_windows):
            self.assertEqual(compile_script("MOD c", us, prof),
                             [("tap", us.LCTRL, [0x06])], prof.__name__)

    def test_mod_is_command_on_macos(self):
        self.assertEqual(compile_script("MOD c", us, t_macos),
                         [("tap", us.LGUI, [0x06])])

    def test_mod_accepts_extra_modifiers(self):
        self.assertEqual(compile_script("MOD SHIFT t", us, t_linux),
                         [("tap", us.LCTRL | us.LSHIFT, [0x17])])

    def test_mod_without_target_raises(self):
        with self.assertRaises(DuckyError):
            compile_script("MOD c", us)


class TerminalAndLauncherTests(unittest.TestCase):
    def test_terminal_expands_to_the_profile_sequence(self):
        for prof in ALL_TARGETS:
            expanded = compile_script("TERMINAL", us, prof)
            direct = compile_script("\n".join(prof.TERMINAL), us, prof)
            self.assertEqual(expanded, direct, prof.__name__)

    def test_terminal_differs_between_targets(self):
        self.assertNotEqual(compile_script("TERMINAL", us, t_windows),
                            compile_script("TERMINAL", us, t_macos))

    def test_launcher_types_text_and_presses_enter(self):
        events = compile_script("LAUNCHER ab", us, t_windows)
        opener = compile_script("\n".join(t_windows.LAUNCHER), us, t_windows)
        self.assertEqual(
            events,
            opener + [("tap", 0, [0x04]), ("tap", 0, [0x05]),
                      ("tap", 0, [us.NAMED["ENTER"]])],
        )

    def test_portable_commands_need_a_target(self):
        for src in ("TERMINAL", "LAUNCHER notepad"):
            with self.assertRaises(DuckyError):
                compile_script(src, us)

    def test_plain_payloads_still_work_without_a_target(self):
        self.assertEqual(compile_script("STRING a", us), [("tap", 0, [0x04])])


class PayloadFileTests(unittest.TestCase):
    """Every shipped payload must compile for the targets it claims."""

    def _payload_dir(self):
        return os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "payloads"
        )

    def test_shipped_payloads_compile(self):
        base = self._payload_dir()
        by_dir = {
            "any": ALL_TARGETS,
            "linux": (t_linux,),
            "windows": (t_windows,),
            "macos": (t_macos,),
        }
        checked = 0
        for sub, profs in by_dir.items():
            d = os.path.join(base, sub)
            if not os.path.isdir(d):
                continue
            for fn in sorted(os.listdir(d)):
                if not fn.endswith(".txt"):
                    continue
                with open(os.path.join(d, fn), encoding="utf-8") as f:
                    text = f.read()
                for prof in profs:
                    try:
                        compile_script(text, us, prof)
                    except DuckyError as e:
                        self.fail("%s/%s failed for %s: %s" % (sub, fn, prof.NAME, e))
                    checked += 1
        self.assertGreater(checked, 0, "no payloads were checked")


if __name__ == "__main__":
    unittest.main()
