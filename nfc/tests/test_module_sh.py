"""Tests for nfc/module.sh (syntax, registration, and temp boot config edits)."""

import os
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ZF_ROOT = os.path.dirname(HERE)
MODULE_SH = os.path.join(HERE, "module.sh")
UI_SH = os.path.join(ZF_ROOT, "lib", "ui.sh")


def run_bash(script, env=None):
    full_env = os.environ.copy()
    full_env["ZF_ROOT"] = ZF_ROOT
    if env:
        full_env.update(env)
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=full_env)


class ModuleShTests(unittest.TestCase):

    def test_syntax_is_valid(self):
        proc = subprocess.run(["bash", "-n", MODULE_SH], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_registers_nfc_module(self):
        proc = run_bash(f'''
            zf_register() {{ echo "$1|$2|$3|$4"; }}
            source "{MODULE_SH}"
        ''')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(
            proc.stdout.strip(),
            "35|NFC|Read 13.56 MHz NFC cards (HW-147C / Si512)|nfc_menu",
        )

    def test_i2c_enable_updates_config_and_backs_it_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = os.path.join(tmp, "config.txt")
            with open(cfg, "w", encoding="utf-8") as fh:
                fh.write("# sample\ndtparam=audio=off\n")

            proc = run_bash(
                f'''
                source "{UI_SH}"
                zf_register() {{ :; }}
                zf_confirm() {{ [[ "$1" == "Make this change?" ]]; }}
                zf_pause() {{ :; }}
                source "{MODULE_SH}"
                nfc_i2c_configured && echo BEFORE=yes || echo BEFORE=no
                nfc_enable
                nfc_i2c_configured && echo AFTER=yes || echo AFTER=no
                ''',
                env={"NFC_BOOT_DIR": tmp, "NFC_I2C_DEV": os.path.join(tmp, "no-i2c")},
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("BEFORE=no", proc.stdout)
            self.assertIn("AFTER=yes", proc.stdout)
            with open(cfg, "r", encoding="utf-8") as fh:
                content = fh.read()
            self.assertIn("dtparam=i2c_arm=on", content)
            backups = [f for f in os.listdir(tmp) if ".zeroflip.bak-" in f]
            self.assertEqual(len(backups), 1)


if __name__ == "__main__":
    unittest.main()
