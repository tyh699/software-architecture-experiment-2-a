import codecs
from pathlib import Path
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kwic import EventBus, build_pipeline, publish_input


class KwicTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.output = self.directory / "结果.txt"

    def cli(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "kwic.py"), *map(str, args)],
                              capture_output=True, timeout=10)

    def file_case(self, data, expected, reverse=False):
        source = self.directory / "输入.txt"
        source.write_bytes(data)
        options = ["--reverse"] if reverse else []
        result = self.cli("--input", source, "--output", self.output, *options)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.output.read_bytes(), expected.encode("utf-8"))

    def test_rotations_and_sort(self):
        self.file_case(b"the quick brown\nAlpha beta\n",
                       "Alpha beta\nbeta Alpha\nbrown the quick\nquick brown the\nthe quick brown\n")

    def test_bom_unicode_whitespace_and_line_endings(self):
        text = "\ufeff  猫\t狗\u00a0鸟\u2003\r\n\t \r独词\n"
        self.file_case(text.encode("utf-8"), "狗 鸟 猫\n独词\n猫 狗 鸟\n鸟 猫 狗\n")

    def test_stable_casefold_order_and_duplicates(self):
        self.file_case("a A\nA a\nStraße\nSTRASSE\nstrasse\nx x\n".encode(),
                       "a A\nA a\nA a\na A\nStraße\nSTRASSE\nstrasse\nx x\nx x\n")

    def test_empty_and_blank_input(self):
        for data in (b"", codecs.BOM_UTF8, b" \t\r\n\n", "\u2003\u00a0\n".encode()):
            with self.subTest(data=data):
                self.file_case(data, "")

    def test_unterminated_last_line(self):
        self.file_case(b"z y", "y z\nz y\n")

    def test_bom_removed_only_at_start(self):
        self.file_case("\ufeffa\n\ufeffb".encode(), "a\n\ufeffb\n")

    def test_same_input_output_path(self):
        self.output.write_bytes(b"b a")
        result = self.cli("--input", self.output, "--output", self.output)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.output.read_bytes(), b"a b\nb a\n")

    def test_invalid_input_does_not_replace_output(self):
        self.output.write_bytes(b"existing")
        source = self.directory / "invalid.txt"
        source.write_bytes(b"hello\n\xff")
        result = self.cli("--input", source, "--output", self.output)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.output.read_bytes(), b"existing")

    def test_cli_errors(self):
        cases = [[], ["--input", "x"], ["--output", self.output],
                 ["--input", "x", "--listen", "127.0.0.1", "0", "--output", self.output],
                 ["--listen", "127.0.0.1", "-1", "--output", self.output],
                 ["--listen", "127.0.0.1", "65536", "--output", self.output],
                 ["--listen", "127.0.0.1", "abc", "--output", self.output]]
        for args in cases:
            with self.subTest(args=args):
                self.assertEqual(self.cli(*args).returncode, 2)

    def test_io_errors(self):
        self.assertEqual(self.cli("--input", self.directory / "missing",
                                  "--output", self.output).returncode, 1)
        source = self.directory / "source"
        source.write_text("hello", encoding="utf-8")
        self.assertEqual(self.cli("--input", source, "--output", self.directory).returncode, 1)

    def socket_case(self, data, expected, half_close, reverse=False):
        options = ["--reverse"] if reverse else []
        process = subprocess.Popen([sys.executable, str(ROOT / "kwic.py"),
                                    "--listen", "127.0.0.1", "0", "--output", str(self.output),
                                    *options],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            ready = queue.Queue()
            threading.Thread(target=lambda: ready.put(process.stderr.readline()), daemon=True).start()
            line = ready.get(timeout=10).decode()
            self.assertTrue(line.startswith("Listening on "), line)
            port = int(line.rsplit(":", 1)[1])
            with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
                for byte in data:
                    client.sendall(bytes([byte]))
                if half_close:
                    client.shutdown(socket.SHUT_WR)
                    # Server must finish while the client's read side remains open.
                    process.wait(timeout=10)
            _, error = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, error)
            self.assertEqual(self.output.read_bytes(), expected.encode())
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=10)

    def test_socket_half_close_with_multiline_utf8(self):
        self.socket_case("\ufeff猫 狗\r\n \t\nA b\r尾".encode(),
                         "A b\nb A\n尾\n狗 猫\n猫 狗\n", True)

    def test_socket_full_close_and_unterminated_line(self):
        self.socket_case(b"z a\nsolo", "a z\nsolo\nz a\n", False)

    def test_socket_empty(self):
        self.socket_case(b"", "", True)

    def test_sort_options_in_both_input_modes(self):
        # Fixed byte expectations distinguish casefold from lower(), and catch
        # reversing the whole ascending result (including equal-key groups).
        data = "\ufeffa A\r\nA a\nStraße\nSTRASSE\nstrasse\nx x".encode()
        ascending = "a A\nA a\nA a\na A\nStraße\nSTRASSE\nstrasse\nx x\nx x\n"
        descending = "x x\nx x\nStraße\nSTRASSE\nstrasse\na A\nA a\nA a\na A\n"
        for mode in ("file", "socket"):
            for reverse, expected in ((False, ascending), (True, descending)):
                with self.subTest(mode=mode, reverse=reverse):
                    if mode == "file":
                        self.file_case(data, expected, reverse=reverse)
                    else:
                        self.socket_case(data, expected, True, reverse=reverse)

    def test_reverse_empty_inputs_in_both_modes(self):
        for data in (b"", codecs.BOM_UTF8, " \t\r\n\u2003\u00a0\n".encode()):
            for mode in ("file", "socket"):
                with self.subTest(mode=mode, data=data):
                    if mode == "file":
                        self.file_case(data, "", reverse=True)
                    else:
                        self.socket_case(data, "", False, reverse=True)

    def test_pipeline_reverse_option_and_default_compatibility(self):
        for options, expected in (({}, b"a A\nA a\nz\n"),
                                  ({"reverse": False}, b"a A\nA a\nz\n"),
                                  ({"reverse": True}, b"z\na A\nA a\n")):
            with self.subTest(options=options):
                bus = build_pipeline(self.output, **options)
                publish_input(bus, ["a A", "z"])
                self.assertEqual(self.output.read_bytes(), expected)

    def test_event_delivery_order(self):
        bus = EventBus()
        calls = []
        bus.subscribe("example", lambda value: calls.append((1, value)))
        bus.subscribe("example", lambda value: calls.append((2, value)))
        bus.publish("example", "payload")
        self.assertEqual(calls, [(1, "payload"), (2, "payload")])

    def test_generation_order_before_sort(self):
        bus = build_pipeline(self.output)
        generated = []
        bus.subscribe("shift", generated.append)
        publish_input(bus, ["b a c", "x x"])
        self.assertEqual(generated, ["b a c", "a c b", "c b a", "x x", "x x"])


if __name__ == "__main__":
    unittest.main()
