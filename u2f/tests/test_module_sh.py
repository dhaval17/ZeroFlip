"""Tests for u2f shell scripts (syntax and module registration)."""

import os
import subprocess
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ZF_ROOT = os.path.dirname(HERE)
MODULE_SH = os.path.join(HERE, "module.sh")
SETUP_SH = os.path.join(HERE, "setup_u2f_gadget.sh")
TEARDOWN_SH = os.path.join(HERE, "teardown_u2f_gadget.sh")


class U2FShellTests(unittest.TestCase):

    def test_scripts_pass_bash_syntax_check(self):
        for path in (MODULE_SH, SETUP_SH, TEARDOWN_SH):
            proc = subprocess.run(["bash", "-n", path], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"{path}: {proc.stderr}")

    def test_registers_u2f_module(self):
        env = os.environ.copy()
        env["ZF_ROOT"] = ZF_ROOT
        proc = subprocess.run(
            ["bash", "-c", f'zf_register() {{ echo "$1|$2|$3|$4"; }}; source "{MODULE_SH}"'],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(
            proc.stdout.strip(),
            "40|U2F|FIDO2/CTAP2.0 passkeys & U2F (CTAP1) security key over USB|u2f_menu",
        )


if __name__ == "__main__":
    unittest.main()
