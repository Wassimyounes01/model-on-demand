"""All requests stay on loopback. No inference engine or model is needed."""
import io
import json
from pathlib import Path
import socket
import subprocess
import sys
import unittest
from unittest.mock import patch

import demand

MOCK = [demand.MOCK_PYTHON, "-IB", str(demand.MOCK)]
CLI = [sys.executable, "-B", str(Path(demand.__file__).resolve())]


class Lifecycle(unittest.TestCase):
    def run_checked(self, fn, error=None):
        original = subprocess.Popen
        children = []

        def launch(args, **kwargs):
            self.assertEqual(args[args.index("--host") + 1], "127.0.0.1")
            self.assertIn("--offline", args)
            self.assertNotIn("shell", kwargs)
            child = original(args, **kwargs)
            self.addCleanup(demand.stop, child)
            children.append(child)
            return child

        with patch.object(demand.subprocess, "Popen", side_effect=launch):
            if error is None:
                result = fn()
            else:
                with self.assertRaises(error):
                    fn()
                result = None
        self.assertEqual(len(children), 1)
        child = children[0]
        self.assertIsNotNone(child.poll(), "An owned server was left running")
        port = int(child.args[child.args.index("--port") + 1])
        with socket.socket() as sock:
            sock.settimeout(0.2)
            self.assertNotEqual(sock.connect_ex((demand.HOST, port)), 0)
        return result

    def test_no_implicit_launch(self):
        with patch.object(sys, "argv", ["demand.py"]), patch.object(subprocess, "Popen") as popen:
            with patch("sys.stderr"), self.assertRaises(SystemExit) as caught:
                demand.main()
            self.assertEqual(caught.exception.code, 2)
            popen.assert_not_called()

    def test_demo(self):
        out = subprocess.check_output(CLI + ["demo"], timeout=20)
        self.assertEqual(json.loads(out), {"answers": ["mock first", "mock second"],
                                           "requests": 2, "stopped": True, "demo": True})

    def test_run_mode_cli(self):
        # Stand-in files validate the path handling. Only the mock is executed.
        argv = ["demand.py", "run", "--server", sys.executable, "--model", str(demand.MOCK),
                "--startup", "8", "--timeout", "5", "--tokens", "50"]
        real_launch = demand.launch

        def substitute(command, prompts, startup, timeout, tokens):
            self.assertEqual(command, [str(Path(sys.executable).resolve()), "--model",
                                       str(demand.MOCK)])
            self.assertEqual((startup, timeout, tokens), (8, 5, 50))
            return real_launch(MOCK, prompts, startup, timeout, tokens)

        with patch.object(sys, "argv", argv), patch.object(demand, "launch", side_effect=substitute):
            with patch("sys.stdin") as reader, patch("sys.stdout", new_callable=io.StringIO) as output:
                reader.buffer = io.BytesIO(b'["check one"]')
                demand.main()
                self.assertEqual(json.loads(output.getvalue()),
                                 {"answers": ["mock check one"], "requests": 1, "stopped": True})

    def test_batch_order_and_reuse(self):
        prompts = ["A", "two\nlines", "Café", "A"]
        data = self.run_checked(lambda: demand.launch(MOCK, prompts))
        self.assertEqual(data["answers"], ["mock " + s for s in prompts])
        self.assertEqual(data["requests"], 4)
        self.assertTrue(data["stopped"])

    def test_empty_input_and_budgets(self):
        with patch.object(subprocess, "Popen") as popen:
            for bad in (None, "x", {}, [], [" "], ["x", 5], ["a"] * 33, ["é" * 8193]):
                with self.assertRaises(ValueError):
                    demand.launch(MOCK, bad)
            for kwargs in (dict(timeout=0), dict(startup=float("nan")), dict(tokens=0)):
                with self.assertRaises(ValueError):
                    demand.launch(MOCK, ["valid"], **kwargs)
            popen.assert_not_called()

    def test_listener_ownership_required(self):
        original = demand.owns_listener

        def health_only(child, port):
            if getattr(self, "checked", False):
                return False
            self.checked = original(child, port)
            return self.checked

        with patch.object(demand, "owns_listener", side_effect=health_only):
            self.run_checked(lambda: demand.launch(MOCK, ["one"]), RuntimeError)
        self.assertTrue(self.checked)

    def test_external_listener_untouched(self):
        with socket.socket() as other:
            other.bind((demand.HOST, 0))
            other.listen(1)
            port = other.getsockname()[1]
            result = self.run_checked(lambda: demand.launch(MOCK, ["one"]))
            self.assertTrue(result["stopped"])
            with socket.create_connection((demand.HOST, port), timeout=1):
                incoming, _ = other.accept()
                incoming.close()

    def test_failed_startup(self):
        self.run_checked(lambda: demand.launch(MOCK + ["--scenario", "starting"],
                                                ["one"], startup=0.5), TimeoutError)

    def test_stalled_request(self):
        self.run_checked(lambda: demand.launch(MOCK + ["--scenario", "stall"],
                                                ["one"], timeout=0.25), TimeoutError)

    def test_invalid_completions(self):
        for scenario, error in (("cut", ValueError), ("bad", ValueError), ("error", RuntimeError)):
            with self.subTest(mode=scenario):
                self.run_checked(lambda: demand.launch(MOCK + ["--scenario", scenario], ["one"]), error)

    def test_early_exit(self):
        self.run_checked(lambda: demand.launch([sys.executable, "-IB", "-c", "raise SystemExit(3)"],
                                              ["one"], startup=5), RuntimeError)

    def test_keyboard_interrupt(self):
        with patch.object(demand, "work", side_effect=KeyboardInterrupt):
            self.run_checked(lambda: demand.launch(MOCK, ["one"]), KeyboardInterrupt)


if __name__ == "__main__":
    unittest.main()
