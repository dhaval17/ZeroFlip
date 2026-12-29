"""Tests for nrf24/module.sh (syntax, registration, and SPI config helper)."""

import os
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ZF_ROOT = os.path.dirname(HERE)
MODULE_SH = os.path.join(HERE, "module.sh")


class NRF24ShellTests(unittest.TestCase):

    def test_module_sh_syntax_ok(self):
        proc = subprocess.run(["bash", "-n", MODULE_SH], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_registers_nrf24_module(self):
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
            "45|2.4 GHz|Spectrum scan and ESB listen (nRF24L01+ PA+LNA)|nrf24_menu",
        )

    def test_spi_configured_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = os.path.join(tmp, "config.txt")
            with open(cfg, "w", encoding="utf-8") as fh:
                fh.write("#dtparam=spi=on\n")
            env = os.environ.copy()
            env["ZF_ROOT"] = ZF_ROOT
            env["NRF24_BOOT_DIR"] = tmp
            proc = subprocess.run(
                ["bash", "-c", f'zf_register() {{ :; }}; source "{MODULE_SH}"; nrf24_spi_configured'],
                env=env,
            )
            self.assertNotEqual(proc.returncode, 0)

            with open(cfg, "w", encoding="utf-8") as fh:
                fh.write("dtparam=spi=on\n")
            proc = subprocess.run(
                ["bash", "-c", f'zf_register() {{ :; }}; source "{MODULE_SH}"; nrf24_spi_configured'],
                env=env,
            )
            self.assertEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
